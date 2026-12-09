"""Tests for the menus the status bar's name pops up."""

import unittest
from typing import cast

from dasha.dialog import Dialog, MenuPopup
from dasha.manager import PresentationManager
from dasha.registry import AppEntry
from dasha.terminal import Terminal
from dasha.window import Window
from dasha.canvas import Rect
from tests.hosted_apps import Hello
from tests.test_application import Notes
from tests.test_context_menu import left_click, right_click
from tests.test_manager import FakeTerminal

CTRL_TILDE, ALT_TILDE = "\x1b[126;5u", "\x1b~"
ESCAPE = ["\x1b", ""]  # then a read that times out: Esc on its own
COLUMNS, LINES = 60, 20
STATUS_ROW = LINES - 1


class Recording(PresentationManager):
    """Records each popup shown."""

    def __init__(self) -> None:
        super().__init__()
        self.popups: list[MenuPopup] = []

    def execute(self, dialog: Dialog) -> str | None:
        if isinstance(dialog, MenuPopup):
            self.popups.append(dialog)
        return super().execute(dialog)


class StatusBarMenuTests(unittest.TestCase):
    """The desktop, with applications installed."""

    def setUp(self) -> None:
        self.manager = Recording()
        self.manager.register(
            [
                AppEntry.of(Hello),
                AppEntry.of(Notes),
                AppEntry("g", "Game", "g.py", group="Games"),
            ]
        )

    def run_with(self, inputs: list[str]) -> None:
        """Run on scripted input, then quit.

        :param inputs: Input to read.
        """
        terminal = FakeTerminal([*inputs, "\x11", "\r"], sizes=[(COLUMNS, LINES)])
        self.manager.run(cast(Terminal, terminal))
        self.assertEqual(terminal.inputs, [])

    def labels(self, number: int = 0) -> list[str]:
        """A shown popup's labels.

        :param number: Which popup.
        """
        return [item.label for item in self.manager.popups[number].menu.items]

    def test_left_click_starts_an_application(self) -> None:
        """A click on the name pops up the installed applications."""
        self.run_with([*left_click(STATUS_ROW, 3), "h"])
        self.assertEqual(self.labels(), ["&Games", "&Hello", "&Notes"])
        self.assertIsInstance(self.manager.applications[0], Hello)

    def test_just_above_the_status_bar(self) -> None:
        """At the left, its bottom on the row above the status bar."""
        self.run_with([*left_click(STATUS_ROW, 3), *ESCAPE])
        rect = self.manager.popups[0].rect
        self.assertEqual((rect.bottom, rect.column), (STATUS_ROW, 0))

    def test_groups_open_beside(self) -> None:
        """A group opens as a submenu."""
        self.run_with([*left_click(STATUS_ROW, 3), "g", *ESCAPE, *ESCAPE])
        self.assertEqual(self.labels(1), ["&Game"])

    def test_right_click_switches(self) -> None:
        """A right-click pops up the running applications."""
        notes = self.manager.launch(Notes)
        self.manager.launch(Hello)
        # Hello's name is on the status bar now: still within it.
        self.run_with([*right_click(STATUS_ROW, 2), "1"])
        self.assertEqual(self.labels(), ["  &1 Notes", "\N{SQUARE ROOT} &2 Hello"])
        self.assertIs(self.manager.active_application, notes)

    def test_beside_the_name_does_nothing(self) -> None:
        """Past the name, a click pops up nothing."""
        self.run_with(left_click(STATUS_ROW, 30))
        self.assertEqual(self.manager.popups, [])

    def test_keys(self) -> None:
        """Ctrl+~ and what terminals send for it; Alt+~ for the running ones."""
        for key in (CTRL_TILDE, "\x00", "\x1e", "\x1b[96;6u"):
            with self.subTest(key=key):
                self.setUp()
                self.run_with([key, *ESCAPE])
                self.assertEqual(self.labels(), ["&Games", "&Hello", "&Notes"])
        self.setUp()
        self.run_with([ALT_TILDE, *ESCAPE])
        self.assertEqual(self.labels(), ["(None running)"])

    def test_the_key_closes_it_again(self) -> None:
        """Pressed again, the key closes the menu."""
        self.run_with([CTRL_TILDE, CTRL_TILDE])
        self.assertEqual(len(self.manager.popups), 1)
        self.assertEqual(self.manager.applications, ())

    def test_not_over_a_dialog(self) -> None:
        """Nothing pops up while a dialog waits."""
        dialog = Window("Dialog", Rect(2, 2, 5, 20))
        dialog.modal = True
        self.manager.add(dialog)
        self.run_with([CTRL_TILDE, *left_click(STATUS_ROW, 3)])
        self.assertEqual(self.manager.popups, [])

    def test_not_in_a_stand_alone_application(self) -> None:
        """An application on its own has neither."""
        self.manager.stand_alone("Hello")
        self.manager.launch(Hello)
        self.run_with([CTRL_TILDE, *left_click(STATUS_ROW, 2)])
        self.assertEqual(self.manager.popups, [])


if __name__ == "__main__":
    unittest.main()
