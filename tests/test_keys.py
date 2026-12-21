"""Tests for the key test screen's loop (``dasha.keytest.run``), key releases, and
buttons held down by Space."""

import unittest
from io import StringIO
from typing import cast

from dasha.canvas import Canvas, Rect
from dasha.dialog import Dialog
from dasha.events import InputDecoder, KeyReleaseEvent, decode
from dasha.keytest import run, describe
from dasha.manager import PresentationManager
from dasha.shortcuts import Shortcuts
from dasha.terminal import Terminal, ansi
from dasha.widgets import Button, Widget
from dasha.window import Window
from tests.support import assert_lines_shown, without_styles
from tests.test_manager import FakeTerminal


class KeyTestTerminal(FakeTerminal):
    """A scripted terminal keeping each frame, cleared on request.

    :param inputs: Reads; ``""`` is a timeout.
    :param sizes: Sizes to report, if any.
    :param clear_at: Frame after which the screen is cleared.
    """

    def __init__(
        self,
        inputs: list[str],
        sizes: list[tuple[int, int]] | None = None,
        clear_at: int = -1,
    ) -> None:
        super().__init__(inputs, sizes=sizes)
        self.frames: list[str] = []
        self.clear_at = clear_at
        self.cleared = False

    def flush(self) -> None:
        """Keep what was written since the last flush."""
        self.frames.append(self.output.getvalue())
        self.output = StringIO()
        self.cleared = len(self.frames) == self.clear_at

    def take_cleared(self) -> bool:
        """Whether the screen was cleared since last asked."""
        cleared, self.cleared = self.cleared, False
        return cleared


class RunTests(unittest.TestCase):
    """Showing each event until Ctrl+C."""

    def test_shows_keys_and_mouse_until_ctrl_c(self) -> None:
        """Keys and clicks are listed; plain movement is not; Ctrl+C ends."""
        terminal = KeyTestTerminal(
            ["a", "\x1b[<35;3;2M", "\x1b[<0;3;2M", "\x03", "never read"],
            sizes=[(80, 10)],
        )
        run(cast(Terminal, terminal))
        self.assertEqual(terminal.inputs, ["never read"])
        output = "".join(terminal.frames)
        assert_lines_shown(self, '"a" (A)\nmouse left press at row 1, column 2', output)
        self.assertNotIn("move", without_styles(output))

    def test_cleared_screen_is_drawn_again(self) -> None:
        """After the terminal clears the screen, the header is drawn again."""
        terminal = KeyTestTerminal(["", "", "\x03"], sizes=[(80, 10)], clear_at=2)
        run(cast(Terminal, terminal))
        self.assertIn("key test", without_styles(terminal.frames[2]))
        self.assertNotIn("key test", without_styles(terminal.frames[1]))

    def test_no_room_for_the_list(self) -> None:
        """On a screen with room only for the header, no keys are listed."""
        terminal = KeyTestTerminal(["a", "", "\x03"], sizes=[(80, 3)])
        run(cast(Terminal, terminal))
        self.assertNotIn('"a"', without_styles("".join(terminal.frames)))


class DecodingTests(unittest.TestCase):
    """The kitty keyboard protocol's event types."""

    def test_release(self) -> None:
        """Event 3 is a release."""
        self.assertEqual(decode(ansi.SPACE_RELEASED), [KeyReleaseEvent(" ")])
        self.assertEqual(decode("\x1b[97;5:3u"), [KeyReleaseEvent("ctrl+a")])
        self.assertEqual(decode("\x1b[97;5:1u\x1b[97;5:2u"), ["ctrl+a", "ctrl+a"])

    def test_split_across_reads(self) -> None:
        """A release can arrive in pieces."""
        decoder = InputDecoder()
        self.assertEqual(decoder.feed(" \x1b[32;1"), [" "])
        self.assertEqual(decoder.feed(":3u"), [KeyReleaseEvent(" ")])

    def test_key_test_shows_it(self) -> None:
        """The key test names releases."""
        self.assertEqual(describe(KeyReleaseEvent(" ")), "release  space")


