"""Tests for menus and the menu bar, submenus, inert menus, and a window's own Window
menu."""

# pylint: disable=protected-access

import unittest
from typing import cast
from unittest import mock
from functools import partial

from dasha.border import SINGLE
from dasha.canvas import Canvas, Rect
from dasha.dialog import Dialog, confirm
from dasha.events import MouseEvent
from dasha.manager import PresentationManager
from dasha.menu import (
    SEPARATOR_LEFT,
    DuplicateMnemonicError,
    Menu,
    MenuBar,
    MenuItem,
    mnemonic_key,
    separator,
    split_mnemonic,
    unique_mnemonics,
    SUBMENU_MARK,
)
from dasha.terminal import Terminal
from dasha.window import Window
from dasha.windowmenu import window_menu
from tests.hosted_apps import Hello, Helpful
from tests.support import without_styles
from tests.test_application import Notes, Scripted
from tests.test_manager import FakeTerminal


class MnemonicTests(unittest.TestCase):
    """The ``&`` marker in labels."""

    def test_split(self) -> None:
        """The marker is removed and its position reported."""
        self.assertEqual(split_mnemonic("&File"), ("File", 0))
        self.assertEqual(split_mnemonic("E&xit"), ("Exit", 1))
        self.assertEqual(split_mnemonic("Plain"), ("Plain", None))
        self.assertEqual(split_mnemonic("Save && &Quit"), ("Save & Quit", 7))

    def test_key(self) -> None:
        """The mnemonic letter is lower-cased."""
        self.assertEqual(mnemonic_key("E&Xit"), "x")
        self.assertIsNone(mnemonic_key("Exit"))


class DuplicateMnemonicTests(unittest.TestCase):
    """Repeated mnemonic letters."""

    def setUp(self) -> None:
        self.chosen: list[str] = []
        self.themes = Menu(
            "&Themes",
            [
                MenuItem("&Default", lambda: self.chosen.append("default")),
                MenuItem("&Dark", lambda: self.chosen.append("dark")),
                separator(),
                MenuItem("&Monochrome", lambda: self.chosen.append("mono")),
            ],
        )
        self.menu_bar = MenuBar()
        self.menu_bar.set_menus([self.themes])

    def test_first_label_keeps_the_letter(self) -> None:
        """In either case; labels without one, and separators, stay without."""
        self.assertEqual(
            unique_mnemonics(["&Default", "&dark", "", "Plain", "&Monochrome"]),
            [0, None, None, None, 0],
        )
        self.assertEqual(self.themes.mnemonics(), ["d", None, None, "m"])

    def test_strict(self) -> None:
        """Strictly, a repeated letter is an error naming both labels."""
        with self.assertRaisesRegex(DuplicateMnemonicError, "'&Dark'.*'&Default'"):
            unique_mnemonics(["&Default", "&Dark"], strict=True)
        self.assertIsInstance(DuplicateMnemonicError(), ValueError)
        self.assertEqual(unique_mnemonics(["&A", "&B"], strict=True), [0, 0])

    def test_check_mnemonics(self) -> None:
        """A menu checks its own items and, separately, its submenus'."""
        with self.assertRaises(DuplicateMnemonicError):
            self.themes.check_mnemonics()
        submenu = Menu("Sub", [MenuItem("&One", print), MenuItem("&Other", print)])
        menu = Menu("&Menu", [MenuItem("&Open", submenu=submenu)])
        with self.assertRaises(DuplicateMnemonicError):
            menu.check_mnemonics()
        submenu.items[1].label = "O&ther"
        menu.check_mnemonics()  # O in the menu and in its submenu is fine
        submenu.items.append(MenuItem("&Back", submenu=menu))
        menu.check_mnemonics()  # a menu that is its own submenu, somewhere

    def test_the_letter_chooses_the_first(self) -> None:
        """D chooses Default, never Dark."""
        self.menu_bar.open(0)
        self.menu_bar.handle_key("d")
        self.assertEqual(self.chosen, ["default"])

    def test_a_disabled_first_does_not_pass_it_on(self) -> None:
        """A disabled first item does not pass its letter on."""
        self.themes.items[0].action = None
        self.menu_bar.open(0)
        self.menu_bar.handle_key("d")
        self.assertEqual(self.chosen, [])
        self.assertTrue(self.menu_bar.is_open)

    def test_only_the_first_letter_is_highlighted(self) -> None:
        """D is lit in Default, and not in Dark."""
        canvas = Canvas(30, 8)
        self.menu_bar.open(0)
        self.menu_bar.handle_key("down")  # Dark highlighted, Default not
        self.menu_bar.paint(canvas)
        self.assertEqual(canvas.cell(2, 3), ("D", self.menu_bar.mnemonic_style))
        self.assertEqual(canvas.cell(3, 3), ("D", self.menu_bar.selected_style))
        self.assertEqual(canvas.cell(5, 3), ("M", self.menu_bar.mnemonic_style))

    def test_check_the_bar(self) -> None:
        """The bar checks its titles and menus."""
        self.menu_bar.set_menus([Menu("&File"), Menu("&Format")])
        with self.assertRaisesRegex(DuplicateMnemonicError, "&Format"):
            self.menu_bar.check_mnemonics()

        def fill(menu: Menu) -> None:
            menu.items = [MenuItem("&Default", print), MenuItem("&Dark", print)]

        self.menu_bar.set_menus([Menu("&Themes", on_open=fill)])
        with self.assertRaisesRegex(DuplicateMnemonicError, "&Dark"):
            self.menu_bar.check_mnemonics()

    def test_menu_titles(self) -> None:
        """Repeated letters among menu titles."""
        file, form = Menu("&File", [MenuItem("&New", print)]), Menu("&Format")
        self.menu_bar.set_menus([file, form])
        self.menu_bar.handle_key("alt+f")
        self.assertIs(self.menu_bar.open_menu, file)
        canvas = Canvas(30, 8)
        self.menu_bar.paint(canvas)
        self.assertEqual(canvas.cell(0, 8), ("F", self.menu_bar.bar_style))
        self.menu_bar.handle_key("escape")
        self.menu_bar.set_menus([file, form], inert=[0])
        self.assertFalse(self.menu_bar.handle_key("alt+f"))
        self.assertFalse(self.menu_bar.is_open)


