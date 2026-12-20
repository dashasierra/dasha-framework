"""Tests for the delay before a context menu's submenu opens."""

import time
import unittest
from typing import cast

from dasha import registry
from dasha.canvas import Rect
from dasha.dialog import Dialog, MenuPopup
from dasha.manager import PresentationManager
from dasha.menu import Menu, MenuItem, separator
from dasha.registry import (
    SUBMENU_DELAY,
    ManifestError,
    read_submenu_delay_setting,
    save_submenu_delay_setting,
)
from dasha.terminal import Terminal
from dasha.widgets import Label
from dasha.window import Window
from tests.support import isolated_home, started_desktop
from tests.test_context_menu import Recording as ContextRecording
from tests.test_manager import FakeTerminal


class SettingTests(unittest.TestCase):
    """``submenu_delay`` in ``settings.toml``."""

    def setUp(self) -> None:
        self.path = isolated_home(self) / "settings.toml"

    def test_read_and_saved(self) -> None:
        """The setting is read and saved."""
        self.assertEqual(read_submenu_delay_setting(self.path), SUBMENU_DELAY)
        self.assertEqual(SUBMENU_DELAY, 400)
        save_submenu_delay_setting(250, self.path)
        self.assertEqual(self.path.read_text("utf-8"), "submenu_delay = 250\n")
        self.assertEqual(read_submenu_delay_setting(self.path), 250)
        save_submenu_delay_setting(0, self.path)
        self.assertEqual(read_submenu_delay_setting(self.path), 0)
        save_submenu_delay_setting(SUBMENU_DELAY, self.path)
        self.assertEqual(self.path.read_text("utf-8"), "")

    def test_refused(self) -> None:
        """A whole number of milliseconds, from 0 to 2,000."""
        for value in ("-1", "2001", "true", '"400"', "400.5"):
            with self.subTest(value=value):
                self.path.write_text(f"submenu_delay = {value}\n", "utf-8")
                with self.assertRaisesRegex(ManifestError, "submenu_delay"):
                    read_submenu_delay_setting(self.path)

    def test_the_desktop_uses_it(self) -> None:
        """Started from the command line, or an application on its own."""
        self.assertEqual(started_desktop()[1].call_args.kwargs["submenu_delay"], 400)
        save_submenu_delay_setting(150, registry.SETTINGS_PATH)
        code, desktop, _ = started_desktop()
        self.assertEqual((code, desktop.call_args.kwargs["submenu_delay"]), (0, 150))
        manager = PresentationManager()
        manager.settings_path = registry.SETTINGS_PATH
        self.assertEqual(manager.submenu_delay, 0.4)
        manager.use_saved_submenu_delay()
        self.assertEqual(manager.submenu_delay, 0.15)

    def test_a_bad_setting_stops_it(self) -> None:
        """Said before the screen is taken over."""
        registry.SETTINGS_PATH.write_text("submenu_delay = -5\n", "utf-8")
        code, desktop, said = started_desktop()
        self.assertEqual(code, 1)
        self.assertFalse(desktop.called)
        self.assertIn("submenu_delay", said)

    def test_a_broken_saved_setting_is_left(self) -> None:
        """A broken saved delay leaves the delay as it was."""
        registry.SETTINGS_PATH.write_text("submenu_delay = -5\n", "utf-8")
        manager = PresentationManager()
        manager.settings_path = registry.SETTINGS_PATH
        manager.use_saved_submenu_delay()
        self.assertEqual(manager.submenu_delay, 0.4)


class Cancelling(ContextRecording):
    """A desktop whose popups are shown and gone, as though cancelled."""

    def execute(self, dialog: Dialog) -> str | None:
        if isinstance(dialog, MenuPopup):
            self.popups.append(dialog)
            return None
        return super().execute(dialog)


