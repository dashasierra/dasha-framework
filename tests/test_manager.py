"""Tests for the presentation manager: Z-order, menus, dragging, the main loop, and the
desktop's edges (settings that cannot be kept, windows added twice, popups placed
near the bottom)."""

# pylint: disable=too-many-lines

# pylint: disable=protected-access

import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from io import StringIO
from pathlib import Path
from typing import cast
from unittest import mock
from unittest.mock import patch

from dasha import registry
from dasha.application import Application
from dasha.canvas import Canvas, Rect
from dasha.desktop import Desktop
from dasha.dialog import Dialog, Popup
from dasha.events import MouseEvent, KeyReleaseEvent
from dasha.manager import (
    PresentationManager,
    _catch_ending_signals,
    drawn_active,
    _Drag,
    _RestoreItem,
)
from dasha.menu import Menu, MenuItem
from dasha.recovery import TerminalFailed
from dasha.registry import AppEntry
from dasha.terminal import Terminal
from dasha.widgets import AutoCompleteBox
from dasha.window import DOUBLE, SINGLE, Window

from tests.support import isolated_home

BURGER = "\N{IDENTICAL TO}"


def make_windows() -> list[Window]:
    """Three overlapping windows."""
    return [
        Window("A", Rect(1, 0, 4, 10)),
        Window("B", Rect(2, 2, 4, 10)),
        Window("C", Rect(3, 4, 4, 10)),
    ]


def titles(manager: PresentationManager) -> str:
    """Window titles, back to front.

    :param manager: The desktop.
    """
    return "".join(window.title for window in manager.windows)


def press(row: int, column: int) -> MouseEvent:
    """A left-button press.

    :param row: Screen row.
    :param column: Screen column.
    """
    return MouseEvent("press", "left", row, column)


def drag(row: int, column: int) -> MouseEvent:
    """A left-button drag.

    :param row: Screen row.
    :param column: Screen column.
    """
    return MouseEvent("drag", "left", row, column)


def release(row: int, column: int) -> MouseEvent:
    """A left-button release.

    :param row: Screen row.
    :param column: Screen column.
    """
    return MouseEvent("release", "left", row, column)


class ZOrderTests(unittest.TestCase):
    """Stacking and activating windows."""

    def setUp(self) -> None:
        self.windows = make_windows()
        self.manager = PresentationManager(windows=self.windows)

    def test_last_added_is_active(self) -> None:
        """New windows go on top and become active."""
        self.assertEqual(titles(self.manager), "ABC")
        self.assertIs(self.manager.active_window, self.windows[2])

    def test_bring_to_front_and_send_to_back(self) -> None:
        """Windows can be raised and lowered."""
        self.manager.bring_to_front(self.windows[0])
        self.assertEqual(titles(self.manager), "BCA")
        self.manager.send_to_back(self.windows[0])
        self.assertEqual(titles(self.manager), "ABC")

    def test_next_and_previous_cycle(self) -> None:
        """Next sends the front window to the back; previous undoes it."""
        self.manager.activate_next()
        self.assertEqual(titles(self.manager), "CAB")
        self.manager.activate_previous()
        self.assertEqual(titles(self.manager), "ABC")

    def test_keys_switch_windows_and_quit(self) -> None:
        """The default key bindings drive the Z-order and quitting."""
        self.manager.handle_event("f6")
        self.assertIs(self.manager.active_window, self.windows[1])
        self.manager.handle_event("shift+f6")
        self.assertIs(self.manager.active_window, self.windows[2])
        self.manager.handle_event("tab")  # Tab no longer changes window
        self.assertIs(self.manager.active_window, self.windows[2])
        self.manager._running = True  # pylint: disable=protected-access
        self.manager.handle_event("escape")  # Escape no longer exits
        self.assertTrue(self.manager.is_running)
        self.manager.handle_event("ctrl+q")
        self.assertFalse(self.manager.is_running)

    def test_mouse_events(self) -> None:
        """Mouse events and raising."""
        a, b, _ = self.windows
        self.manager.handle_event(MouseEvent("scroll", "up", 1, 0))
        self.manager.handle_event(MouseEvent("release", "left", 1, 0))
        self.manager.handle_event(MouseEvent("press", "middle", 1, 0))
        self.assertEqual(titles(self.manager), "ABC")
        self.manager.handle_event(MouseEvent("press", "right", 1, 0))
        self.assertEqual(titles(self.manager), "BCA")
        self.manager.handle_event(MouseEvent("press", "right", 0, 0))  # menu bar
        self.assertEqual(titles(self.manager), "BCA")
        self.manager.handle_event(press(2, 11))
        self.assertIs(self.manager.active_window, b)
        self.manager.handle_event(press(1, 0))
        self.assertIs(self.manager.active_window, a)
        self.manager.handle_event(press(7, 19))
        self.assertIs(self.manager.active_window, a)

    def test_window_at_finds_front_most(self) -> None:
        """Hit-testing picks the top window at a point."""
        self.assertIs(self.manager.window_at(3, 5), self.windows[2])
        self.assertIs(self.manager.window_at(1, 0), self.windows[0])
        self.assertIsNone(self.manager.window_at(10, 30))

    def test_adding_twice_is_rejected(self) -> None:
        """A window can only be on the desktop once."""
        with self.assertRaises(ValueError):
            self.manager.add(self.windows[0])

    def test_compose_draws_front_window_on_top(self) -> None:
        """The front window gets the double frame and covers the others."""
        canvas = Canvas(20, 8)
        self.manager.compose(canvas)
        self.assertEqual(canvas.cell(3, 4)[0], DOUBLE.top_left)
        self.assertEqual(canvas.cell(1, 0)[0], SINGLE.top_left)
        self.assertEqual(canvas.cell(6, 19)[0], Desktop.pattern)
        self.assertEqual(canvas.cell(7, 19), (" ", self.manager.status_bar.style))