class BuiltInMenusTests(unittest.TestCase):
    """Dasha Framework's own menus never repeat a letter."""

    def test_the_desktops_menus(self) -> None:
        """The desktop's built-in menus."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        manager.launch(Hello)
        manager.launch(Helpful)
        menu_bar = MenuBar()
        menu_bar.set_menus(manager.bar_menus())
        self.assertIn("&Window", [menu.title for menu in menu_bar.menus])
        menu_bar.check_mnemonics()
        lone = PresentationManager()
        lone.handle_resize(80, 24)
        lone.add(Window("Lone", Rect(2, 2, 6, 20)))
        menu_bar.set_menus(lone.bar_menus())
        menu_bar.check_mnemonics()


class MenuBarTests(unittest.TestCase):
    """Keyboard and mouse handling, and drawing."""

    def setUp(self) -> None:
        self.chosen: list[str] = []
        self.file = Menu(
            "&File",
            [
                MenuItem("&New", lambda: self.chosen.append("new"), "Ctrl+N"),
                MenuItem("&Open", None, "F3"),
                separator(),
                MenuItem("E&xit", lambda: self.chosen.append("exit")),
            ],
        )
        self.help = Menu(
            "&Help", [MenuItem("&About", lambda: self.chosen.append("about"))]
        )
        self.menu_bar = MenuBar()
        self.menu_bar.set_menus([self.file, self.help])

    def test_closed_bar_ignores_ordinary_keys(self) -> None:
        """Keys the bar does not own pass through while it is closed."""
        self.assertFalse(self.menu_bar.handle_key("tab"))
        self.assertFalse(self.menu_bar.handle_key("alt+q"))
        self.assertFalse(self.menu_bar.is_open)

    def test_alt_mnemonic_and_f10_open_menus(self) -> None:
        """Alt+letter opens that menu; F10 opens the first."""
        self.assertTrue(self.menu_bar.handle_key("alt+h"))
        self.assertIs(self.menu_bar.open_menu, self.help)
        self.menu_bar.handle_key("f10")
        self.assertFalse(self.menu_bar.is_open)
        self.menu_bar.handle_key("f10")
        self.assertIs(self.menu_bar.open_menu, self.file)

    def test_arrows_move_and_skip_separators(self) -> None:
        """Arrows move and skip separators."""
        self.menu_bar.open(0)
        self.assertEqual(self.menu_bar.highlighted, self.file.items[0])
        self.menu_bar.handle_key("down")  # past disabled Open and the separator
        self.assertEqual(self.menu_bar.highlighted, self.file.items[3])
        self.menu_bar.handle_key("down")
        self.assertEqual(self.menu_bar.highlighted, self.file.items[0])
        self.menu_bar.handle_key("up")
        self.assertEqual(self.menu_bar.highlighted, self.file.items[3])
        self.menu_bar.handle_key("right")
        self.assertIs(self.menu_bar.open_menu, self.help)
        self.menu_bar.handle_key("right")
        self.assertIs(self.menu_bar.open_menu, self.file)
        self.menu_bar.handle_key("left")
        self.assertIs(self.menu_bar.open_menu, self.help)

    def test_left_and_right_with_one_menu(self) -> None:
        """Left and Right with one menu."""
        opened: list[Menu] = []
        self.file.on_open = opened.append
        self.menu_bar.set_menus(menus=[self.file])
        self.menu_bar.open(index=0)
        self.menu_bar.handle_key(key="down")  # Exit
        for key in ("right", "left"):
            self.assertTrue(self.menu_bar.handle_key(key=key))
            self.assertIs(self.menu_bar.open_menu, self.file)
            self.assertEqual(self.menu_bar.highlighted, self.file.items[3])
        self.assertEqual(opened, [self.file])

    def test_enter_and_mnemonic_choose_items(self) -> None:
        """Enter chooses the highlighted item; a letter chooses by mnemonic."""
        self.menu_bar.open(0)
        self.menu_bar.handle_key("enter")
        self.assertEqual(self.chosen, ["new"])
        self.assertFalse(self.menu_bar.is_open)
        self.menu_bar.open(0)
        self.menu_bar.handle_key("X")
        self.assertEqual(self.chosen, ["new", "exit"])

    def test_letter_opens_another_menu(self) -> None:
        """A letter opens another menu."""
        self.menu_bar.open(0)
        self.assertTrue(self.menu_bar.handle_key("h"))
        self.assertIs(self.menu_bar.open_menu, self.help)
        self.menu_bar.handle_key("H")
        self.assertIs(self.menu_bar.open_menu, self.help)
        self.menu_bar.handle_key("F")
        self.assertIs(self.menu_bar.open_menu, self.file)
        self.assertEqual(self.chosen, [])

    def test_item_letter_beats_menu_letter_only_when_enabled(self) -> None:
        """An enabled item's letter beats a menu's."""
        window = Menu("&Window", [MenuItem("&Tile", print)])
        file = Menu(
            "&File",
            [
                MenuItem("&Write", lambda: self.chosen.append("write")),
                MenuItem("&Help topics"),  # disabled
            ],
        )
        self.menu_bar.set_menus([file, window, self.help])
        self.menu_bar.open(0)
        self.menu_bar.handle_key("w")
        self.assertEqual(self.chosen, ["write"])
        self.assertFalse(self.menu_bar.is_open)
        self.menu_bar.open(0)
        self.menu_bar.handle_key("h")
        self.assertIs(self.menu_bar.open_menu, self.help)
        self.assertEqual(self.chosen, ["write"])

    def test_disabled_items_cannot_be_chosen(self) -> None:
        """An item without an action ignores its letter and a click."""
        self.menu_bar.open(0)
        self.menu_bar.handle_key("o")
        self.click(3, 4)
        self.assertEqual(self.chosen, [])
        self.assertTrue(self.menu_bar.is_open)

    def test_disabled_items_are_never_highlighted(self) -> None:
        """Hovering over a disabled item leaves the highlight where it was."""
        self.menu_bar.open(0)
        self.menu_bar.handle_key("down")  # Exit
        self.menu_bar.handle_mouse(MouseEvent("move", "none", 3, 4), 40)  # Open
        self.assertEqual(self.menu_bar.highlighted, self.file.items[3])
        canvas = Canvas(40, 8)
        self.menu_bar.paint(canvas)
        self.assertEqual(canvas.cell(3, 3), ("O", self.menu_bar.disabled_style))
        self.assertEqual(canvas.cell(5, 3)[1], self.menu_bar.selected_style)

    def test_menu_with_nothing_enabled(self) -> None:
        """A menu with nothing enabled."""
        dead = Menu(
            "&Edit",
            [MenuItem("&Cut", None, "Ctrl+X"), separator(), MenuItem("&Paste")],
        )
        self.menu_bar.set_menus([self.file, dead])
        self.menu_bar.open(1)
        self.assertIsNone(self.menu_bar.highlighted)
        for key in ("down", "up", "enter", "c"):
            self.menu_bar.handle_key(key)
        rect = self.menu_bar.dropdown_rect(40)
        assert rect is not None
        self.menu_bar.handle_mouse(
            MouseEvent("move", "none", rect.row + 1, rect.column + 3), 40
        )
        self.assertIsNone(self.menu_bar.highlighted)
        self.assertTrue(self.menu_bar.is_open)
        canvas = Canvas(40, 8)
        self.menu_bar.paint(canvas)
        inside = rect.column + self.menu_bar.frame_padding + 1
        for row in (rect.row + 1, rect.row + 3):
            for column in range(inside, inside + rect.width - 4):
                self.assertEqual(
                    canvas.cell(row, column)[1], self.menu_bar.disabled_style
                )
        self.assertIn("Ctrl+X", canvas.text(rect.row + 1))

    def test_open_menu_swallows_other_keys(self) -> None:
        """While open, unrelated keys are consumed; Escape closes."""
        self.menu_bar.open(0)
        self.assertTrue(self.menu_bar.handle_key("tab"))
        self.assertTrue(self.menu_bar.is_open)
        self.assertTrue(self.menu_bar.handle_key("escape"))
        self.assertFalse(self.menu_bar.is_open)

    def test_paint_bar_and_dropdown(self) -> None:
        """Titles on row 0; a framed drop-down with shortcuts and a separator."""
        canvas = Canvas(40, 8)
        self.menu_bar.open(0)
        self.menu_bar.paint(canvas)
        self.assertEqual(canvas.text(0).rstrip(), "  File  Help")
        self.assertEqual(
            canvas.cell(0, 2), ("F", self.menu_bar.selected_mnemonic_style)
        )
        self.assertEqual(canvas.cell(0, 8), ("H", self.menu_bar.mnemonic_style))
        rect = self.menu_bar.dropdown_rect(40)
        assert rect is not None
        self.assertEqual((rect.row, rect.column, rect.height), (1, 0, 6))
        # A blank column each side of the frame.
        self.assertEqual(canvas.text(1)[:2], " " + SINGLE.top_left)
        self.assertEqual(
            canvas.text(2)[: rect.width],
            " " + SINGLE.vertical + " New   Ctrl+N " + SINGLE.vertical + " ",
        )
        self.assertEqual(canvas.cell(2, 0)[1], self.menu_bar.bar_style)  # padding
        self.assertEqual(canvas.cell(2, 2)[1], self.menu_bar.selected_style)
        self.assertEqual(canvas.cell(3, 3), ("O", self.menu_bar.disabled_style))
        self.assertEqual(canvas.cell(4, 1)[0], SEPARATOR_LEFT)
        self.assertEqual(
            canvas.text(rect.bottom - 1)[rect.width - 2 : rect.width],
            SINGLE.bottom_right + " ",
        )

    def test_dropdown_stays_on_screen(self) -> None:
        """A drop-down near the right edge is shifted left to fit."""
        self.menu_bar.open(1)
        rect = self.menu_bar.dropdown_rect(12)
        assert rect is not None
        self.assertEqual(rect.right, 12)

    def click(self, row: int, column: int) -> bool:
        """Left-click on a 40-column screen.

        :param row: Screen row.
        :param column: Screen column.
        """
        return self.menu_bar.handle_mouse(MouseEvent("press", "left", row, column), 40)

    def test_mouse_opens_toggles_and_chooses(self) -> None:
        """The mouse opens, toggles and chooses."""
        click = self.click
        self.assertTrue(click(0, 8))
        self.assertIs(self.menu_bar.open_menu, self.help)
        click(0, 8)
        self.assertFalse(self.menu_bar.is_open)
        click(0, 3)
        self.assertIs(self.menu_bar.open_menu, self.file)
        click(3, 4)  # disabled "Open": nothing happens
        self.assertTrue(self.menu_bar.is_open)
        click(5, 4)  # "Exit"
        self.assertEqual(self.chosen, ["exit"])
        self.assertFalse(self.menu_bar.is_open)

    def test_mouse_outside_closes(self) -> None:
        """Clicking away from an open menu closes it; closed, it is ignored."""
        self.menu_bar.open(0)
        self.assertTrue(
            self.menu_bar.handle_mouse(MouseEvent("press", "left", 7, 30), 40)
        )
        self.assertFalse(self.menu_bar.is_open)
        self.assertFalse(
            self.menu_bar.handle_mouse(MouseEvent("press", "left", 7, 30), 40)
        )

    def test_shortcut_hint_chooses_item_when_closed(self) -> None:
        """A shortcut chooses its item when closed."""
        self.assertTrue(self.menu_bar.handle_key("ctrl+n"))
        self.assertEqual(self.chosen, ["new"])
        self.assertFalse(self.menu_bar.handle_key("f3"))  # Open is disabled
        self.assertFalse(self.menu_bar.handle_key("ctrl+m"))

    def test_shortcut_hint_chooses_item_when_open(self) -> None:
        """A shortcut chooses its item when open."""
        self.menu_bar.open(1)  # Help
        self.assertTrue(self.menu_bar.handle_key("ctrl+n"))
        self.assertEqual(self.chosen, ["new"])
        self.assertFalse(self.menu_bar.is_open)

    def test_a_key_that_is_only_shown_is_not_handled(self) -> None:
        """A key shown beside an item, for another to handle, is left alone."""
        self.file.items.append(
            MenuItem(
                "&Index",
                partial(self.chosen.append, "index"),
                "F1",
                shows_key_only=True,
            )
        )
        self.assertFalse(self.menu_bar.handle_key("f1"))
        self.menu_bar.open(0)
        self.menu_bar.handle_key("f1")
        self.assertEqual(self.chosen, [])

    def test_plain_character_hints_do_nothing(self) -> None:
        """Plain character hints do nothing."""
        self.file.items.append(MenuItem("&Quit", lambda: self.chosen.append("q"), "Q"))
        self.assertFalse(self.menu_bar.handle_key("q"))
        self.assertFalse(self.menu_bar.handle_key("Q"))
        self.assertEqual(self.chosen, [])

    def test_alt_f3_closes_window_with_menu_open(self) -> None:
        """Alt+F3 closes a window with a menu open."""
        window = Window("W", Rect(2, 2, 5, 20), closable=True)
        manager = PresentationManager(windows=[window])
        window.menus = [
            Menu(
                "&Window",
                [MenuItem("&Close", lambda: manager.close(window), "Alt+F3")],
            )
        ]
        manager.handle_resize(40, 12)
        manager.handle_event("alt+w")
        self.assertTrue(manager.menu_bar.is_open)
        manager.handle_event("alt+f3")
        self.assertEqual(manager.windows, ())
        self.assertFalse(manager.menu_bar.is_open)

    def test_changing_menus_closes_open_menu(self) -> None:
        """Changing menus closes the open one."""
        self.menu_bar.open(1)
        self.menu_bar.set_menus([self.file, self.help])
        self.assertTrue(self.menu_bar.is_open)
        self.menu_bar.set_menus([self.file])
        self.assertFalse(self.menu_bar.is_open)


class MenuBarGapTests(unittest.TestCase):
    """Keyboard and mouse handling, in the rarer cases."""

    def setUp(self) -> None:
        self.chosen: list[str] = []
        self.sub = Menu("More", [MenuItem("&A", lambda: self.chosen.append("a"))])
        self.file = Menu(
            "&File",
            [
                MenuItem("&More", submenu=self.sub),
                MenuItem("&Open", None),
            ],
        )
        self.help = Menu("&Help", [MenuItem("&About", print)])
        self.menu_bar = MenuBar()
        self.menu_bar.set_menus([self.file, self.help])

    def test_nothing_is_highlighted_when_closed(self) -> None:
        """None."""
        self.assertIsNone(self.menu_bar.highlighted)

    def test_choosing_an_item_that_does_nothing(self) -> None:
        """The menus stay open."""
        self.menu_bar.open(0)
        self.menu_bar.choose(self.file.items[1])
        self.assertTrue(self.menu_bar.is_open)

    def test_a_mnemonic_opens_another_menu_while_one_is_open(self) -> None:
        """The other opens."""
        self.menu_bar.open(0)
        self.menu_bar.handle_key("alt+h")
        self.assertIs(self.menu_bar.open_menu, self.help)

    def test_hovering_over_an_item_whose_submenu_is_open(self) -> None:
        """Left as it is."""
        self.menu_bar.open(0)
        self.menu_bar._hover(0, 0)
        depth = len(self.menu_bar._levels)
        self.assertEqual(depth, 2)
        self.menu_bar._hover(0, 0)
        self.assertEqual(len(self.menu_bar._levels), depth)

    def test_releasing_on_an_item_with_a_submenu(self) -> None:
        """Nothing is chosen."""
        self.menu_bar.open(0)
        with mock.patch.object(self.menu_bar, "_item_at", return_value=(0, 0)):
            used = self.menu_bar.handle_mouse(MouseEvent("release", "left", 2, 3), 80)
        self.assertTrue(used)
        self.assertEqual(self.chosen, [])


class SubmenuTests(unittest.TestCase):
    """File > Recent > Older, with letters that overlap on purpose."""

    def setUp(self) -> None:
        self.chosen: list[str] = []
        say = self.chosen.append
        self.older = Menu(
            "Older",
            [
                MenuItem("&Ancient", lambda: say("ancient")),
                MenuItem("&Dusty", lambda: say("dusty"), "Ctrl+D"),
            ],
        )
        self.recent = Menu(
            "Recent",
            [
                MenuItem("&Draft", lambda: say("draft")),
                MenuItem("&Older", submenu=self.older, status="Older files"),
                MenuItem("&Notes", lambda: say("notes")),
            ],
        )
        self.file = Menu(
            "&File",
            [
                MenuItem("&New", lambda: say("new")),
                MenuItem("&Recent", submenu=self.recent),
                MenuItem("&Delete", lambda: say("delete")),
            ],
        )
        self.help = Menu("&Help", [MenuItem("&About", lambda: say("about"))])
        self.menu_bar = MenuBar()
        self.menu_bar.set_menus([self.file, self.help])
        self.menu_bar.lines = 24

    def keys(self, *names: str) -> None:
        """Press keys at the menu bar.

        :param names: The keys.
        """
        for name in names:
            self.menu_bar.handle_key(name)

    # Opening and closing

    def test_item_with_a_submenu_is_enabled_and_marked(self) -> None:
        """An item with a submenu can be chosen, and shows ►."""
        item = self.file.items[1]
        self.assertTrue(item.is_available)
        self.menu_bar.open(0)
        canvas = Canvas(60, 24)
        self.menu_bar.paint(canvas)
        self.assertIn(SUBMENU_MARK, canvas.text(3))

    def test_right_enter_left_and_escape(self) -> None:
        """Right, Enter, Left and Escape."""
        self.keys("f10", "down", "right")
        self.assertEqual(self.menu_bar.open_menus, [self.file, self.recent])
        self.keys("down", "enter")
        self.assertEqual(self.menu_bar.open_menus, [self.file, self.recent, self.older])
        self.keys("left")
        self.assertEqual(self.menu_bar.open_menus, [self.file, self.recent])
        self.keys("escape")
        self.assertEqual(self.menu_bar.open_menus, [self.file])
        self.keys("right", "f10")
        self.assertFalse(self.menu_bar.is_open)
        self.keys("f10", "escape")
        self.assertFalse(self.menu_bar.is_open)

    def test_right_on_a_plain_item_goes_to_the_next_menu(self) -> None:
        """Right on a plain item goes to the next menu."""
        self.keys("f10", "down", "right")  # Recent open, Draft highlighted
        self.keys("right")
        self.assertIs(self.menu_bar.open_menu, self.help)
        self.assertEqual(len(self.menu_bar.open_menus), 1)

    def test_choosing_in_a_submenu(self) -> None:
        """Choosing in a submenu."""
        self.keys("f10", "down", "right", "enter")
        self.assertEqual(self.chosen, ["draft"])
        self.assertFalse(self.menu_bar.is_open)

    def test_status_is_the_innermost_item(self) -> None:
        """The highlighted item is the one in the innermost open menu."""
        self.keys("f10", "down", "right", "down")
        self.assertEqual(self.menu_bar.highlighted, self.recent.items[1])

    # Letters, innermost first

    def test_innermost_open_menu_wins(self) -> None:
        """The innermost open menu wins."""
        self.keys("f10", "r", "o", "d")
        self.assertEqual(self.chosen, ["dusty"])

    def test_then_the_menu_out_from_it(self) -> None:
        """With Recent open, D is Draft; with only File open, Delete."""
        self.keys("f10", "r", "d")
        self.keys("f10", "d")
        self.assertEqual(self.chosen, ["draft", "delete"])

    def test_letters_from_further_out(self) -> None:
        """Letters from further out."""
        self.keys("f10", "r", "o", "n")
        self.keys("f10", "r", "o")
        self.keys("e")  # in no menu: ignored, everything stays open
        self.assertEqual(len(self.menu_bar.open_menus), 3)
        self.keys("h")
        self.assertIs(self.menu_bar.open_menu, self.help)
        self.assertEqual(self.chosen, ["notes"])

    def test_closed_submenus_do_not_count(self) -> None:
        """A letter only in a submenu that is not showing does nothing."""
        self.keys("f10", "a")  # Ancient is in Older, which is not open
        self.assertEqual(self.chosen, [])
        self.assertEqual(self.menu_bar.open_menus, [self.file])

    def test_shortcut_hints_reach_submenus(self) -> None:
        """An item's shortcut works from a submenu too, open or closed."""
        self.assertTrue(self.menu_bar.handle_key("ctrl+d"))
        self.keys("f10", "ctrl+d")
        self.assertEqual(self.chosen, ["dusty", "dusty"])
        self.assertFalse(self.menu_bar.is_open)

    def test_a_menu_inside_itself_is_safe(self) -> None:
        """A submenu that contains its own parent does not loop forever."""
        self.older.items.append(MenuItem("&Back", submenu=self.recent))
        self.assertIsNone(self.menu_bar.item_for_shortcut("ctrl+q"))

    def test_greyed_out_submenu_stays_shut(self) -> None:
        """A greyed-out submenu stays shut."""
        self.file.items[1].enabled = lambda: False  # Recent
        self.assertIsNone(self.menu_bar.item_for_shortcut("ctrl+d"))
        self.keys("f10", "r")
        self.assertEqual(self.menu_bar.open_menus, [self.file])
        self.keys("right")  # nothing to open here: on to the next menu, as ever
        self.assertNotIn(self.recent, self.menu_bar.open_menus)
        self.assertEqual(self.chosen, [])

    def test_shortcut_key_while_its_item_runs(self) -> None:
        """Chosen by its shortcut, an item can see which key: only then."""
        seen: list[object] = []
        self.older.items[1].action = lambda: seen.append(self.menu_bar.shortcut_key)
        self.menu_bar.handle_key("ctrl+d")
        self.keys("f10", "r", "o", "d")  # by letters: no key to pass on
        self.assertEqual(seen, ["ctrl+d", None])
        self.assertIsNone(self.menu_bar.shortcut_key)

    # Placement

    def test_beside_its_item(self) -> None:
        """Beside its item."""
        self.keys("f10", "r", "o")
        drop, recent, older = self.menu_bar.level_rects(80, 24)
        self.assertEqual(recent.row + 1, drop.row + 1 + 1)  # level with Recent
        self.assertEqual(older.row + 1, recent.row + 1 + 1)  # level with Older
        self.assertGreater(recent.column, drop.column)
        self.assertGreater(older.column, recent.column)

    def test_to_the_left_when_there_is_no_room(self) -> None:
        """To the left without room."""
        self.menu_bar.set_menus([self.help, self.file])  # File further along
        self.menu_bar.open(1)
        self.keys("r", "o")
        _, recent, older = self.menu_bar.level_rects(50, 24)
        self.assertLess(older.column, recent.column)
        self.assertEqual(older.right, recent.column + self.menu_bar.frame_padding)

    def test_kept_on_the_screen(self) -> None:
        """Kept on the screen."""
        self.keys("f10", "r", "o")
        for rect in self.menu_bar.level_rects(22, 24):
            self.assertGreaterEqual(rect.column, 0)
            self.assertLessEqual(rect.right, 22)
        rects = self.menu_bar.level_rects(80, 6)
        self.assertLessEqual(rects[-1].bottom, 6)
        self.assertGreaterEqual(rects[-1].row, 1)

    # The mouse

    def move(self, row: int, column: int) -> None:
        """A mouse move with no button.

        :param row: Screen row.
        :param column: Screen column.
        """
        self.menu_bar.handle_mouse(MouseEvent("move", "none", row, column), 80)

    def click(self, row: int, column: int, action: str = "press") -> None:
        """A left-button event.

        :param row: Screen row.
        :param column: Screen column.
        :param action: Mouse action.
        """
        self.menu_bar.handle_mouse(MouseEvent(action, "left", row, column), 80)

    def test_hover_opens_and_closes_submenus(self) -> None:
        """Hovering opens and closes submenus."""
        self.menu_bar.open(0)
        drop = self.menu_bar.level_rects(80)[0]
        self.move(drop.row + 2, drop.column + 4)  # Recent
        self.assertEqual(self.menu_bar.open_menus, [self.file, self.recent])
        self.move(drop.row + 3, drop.column + 4)  # Delete
        self.assertEqual(self.menu_bar.open_menus, [self.file])

    def test_click_in_a_submenu(self) -> None:
        """Clicks in a submenu."""
        self.menu_bar.open(0)
        drop = self.menu_bar.level_rects(80)[0]
        self.click(drop.row + 2, drop.column + 4)  # Recent: opens
        recent = self.menu_bar.level_rects(80)[1]
        self.click(recent.row + 3, recent.column + 4)  # Notes
        self.assertEqual(self.chosen, ["notes"])
        self.menu_bar.open(0)
        self.click(20, 70)
        self.assertFalse(self.menu_bar.is_open)

    def test_release_after_dragging_chooses(self) -> None:
        """Press on the title, drag into a submenu, release on an item."""
        self.click(0, 2)
        drop = self.menu_bar.level_rects(80)[0]
        self.menu_bar.handle_mouse(
            MouseEvent("drag", "left", drop.row + 2, drop.column + 4), 80
        )
        recent = self.menu_bar.level_rects(80)[1]
        row, column = recent.row + 1, recent.column + 4  # Draft
        self.menu_bar.handle_mouse(MouseEvent("drag", "left", row, column), 80)
        self.click(row, column, "release")
        self.assertEqual(self.chosen, ["draft"])

    # Shadows

    def test_submenu_shadow_stays_off_the_status_bar(self) -> None:
        """Submenu shadows stay off the status bar."""
        window = Window("W", Rect(2, 0, 5, 30), menus=[self.file])
        manager = PresentationManager(windows=[window])
        manager.handle_resize(60, 9)
        manager.handle_event("alt+f")
        manager.handle_event("r")
        manager.handle_event("o")
        canvas = Canvas(60, 9)
        manager.compose(canvas)
        status_styles = {canvas.cell(8, column)[1] for column in range(60)}
        self.assertNotIn(manager.menu_bar.shadow_style, status_styles)


