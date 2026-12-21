"""Tests for the POSIX console backend."""

import os
import signal
import sys
import threading
import unittest
from unittest import mock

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


if __name__ == "__main__":
    unittest.main()
