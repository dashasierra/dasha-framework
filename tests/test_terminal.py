"""Tests for the cross-platform Terminal wrapper, using a fake console, and for the
POSIX and Windows console backends."""

import ctypes
import os
import signal
import sys
import threading
import unittest
from ctypes import wintypes
from io import StringIO
from typing import Any
from unittest import mock
from unittest.mock import Mock, patch

from dasha.terminal import Terminal, _make_console, ansi


class FakeConsole:
    """Records calls instead of touching a real console."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.has_outgrown_window = False
        self.stream: StringIO | None = None
        self.output_at_refit = ""  # what had been written when refit came

    def enable(self) -> None:
        """Record that the console was enabled."""
        self.calls.append("enable")

    def restore(self) -> None:
        """Record that the console was restored."""
        self.calls.append("restore")

    def read(self, timeout: float | None = None) -> str:
        """Pretend ``q`` was pressed.

        :param timeout: Ignored.
        """
        self.calls.append(f"read({timeout})")
        return "q"

    def refit(self) -> None:
        """Record the refit, and what had been written by then."""
        self.calls.append("refit")
        self.has_outgrown_window = False
        if self.stream is not None:
            self.output_at_refit = self.stream.getvalue()


class TerminalTests(unittest.TestCase):
    """Terminal must always leave the user's terminal as it found it."""

    def setUp(self) -> None:
        self.console = FakeConsole()
        patcher = patch("dasha.terminal._make_console", return_value=self.console)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stream = StringIO()

    def test_enters_and_leaves_alternate_screen(self) -> None:
        """The alternate screen is entered on enter and left on exit."""
        with Terminal(self.stream) as terminal:
            self.assertTrue(self.stream.getvalue().startswith(ansi.ENTER_ALT_SCREEN))
            self.assertEqual(terminal.read(0.5), "q")
        output = self.stream.getvalue()
        self.assertTrue(output.endswith(ansi.LEAVE_ALT_SCREEN + ansi.RESTORE_SCROLLBAR))
        self.assertIn(ansi.SHOW_CURSOR, output)
        self.assertEqual(self.console.calls, ["enable", "read(0.5)", "restore"])

    def test_scroll_bar_is_saved_hidden_and_restored(self) -> None:
        """The scroll bar is saved, hidden and restored."""
        with Terminal(self.stream):
            entered = self.stream.getvalue()
            self.assertIn(ansi.HIDE_SCROLLBAR, entered)
            self.assertNotIn(ansi.RESTORE_SCROLLBAR, entered)
        self.assertEqual(self.stream.getvalue().count(ansi.RESTORE_SCROLLBAR), 1)
        self.assertEqual(ansi.HIDE_SCROLLBAR, "\x1b[?30s\x1b[?30l")
        self.assertEqual(ansi.RESTORE_SCROLLBAR, "\x1b[?30r")

    def test_mouse_reporting_is_switched_on_and_off(self) -> None:
        """Mouse reporting is enabled inside the session and disabled after."""
        with Terminal(self.stream):
            self.assertTrue(self.stream.getvalue().endswith(ansi.ENABLE_MOUSE))
        output = self.stream.getvalue()
        self.assertLess(
            output.index(ansi.DISABLE_MOUSE), output.index(ansi.LEAVE_ALT_SCREEN)
        )

    def test_bracketed_paste_is_switched_on_and_off(self) -> None:
        """Bracketed paste is switched on and off."""
        with Terminal(self.stream, mouse=False):
            self.assertIn(ansi.ENABLE_BRACKETED_PASTE, self.stream.getvalue())
            self.assertNotIn(ansi.DISABLE_BRACKETED_PASTE, self.stream.getvalue())
        output = self.stream.getvalue()
        self.assertLess(
            output.index(ansi.DISABLE_BRACKETED_PASTE),
            output.index(ansi.LEAVE_ALT_SCREEN),
        )
        self.assertEqual(ansi.ENABLE_BRACKETED_PASTE, "\x1b[?2004h")
        self.assertEqual(ansi.DISABLE_BRACKETED_PASTE, "\x1b[?2004l")

    def test_mouse_reporting_can_be_turned_off(self) -> None:
        """With mouse=False no mouse sequences are sent."""
        with Terminal(self.stream, mouse=False):
            pass
        self.assertNotIn(ansi.ENABLE_MOUSE, self.stream.getvalue())
        self.assertNotIn(ansi.DISABLE_MOUSE, self.stream.getvalue())

    def test_restores_console_after_exception(self) -> None:
        """An error inside the session still restores the terminal."""
        with self.assertRaises(RuntimeError):
            with Terminal(self.stream):
                raise RuntimeError("boom")
        self.assertTrue(
            self.stream.getvalue().endswith(
                ansi.LEAVE_ALT_SCREEN + ansi.RESTORE_SCROLLBAR
            )
        )
        self.assertEqual(self.console.calls, ["enable", "restore"])

    def test_suspended(self) -> None:
        """Suspended."""
        with Terminal(self.stream) as terminal:
            entered = self.stream.getvalue()
            with terminal.suspended():
                given_back = self.stream.getvalue()[len(entered) :]
                self.assertIn(ansi.DISABLE_MOUSE, given_back)
                self.assertIn(ansi.SHOW_CURSOR, given_back)
                self.assertTrue(
                    given_back.endswith(ansi.LEAVE_ALT_SCREEN + ansi.RESTORE_SCROLLBAR)
                )
                self.assertEqual(self.console.calls, ["enable", "restore"])
            taken = self.stream.getvalue()[len(entered) + len(given_back) :]
            self.assertEqual(taken, entered)
            self.assertIn(ansi.CLEAR_SCREEN, taken)
            self.assertEqual(self.console.calls, ["enable", "restore", "enable"])
        self.assertEqual(self.console.calls[-1], "restore")

    def test_suspended_takes_it_back_after_a_failure(self) -> None:
        """Even when what ran meanwhile failed."""
        with Terminal(self.stream) as terminal:
            with self.assertRaises(RuntimeError):
                with terminal.suspended():
                    raise RuntimeError("boom")
            self.assertEqual(self.console.calls, ["enable", "restore", "enable"])
            self.assertTrue(self.stream.getvalue().endswith(ansi.ENABLE_MOUSE))

    def test_suspended_without_the_mouse(self) -> None:
        """Mouse reporting stays off where it was not asked for."""
        with Terminal(self.stream, mouse=False) as terminal:
            with terminal.suspended():
                pass
        self.assertNotIn(ansi.ENABLE_MOUSE, self.stream.getvalue())

    def test_outgrown_screen_is_entered_afresh(self) -> None:
        """An outgrown screen is entered afresh."""
        self.console.stream = self.stream
        with Terminal(self.stream) as terminal:
            self.assertFalse(terminal.take_cleared())
            before = self.stream.getvalue()
            self.console.has_outgrown_window = True
            self.assertEqual(terminal.read(), "q")
            self.assertEqual(self.console.calls, ["enable", "read(None)", "refit"])
            self.assertEqual(
                self.console.output_at_refit, before + ansi.LEAVE_ALT_SCREEN
            )
            self.assertEqual(
                self.stream.getvalue()[len(self.console.output_at_refit) :],
                ansi.ENTER_ALT_SCREEN
                + ansi.HIDE_CURSOR
                + ansi.CLEAR_SCREEN
                + ansi.ENABLE_BRACKETED_PASTE
                + ansi.ENABLE_MOUSE,
            )
            self.assertTrue(terminal.take_cleared())
            self.assertFalse(terminal.take_cleared())
            self.assertEqual(terminal.read(), "q")  # it fits now: left alone
            self.assertFalse(terminal.take_cleared())
        self.assertEqual(self.console.calls.count("refit"), 1)

    def test_outgrown_screen_without_the_mouse(self) -> None:
        """An outgrown screen without the mouse."""
        with Terminal(self.stream, mouse=False) as terminal:
            self.console.has_outgrown_window = True
            terminal.read()
            self.assertTrue(terminal.take_cleared())
        self.assertNotIn(ansi.ENABLE_MOUSE, self.stream.getvalue())

    def test_reads_that_fit_leave_the_screen_alone(self) -> None:
        """Without the console's report, a read writes nothing."""
        with Terminal(self.stream) as terminal:
            before = self.stream.getvalue()
            terminal.read()
            self.assertEqual(self.stream.getvalue(), before)
            self.assertFalse(terminal.take_cleared())

    def test_size_falls_back_when_terminal_reports_none(self) -> None:
        """A terminal with no usable size is treated as 80x24."""
        with patch("os.get_terminal_size", return_value=os.terminal_size((0, 0))):
            self.assertEqual(tuple(Terminal(self.stream).size()), (80, 24))