BURGER = PresentationManager.system_menu_title


class InertMenuBarTests(unittest.TestCase):
    """Inert menus show, but do not open, by any way in."""

    def setUp(self) -> None:
        self.chosen: list[str] = []
        say = self.chosen.append
        self.menu_bar = MenuBar()
        self.first = Menu(
            title="&Apps", items=[MenuItem(label="&Go", action=lambda: say("go"))]
        )
        self.second = Menu(
            title="&File",
            items=[MenuItem(label="&Save", action=lambda: say("save"), shortcut="F2")],
        )
        self.third = Menu(
            title="&Edit", items=[MenuItem(label="&Cut", action=lambda: say("cut"))]
        )
        self.menu_bar.set_menus(
            menus=[self.first, self.second, self.third], inert=[1, 2]
        )

    def test_keys_do_not_open_them(self) -> None:
        """Keys do not open inert menus."""
        self.assertFalse(self.menu_bar.handle_key(key="alt+f"))
        self.assertFalse(self.menu_bar.handle_key(key="f2"))
        self.assertEqual(self.chosen, [])
        self.menu_bar.handle_key(key="f10")
        self.assertIs(self.menu_bar.open_menu, self.first)
        self.menu_bar.handle_key(key="right")
        self.assertIs(self.menu_bar.open_menu, self.first)  # round, past both
        self.menu_bar.handle_key(key="left")
        self.assertIs(self.menu_bar.open_menu, self.first)
        self.menu_bar.handle_key(key="e")  # Edit's letter, with a menu open
        self.assertIs(self.menu_bar.open_menu, self.first)

    def test_right_and_left_keep_the_highlight(self) -> None:
        """Right and Left keep the highlight."""
        say = self.chosen.append
        self.first.items.append(MenuItem(label="&Stop", action=lambda: say("stop")))
        self.menu_bar.handle_key(key="f10")
        self.menu_bar.handle_key(key="down")
        self.menu_bar.handle_key(key="right")
        self.assertIs(self.menu_bar.highlighted, self.first.items[1])
        self.menu_bar.handle_key(key="left")
        self.assertIs(self.menu_bar.highlighted, self.first.items[1])

    def test_clicks_do_not_open_them(self) -> None:
        """A click on an inert title, or moving over one, opens nothing."""
        file_title = self.menu_bar.title_spans[1]
        click = MouseEvent(
            action="press", button="left", row=0, column=file_title.column
        )
        self.assertTrue(self.menu_bar.handle_mouse(event=click, columns=80))
        self.assertFalse(self.menu_bar.is_open)
        self.menu_bar.handle_key(key="f10")
        move = MouseEvent(action="move", button="none", row=0, column=file_title.column)
        self.menu_bar.handle_mouse(event=move, columns=80)
        self.assertIs(self.menu_bar.open_menu, self.first)

    def test_an_open_menu_turning_inert_closes(self) -> None:
        """One that is open when it turns inert closes."""
        self.menu_bar.set_menus(menus=[self.first, self.second, self.third])
        self.menu_bar.handle_key(key="alt+f")
        self.assertIs(self.menu_bar.open_menu, self.second)
        self.menu_bar.set_menus(menus=[self.first, self.second, self.third], inert=[1])
        self.assertFalse(self.menu_bar.is_open)

    def test_all_inert(self) -> None:
        """Nothing to open: F10 opens nothing."""
        self.menu_bar.set_menus(menus=[self.first, self.second], inert=[0, 1])
        self.menu_bar.handle_key(key="f10")
        self.assertFalse(self.menu_bar.is_open)