class MenuTests(unittest.TestCase):
    """The menu bar: system menu plus the active window's menus."""

    def setUp(self) -> None:
        self.chosen: list[str] = []
        self.edit = Menu(
            "&Edit", [MenuItem("&Copy", lambda: self.chosen.append("copy"))]
        )
        self.view = Menu(
            "&View", [MenuItem("&Zoom", lambda: self.chosen.append("zoom"))]
        )
        self.a = Window("A", Rect(1, 0, 4, 10), menus=[self.edit])
        self.b = Window("B", Rect(2, 30, 4, 10), menus=[self.view])
        self.manager = PresentationManager(windows=[self.a, self.b])

    def menu_titles(self) -> list[str]:
        """Titles currently on the menu bar."""
        return [menu.title for menu in self.manager.bar_menus()]

    def test_bar_follows_active_window(self) -> None:
        """The system menu always comes first, then the active window's menus."""
        self.assertEqual(self.menu_titles(), [BURGER, "&View"])
        self.manager.bring_to_front(self.a)
        self.assertEqual(self.menu_titles(), [BURGER, "&Edit"])
        self.manager.remove(self.a)
        self.manager.remove(self.b)
        self.assertEqual(self.menu_titles(), [BURGER])

    def test_bar_is_painted_on_top_row(self) -> None:
        """The burger and window menu titles are drawn on row 0."""
        canvas = Canvas(30, 6)
        self.manager.compose(canvas)
        self.assertEqual(canvas.text(0), "  " + BURGER + "  View " + " " * 20)

    def test_exit_from_system_menu_by_keyboard(self) -> None:
        """F10 opens the system menu; Shutdown's letter, S, quits."""
        self.manager._running = True  # pylint: disable=protected-access
        self.manager.handle_event("f10")
        self.assertIs(self.manager.menu_bar.open_menu, self.manager.system_menu)
        self.manager.handle_event("s")
        self.assertFalse(self.manager.is_running)
        self.assertFalse(self.manager.menu_bar.is_open)

    def test_exit_from_system_menu_by_mouse(self) -> None:
        """Exit from the system menu by mouse."""
        self.manager._running = True  # pylint: disable=protected-access
        self.manager.handle_event(press(0, 1))
        self.assertTrue(self.manager.menu_bar.is_open)
        self.manager.handle_event(press(6, 3))
        self.assertFalse(self.manager.is_running)

    def test_escape_closes_menu_before_quitting(self) -> None:
        """Escape closes a menu before quitting."""
        self.manager._running = True  # pylint: disable=protected-access
        self.manager.handle_event("alt+v")
        self.assertIs(self.manager.menu_bar.open_menu, self.view)
        self.manager.handle_event("escape")
        self.assertFalse(self.manager.menu_bar.is_open)
        self.assertTrue(self.manager.is_running)
        self.manager.handle_event("escape")
        self.assertTrue(self.manager.is_running)
        self.manager.handle_event("ctrl+q")
        self.assertFalse(self.manager.is_running)

    def test_window_menu_item_runs_action(self) -> None:
        """Choosing an item of the active window's menu runs its action."""
        self.manager.handle_event("alt+v")
        self.manager.handle_event("z")
        self.assertEqual(self.chosen, ["zoom"])

    def test_open_menu_takes_input(self) -> None:
        """An open menu takes input."""
        self.manager.handle_event("f10")
        self.manager.handle_event("tab")
        self.assertIs(self.manager.active_window, self.b)
        self.manager.handle_event(press(1, 0))  # the drop-down's own frame
        self.assertTrue(self.manager.menu_bar.is_open)
        self.manager.handle_event(press(6, 45))  # outside: closes the menu
        self.assertFalse(self.manager.menu_bar.is_open)
        self.assertIs(self.manager.active_window, self.b)

    def test_switching_windows_closes_open_menu(self) -> None:
        """If the menus change while one is open, it closes."""
        self.manager.handle_event("alt+v")
        self.manager.bring_to_front(self.a)
        self.manager.handle_event("down")  # menus re-synced first
        self.assertFalse(self.manager.menu_bar.is_open)

    def test_system_menu_can_be_extended(self) -> None:
        """Applications can add items to the system menu."""
        self.manager.system_menu.items.insert(
            0, MenuItem("&About", lambda: self.chosen.append("about"))
        )
        self.manager.handle_event("f10")
        self.manager.handle_event("a")
        self.assertEqual(self.chosen, ["about"])