class TerminalFailureTests(unittest.TestCase):
    """What Terminal does when the real terminal fails it."""

    def test_console_restored_when_entering_fails(self) -> None:
        """If writing the opening sequences fails, the console is put back."""
        console = FakeConsole()
        stream = Mock()
        stream.write.side_effect = OSError("gone")
        with patch("dasha.terminal._make_console", return_value=console):
            terminal = Terminal(stream)
        with self.assertRaises(OSError):
            with terminal:
                self.fail("should not be entered")
        self.assertEqual(console.calls, ["enable", "restore"])


class MakeConsoleTests(unittest.TestCase):
    """The backend is chosen by platform; each is tried on any system."""

    def test_windows(self) -> None:
        """Windows gets the Windows console."""
        module = Mock()
        modules = {"dasha.terminal._windows": module}
        with patch("sys.platform", "win32"), patch.dict(sys.modules, modules):
            console = _make_console()
        self.assertIs(console, module.WindowsConsole.return_value)

    def test_other_systems(self) -> None:
        """Everything else gets the POSIX console."""
        module = Mock()
        modules = {"dasha.terminal._posix": module}
        with patch("sys.platform", "linux"), patch.dict(sys.modules, modules):
            console = _make_console()
        self.assertIs(console, module.PosixConsole.return_value)