class BehindADialogTests(unittest.TestCase):
    """The active application's menus stay on the bar behind a dialog."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(columns=80, lines=24)
        self.notes = self.manager.launch(application=Notes)

    def titles(self) -> list[str]:
        """The titles on the menu bar."""
        return [menu.title for menu in self.manager.bar_menus()]

    def test_shown_but_inert(self) -> None:
        """File and Window stay, inert; the system menu still works."""
        self.manager.add(window=confirm(title="Notes", message="Save the changes?"))
        self.assertEqual(self.titles(), [BURGER, "&File", "&Window"])
        self.assertEqual(self.manager.inert_menus(), [1, 2])
        canvas = Canvas(width=80, height=24)
        self.manager.compose(canvas=canvas)
        self.assertTrue(canvas.text(row=0).startswith(f"  {BURGER}  File  Window"))

    def test_a_menu_after_the_window_menu_is_inert_too(self) -> None:
        """The menu after the Window menu waits for the dialog as well."""
        self.notes.menus.append(Menu("&Help", after_window=True))
        self.manager.add(window=confirm(title="Notes", message="Save the changes?"))
        self.assertEqual(self.titles(), [BURGER, "&File", "&Window", "&Help"])
        self.assertEqual(self.manager.inert_menus(), [1, 2, 3])

    def test_standalone_every_menu_inert(self) -> None:
        """With no system menu, the whole bar is the application's: inert."""
        self.manager.show_system_menu = False
        self.manager.add(window=Dialog(title="Q", width=20, height=6))
        self.assertEqual(self.titles(), ["&File", "&Window"])
        self.assertEqual(self.manager.inert_menus(), [0, 1])

    def test_usable_again_after(self) -> None:
        """Once the dialog is gone, the menus can be used again."""
        dialog = Dialog(title="Q", width=20, height=6)
        self.manager.add(window=dialog)
        self.manager.remove(window=dialog)
        self.assertEqual(self.manager.inert_menus(), [])

    def test_a_window_with_menus_of_its_own(self) -> None:
        """Not a dialog: its own menus show, and can be used."""
        self.manager.add(
            window=Window(title="W", rect=Rect(2, 2, 5, 20), menus=[Menu("&Own")])
        )
        self.assertEqual(self.titles(), [BURGER, "&Own"])
        self.assertEqual(self.manager.inert_menus(), [])

    def test_while_execute_waits(self) -> None:
        """Inert behind a waiting dialog."""
        manager = Scripted()
        manager.launch(application=Notes)
        answers: list[object] = []

        def ask() -> None:
            answers.append(
                manager.execute(dialog=confirm(title="Notes", message="Sure?"))
            )

        manager.actions += [ask, manager.quit]
        terminal = FakeTerminal(
            inputs=["x", "\x1b[21~", "\x1bf", "\r", "x"], sizes=[(80, 24)]
        )
        manager.run(terminal=cast(Terminal, terminal))
        self.assertEqual(answers, ["ok"])
        shown = without_styles(terminal.output.getvalue())
        self.assertIn("Sure?", shown)
        self.assertIn("File  Window", shown)