class DragTests(unittest.TestCase):
    """Moving windows by dragging the title bar."""

    def setUp(self) -> None:
        self.windows = make_windows()
        self.manager = PresentationManager(windows=self.windows)

    def drag_path(self, *events: MouseEvent) -> None:
        """Send mouse events.

        :param events: The events.
        """
        for event in events:
            self.manager.handle_event(event)

    def test_drag_title_bar_moves_window(self) -> None:
        """The window follows the pointer, keeping the grab point."""
        c = self.windows[2]  # at row 3, column 4
        self.drag_path(press(3, 7), drag(4, 8), drag(10, 20))
        self.assertIs(self.manager.dragging, c)
        self.assertEqual((c.rect.row, c.rect.column), (10, 17))
        self.drag_path(release(10, 20), drag(5, 5))
        self.assertIsNone(self.manager.dragging)
        self.assertEqual((c.rect.row, c.rect.column), (10, 17))

    def test_dragging_back_window_raises_it_first(self) -> None:
        """Grabbing a back window's title bar brings it forward and moves it."""
        a = self.windows[0]  # title bar row 1, columns 0-9, uncovered there
        self.drag_path(press(1, 1), drag(5, 31), release(5, 31))
        self.assertIs(self.manager.active_window, a)
        self.assertEqual((a.rect.row, a.rect.column), (5, 30))

    def test_cannot_drag_under_menu_bar(self) -> None:
        """The title bar stops just below the menu bar."""
        c = self.windows[2]
        self.drag_path(press(3, 7), drag(0, 7), release(0, 7))
        self.assertEqual((c.rect.row, c.rect.column), (1, 4))

    def test_pressing_body_does_not_drag(self) -> None:
        """Only the top row starts a drag."""
        c = self.windows[2]
        self.drag_path(press(4, 7), drag(10, 20))
        self.assertIsNone(self.manager.dragging)
        self.assertEqual(c.rect, Rect(3, 4, 4, 10))

    def test_other_buttons_do_not_drag(self) -> None:
        """Right-button drags are ignored."""
        self.manager.handle_event(MouseEvent("press", "right", 3, 7))
        self.assertIsNone(self.manager.dragging)

    def test_window_can_be_dragged_partly_off_screen(self) -> None:
        """A window dragged past the edge stays there."""
        c = self.windows[2]
        self.drag_path(press(3, 13), drag(5, 0), release(5, 0))
        self.assertEqual((c.rect.row, c.rect.column), (5, -9))
        self.manager.handle_resize(80, 24)  # still visible: left alone
        self.assertEqual((c.rect.row, c.rect.column), (5, -9))

    def test_removing_dragged_window_ends_drag(self) -> None:
        """A window taken away mid-drag is no longer dragged."""
        self.drag_path(press(3, 7))
        self.manager.remove(self.windows[2])
        self.assertIsNone(self.manager.dragging)


class ResizeTests(unittest.TestCase):
    """Keeping windows reachable when the terminal shrinks."""

    def resized(self, rect: Rect, columns: int, lines: int) -> Rect:
        """Where a window ends up after a resize.

        :param rect: Its rect.
        :param columns: New screen width.
        :param lines: New screen height.
        """
        window = Window("w", rect)
        PresentationManager(windows=[window]).handle_resize(columns, lines)
        return window.rect

    def test_visible_windows_are_left_alone(self) -> None:
        """Partly visible windows do not move."""
        self.assertEqual(
            self.resized(Rect(20, 70, 10, 30), 80, 24), Rect(20, 70, 10, 30)
        )

    def test_window_off_the_right_is_pulled_back(self) -> None:
        """A window past the right edge shows its left end."""
        self.assertEqual(self.resized(Rect(5, 70, 10, 30), 40, 24), Rect(5, 36, 10, 30))

    def test_window_below_the_bottom_is_pulled_up(self) -> None:
        """A window below the screen ends up just above the status bar."""
        self.assertEqual(
            self.resized(Rect(30, 10, 10, 30), 80, 24), Rect(22, 10, 10, 30)
        )

    def test_window_off_bottom_right_corner(self) -> None:
        """Off both edges: pulled back in both directions."""
        self.assertEqual(
            self.resized(Rect(30, 90, 10, 30), 80, 24), Rect(22, 76, 10, 30)
        )

    def test_window_off_the_left_is_pulled_back(self) -> None:
        """A window past the left edge shows its right end."""
        self.assertEqual(
            self.resized(Rect(5, -40, 10, 30), 80, 24), Rect(5, -26, 10, 30)
        )

    def test_narrow_window_is_fully_shown(self) -> None:
        """A window narrower than the margin is pulled fully on screen."""
        self.assertEqual(self.resized(Rect(5, 100, 4, 3), 80, 24), Rect(5, 77, 4, 3))

    def test_title_bar_under_menu_bar_is_moved_down(self) -> None:
        """A hidden title bar is moved down."""
        self.assertEqual(self.resized(Rect(0, 5, 4, 10), 80, 24), Rect(1, 5, 4, 10))