class AnsiTests(unittest.TestCase):
    """Escape sequence helpers."""

    def test_move_to_is_one_based(self) -> None:
        """Rows and columns are 0-based in Python but 1-based on the wire."""
        self.assertEqual(ansi.move_to(0, 0), "\x1b[1;1H")
        self.assertEqual(ansi.move_to(4, 9), "\x1b[5;10H")


if sys.platform != "win32":
    import termios  # pylint: disable=import-error  # absent on Windows

    from dasha.terminal._posix import PosixConsole

    PATIENCE = 5.0
    """Seconds to wait before failing."""

    # pylint: disable=no-member  # signals and openpty are absent on Windows
    # pylint: disable=protected-access  # the pipe is what is being tested

    class PosixConsoleTests(unittest.TestCase):
        """The POSIX console, on a pseudo-terminal of its own."""

        def setUp(self) -> None:
            self.main, self.other = os.openpty()
            self.addCleanup(os.close, self.main)
            self.addCleanup(os.close, self.other)

        def console(self) -> PosixConsole:
            """A console reading the pseudo-terminal."""
            stdin = mock.Mock()
            stdin.fileno.return_value = self.other
            with mock.patch("sys.stdin", stdin):
                console = PosixConsole()
            self.addCleanup(console.restore)
            return console

        def test_enable_and_restore(self) -> None:
            """Raw mode and the resize handler last until restore."""
            before = termios.tcgetattr(self.other)
            handler = signal.getsignal(signal.SIGWINCH)
            console = self.console()
            console.enable()
            self.assertFalse(termios.tcgetattr(self.other)[3] & termios.ICANON)
            self.assertNotEqual(signal.getsignal(signal.SIGWINCH), handler)
            wake_read, wake_write = console._wake_read, console._wake_write
            console.restore()
            self.assertEqual(termios.tcgetattr(self.other), before)
            self.assertEqual(signal.getsignal(signal.SIGWINCH), handler)
            assert wake_read is not None and wake_write is not None
            for fd in (wake_read, wake_write):
                with self.assertRaises(OSError):
                    os.fstat(fd)
            console.restore()  # again: nothing left to put back
            console.wake()  # and nothing to wake

        def test_restore_when_never_enabled(self) -> None:
            """Restoring a console that was never enabled changes nothing."""
            before = termios.tcgetattr(self.other)
            self.console().restore()
            self.assertEqual(termios.tcgetattr(self.other), before)

        def test_resize_ends_a_read(self) -> None:
            """A resize signal ends a read that is waiting."""
            console = self.console()
            console.enable()
            signal.raise_signal(signal.SIGWINCH)
            self.assertEqual(console.read(PATIENCE), "")
            self.assertTrue(console.is_woken)
            self.assertEqual(console.read(0.05), "")  # the wake-up was used up
            self.assertFalse(console.is_woken)

        def test_wake_while_one_is_waiting(self) -> None:
            """When a wake-up is already waiting, another is not needed."""
            console = self.console()
            console.enable()
            assert console._wake_write is not None
            with self.assertRaises(BlockingIOError):
                while True:  # fill the pipe
                    os.write(console._wake_write, b"\0" * 4096)
            console.wake()
            console._on_resize(signal.SIGWINCH, None)
            self.assertEqual(console.read(PATIENCE), "")
            self.assertTrue(console.is_woken)

        def test_resize_after_restore(self) -> None:
            """A resize signal that arrives once restored is dropped."""
            console = self.console()
            console.enable()
            console.restore()
            console._on_resize(signal.SIGWINCH, None)  # no pipe left to write to

        def test_enable_away_from_the_main_thread(self) -> None:
            """Signal handlers can only be set in the main thread: no resizes."""
            console = self.console()
            handler = signal.getsignal(signal.SIGWINCH)
            thread = threading.Thread(target=console.enable)
            thread.start()
            thread.join(PATIENCE)
            self.assertFalse(console._watching_resizes)
            self.assertEqual(signal.getsignal(signal.SIGWINCH), handler)
            os.write(self.main, b"x")
            self.assertEqual(console.read(PATIENCE), "x")
            console.restore()

        def test_read_without_enable(self) -> None:
            """Reading works before enable, with no wake-up pipe to watch."""
            console = self.console()
            self.assertEqual(console.read(0.05), "")
            self.assertFalse(console.is_woken)
            os.write(self.main, b"hi\n")  # the terminal still waits for a line
            self.assertEqual(console.read(PATIENCE), "hi\n")
            console._drain_wake_pipe()  # and there is nothing to drain

        def test_wake_pipe_that_has_closed(self) -> None:
            """A wake-up pipe with no writer left ends the read, and ends the drain."""
            console = self.console()
            console.enable()
            assert console._wake_write is not None
            os.close(console._wake_write)
            console._wake_write = None
            self.assertEqual(console.read(PATIENCE), "")
            self.assertTrue(console.is_woken)