class ButtonTests(unittest.TestCase):
    """Space holds a button in where releases are reported."""

    def setUp(self) -> None:
        self.pressed: list[str] = []
        self.window = Window("W", Rect(0, 0, 8, 40))
        self.ok = self.window.add(
            Button("&OK", 1, 1, action=lambda b: self.pressed.append("ok"))
        )
        self.other = self.window.add(Button("&No", 4, 1, default=True))
        self.shortcuts = Shortcuts()

    def tearDown(self) -> None:
        Widget.key_releases = False

    def test_held_until_released(self) -> None:
        """Held until released."""
        Widget.key_releases = True
        for _ in range(3):  # the press, and two repeats while held
            self.window.handle_key(" ", self.shortcuts)
        self.assertEqual(self.pressed, [])
        canvas = Canvas(40, 8)
        self.window.paint(canvas, active=True)
        face_row = 2  # the window's interior starts at row 1
        self.assertEqual(canvas.text(face_row)[1:4], "   ")  # moved right one
        self.window.handle_key_release(" ")
        self.assertEqual(self.pressed, ["ok"])
        self.window.handle_key_release(" ")  # a stray release: nothing more
        self.assertEqual(self.pressed, ["ok"])

    def test_focus_moved_away_cancels(self) -> None:
        """Moving the focus cancels."""
        Widget.key_releases = True
        self.window.handle_key(" ", self.shortcuts)
        self.window.handle_key("tab", self.shortcuts)
        self.window.handle_key_release(" ")
        self.assertEqual(self.pressed, [])

    def test_without_releases_it_presses_at_once(self) -> None:
        """Without releases it presses at once."""
        self.window.handle_key(" ", self.shortcuts)
        self.assertEqual(self.pressed, ["ok"])

    def test_enter_presses_at_once(self) -> None:
        """Enter never waits: it presses as soon as it arrives."""
        Widget.key_releases = True
        self.window.handle_key("enter", self.shortcuts)
        self.assertEqual(self.pressed, ["ok"])


class ReleasingTerminal(FakeTerminal):
    """A scripted terminal that reports key releases, as Windows does."""

    can_report_key_releases = True


class ManagerTests(unittest.TestCase):
    """Releases reach the focused widget, in windows and dialogs."""

    def test_in_a_dialog(self) -> None:
        """In the Shutdown dialog, Space then its release presses Shutdown."""
        manager = PresentationManager()
        terminal = ReleasingTerminal(["\x11", " ", ansi.SPACE_RELEASED, "never read"])
        manager.run(cast(Terminal, terminal))
        self.assertEqual(terminal.inputs, ["never read"])
        self.assertFalse(Widget.key_releases)  # put back once Dasha Framework stops

    def test_without_releases_in_a_dialog(self) -> None:
        """Without releases, Space alone presses Shutdown, as before."""
        manager = PresentationManager()
        terminal = FakeTerminal(["\x11", " ", "never read"])
        manager.run(cast(Terminal, terminal))
        self.assertEqual(terminal.inputs, ["never read"])

    def test_in_a_window(self) -> None:
        """The manager passes releases to the active window."""
        pressed: list[str] = []
        window = Window("W", Rect(1, 0, 8, 30))
        window.add(Button("&Go", 1, 1, action=lambda b: pressed.append("go")))
        window.add(Button("&Stop", 4, 1))
        manager = PresentationManager(windows=[window])
        manager.run(
            cast(
                Terminal,
                ReleasingTerminal([" ", "", ansi.SPACE_RELEASED, "\x11", "\r"]),
            )
        )
        self.assertEqual(pressed, ["go"])

    def test_dialog_widget_release(self) -> None:
        """A dialog is a window, so its buttons hear releases too."""
        dialog = Dialog("Q", 30, 8)
        dialog.add(Button("&OK", 1, 2, result="ok", default=True))
        Widget.key_releases = True
        try:
            dialog.handle_key(" ", Shortcuts())
            self.assertIsNone(dialog.result)
            dialog.handle_key_release(" ")
            self.assertEqual(dialog.result, "ok")
        finally:
            Widget.key_releases = False


if __name__ == "__main__":
    unittest.main()