class HoverTests(unittest.TestCase):
    """Resting the mouse on a submenu item opens it, after the delay."""

    def setUp(self) -> None:
        self.inner = Menu("More", [MenuItem("&Inner", print)])
        self.menu = Menu(
            "M",
            [
                MenuItem("&First", print),
                separator(),
                MenuItem("&More", submenu=self.inner),
                MenuItem("&Other", submenu=Menu("Other", [MenuItem("&Deep", print)])),
                MenuItem("&Last", print),
            ],
        )
        self.manager = Cancelling([Window("W", Rect(0, 0, 10, 30))])
        self.manager.handle_resize(60, 20)
        self.popup = MenuPopup(self.menu)
        self.manager.place_popup(self.popup, 2, 2)
        self.popup.manager = self.manager

    def over(self, number: int) -> None:
        """Move the mouse onto an item.

        :param number: The item's number.
        """
        interior = self.popup.interior
        self.popup.hover(interior.row + number, interior.column + 1)

    def test_it_waits_for_the_delay(self) -> None:
        """Nothing opens at first; the item's timer wakes after the delay."""
        self.over(2)
        self.assertEqual(self.manager.popups, [])
        wake = self.popup.items.wake_time()
        assert wake is not None
        self.popup.items.on_timer(wake - 0.01)
        self.assertEqual(self.manager.popups, [])
        self.popup.items.on_timer(wake)
        self.assertEqual([p.menu for p in self.manager.popups], [self.inner])
        self.assertIsNone(self.popup.items.wake_time())  # once, not again

    def test_it_is_measured_by_the_setting(self) -> None:
        """The delay is the manager's."""
        self.manager.submenu_delay = 1.5
        self.over(2)
        assert self.popup.items.pending is not None
        remaining = self.popup.items.pending[1] - time.monotonic()
        self.assertGreater(remaining, 1.0)

    def test_no_delay_opens_at_once(self) -> None:
        """With a delay of nothing, it opens as the mouse arrives."""
        self.manager.submenu_delay = 0
        self.over(2)
        self.assertEqual([p.menu for p in self.manager.popups], [self.inner])

    def test_moving_on_before_it_opens(self) -> None:
        """Leaving the item cancels it; the next one has its own wait."""
        self.over(2)
        self.over(4)  # Last: no submenu
        self.assertIsNone(self.popup.items.wake_time())
        self.over(2)
        self.over(3)  # Other
        pending = self.popup.items.pending
        assert pending is not None
        self.assertEqual(pending[0], 3)
        self.popup.hover(0, 0)  # off the menu
        self.assertIsNone(self.popup.items.wake_time())
        self.popup.items.on_timer(10**9)
        self.assertEqual(self.manager.popups, [])

    def test_a_separator_or_a_greyed_item_cancels_it(self) -> None:
        """Resting is not on a choice any more."""
        self.over(2)
        self.over(1)  # the separator
        self.assertIsNone(self.popup.items.wake_time())

    def test_the_same_item_does_not_reopen_it(self) -> None:
        """After it has been opened and closed, staying on the item leaves it."""
        self.over(2)
        self.popup.items.on_timer(10**9)
        self.over(2)
        self.over(2)
        self.assertIsNone(self.popup.items.wake_time())
        self.over(4)
        self.over(2)  # back again: a new rest
        self.assertIsNotNone(self.popup.items.wake_time())

    def test_the_keys_take_over(self) -> None:
        """Moving the highlight by key drops a wait that is under way."""
        self.over(2)
        self.popup.items.move(1)
        self.assertIsNone(self.popup.items.wake_time())

    def test_a_choice_by_click_drops_it(self) -> None:
        """Clicking the item opens it at once, and not again after."""
        self.over(2)
        self.popup.choose(2)
        self.assertEqual(len(self.manager.popups), 1)
        self.popup.items.on_timer(10**9)
        self.assertEqual(len(self.manager.popups), 1)

    def test_a_timer_for_a_highlight_that_moved_on(self) -> None:
        """A wake after the highlight has gone elsewhere opens nothing."""
        self.over(2)
        self.popup.items.highlight = 0
        self.popup.items.on_timer(10**9)
        self.assertEqual(self.manager.popups, [])

    def test_through_the_terminal(self) -> None:
        """Mouse reports of a rest on More open its submenu."""
        label = Label("label", 4, 1)
        label.context_menu = self.menu
        window = Window("W", Rect(1, 0, 12, 40))
        window.add(label)
        manager = ContextRecording([window])
        manager.submenu_delay = 0
        # Right-click the label; then move onto More (row 9 of the screen).
        away = ["\x1b[<0;51;15M", "\x1b[<0;51;15m"]  # a click closes one menu
        keys = ["\x1b[<2;4;7M", "\x1b[<2;4;7m", "\x1b[<35;6;10M", *away, *away]
        keys += ["\x11", "\r"]
        terminal = FakeTerminal(keys, sizes=[(60, 20)])
        manager.run(cast(Terminal, terminal))
        self.assertEqual([p.menu for p in manager.popups[:2]], [self.menu, self.inner])


if __name__ == "__main__":
    unittest.main()