if sys.platform == "win32":
    from dasha.terminal import _windows
    from dasha.terminal._winbuffer import (
        COORD,
        CONSOLE_SCREEN_BUFFER_INFO,
        SMALL_RECT,
    )
    from dasha.terminal._windows import (
        CTRL_PRESSED,
        INPUT_RECORD,
        KEY_EVENT,
        VK_OEM_3,
        VK_SPACE,
        WINDOW_BUFFER_SIZE_EVENT,
        WindowsConsole,
        records_to_text,
    )

    def make_records(*specs: tuple[int, str, bool]) -> "list[INPUT_RECORD]":
        """Build input records.

        :param specs: (event type, character, key down) triples.
        """
        records = []
        for event_type, char, down in specs:
            record = INPUT_RECORD(EventType=event_type)
            record.Event.KeyEvent.bKeyDown = down
            record.Event.KeyEvent.wRepeatCount = 1
            record.Event.KeyEvent.UnicodeChar = char
            records.append(record)
        return records

    class RecordsToTextTests(unittest.TestCase):
        """Turning console input records into text."""

        def convert(self, *specs: tuple[int, str, bool]) -> tuple[str, bool]:
            """Run ``records_to_text`` on built records.

            :param specs: (event type, character, key down) triples.
            """
            records = make_records(*specs)
            array = (INPUT_RECORD * len(records))(*records)
            return records_to_text(array, len(records))

        def test_key_downs_become_text(self) -> None:
            """Key presses give their characters; releases are skipped."""
            self.assertEqual(
                self.convert(
                    (KEY_EVENT, "\x1b", True),
                    (KEY_EVENT, "[", True),
                    (KEY_EVENT, "[", False),
                    (KEY_EVENT, "A", True),
                ),
                ("\x1b[A", False),
            )

        def test_resize_is_reported(self) -> None:
            """A window buffer size event sets the resized flag."""
            self.assertEqual(
                self.convert((WINDOW_BUFFER_SIZE_EVENT, "\0", False)), ("", True)
            )

        def test_surrogate_pairs_are_joined(self) -> None:
            """Characters beyond U+FFFF arrive in two halves and are joined."""
            text, _ = self.convert(
                (KEY_EVENT, chr(0xD83D), True), (KEY_EVENT, chr(0xDE00), True)
            )
            self.assertEqual(text, chr(0x1F600))

        def test_halves_split_between_reads(self) -> None:
            """Halves split between reads."""
            held: list[int] = []
            first = make_records((KEY_EVENT, "a", True), (KEY_EVENT, chr(0xD83D), True))
            second = make_records(
                (KEY_EVENT, chr(0xDE00), True), (KEY_EVENT, "b", True)
            )
            for records, expected in ((first, "a"), (second, chr(0x1F600) + "b")):
                array = (INPUT_RECORD * 2)(*records)
                self.assertEqual(records_to_text(array, 2, held), (expected, False))
            self.assertEqual(held, [])

        def test_repeat_count(self) -> None:
            """A held key's repeat count is honoured."""
            records = make_records((KEY_EVENT, "x", True))
            records[0].Event.KeyEvent.wRepeatCount = 3
            array = (INPUT_RECORD * 1)(*records)
            self.assertEqual(records_to_text(array, 1), ("xxx", False))

        def test_space_release_is_reported(self) -> None:
            """A Space release is reported."""
            records = make_records(
                (KEY_EVENT, " ", True), (KEY_EVENT, " ", False), (KEY_EVENT, "x", False)
            )
            records[1].Event.KeyEvent.wVirtualKeyCode = VK_SPACE
            records[2].Event.KeyEvent.wVirtualKeyCode = ord("X")
            array = (INPUT_RECORD * 3)(*records)
            text, _ = records_to_text(array, 3)
            self.assertEqual(text, " " + ansi.SPACE_RELEASED)
            self.assertTrue(WindowsConsole.can_report_key_releases)

        def test_ctrl_tilde_types_nul(self) -> None:
            """Ctrl+~ (and Ctrl+Space, Ctrl+2) type NUL, as in other terminals."""
            records = make_records(
                (KEY_EVENT, "\0", True),
                (KEY_EVENT, "\0", True),
                (KEY_EVENT, "\0", True),
            )
            records[0].Event.KeyEvent.wVirtualKeyCode = VK_OEM_3
            records[0].Event.KeyEvent.dwControlKeyState = CTRL_PRESSED
            records[1].Event.KeyEvent.wVirtualKeyCode = VK_OEM_3  # no Ctrl
            records[2].Event.KeyEvent.wVirtualKeyCode = 0x11  # Ctrl on its own
            records[2].Event.KeyEvent.dwControlKeyState = CTRL_PRESSED
            array = (INPUT_RECORD * 3)(*records)
            self.assertEqual(records_to_text(array, 3), ("\0", False))

    def screen_buffer(
        columns: int, lines: int, window: tuple[int, int, int, int]
    ) -> CONSOLE_SCREEN_BUFFER_INFO:
        """A screen buffer's info.

        :param columns: Buffer width.
        :param lines: Buffer height.
        :param window: Window (left, top, right, bottom).
        """
        return CONSOLE_SCREEN_BUFFER_INFO(
            dwSize=COORD(columns, lines), srWindow=SMALL_RECT(*window)
        )

    class OutgrownWindowTests(unittest.TestCase):
        """Noticing an outgrown window."""

        def setUp(self) -> None:
            self.console = WindowsConsole()
            waiting = patch.object(self.console, "_wait", return_value=True)
            waiting.start()
            self.addCleanup(waiting.stop)

        def read_resize(self, info: "CONSOLE_SCREEN_BUFFER_INFO | OSError") -> str:
            """Read one resize event.

            :param info: Buffer info, or an error.
            """

            def one_resize(
                _handle: int, records: "ctypes.Array[INPUT_RECORD]", *args: Any
            ) -> int:
                records[0] = make_records((WINDOW_BUFFER_SIZE_EVENT, "\0", False))[0]
                # pylint: disable-next=protected-access
                args[-1]._obj.value = 1  # the count, passed by reference
                return 1

            with (
                patch.object(_windows, "_ReadConsoleInputW", one_resize),
                patch.object(_windows, "buffer_info", side_effect=[info]),
            ):
                return self.console.read(0)

        def test_restored_window_is_reported(self) -> None:
            """A restored window is reported."""
            self.assertEqual(
                self.read_resize(screen_buffer(213, 63, (0, 35, 117, 62))), ""
            )
            self.assertTrue(self.console.is_woken)
            self.assertTrue(self.console.has_outgrown_window)

        def test_fitting_buffer_is_not_reported(self) -> None:
            """Maximising: the buffer grows with the window."""
            self.read_resize(screen_buffer(213, 63, (0, 0, 212, 62)))
            self.assertTrue(self.console.is_woken)
            self.assertFalse(self.console.has_outgrown_window)

        def test_unknown_buffer_is_not_reported(self) -> None:
            """If the console cannot say, the screen is left as it is."""
            self.read_resize(OSError("no console"))
            self.assertFalse(self.console.has_outgrown_window)

        def test_refit_fits_the_main_buffer_and_clears_the_report(self) -> None:
            """Refit fits the main buffer."""
            self.read_resize(screen_buffer(213, 63, (0, 35, 117, 62)))
            # pylint: disable-next=protected-access
            hider = self.console._scroll_bars
            with patch.object(hider, "refit", side_effect=OSError) as refit:
                self.console.refit()
            refit.assert_called_once_with()
            self.assertFalse(self.console.has_outgrown_window)

    class ConsoleModeTests(unittest.TestCase):
        """Setting the console's modes, and putting them back."""

        def setUp(self) -> None:
            self.console = WindowsConsole()
            # pylint: disable-next=protected-access
            self.hider = self.console._scroll_bars
            self.set_modes: list[tuple[int, int]] = []
            for name, value in (
                ("_get_mode", {"side_effect": [0x0003, 0x01F7]}),
                ("_set_mode", {"side_effect": self.record_mode}),
            ):
                patcher = patch.object(_windows, name, **value)
                patcher.start()
                self.addCleanup(patcher.stop)

        def record_mode(self, handle: int, mode: int) -> None:
            """Note a mode set.

            :param handle: The console handle.
            :param mode: The mode.
            """
            self.set_modes.append((handle, mode))

        def test_enable_then_restore(self) -> None:
            """Enable turns on VT output and raw input; restore puts both
            back once."""
            with patch.object(self.hider, "hide") as hide:
                self.console.enable()
            hide.assert_called_once_with()
            output_mode = self.set_modes[0][1]
            input_mode = self.set_modes[1][1]
            self.assertEqual(len(self.set_modes), 2)
            self.assertTrue(output_mode & _windows.ENABLE_VIRTUAL_TERMINAL_PROCESSING)
            self.assertTrue(input_mode & _windows.ENABLE_VIRTUAL_TERMINAL_INPUT)
            self.assertFalse(input_mode & _windows.ENABLE_LINE_INPUT)
            self.assertFalse(input_mode & _windows.ENABLE_QUICK_EDIT_MODE)
            self.set_modes.clear()
            with patch.object(self.hider, "restore") as restore:
                self.console.restore()
                self.console.restore()
            self.assertEqual([mode for _, mode in self.set_modes], [0x01F7, 0x0003])
            self.assertEqual(restore.call_count, 2)

        def test_scroll_bar_errors_are_ignored(self) -> None:
            """Scroll bars that cannot be hidden or restored stop nothing."""
            with patch.object(self.hider, "hide", side_effect=OSError):
                self.console.enable()
            with patch.object(self.hider, "restore", side_effect=OSError):
                self.console.restore()
            self.assertEqual(len(self.set_modes), 4)

        def test_console_without_vt_output(self) -> None:
            """A console that cannot take VT output says so, and changes no
            input mode."""
            with patch.object(_windows, "_set_mode", side_effect=OSError):
                with self.assertRaisesRegex(OSError, "ANSI escape sequences"):
                    self.console.enable()
            self.console.restore()
            self.assertEqual(self.set_modes, [])

    class ConsoleCallTests(unittest.TestCase):
        """Failing console calls, waiting and reading."""

        def test_failures_raise(self) -> None:
            """Failed handle and mode calls raise ``OSError``."""
            # pylint: disable=protected-access
            with patch.object(
                _windows, "_GetStdHandle", return_value=_windows.INVALID_HANDLE_VALUE
            ):
                with self.assertRaises(OSError):
                    _windows._std_handle(_windows.STD_INPUT_HANDLE)
            with patch.object(_windows, "_GetConsoleMode", return_value=0):
                with self.assertRaises(OSError):
                    _windows._get_mode(0)
            with patch.object(_windows, "_SetConsoleMode", return_value=0):
                with self.assertRaises(OSError):
                    _windows._set_mode(0, 0)

        def test_modes_are_read_and_set(self) -> None:
            """The console's mode is read through a pointer and set by value."""
            # pylint: disable=protected-access

            def get_mode(_handle: int, pointer: Any) -> int:
                # pylint: disable-next=protected-access
                pointer._obj.value = 0x01F7  # the mode, passed by reference
                return 1

            with patch.object(_windows, "_GetConsoleMode", get_mode):
                self.assertEqual(_windows._get_mode(5), 0x01F7)
            with patch.object(_windows, "_SetConsoleMode", return_value=1) as setter:
                _windows._set_mode(5, 0x0003)
            setter.assert_called_once_with(5, 0x0003)

        def test_wait_results(self) -> None:
            """Input, a timeout, a wake and a failure."""
            console = WindowsConsole()
            results = [
                _windows.WAIT_OBJECT_0,
                _windows.WAIT_TIMEOUT,
                _windows.WAIT_OBJECT_0 + 1,
                0xFFFFFFFF,
            ]
            with patch.object(
                _windows, "_WaitForMultipleObjects", side_effect=results
            ) as wait:
                # pylint: disable=protected-access
                self.assertTrue(console._wait(None))
                self.assertFalse(console._wait(0))
                self.assertFalse(console.is_woken)
                self.assertFalse(console._wait(0))
                self.assertTrue(console.is_woken)
                with self.assertRaises(OSError):
                    console._wait(0)
            self.assertEqual(wait.call_args_list[0].args[3], _windows.INFINITE)
            self.assertEqual(wait.call_args_list[1].args[3], 0)

        def test_wake_sets_the_event(self) -> None:
            """Wake signals the event a read waits on; failing to make one
            raises ``OSError``."""
            # pylint: disable=protected-access
            console = WindowsConsole()
            console.wake()
            handles = (ctypes.wintypes.HANDLE * 1)(console._wake_event)
            waited = _windows._WaitForMultipleObjects(1, handles, False, 0)
            self.assertEqual(waited, _windows.WAIT_OBJECT_0)
            with patch.object(_windows, "_CreateEventW", return_value=None):
                with self.assertRaises(OSError):
                    WindowsConsole()

        def test_other_records_are_skipped(self) -> None:
            """Focus and menu records give no text."""
            records = make_records((0x0010, "\0", False), (KEY_EVENT, "a", True))
            array = (INPUT_RECORD * 2)(*records)
            self.assertEqual(records_to_text(array, 2), ("a", False))

        def test_failed_read_raises(self) -> None:
            """A failed read raises ``OSError``."""
            console = WindowsConsole()
            with (
                patch.object(console, "_wait", return_value=True),
                patch.object(_windows, "_ReadConsoleInputW", return_value=0),
            ):
                with self.assertRaises(OSError):
                    console.read(0)

        def test_releases_alone_keep_waiting(self) -> None:
            """Records with no text and no resize are read past."""

            def one_release(
                _handle: int, records: "ctypes.Array[INPUT_RECORD]", *args: Any
            ) -> int:
                records[0] = make_records((KEY_EVENT, "a", False))[0]
                # pylint: disable-next=protected-access
                args[-1]._obj.value = 1  # the count, passed by reference
                return 1

            console = WindowsConsole()
            with (
                patch.object(console, "_wait", side_effect=[True, False]) as wait,
                patch.object(_windows, "_ReadConsoleInputW", one_release),
            ):
                self.assertEqual(console.read(0), "")
            self.assertEqual(wait.call_count, 2)
            self.assertFalse(console.is_woken)