class FakeTerminal:
    """A terminal stand-in with scripted input.

    :param inputs: Reads; ``""`` is a timeout.
    :param sizes: Sizes to report, if any.
    """

    def __init__(
        self, inputs: list[str], sizes: list[tuple[int, int]] | None = None
    ) -> None:
        self.inputs = inputs
        self.output = StringIO()
        self.sizes = sizes if sizes is not None else [(20, 8)]

    def size(self) -> tuple[int, int]:
        """The current size; each read moves on to the next scripted size."""
        return self.sizes[0]

    def write(self, text: str) -> None:
        """Capture output.

        :param text: The output.
        """
        self.output.write(text)

    def flush(self) -> None:
        """Nothing to flush."""

    def read(self, timeout: float | None = None) -> str:
        """The next scripted input.

        :param timeout: Ignored.
        """
        del timeout
        if len(self.sizes) > 1:
            self.sizes.pop(0)
        return self.inputs.pop(0)


class RunTests(unittest.TestCase):
    """The main loop."""

    def test_run_redraws_until_quit(self) -> None:
        """Run draws, handles keys, and ignores keys after the exit key."""
        manager = PresentationManager(windows=make_windows())
        terminal = FakeTerminal(["\x1b[17~", "\x11", "\r", "never read"])  # F6
        with patch.object(manager, "compose", wraps=manager.compose) as compose:
            manager.run(cast(Terminal, terminal))
        self.assertEqual(compose.call_count, 3)  # the last frame shows the exit dialog
        self.assertEqual(titles(manager), "CAB")
        self.assertEqual(terminal.inputs, ["never read"])
        self.assertFalse(manager.is_running)

    def test_escape_sequence_split_across_reads(self) -> None:
        """A split escape sequence is joined."""
        manager = PresentationManager(windows=make_windows())
        # Shift+F6 arrives as ESC, then [17;2~; then a real Escape quits.
        terminal = FakeTerminal(["\x1b", "[17;2~", "\x11", "\r"])
        manager.run(cast(Terminal, terminal))
        self.assertEqual(titles(manager), "BCA")

    def test_click_brings_window_to_front(self) -> None:
        """Clicking a window behind others brings it to the front."""
        manager = PresentationManager(windows=make_windows())
        # Press and release at 1-based column 1, row 2: inside window A only.
        terminal = FakeTerminal(["\x1b[<0;1;2M\x1b[<0;1;2m", "\x11", "\r"])
        manager.run(cast(Terminal, terminal))
        self.assertEqual(titles(manager), "BCA")

    def test_exit_through_menu_with_mouse(self) -> None:
        """Clicking the burger and then Exit ends the main loop."""
        manager = PresentationManager(windows=make_windows())
        # The burger, then Exit: row 7 (counting from 1), under Config...,
        # Prompt and Help.
        terminal = FakeTerminal(["\x1b[<0;2;1M", "\x1b[<0;4;7M", "\r", "never read"])
        manager.run(cast(Terminal, terminal))
        self.assertFalse(manager.is_running)
        self.assertEqual(terminal.inputs, ["never read"])

    def test_resize_rescues_window_and_redraws(self) -> None:
        """A resize with no other input redraws at the new size."""
        window = Window("w", Rect(2, 60, 4, 10))
        manager = PresentationManager(windows=[window])
        # The first read is a resize wake-up ("" with no input).
        terminal = FakeTerminal(["", "\x11", "\r"], sizes=[(80, 24), (40, 10)])
        with patch.object(manager, "compose", wraps=manager.compose) as compose:
            manager.run(cast(Terminal, terminal))
        self.assertEqual(compose.call_count, 3)  # the last frame shows the exit dialog
        self.assertEqual(window.rect, Rect(2, 36, 4, 10))

    def test_screen_cleared_by_the_terminal_is_drawn_again(self) -> None:
        """A cleared screen is drawn again."""

        class ClearingTerminal(FakeTerminal):
            """Clears the screen on its first read; keeps each frame."""

            def __init__(self) -> None:
                super().__init__(["", "\x11", "\r"], sizes=[(80, 24)])
                self.frames: list[str] = []
                self.cleared = False

            def flush(self) -> None:
                """Keep what was written since the last flush."""
                self.frames.append(self.output.getvalue())
                self.output = StringIO()

            def read(self, timeout: float | None = None) -> str:
                """Clear the screen on the first read.

                :param timeout: Ignored.
                """
                self.cleared = len(self.frames) == 1
                return super().read(timeout)

            def take_cleared(self) -> bool:
                """Whether the screen was cleared since last asked."""
                cleared, self.cleared = self.cleared, False
                return cleared

        terminal = ClearingTerminal()
        PresentationManager(windows=make_windows()).run(cast(Terminal, terminal))
        self.assertGreater(len(terminal.frames), 2)
        self.assertEqual(terminal.frames[1], terminal.frames[0])  # all of it
        self.assertLess(len(terminal.frames[2]), len(terminal.frames[0]))

    def test_drag_through_run(self) -> None:
        """Mouse reports drive a drag through the main loop."""
        window = Window("w", Rect(1, 0, 4, 10))
        manager = PresentationManager(windows=[window])
        terminal = FakeTerminal(
            ["\x1b[<0;3;2M", "\x1b[<32;8;5M\x1b[<0;8;5m", "\x11", "\r"]
        )
        manager.run(cast(Terminal, terminal))
        self.assertEqual(window.rect, Rect(4, 5, 4, 10))

    def test_second_frame_only_sends_changes(self) -> None:
        """After the first frame, only changed cells are redrawn."""
        manager = PresentationManager(windows=make_windows())
        terminal = FakeTerminal(["x", "\x11", "\r"])
        manager.run(cast(Terminal, terminal))
        # "x" changes nothing, so the second frame sends no cells at all and
        # each visible desktop cell is drawn exactly once.
        canvas = Canvas(20, 8)
        manager.compose(canvas)
        shade = Desktop.pattern
        visible = sum(canvas.text(row).count(shade) for row in range(8))
        self.assertEqual(terminal.output.getvalue().count(shade), visible)