def labels(menu: Menu) -> list[str]:
    """A menu's labels; separators as "".

    :param menu: The menu.
    """
    return [item.label for item in menu.items]


class WindowMenuTests(unittest.TestCase):
    """What a window's Window menu offers, and what each item does."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(80, 24)
        self.back = Window("Back", Rect(1, 0, 6, 20), closable=True)
        self.window = Window(
            "Front",
            Rect(3, 10, 8, 30),
            resizable=True,
            maximisable=True,
            minimisable=True,
            closable=True,
        )
        for window in (self.back, self.window):
            self.manager.add(window)

    def choose(self, menu: Menu, label: str) -> None:
        """Run an item's action.

        :param menu: The menu.
        :param label: The item's label.
        """
        item = next(item for item in menu.items if item.label == label)
        assert item.action is not None
        item.action()

    def test_everything_a_window_allows(self) -> None:
        """Every item, with the keys from the shortcuts."""
        menu = window_menu(self.manager, self.window)
        self.assertEqual(menu.title, "&Window")
        self.assertTrue(menu.lists_minimised)
        self.assertEqual(
            [label for label in labels(menu) if label],
            [
                "Ma&ximise / restore",
                "Mi&nimise",
                "&Move",
                "&Size",
                "Send to &back",
                "Nex&t window",
                "&Close",
            ],
        )
        maximise = menu.items[0]
        self.assertEqual(
            maximise.shortcut, self.manager.shortcuts.hint("maximise_window")
        )

    def test_only_what_it_allows(self) -> None:
        """A plain window: no Maximise, Minimise or Size."""
        menu = window_menu(self.manager, self.back)
        for missing in ("Ma&ximise / restore", "Mi&nimise", "&Size"):
            self.assertNotIn(missing, labels(menu))
        self.assertIn("&Move", labels(menu))

    def test_the_items_act_on_the_window(self) -> None:
        """Maximise, send to back, next window, minimise and close."""
        menu = window_menu(self.manager, self.window)
        self.choose(menu, "Ma&ximise / restore")
        self.assertTrue(self.window.maximised)
        self.choose(menu, "Ma&ximise / restore")
        self.assertFalse(self.window.maximised)
        self.choose(menu, "Send to &back")
        self.assertIs(self.manager.windows[0], self.window)
        self.choose(menu, "Nex&t window")
        self.assertIs(self.manager.windows[-1], self.window)
        self.choose(menu, "Mi&nimise")
        self.assertIn(self.window, self.manager.minimised)
        self.manager.show_window(self.window)
        self.choose(menu, "&Close")
        self.assertNotIn(self.window, self.manager.windows)

    def test_move_and_size_start_adjusting(self) -> None:
        """Move and Size start moving or resizing it with the keyboard."""
        menu = window_menu(self.manager, self.window)
        self.choose(menu, "&Move")
        self.assertTrue(self.window.adjusting)
        self.manager.handle_event("enter")
        self.choose(menu, "&Size")
        self.assertTrue(self.window.adjusting)


if __name__ == "__main__":
    unittest.main()