if sys.platform == "win32":
    from dasha.terminal import _winbuffer
    from dasha.terminal._winbuffer import (
        COORD,
        CONSOLE_SCREEN_BUFFER_INFO,
        SMALL_RECT,
        ScrollBarHider,
        buffer_info,
    )

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateConsoleScreenBuffer.restype = wintypes.HANDLE
    kernel32.CreateConsoleScreenBuffer.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPVOID,
    ]
    kernel32.SetConsoleScreenBufferSize.argtypes = [wintypes.HANDLE, COORD]
    kernel32.WriteConsoleOutputCharacterW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        COORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.ReadConsoleOutputCharacterW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        COORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.SetConsoleCursorPosition.argtypes = [wintypes.HANDLE, COORD]
    kernel32.SetConsoleWindowInfo.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.POINTER(SMALL_RECT),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    GENERIC_READ_WRITE = 0x80000000 | 0x40000000
    CONSOLE_TEXTMODE_BUFFER = 1
    INVALID_HANDLE = wintypes.HANDLE(-1).value

    class ScrollBarHiderTests(unittest.TestCase):
        """Shrinking to the window and restoring everything afterwards."""

        def setUp(self) -> None:
            handle = kernel32.CreateConsoleScreenBuffer(
                GENERIC_READ_WRITE, 0, None, CONSOLE_TEXTMODE_BUFFER, None
            )
            if handle in (None, INVALID_HANDLE):
                self.skipTest("no console attached to this process")
            self.handle = int(handle)
            self.addCleanup(kernel32.CloseHandle, self.handle)
            # A tall buffer, like a PowerShell window's, with 80 numbered rows:
            # more than one copy chunk (8000 cells is 66 rows at 120 columns).
            if not kernel32.SetConsoleScreenBufferSize(self.handle, COORD(120, 300)):
                self.skipTest("cannot resize a console buffer here")
            # A pseudoconsole (Windows Terminal, say) puts its buffer back to
            # the window's size once the window is set, so it never has scroll
            # bars to hide; these tests are for the classic console.
            window = buffer_info(self.handle).srWindow
            kernel32.SetConsoleWindowInfo(self.handle, True, ctypes.byref(window))
            if buffer_info(self.handle).dwSize.Y != 300:
                self.skipTest("this console fits its buffer to its window")
            for row in range(80):
                self.write_row(row, f"row {row}")
            kernel32.SetConsoleCursorPosition(self.handle, COORD(0, 79))

        def write_row(self, row: int, text: str) -> None:
            """Write text at the start of a row.

            :param row: The row.
            :param text: The text.
            """
            written = wintypes.DWORD()
            kernel32.WriteConsoleOutputCharacterW(
                self.handle, text, len(text), COORD(0, row), ctypes.byref(written)
            )

        def read_row(self, row: int) -> str:
            """A row's first characters.

            :param row: The row.
            """
            buffer = ctypes.create_unicode_buffer(10)
            read = wintypes.DWORD()
            kernel32.ReadConsoleOutputCharacterW(
                self.handle, buffer, 10, COORD(0, row), ctypes.byref(read)
            )
            return ctypes.wstring_at(buffer, read.value).rstrip()

        def test_hide_shrinks_and_restore_brings_everything_back(self) -> None:
            """The buffer fits the window while hidden; history survives."""
            before = buffer_info(self.handle)
            hider = ScrollBarHider(self.handle)
            hider.hide()
            self.assertTrue(hider.is_active)
            during = buffer_info(self.handle)
            window = during.srWindow
            self.assertEqual(
                (during.dwSize.X, during.dwSize.Y),
                (window.Right - window.Left + 1, window.Bottom - window.Top + 1),
            )
            hider.restore()
            self.assertFalse(hider.is_active)
            after = buffer_info(self.handle)
            self.assertEqual((after.dwSize.X, after.dwSize.Y), (120, 300))
            self.assertEqual(after.dwCursorPosition.Y, before.dwCursorPosition.Y)
            for row in (0, 1, 65, 66, 67, 79):
                self.assertEqual(self.read_row(row), f"row {row}")
            self.assertEqual(self.read_row(80), "")

        def set_window(self, columns: int, lines: int, bottom: int) -> None:
            """Set the visible window.

            :param columns: Window width.
            :param lines: Window height.
            :param bottom: Bottom row.
            """
            window = SMALL_RECT(0, bottom - lines + 1, columns - 1, bottom)
            if not kernel32.SetConsoleWindowInfo(
                self.handle, True, ctypes.byref(window)
            ):
                self.skipTest(f"cannot make a {columns}x{lines} console window")

        def test_restore_while_the_window_is_larger(self) -> None:
            """Restore while the window is larger."""
            self.set_window(40, 20, 19)
            # A pseudoconsole (Windows Terminal, say) keeps its buffer's width.
            if not kernel32.SetConsoleScreenBufferSize(self.handle, COORD(60, 300)):
                self.skipTest("cannot change a console buffer's width here")
            hider = ScrollBarHider(self.handle)
            hider.hide()
            # Maximising grows the main buffer along with the window.
            kernel32.SetConsoleScreenBufferSize(self.handle, COORD(80, 30))
            self.set_window(80, 30, 29)
            written = wintypes.DWORD()
            kernel32.WriteConsoleOutputCharacterW(
                self.handle, "rewrapped", 9, COORD(60, 1), ctypes.byref(written)
            )
            hider.restore()
            after = buffer_info(self.handle)
            self.assertEqual((after.dwSize.X, after.dwSize.Y), (80, 300))
            self.assertEqual(after.dwCursorPosition.Y, 79)
            window = after.srWindow
            self.assertEqual(
                (window.Left, window.Top, window.Right, window.Bottom),
                (0, 0, 79, 29),
            )
            for row in (0, 1, 65, 66, 67, 79):
                self.assertEqual(self.read_row(row), f"row {row}")
            buffer = ctypes.create_unicode_buffer(9)
            kernel32.ReadConsoleOutputCharacterW(
                self.handle, buffer, 9, COORD(60, 1), ctypes.byref(written)
            )
            self.assertEqual(buffer.value.strip(), "")

        def test_buffer_that_fits_is_left_alone(self) -> None:
            """No scroll bars to hide: nothing is saved or changed."""
            info = buffer_info(self.handle)
            window = info.srWindow
            fitted = COORD(
                window.Right - window.Left + 1, window.Bottom - window.Top + 1
            )
            kernel32.SetConsoleScreenBufferSize(self.handle, fitted)
            hider = ScrollBarHider(self.handle)
            hider.hide()
            self.assertFalse(hider.is_active)
            hider.restore()  # harmless

    class ScrollBarHiderEdgeTests(unittest.TestCase):
        """The cases that need no console: it is described, not attached."""

        def test_failing_call_raises(self) -> None:
            """A call Windows refuses raises ``OSError``."""
            with self.assertRaises(OSError):
                buffer_info(0)

        def test_refit_before_hide_does_nothing(self) -> None:
            """With nothing saved, there is nothing to fit."""
            with patch.object(_winbuffer, "buffer_info") as info:
                ScrollBarHider(0).refit()
            info.assert_not_called()

        def test_refit_of_a_buffer_that_fits(self) -> None:
            """A buffer already the size of its window is not resized."""
            fitted = CONSOLE_SCREEN_BUFFER_INFO(
                dwSize=COORD(80, 24), srWindow=SMALL_RECT(0, 0, 79, 23)
            )
            hider = ScrollBarHider(0)
            hider._saved = (fitted, [])  # pylint: disable=protected-access
            with (
                patch.object(_winbuffer, "buffer_info", return_value=fitted),
                patch.object(_winbuffer, "_SetConsoleScreenBufferSize") as resize,
            ):
                hider.refit()
            resize.assert_not_called()


if __name__ == "__main__":
    unittest.main()