class Showing(PresentationManager):
    """A desktop that can show dialogs, noting each instead."""

    def __init__(self) -> None:
        super().__init__()
        self.shown: list[str] = []
        self.answer: Callable[[Dialog], str | None] = lambda dialog: "ok"
        """What each dialog is answered with."""
        self._terminal = cast(Terminal, object())

    def execute(self, dialog: Dialog) -> str | None:
        self.shown.append(dialog.title)
        return self.answer(dialog)


class SettingsProblemTests(unittest.TestCase):
    """Settings that cannot be read or remembered are said."""

    def setUp(self) -> None:
        self.home = isolated_home(self)
        self.manager = Showing()
        self.manager.handle_resize(80, 24)
        self.manager.settings_path = self.home / "settings.toml"
        self.manager.colours_path = self.home / "colours.json"

    def test_animations_and_mouse_that_cannot_be_remembered(self) -> None:
        """Each is used, and the problem said under its own title."""
        with (
            mock.patch.object(
                registry, "save_animations_setting", side_effect=OSError("read-only")
            ),
            mock.patch.object(
                registry, "save_show_mouse_setting", side_effect=OSError("read-only")
            ),
        ):
            self.manager.set_animations(True, remember=True)
            self.manager.set_show_mouse(True, remember=True)
        self.assertEqual(self.manager.shown, ["Animations", "Show the mouse"])
        self.assertTrue(self.manager.animations)
        self.assertTrue(self.manager.show_mouse)

    def test_an_escape_wait_that_cannot_be_read(self) -> None:
        """A broken saved wait leaves the wait as it was."""
        before = self.manager.escape_timeout
        with mock.patch.object(
            registry,
            "read_escape_timeout_setting",
            side_effect=registry.ManifestError("bad"),
        ):
            self.manager.use_saved_escape_timeout()
        self.assertEqual(self.manager.escape_timeout, before)


class WindowEdgeTests(unittest.TestCase):
    """Adding, minimising and scrolling windows."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(80, 24)
        self.window = Window("W", Rect(2, 2, 8, 30))

    def test_a_window_added_twice(self) -> None:
        """A window already on the desktop cannot be added again, behind."""
        self.manager.add(self.window)
        with self.assertRaises(ValueError):
            self.manager.add_behind(self.window)

    def test_maximised_windows_fill_this_workspace(self) -> None:
        """A window maximised elsewhere fills this desktop's workspace."""
        behind = Window("B", Rect(2, 2, 8, 30))
        for window in (self.window, behind):
            window.maximise(Rect(0, 0, 5, 20))
        self.manager.add(self.window)
        self.manager.add_behind(behind)
        workspace = self.manager.workspace
        self.assertEqual(self.window.rect, workspace)
        self.assertEqual(behind.rect, workspace)

    def test_minimise_twice_or_alone(self) -> None:
        """Minimising a minimised window does nothing; nor does minimising
        the only window when there is no system menu to get it back."""
        self.manager.add(self.window)
        self.manager.add(Window("Other", Rect(3, 3, 8, 30)))
        self.manager.minimise(self.window)
        self.manager.minimise(self.window)
        self.assertEqual(self.manager.minimised, (self.window,))
        alone = PresentationManager()
        alone.handle_resize(80, 24)
        alone.show_system_menu = False
        only = Window("Only", Rect(2, 2, 8, 30))
        alone.add(only)
        alone.minimise(only)
        self.assertEqual(alone.minimised, ())

    def test_the_wheel_outside_and_sideways(self) -> None:
        """The wheel on the menu bar does nothing; sideways scrolls across."""
        self.manager.add(self.window)
        with mock.patch.object(self.window, "scroll_by") as scroll_by:
            self.manager._mouse_wheel(MouseEvent("scroll", "down", 0, 5))
            scroll_by.assert_not_called()
            self.manager._mouse_wheel(MouseEvent("scroll", "right", 4, 5))
        scroll_by.assert_called_once_with(0, 3)

    def test_window_menu(self) -> None:
        """Each window has a Window menu."""
        self.assertIsInstance(self.manager.window_menu(self.window), Menu)


