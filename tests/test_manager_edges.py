"""Tests for the desktop's edges: settings that cannot be kept, windows
added twice, and popups placed near the bottom."""

# pylint: disable=protected-access

import threading
import unittest
from collections.abc import Callable
from typing import cast
from unittest import mock
import time
import tempfile
from pathlib import Path

from dasha import registry
from dasha.canvas import Rect, Canvas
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
from dasha.terminal import Terminal
from dasha.widgets import AutoCompleteBox
from dasha.window import Window
from dasha.recovery import TerminalFailed
from dasha.application import Application
from dasha.registry import AppEntry
from tests.support import isolated_home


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
        drag = mock.Mock()
        self.manager._drag = drag
        self.manager.handle_mouse(MouseEvent("unknown", "left", 5, 5))
        self.assertIs(self.manager._drag, drag)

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
        drag = mock.Mock()
        drag.kind = "repeat"
        drag.vertical = True
        drag.window.scroll_bars = (None, None)
        drag.repeat.due.return_value = False
        self.manager._drag = drag
        self.manager.run_timers(time.monotonic())
        drag.window.press_scroll_bar.assert_not_called()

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