class SmallPartsTests(unittest.TestCase):
    """The desktop's helpers, at their edges."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(80, 24)

    def test_a_window_behind_an_open_popup(self) -> None:
        """A window not on the desktop is not drawn active behind a popup."""
        popup = Popup("", 10, 5)
        self.assertFalse(drawn_active(Window("W", Rect(2, 2, 5, 20)), popup, []))

    def test_ending_signals(self) -> None:
        """Only the main thread catches them; ones it cannot catch are
        skipped."""
        caught: list[dict[int, object]] = []
        thread = threading.Thread(target=lambda: caught.append(_catch_ending_signals()))
        thread.start()
        thread.join()
        self.assertEqual(caught, [{}])
        with mock.patch("signal.signal", side_effect=ValueError):
            self.assertEqual(_catch_ending_signals(), {})

    def test_minimised_windows_in_a_lone_windows_menu(self) -> None:
        """Without a system menu, a window's own Window menu lists the
        minimised windows."""
        self.manager.show_system_menu = False
        menu = Menu("Window", lists_minimised=True)
        front = Window("Front", Rect(2, 2, 8, 30), menus=[menu])
        hidden = Window("Hidden", Rect(3, 3, 8, 30))
        self.manager.add(hidden)
        self.manager.add(front)
        self.manager.minimise(hidden)
        self.manager.bar_menus()
        self.assertIn("Hidden", " ".join(item.label for item in menu.items))

    def test_actions_with_nothing_to_act_on(self) -> None:
        """A right-click off the workspace, resizing with no window, keeping
        a maximised window reachable, and calls after the desktop stopped
        do nothing."""
        self.manager._right_press(MouseEvent("press", "right", 0, 0))
        self.manager.start_resizing()
        self.assertIsNone(self.manager._adjust)
        window = Window("W", Rect(2, 2, 8, 30))
        window.maximise(Rect(40, 40, 5, 5))
        self.manager.keep_reachable(window)
        self.assertEqual(window.rect, Rect(40, 40, 5, 5))
        called: list[str] = []
        self.manager.call_from_thread(lambda: called.append("late"))
        self.manager._call_from_threads()
        self.assertEqual(called, [])


class PopupPlacementTests(unittest.TestCase):
    """Popups near the edges of the screen."""

    def test_near_the_bottom_it_opens_upwards(self) -> None:
        """A popup that would go off the bottom ends at the row asked for."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        popup = Dialog("P", 10, 5)
        manager.place_popup(popup, 20, 5)
        self.assertEqual(popup.rect.bottom, 21)

    def test_no_room_for_suggestions(self) -> None:
        """With no row free above or below the box, nothing is suggested."""
        manager = Showing()
        manager.handle_resize(40, 5)
        window = Window("W", Rect(0, 0, 5, 40))
        box = window.add(AutoCompleteBox(0, 2, 20, suggestions=["alpha", "alps"]))
        manager.add(window)
        box.text = "al"
        self.assertIsNone(manager.suggest(box, box.matches()))
        self.assertEqual(manager.shown, [])


class Quiet(Application):
    """An application that does nothing."""

    single_instance = True


class Other(Application):
    """Another."""


class Stopped(Application):
    """An application that is not running once started."""

    def start(self) -> None:
        self.is_running = False


class Case(unittest.TestCase):
    """A desktop with an isolated home."""

    def setUp(self) -> None:
        self.home = isolated_home(self)
        self.manager = Showing()
        self.window = Window("W", Rect(2, 2, 8, 30))
        for name, value in (
            ("settings_path", self.home / "settings.toml"),
            ("colours_path", self.home / "colours.json"),
        ):
            setattr(self.manager, name, value)
        self.manager.handle_resize(80, 24)


class ThemeFileTests(Case):
    """Using and remembering the colours file."""

    def test_no_colours_file(self) -> None:
        """Nothing to use."""
        self.manager.colours_path = None
        with mock.patch.object(self.manager, "use_theme") as use:
            self.manager._use_colours_file()
        use.assert_not_called()

    def test_a_colours_file_that_does_not_work(self) -> None:
        """Said, and not used."""
        self.manager.colours_path.write_text("[", encoding="utf-8")  # type: ignore[union-attr]
        with mock.patch.object(self.manager, "use_theme") as use:
            self.manager._use_colours_file()
        self.assertEqual(self.manager.shown, ["Themes"])
        use.assert_not_called()

    def test_a_colours_file_that_is_not_remembered(self) -> None:
        """Used, and that is all."""
        self.manager.colours_path.write_text("{}", encoding="utf-8")  # type: ignore[union-attr]
        with mock.patch.object(registry, "save_theme_setting") as save:
            self.manager._use_colours_file()
        save.assert_not_called()

    def test_a_colours_file_is_remembered(self) -> None:
        """Remembered, as the file."""
        self.manager.colours_path.write_text("{}", encoding="utf-8")  # type: ignore[union-attr]
        self.manager.remember_theme = True
        with mock.patch.object(registry, "save_theme_setting") as save:
            self.manager._use_colours_file()
        save.assert_called_once_with(None, self.manager.settings_path)

    def test_a_theme_that_cannot_be_remembered(self) -> None:
        """Said."""
        with mock.patch.object(
            registry, "save_theme_setting", side_effect=OSError("read-only")
        ):
            self.manager._remember(None)
        self.assertEqual(self.manager.shown, ["Themes"])


class DialogTests(Case):
    """Showing dialogs."""

    def test_the_configuration_dialog(self) -> None:
        """Shown, where dialogs can be."""
        self.manager.configuration_dialog()
        self.assertEqual(len(self.manager.shown), 1)
        PresentationManager().configuration_dialog()

    def test_run_that_is_cancelled(self) -> None:
        """Nothing is started."""
        self.manager.answer = lambda dialog: None
        with mock.patch.object(self.manager, "start") as start:
            self.manager.run_dialog()
        start.assert_not_called()

    def test_run_with_no_entry(self) -> None:
        """Nothing is started."""
        with mock.patch.object(self.manager, "start") as start:
            self.manager.run_dialog()
        start.assert_not_called()

    def test_a_menu_item_with_nothing_to_do(self) -> None:
        """Chosen, and nothing happens."""
        item = MenuItem("Nothing", None)

        def choose(dialog: Dialog) -> str:
            dialog.chosen = item  # type: ignore[attr-defined]
            return "ok"

        self.manager.answer = choose
        self.manager.context_menu(Menu("Menu", [item]), 3, 3)
        self.assertEqual(len(self.manager.shown), 1)

    def test_help_that_has_no_topics(self) -> None:
        """Nothing is shown."""
        with tempfile.TemporaryDirectory() as folder:
            self.manager.help_folder = Path(folder)
            self.manager.show_desktop_help()
        self.assertEqual(self.manager.windows, ())


class ExecuteTests(Case):
    """Running a dialog's loop."""

    def test_a_dialog_already_on_the_desktop(self) -> None:
        """Not added again, and taken away after."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        manager._terminal = cast(Terminal, object())
        dialog = Dialog("Hello", 20, 5)
        manager.add(dialog)
        self.assertIsNone(manager.execute(dialog))
        self.assertNotIn(dialog, manager.windows)

    def test_a_dialog_that_is_taken_away_by_its_answer(self) -> None:
        """Left away."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        manager._terminal = cast(Terminal, object())
        manager._running = True
        dialog = Dialog("Hello", 20, 5)

        def draw(_terminal: object) -> None:
            manager.remove(dialog)
            dialog.result = "ok"

        with (
            mock.patch.object(manager, "_draw_frame", side_effect=draw),
            mock.patch.object(manager, "_wait_for_events", return_value=[]),
        ):
            self.assertEqual(manager.execute(dialog), "ok")


class ApplicationTests(Case):
    """Starting and switching applications."""

    def test_an_application_added_twice(self) -> None:
        """Once in the list."""
        application = Other()
        self.manager.add_application(application)
        self.manager.add_application(application)
        self.assertEqual(self.manager.applications, (application,))

    def test_launching_another_kind(self) -> None:
        """A single instance of one kind does not stand in for another."""
        other = self.manager.launch(Other)
        quiet = self.manager.launch(Quiet)
        self.assertIsNot(quiet, other)
        self.assertIs(self.manager.launch(Quiet), quiet)

    def test_launching_one_that_stops_at_once(self) -> None:
        """Left as it is."""
        stopped = self.manager.launch(Stopped)
        self.assertFalse(stopped.is_running)

    def test_showing_a_window_that_is_not_here(self) -> None:
        """Nothing happens."""
        self.manager.show_window(self.window)
        self.assertEqual(self.manager.windows, ())

    def test_a_window_added_before_the_size_is_known(self) -> None:
        """Left where it is, whether in front or behind."""
        manager = PresentationManager()
        manager.add(self.window)
        behind = Window("Behind", Rect(40, 60, 8, 30))
        manager.add_behind(behind)
        self.assertEqual(self.window.rect, Rect(2, 2, 8, 30))
        self.assertEqual(behind.rect, Rect(40, 60, 8, 30))


class StartTests(Case):
    """Starting an application in its own process."""

    def entry(self, **changes: object) -> mock.Mock:
        """An entry for an application of its own.

        :param changes: Fields to change.
        """
        entry = mock.Mock(spec=AppEntry)
        entry.application = None
        entry.venv = None
        entry.manifest = Path("manifest.toml")
        entry.single_instance = False
        entry.target = "x:Y"
        entry.name = "Y"
        for name, value in changes.items():
            setattr(entry, name, value)
        return entry

    def test_the_server_is_made(self) -> None:
        """The first one starts it."""
        with mock.patch("dasha.hosting.AppServer") as server:
            self.manager.start(self.entry())
        server.assert_called_once_with(self.manager)
        server.return_value.start.assert_called_once()

    def test_one_instance_that_is_running(self) -> None:
        """Brought forward, not started again."""
        server = mock.Mock()
        server.running.return_value.is_loading = False
        self.manager.server = server
        with mock.patch.object(self.manager, "switch_to") as switch:
            self.manager.start(self.entry(single_instance=True))
        switch.assert_called_once_with(server.running.return_value.application)
        server.start.assert_not_called()


class MenuBarTests(Case):
    """Menus on the bar."""

    def test_a_restore_item_that_is_not_in_the_menu(self) -> None:
        """Dropped all the same."""
        self.manager._restore_items = [_RestoreItem("Gone")]
        self.manager._update_restore_items()
        self.assertEqual(self.manager._restore_items, [])

    def test_no_minimised_windows_to_list(self) -> None:
        """The menu is left as it is."""
        item = MenuItem("Item", print)
        menu = Menu("Window", [item])
        self.manager._list_minimised(menu)
        self.assertEqual(menu.items, [item])

    def test_a_window_menu_without_the_system_menu(self) -> None:
        """Not given the list of minimised windows when it does not ask."""
        self.manager.show_system_menu = False
        self.window.menus = [Menu("Own", [MenuItem("Item", print)])]
        self.manager.add(self.window)
        self.assertEqual([menu.title for menu in self.manager.bar_menus()], ["Own"])

    def test_a_waiting_dialog_of_no_application(self) -> None:
        """Not named."""
        application = self.manager.launch(Other)
        dialog = Dialog("Ask", 20, 5)
        dialog.modal = True
        self.manager.add(dialog)
        self.window.application = application
        self.manager.add(self.window)
        self.manager.no_application = ""
        self.assertNotIn("waiting", self.manager.status_owner)


class EventTests(Case):
    """Input."""

    def test_a_key_release_with_no_window(self) -> None:
        """Nobody to tell."""
        self.manager.handle_event(KeyReleaseEvent("a"))

    def test_a_press_that_closes_a_drop_down(self) -> None:
        """Used up."""
        self.manager.server = mock.Mock()
        self.manager.server.outside_press.return_value = True
        self.manager.server.is_busy = False
        with mock.patch.object(self.manager, "hint_key_at") as hints:
            self.manager.handle_event(MouseEvent("press", "left", 5, 5))
        hints.assert_not_called()

    def test_paste_with_no_window(self) -> None:
        """Nowhere to go."""
        self.manager.handle_paste("text")

    def test_a_scroll_thumb_dragged_sideways(self) -> None:
        """Followed."""
        window = mock.Mock()
        scroll_bar = mock.Mock()
        scroll_bar.value_at.return_value = 7
        window.scroll_bars = (None, scroll_bar)
        window.scroll_row = 1
        self.manager._drag = _Drag(window, "horizontal_thumb")
        self.manager._drag_thumb(window, MouseEvent("drag", "left", 5, 5))
        window.scroll_to.assert_called_once_with(1, 7)

    def test_a_scroll_thumb_with_no_bar(self) -> None:
        """Nothing to follow."""
        window = mock.Mock()
        window.scroll_bars = (None, None)
        self.manager._drag = _Drag(window, "horizontal_thumb")
        self.manager._drag_thumb(window, MouseEvent("drag", "left", 5, 5))
        window.scroll_to.assert_not_called()

    def test_an_unknown_action_in_a_drag_is_ignored(self) -> None:
        """Only a release ends a drag: anything else leaves it going."""
        dragging = mock.Mock()
        self.manager._drag = dragging
        self.manager.handle_mouse(MouseEvent("unknown", "left", 5, 5))
        self.assertIs(self.manager._drag, dragging)

    def test_a_right_press_on_empty_desktop(self) -> None:
        """Nothing to pop up."""
        self.manager._right_press(MouseEvent("press", "right", 5, 40))

    def test_a_button_that_is_not_one(self) -> None:
        """Ignored."""
        self.manager.add(self.window)
        self.manager.press_button(self.window, "nothing")
        self.assertIn(self.window, self.manager.windows)

    def test_the_mouse_moving_while_adjusting(self) -> None:
        """Does not end it."""
        self.manager.add(self.window)
        self.manager.start_moving(self.window)
        self.manager.handle_event(MouseEvent("move", "none", 5, 5))
        self.assertIsNotNone(self.manager.adjusting)

    def test_help_while_adjusting_with_no_keys(self) -> None:
        """Says only what is there."""
        self.manager.add(self.window)
        self.manager.start_moving(self.window)
        with mock.patch.object(self.manager.shortcuts, "hint", return_value=""):
            self.assertEqual(self.manager._adjust_help(), "Moving: arrows move")

    def test_the_mouse_off_screen(self) -> None:
        """Not shown."""
        self.manager.show_mouse = True
        self.manager._mouse_at = (500, 500)
        canvas = Canvas(5, 5)
        self.manager._paint_mouse(canvas)


class LoopTests(Case):
    """The loop's timers and guards."""

    def test_a_drag_that_repeats_sets_the_wait(self) -> None:
        """Waits for it."""
        self.manager._drag = mock.Mock()
        self.manager._drag.repeat.wake_time.return_value = time.monotonic() + 5
        with (
            mock.patch("dasha.manager.read_events", return_value=[]) as read,
            mock.patch.object(self.manager, "run_timers"),
        ):
            self.manager._wait_for_events(cast(Terminal, object()))
        timeout = read.call_args.args[3]
        self.assertGreater(timeout, 0)

    def test_a_repeating_drag_without_its_bar(self) -> None:
        """Nothing to repeat."""
        dragging = mock.Mock()
        dragging.kind = "repeat"
        dragging.vertical = True
        dragging.window.scroll_bars = (None, None)
        dragging.repeat.due.return_value = False
        self.manager._drag = dragging
        self.manager.run_timers(time.monotonic())
        dragging.window.press_scroll_bar.assert_not_called()

    def test_the_terminal_failing_is_not_survived(self) -> None:
        """Passed on."""
        self.manager.survive_errors = True

        def fail() -> None:
            raise TerminalFailed(5, "Input/output error")

        with self.assertRaises(TerminalFailed):
            self.manager._guard(fail, "drawing")

    def test_putting_things_aside_that_fail(self) -> None:
        """The recovery goes on."""
        self.manager.error_log_folder = self.home / "logs"
        with mock.patch.object(
            self.manager.menu_bar, "close", side_effect=RuntimeError("broken")
        ):
            self.manager._recover(RuntimeError("first"), "drawing")
        self.assertEqual(self.manager.recovery.count, 1)  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()
