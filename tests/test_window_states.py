"""Tests for maximising, minimising and restoring windows, and resizing and moving
them."""

import unittest
from typing import cast

from dasha.canvas import Canvas, Rect
from dasha.dialog import Dialog
from dasha.events import MouseEvent, PasteEvent
from dasha.manager import PresentationManager
from dasha.menu import MenuItem
from dasha.shortcuts import Shortcuts, ShortcutsError
from dasha.terminal import Terminal
from dasha.widgets import TextBox
from dasha.window import Window, DOUBLE, SINGLE

from tests.test_manager import FakeTerminal

MINIMISE = "[\N{DOWNWARDS ARROW}]"
MAXIMISE = "[\N{UPWARDS ARROW}]"
RESTORE = "[\N{UP DOWN ARROW}]"


def press(row: int, column: int) -> MouseEvent:
    """A left-button press.

    :param row: Screen row.
    :param column: Screen column.
    """
    return MouseEvent("press", "left", row, column)


class TitleButtonTests(unittest.TestCase):
    """The buttons at the right of a window's title bar."""

    def test_buttons_follow_options(self) -> None:
        """Each option adds its button, right to left: maximise, minimise."""
        rect = Rect(1, 0, 5, 30)
        self.assertEqual(Window("w", rect).title_buttons, [])
        both = Window("w", rect, maximisable=True, minimisable=True)
        self.assertEqual(
            both.title_buttons,
            [("maximise", Rect(1, 25, 1, 3)), ("minimise", Rect(1, 22, 1, 3))],
        )
        self.assertEqual(
            Window("w", rect, minimisable=True).title_buttons,
            [("minimise", Rect(1, 25, 1, 3))],
        )

    def test_restore_button_when_maximised(self) -> None:
        """A maximised window offers restore instead of maximise."""
        window = Window("w", Rect(1, 0, 5, 30), maximisable=True)
        window.maximise(Rect(1, 0, 20, 60))
        self.assertEqual(window.title_buttons, [("restore", Rect(1, 55, 1, 3))])

    def test_buttons_use_code_page_437(self) -> None:
        """Button arrows are code page 437 glyphs."""
        low_glyphs = {
            "\N{UP DOWN ARROW}": 18,
            "\N{UPWARDS ARROW}": 24,
            "\N{DOWNWARDS ARROW}": 25,
        }
        for text in (MINIMISE, MAXIMISE, RESTORE):
            brackets, arrow = text[0] + text[2], text[1]
            brackets.encode("cp437")
            self.assertIn(arrow, low_glyphs)

    def test_buttons_drawn_only_on_active_window(self) -> None:
        """The active window shows its buttons; the title moves left of them."""
        window = Window("Title", Rect(0, 0, 4, 24), maximisable=True, minimisable=True)
        canvas = Canvas(24, 4)
        window.paint(canvas, active=True)
        top = canvas.text(0)
        self.assertEqual(top[16:22], MINIMISE + MAXIMISE)
        self.assertEqual(canvas.cell(0, 17), (MINIMISE[1], window.button_style))
        self.assertLess(top.index("Title"), 16)
        canvas = Canvas(24, 4)
        window.paint(canvas, active=False)
        self.assertNotIn(MAXIMISE, canvas.text(0))

    def test_too_narrow_for_buttons(self) -> None:
        """Buttons that would not fit are left out rather than overlapping."""
        window = Window("w", Rect(0, 0, 3, 6), maximisable=True, minimisable=True)
        self.assertEqual(window.title_buttons, [("maximise", Rect(0, 1, 1, 3))])

    def test_maximise_remembers_size(self) -> None:
        """Maximise then unmaximise returns to the original rectangle."""
        window = Window("w", Rect(3, 4, 6, 20), resizable=True)
        window.maximise(Rect(1, 0, 22, 80))
        self.assertTrue(window.maximised)
        self.assertEqual(window.restored_rect, Rect(3, 4, 6, 20))
        # The grip stays, to resize it from here.
        grip = window.resize_grip
        self.assertEqual(
            window.resize_grip_rect, Rect(22, 80 - len(grip), 1, len(grip))
        )
        canvas = Canvas(80, 24)
        window.paint(canvas, active=True)
        self.assertEqual(canvas.text(22)[80 - len(grip) : 80], grip)
        window.maximise(Rect(1, 0, 10, 40))  # refit: keeps the saved size
        window.unmaximise()
        self.assertFalse(window.maximised)
        self.assertEqual(window.rect, Rect(3, 4, 6, 20))


class ManagerStateTests(unittest.TestCase):
    """Maximise, minimise and restore through the presentation manager."""

    def setUp(self) -> None:
        self.notes = Window(
            "Notes", Rect(2, 2, 6, 30), maximisable=True, minimisable=True
        )
        self.files = Window(
            "Files", Rect(4, 20, 6, 30), maximisable=True, minimisable=True
        )
        self.manager = PresentationManager(windows=[self.notes, self.files])
        self.manager.handle_resize(80, 24)

    def system_labels(self) -> list[str]:
        """Labels in the system menu, separators shown as '-'."""
        return [
            "-" if item.is_separator else item.label
            for item in self.manager.system_menu.items
        ]

    def test_maximise_fills_work_area_and_follows_terminal(self) -> None:
        """A maximised window fills the work area, even after a resize."""
        self.manager.maximise(self.notes)
        self.assertIs(self.manager.active_window, self.notes)
        self.assertEqual(self.notes.rect, Rect(1, 0, 22, 80))
        self.manager.handle_resize(100, 30)
        self.assertEqual(self.notes.rect, Rect(1, 0, 28, 100))
        self.manager.restore(self.notes)
        self.assertEqual(self.notes.rect, Rect(2, 2, 6, 30))

    def test_dragging_a_maximised_window_restores_it(self) -> None:
        """Dragging a maximised window restores it."""
        self.manager.maximise(self.files)
        self.manager.handle_event(press(1, 40))
        self.manager.handle_event(MouseEvent("release", "left", 1, 40))
        self.assertTrue(self.files.maximised)
        # Another cell, or that would be a double-click, which restores it.
        self.manager.handle_event(press(1, 42))
        self.manager.handle_event(MouseEvent("drag", "left", 8, 42))
        self.assertFalse(self.files.maximised)
        self.assertEqual(self.files.rect, Rect(8, 42 - 16, 6, 30))
        self.manager.handle_event(MouseEvent("drag", "left", 9, 43))
        self.assertEqual(self.files.rect, Rect(9, 43 - 16, 6, 30))

    def test_resizing_a_maximised_window(self) -> None:
        """Resizing a maximised window."""
        self.files.resizable = True
        self.manager.maximise(self.files)
        grip = self.files.resize_grip_rect
        assert grip is not None
        self.manager.handle_event(press(grip.row, 79))
        self.manager.handle_event(MouseEvent("drag", "left", 15, 60))
        self.assertFalse(self.files.maximised)
        self.assertEqual(self.files.rect, Rect(1, 0, 15, 61))
        self.manager.restore(self.files)  # nothing to go back to now
        self.assertEqual(self.files.rect, Rect(1, 0, 15, 61))

    def test_from_the_keyboard(self) -> None:
        """From the keyboard."""
        self.files.resizable = True
        self.manager.maximise(self.files)
        for key in ("alt+f8", "left", "up", "enter"):
            self.manager.handle_event(key)
        self.assertFalse(self.files.maximised)
        self.assertEqual(self.files.rect, Rect(1, 0, 21, 79))
        self.manager.maximise(self.files)
        for key in ("alt+f7", "right", "down", "enter"):
            self.manager.handle_event(key)
        self.assertFalse(self.files.maximised)
        self.assertEqual(self.files.rect, Rect(2, 1, 21, 79))  # its size before
        self.manager.maximise(self.files)
        for key in ("alt+f7", "right", "escape"):
            self.manager.handle_event(key)
        self.assertTrue(self.files.maximised)
        self.assertEqual(self.files.rect, Rect(1, 0, 22, 80))
        self.manager.restore(self.files)
        self.assertEqual(self.files.rect, Rect(2, 1, 21, 79))

    def test_a_minimised_window_brought_to_the_front(self) -> None:
        """A minimised window brought to the front."""
        self.manager.minimise(self.notes)
        self.manager.send_to_back(self.notes)
        self.assertEqual(self.manager.minimised, (self.notes,))
        self.manager.bring_to_front(self.notes)
        self.assertEqual(self.manager.minimised, ())
        self.assertEqual(self.manager.windows, (self.files, self.notes))
        self.assertIs(self.manager.active_window, self.notes)

    def test_a_window_it_does_not_have(self) -> None:
        """Brought to the front or sent to the back, changes nothing."""
        stranger = Window("Stranger", Rect(0, 0, 4, 10))
        self.manager.bring_to_front(stranger)
        self.manager.send_to_back(stranger)
        self.assertEqual(self.manager.windows, (self.notes, self.files))

    def test_minimise_hides_and_lists_in_system_menu(self) -> None:
        """A minimised window leaves the screen and appears in the ≡ menu."""
        self.manager.minimise(self.files)
        self.assertEqual(self.manager.windows, (self.notes,))
        self.assertEqual(self.manager.minimised, (self.files,))
        self.assertEqual(
            self.system_labels(),
            [
                "&1 Files",
                "-",
                "&Config...",
                "&Prompt",
                "&Help",
                "-",
                "&Shutdown",
            ],
        )
        self.manager.minimise(self.notes)
        self.assertIsNone(self.manager.active_window)
        self.assertEqual(
            self.system_labels(),
            [
                "&1 Files",
                "&2 Notes",
                "-",
                "&Config...",
                "&Prompt",
                "&Help",
                "-",
                "&Shutdown",
            ],
        )
        self.assertEqual(self.manager.bar_menus(), [self.manager.system_menu])

    def test_restore_from_system_menu(self) -> None:
        """Restore from the system menu."""
        self.manager.minimise(self.files)
        self.manager.handle_event("f10")
        self.manager.handle_event("1")
        self.assertEqual(self.manager.minimised, ())
        self.assertIs(self.manager.active_window, self.files)
        self.assertEqual(self.files.rect, Rect(4, 20, 6, 30))
        self.assertEqual(
            self.system_labels(),
            [
                "&Config...",
                "&Prompt",
                "&Help",
                "-",
                "&Shutdown",
            ],
        )

    def test_minimised_while_maximised_comes_back_maximised(self) -> None:
        """Restoring from minimised returns to maximised, fitted to the screen."""
        self.manager.maximise(self.notes)
        self.manager.minimise(self.notes)
        self.manager.handle_resize(60, 20)
        self.manager.restore(self.notes)
        self.assertTrue(self.notes.maximised)
        self.assertEqual(self.notes.rect, Rect(1, 0, 18, 60))
        self.manager.restore(self.notes)  # and from maximised to normal
        self.assertEqual(self.notes.rect, Rect(2, 2, 6, 30))

    def test_tab_skips_minimised_windows(self) -> None:
        """Only windows on screen take part in cycling."""
        self.manager.minimise(self.notes)
        self.manager.handle_event("tab")
        self.assertIs(self.manager.active_window, self.files)

    def test_removing_minimised_window_unlists_it(self) -> None:
        """Closing a minimised window removes it from the ≡ menu too."""
        self.manager.minimise(self.notes)
        self.manager.remove(self.notes)
        self.assertEqual(self.manager.minimised, ())
        self.assertEqual(
            self.system_labels(),
            [
                "&Config...",
                "&Prompt",
                "&Help",
                "-",
                "&Shutdown",
            ],
        )

    def test_application_items_are_kept(self) -> None:
        """Application items are kept."""
        helper = MenuItem("&Help", print)
        self.manager.system_menu.items.insert(0, helper)
        self.manager.minimise(self.files)
        self.assertEqual(
            self.system_labels(),
            [
                "&1 Files",
                "-",
                "&Help",
                "&Config...",
                "&Prompt",
                "&Help",
                "-",
                "&Shutdown",
            ],
        )
        self.manager.restore(self.files)
        self.assertEqual(
            self.system_labels(),
            [
                "&Help",
                "&Config...",
                "&Prompt",
                "&Help",
                "-",
                "&Shutdown",
            ],
        )

    def test_ampersand_in_title_is_not_a_mnemonic(self) -> None:
        """A title with & is listed literally."""
        self.files.title = "Tom & Jerry"
        self.manager.minimise(self.files)
        self.assertEqual(self.system_labels()[0], "&1 Tom && Jerry")

    def test_title_buttons_by_mouse(self) -> None:
        """Click maximise, then restore, then minimise on the active window."""
        maximise_cell = self.files.title_buttons[0][1]
        self.manager.handle_event(press(maximise_cell.row, maximise_cell.column + 1))
        self.assertTrue(self.files.maximised)
        restore_cell = self.files.title_buttons[0][1]
        self.manager.handle_event(press(restore_cell.row, restore_cell.column))
        self.assertFalse(self.files.maximised)
        minimise_cell = self.files.title_buttons[1][1]
        self.manager.handle_event(press(minimise_cell.row, minimise_cell.column + 2))
        self.assertEqual(self.manager.minimised, (self.files,))

    def test_button_area_of_inactive_window_only_raises(self) -> None:
        """Buttons are not drawn on inactive windows, so clicks just raise."""
        self.manager.bring_to_front(self.files)  # notes inactive
        cell = self.notes.title_buttons[1][1]  # its minimise button
        self.manager.handle_event(press(cell.row, cell.column))
        self.assertIs(self.manager.active_window, self.notes)
        self.assertEqual(self.manager.minimised, ())

    def test_keyboard_shortcuts(self) -> None:
        """F5 toggles maximise; minimise works once a key is bound."""
        self.manager.handle_event("f5")
        self.assertTrue(self.files.maximised)
        self.manager.handle_event("f5")
        self.assertFalse(self.files.maximised)
        manager = PresentationManager(
            windows=[self.notes], shortcuts=Shortcuts({"minimise_window": ["f4"]})
        )
        manager.handle_event("f4")
        self.assertEqual(manager.minimised, (self.notes,))

    def test_shortcuts_respect_window_options(self) -> None:
        """F5 does nothing on a window that is not maximisable."""
        fixed = Window("Fixed", Rect(2, 2, 6, 30))
        manager = PresentationManager(windows=[fixed])
        manager.handle_event("f5")
        self.assertFalse(fixed.maximised)


class TitleBarDoubleClickTests(unittest.TestCase):
    """A double-click on the title bar maximises or restores."""

    def setUp(self) -> None:
        self.window = Window("W", Rect(3, 5, 6, 20), maximisable=True)
        self.manager = PresentationManager(windows=[self.window])
        self.manager.handle_resize(40, 20)

    def double_click(self, row: int, column: int) -> None:
        """A double click in a cell.

        :param row: Screen row.
        :param column: Screen column.
        """
        for _ in range(2):
            self.manager.handle_event(press(row, column))
            self.manager.handle_event(MouseEvent("release", "left", row, column))

    def test_maximise_and_restore(self) -> None:
        """Maximise and restore."""
        self.manager.double_click_time = 60.0  # however slow the test runs
        self.double_click(3, 12)
        self.assertTrue(self.window.maximised)
        self.double_click(1, 12)
        self.assertFalse(self.window.maximised)
        self.assertEqual(self.window.rect, Rect(3, 5, 6, 20))

    def test_single_clicks_and_slow_clicks_do_not(self) -> None:
        """One click, or two too far apart, leaves it as it is."""
        self.manager.handle_event(press(3, 12))
        self.manager.handle_event(MouseEvent("release", "left", 3, 12))
        self.manager.double_click_time = 0.0  # every click is a new one
        self.double_click(3, 12)
        self.assertFalse(self.window.maximised)

    def test_not_maximisable(self) -> None:
        """A window that cannot be maximised ignores the double-click."""
        fixed = Window("F", Rect(10, 5, 6, 20))
        self.manager.add(fixed)
        self.manager.double_click_time = 60.0
        self.double_click(10, 12)
        self.assertFalse(fixed.maximised)
        self.assertEqual(fixed.rect, Rect(10, 5, 6, 20))

    def test_double_click_inside_does_not(self) -> None:
        """Only the title bar counts, not the inside of the window."""
        self.manager.double_click_time = 60.0
        self.double_click(5, 12)
        self.assertFalse(self.window.maximised)


GRIP = "\N{BOX DRAWINGS LIGHT HORIZONTAL}\N{BOX DRAWINGS LIGHT UP AND LEFT}"


def grip_cells(canvas: Canvas, row: int, right: int) -> tuple[str, set[object]]:
    """The two grip cells' text and styles.

    :param canvas: The canvas.
    :param row: Grip row.
    :param right: Grip's right column.
    """
    cells = [canvas.cell(row, column) for column in (right - 1, right)]
    return "".join(char for char, _ in cells), {style for _, style in cells}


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


class GripTests(unittest.TestCase):
    """How a resizable window shows that it can be resized."""

    def paint(self, window: Window, active: bool) -> Canvas:
        """Paint one window on a fresh canvas.

        :param window: The window.
        :param active: Whether it is drawn active.
        """
        canvas = Canvas(20, 8)
        window.paint(canvas, active)
        return canvas

    def test_resizable_window_has_highlighted_grip(self) -> None:
        """The active window's corner is the grip, in the grip colours."""
        window = Window("W", Rect(1, 1, 5, 14), resizable=True)
        canvas = self.paint(window, active=True)
        self.assertEqual(grip_cells(canvas, 5, 14), (GRIP, {window.resize_grip_style}))
        self.assertEqual(window.resize_grip_rect, Rect(5, 13, 1, 2))
        self.assertNotEqual(canvas.cell(5, 12)[1], window.resize_grip_style)

    def test_grip_uses_code_page_437_characters(self) -> None:
        """Both grip characters exist in code page 437."""
        self.assertEqual(len(Window.resize_grip), 2)
        Window.resize_grip.encode("cp437")  # raises if either is missing

    def test_inactive_grip_uses_frame_colours(self) -> None:
        """An inactive window keeps the grip shape, in its frame's colours."""
        window = Window("W", Rect(1, 1, 5, 14), resizable=True)
        canvas = self.paint(window, active=False)
        self.assertEqual(
            grip_cells(canvas, 5, 14), (GRIP, {window.inactive_frame_style})
        )

    def test_fixed_window_has_ordinary_corner(self) -> None:
        """Windows are fixed-size unless asked, with a plain corner."""
        window = Window("W", Rect(1, 1, 5, 14))
        self.assertFalse(window.resizable)
        self.assertIsNone(window.resize_grip_rect)
        self.assertEqual(self.paint(window, True).cell(5, 14)[0], DOUBLE.bottom_right)
        self.assertEqual(self.paint(window, False).cell(5, 14)[0], SINGLE.bottom_right)

    def test_resize_keeps_corner_and_minimum(self) -> None:
        """resize() keeps the top-left corner and respects the minimum size."""
        window = Window("W", Rect(2, 3, 5, 14), resizable=True)
        window.resize(30, 9)
        self.assertEqual(window.rect, Rect(2, 3, 9, 30))
        window.resize(1, 1)
        self.assertEqual(window.rect, Rect(2, 3, window.min_height, window.min_width))


class DragGripTests(unittest.TestCase):
    """Resizing with the mouse."""

    def setUp(self) -> None:
        self.back = Window("Back", Rect(1, 0, 6, 20), resizable=True)
        self.front = Window(
            "Front", Rect(3, 22, 5, 14)
        )  # fixed size; clear of the back grip
        self.manager = PresentationManager(windows=[self.back, self.front])
        self.manager.handle_resize(60, 20)

    def send(self, *events: MouseEvent) -> None:
        """Send mouse events.

        :param events: The events.
        """
        for event in events:
            self.manager.handle_event(event)

    def test_drag_grip_resizes(self) -> None:
        """The grip follows the pointer; the top-left corner stays put."""
        self.front.resizable = True
        self.send(press(7, 35))
        self.assertTrue(self.manager.is_resizing)
        self.send(drag(10, 30), drag(12, 40))
        self.assertEqual(self.front.rect, Rect(3, 22, 10, 19))
        self.send(release(12, 40), drag(15, 50))
        self.assertIsNone(self.manager.dragging)
        self.assertEqual(self.front.rect, Rect(3, 22, 10, 19))

    def test_left_grip_cell_resizes_without_a_jump(self) -> None:
        """The left grip cell resizes without a jump."""
        self.front.resizable = True  # grip cells (7, 34) and (7, 35)
        self.send(press(7, 34), drag(7, 34))
        self.assertTrue(self.manager.is_resizing)
        self.assertEqual(self.front.rect, Rect(3, 22, 5, 14))
        self.send(drag(10, 40), release(10, 40))
        self.assertEqual(self.front.rect, Rect(3, 22, 8, 20))

    def test_grip_of_back_window_raises_then_resizes(self) -> None:
        """Grabbing a back window's grip brings it forward first."""
        self.send(press(6, 19), drag(8, 9), release(8, 9))
        self.assertIs(self.manager.active_window, self.back)
        self.assertEqual(self.back.rect, Rect(1, 0, 8, 12))  # held at min width

    def test_shrinking_stops_at_minimum(self) -> None:
        """Dragging the grip past the top-left corner stops at the minimum."""
        self.send(press(6, 19), drag(0, 0))
        self.assertEqual(
            self.back.rect, Rect(1, 0, self.back.min_height, self.back.min_width)
        )

    def test_fixed_window_corner_does_not_resize(self) -> None:
        """A window that is not resizable just comes to the front."""
        self.manager.bring_to_front(self.back)
        self.send(press(7, 35), drag(12, 40), release(12, 40))
        self.assertIs(self.manager.active_window, self.front)
        self.assertEqual(self.front.rect, Rect(3, 22, 5, 14))
        self.assertFalse(self.manager.is_resizing)

    def test_title_bar_still_moves_a_resizable_window(self) -> None:
        """Resizable windows move by their title bar as before."""
        self.send(press(1, 3), drag(5, 8), release(5, 8))
        self.assertEqual(self.back.rect, Rect(5, 5, 6, 20))

    def test_grip_hidden_by_front_window_cannot_be_grabbed(self) -> None:
        """Only the front-most window at the pointer can be resized."""
        self.back.resize(25, 6)  # grip at (6, 24), under the front window
        self.send(press(6, 24), drag(10, 30))
        self.assertIs(self.manager.active_window, self.front)
        self.assertEqual(self.back.rect, Rect(1, 0, 6, 25))

    def test_shadow_follows_new_size(self) -> None:
        """After resizing, the shadow is drawn around the new size."""
        self.send(press(6, 19), drag(9, 29), release(9, 29))
        canvas = Canvas(60, 20)
        self.manager.compose(canvas)
        self.assertEqual(
            grip_cells(canvas, 9, 29), (GRIP, {self.back.resize_grip_style})
        )
        self.assertEqual(canvas.cell(10, 5)[1], self.back.shadow_style)
        self.assertEqual(canvas.cell(5, 31)[1], self.back.shadow_style)

    def test_resize_through_main_loop(self) -> None:
        """SGR mouse reports resize a window through the main loop."""
        window = Window("W", Rect(1, 0, 4, 12), resizable=True)
        manager = PresentationManager(windows=[window])
        # Grip at 0-based (4, 11) is 1-based column 12, row 5.
        terminal = FakeTerminal(
            ["\x1b[<0;12;5M", "\x1b[<32;16;7M\x1b[<0;16;7m", "\x11", "\r"],
            sizes=[(40, 12)],
        )
        manager.run(cast(Terminal, terminal))
        self.assertEqual(window.rect, Rect(1, 0, 6, 16))


class KeyboardAdjustTests(unittest.TestCase):
    """Alt+F7 to move, Alt+F8 to resize, arrows, Tab, Enter and Escape."""

    def setUp(self) -> None:
        self.back = Window("Back", Rect(10, 30, 5, 20))
        self.window = Window("W", Rect(5, 10, 6, 20), resizable=True)
        self.manager = PresentationManager(windows=[self.back, self.window])
        self.manager.handle_resize(80, 24)

    def keys(self, *keys: str) -> None:
        """Send keys through the manager.

        :param keys: The keys.
        """
        for key in keys:
            self.manager.handle_event(key)

    def test_move_with_arrows_and_keep(self) -> None:
        """Alt+F7, arrows move a cell at a time, Enter keeps the result."""
        self.keys("alt+f7")
        self.assertIs(self.manager.adjusting, self.window)
        self.assertTrue(self.window.adjusting)
        self.keys("right", "right", "down", "left", "up", "up")
        self.assertEqual(self.window.rect, Rect(4, 11, 6, 20))
        self.keys("enter")
        self.assertIsNone(self.manager.adjusting)
        self.assertFalse(self.window.adjusting)
        self.assertEqual(self.window.rect, Rect(4, 11, 6, 20))

    def test_escape_puts_it_back(self) -> None:
        """Escape cancels, after moving and resizing both."""
        self.keys("alt+f7", "down", "tab", "right", "down", "escape")
        self.assertEqual(self.window.rect, Rect(5, 10, 6, 20))
        self.assertIsNone(self.manager.adjusting)

    def test_resize_and_switch(self) -> None:
        """Resize and switch modes."""
        self.keys("alt+f8", "right", "down", "down")
        self.assertEqual(self.window.rect, Rect(5, 10, 8, 21))
        self.keys("tab", "left")
        self.assertEqual(self.window.rect, Rect(5, 9, 8, 21))
        self.keys("tab", *["left"] * 30, "enter")
        self.assertEqual(self.window.rect.width, self.window.min_width)

    def test_it_cannot_be_moved_off_screen(self) -> None:
        """It cannot be moved off screen."""
        self.keys("alt+f7", *["left"] * 200)
        self.assertEqual(self.window.rect.column, 4 - 20)
        self.keys(*["right"] * 300)
        self.assertEqual(self.window.rect.column, 80 - 4)
        self.keys(*["down"] * 100)
        self.assertEqual(self.window.rect.row, 22)  # just above the status bar
        self.keys(*["up"] * 100, "enter")
        self.assertEqual(self.window.rect.row, 1)  # just below the menu bar

    def test_resizing_cannot_lose_it_either(self) -> None:
        """Resizing cannot lose it."""
        self.window.move_to(5, -14)  # six columns showing
        self.keys("alt+f8", *["left"] * 30, "enter")
        rect = self.window.rect
        self.assertEqual(rect.width, self.window.min_width)
        self.assertGreaterEqual(rect.column + rect.width, min(4, rect.width))

    def test_a_window_put_off_screen_is_brought_back(self) -> None:
        """A window put off screen is brought back."""
        lost = Window("Lost", Rect(40, 500, 6, 20))
        self.manager.add(lost)
        self.assertEqual((lost.rect.row, lost.rect.column), (22, 76))
        early = PresentationManager()  # before the screen size is known
        wide = Window("Wide", Rect(2, 100, 6, 20))
        early.add(wide)
        early.handle_resize(132, 40)
        self.assertEqual(wide.rect.column, 100)  # left where it was put

    def test_ctrl_f5_moves_too(self) -> None:
        """Ctrl+F5 is a second key for moving."""
        self.keys("ctrl+f5", "down", "enter")
        self.assertEqual(self.window.rect.row, 6)

    def test_not_resizable(self) -> None:
        """Not resizable."""
        self.manager.bring_to_front(self.back)
        self.keys("alt+f8")
        self.assertIsNone(self.manager.adjusting)
        self.keys("alt+f7", "tab", "right", "enter")
        self.assertEqual(self.back.rect, Rect(10, 31, 5, 20))

    def test_title_bar_stays_between_the_bars(self) -> None:
        """The title bar stays between the bars."""
        self.keys("alt+f7", *["up"] * 10)
        self.assertEqual(self.window.rect.row, 1)
        self.keys(*["down"] * 40)
        self.assertEqual(self.window.rect.row, 22)

    def test_maximised_window_is_restored_first(self) -> None:
        """Moving a maximised window restores it, then moves it."""
        self.manager.maximise(self.window)
        self.keys("alt+f7", "right", "enter")
        self.assertFalse(self.window.maximised)
        self.assertEqual(self.window.rect, Rect(5, 11, 6, 20))

    def test_keys_go_to_the_mode_not_the_window(self) -> None:
        """Keys go to the mode, not the window."""
        box = self.window.add(TextBox(0, 0, 10, text="abc"))
        self.keys("alt+f7", "left", "f10", "x")
        self.manager.handle_event(PasteEvent("pasted"))
        self.assertEqual((box.text, box.cursor), ("abc", 3))
        self.assertFalse(self.manager.menu_bar.is_open)
        self.keys("enter")

    def test_mouse_press_finishes(self) -> None:
        """A click keeps the window where it is and is then handled."""
        self.keys("alt+f7", "right")
        self.manager.handle_event(MouseEvent("press", "left", 11, 45))  # Back
        self.assertIsNone(self.manager.adjusting)
        self.assertIs(self.manager.active_window, self.back)
        self.assertEqual(self.window.rect.column, 11)

    def test_status_bar_explains_the_keys(self) -> None:
        """The status bar says what the keys do."""
        self.keys("alt+f7")
        self.assertEqual(
            self.manager.status(),
            "Moving: arrows move, Tab to resize, Enter to finish, Esc to cancel",
        )
        self.keys("tab")
        self.assertTrue(self.manager.status().startswith("Resizing: arrows resize"))

    def test_frame_shows_the_mode(self) -> None:
        """The frame is drawn in its own colours while adjusting."""
        self.keys("alt+f7")
        canvas = Canvas(80, 24)
        self.manager.compose(canvas)
        corner = canvas.cell(self.window.rect.row, self.window.rect.column)
        self.assertEqual(corner[1], self.window.adjusting_frame_style)

    def corner_style(self) -> object:
        """The style the window's top-left corner is drawn in."""
        canvas = Canvas(80, 24)
        self.manager.compose(canvas)
        return canvas.cell(self.window.rect.row, self.window.rect.column)[1]

    def test_mouse_move_shows_the_same_frame(self) -> None:
        """A mouse move shows the same frame."""
        title = (self.window.rect.row, self.window.rect.column + 8)
        self.manager.handle_event(MouseEvent("press", "left", *title))
        self.assertEqual(self.corner_style(), self.window.adjusting_frame_style)
        self.manager.handle_event(MouseEvent("drag", "left", title[0] + 2, title[1]))
        self.assertEqual(self.corner_style(), self.window.adjusting_frame_style)
        self.manager.handle_event(MouseEvent("release", "left", title[0] + 2, title[1]))
        self.assertEqual(self.corner_style(), self.window.frame_style)
        self.assertFalse(self.window.adjusting)

    def test_single_lines_while_moving(self) -> None:
        """Single lines while moving."""
        canvas = Canvas(80, 24)
        corner = (self.window.rect.row, self.window.rect.column)
        self.manager.compose(canvas)
        self.assertEqual(canvas.cell(*corner)[0], DOUBLE.top_left)
        self.keys("alt+f7")
        self.manager.compose(canvas)
        self.assertEqual(canvas.cell(*corner)[0], SINGLE.top_left)
        self.keys("enter")
        title = (self.window.rect.row, self.window.rect.column + 8)
        self.manager.handle_event(MouseEvent("press", "left", *title))
        self.manager.compose(canvas)
        self.assertEqual(canvas.cell(*corner)[0], SINGLE.top_left)
        self.manager.handle_event(MouseEvent("release", "left", *title))
        self.manager.compose(canvas)
        self.assertEqual(canvas.cell(*corner)[0], DOUBLE.top_left)

    def test_dialog_keeps_its_background(self) -> None:
        """A dialog keeps its background."""
        dialog = Dialog("Q", 30, 8)
        dialog.move_to(5, 5)
        manager = PresentationManager(windows=[dialog])
        manager.handle_resize(80, 24)
        manager.handle_event(MouseEvent("press", "left", 5, 12))
        canvas = Canvas(80, 24)
        manager.compose(canvas)
        style = canvas.cell(5, 5)[1]
        self.assertEqual(style, Dialog.adjusting_frame_style)
        self.assertEqual(style.background, Dialog.frame_style.background)
        self.assertNotEqual(style.background, Window.adjusting_frame_style.background)

    def test_mouse_resize_shows_it_too(self) -> None:
        """Dragging the resize grip shows it as well."""
        rect = self.window.rect
        grip = (rect.bottom - 1, rect.right - 1)
        self.manager.handle_event(MouseEvent("press", "left", *grip))
        self.assertTrue(self.window.adjusting)
        self.manager.handle_event(MouseEvent("release", "left", *grip))
        self.assertFalse(self.window.adjusting)

    def test_minimised_mid_drag(self) -> None:
        """A window minimised while dragged keeps no moving frame."""
        title = (self.window.rect.row, self.window.rect.column + 8)
        self.manager.handle_event(MouseEvent("press", "left", *title))
        self.manager.minimise(self.window)
        self.assertFalse(self.window.adjusting)

    def test_closing_or_minimising_ends_it(self) -> None:
        """A window that goes away stops being adjusted."""
        self.manager.start_moving(self.window)
        self.manager.minimise(self.window)
        self.assertIsNone(self.manager.adjusting)
        self.manager.restore(self.window)
        self.manager.start_resizing()
        self.manager.remove(self.window)
        self.assertIsNone(self.manager.adjusting)
        self.assertFalse(self.window.adjusting)

    def test_remapped_keys(self) -> None:
        """Every key of the mode can be remapped."""
        shortcuts = Shortcuts(
            {"move_window": ["ctrl+w"], "adjust_right": ["l"], "adjust_accept": ["q"]}
        )
        manager = PresentationManager(windows=[self.window], shortcuts=shortcuts)
        manager.handle_resize(80, 24)
        for key in ("ctrl+w", "l", "right", "q"):
            manager.handle_event(key)
        self.assertEqual(self.window.rect.column, 11)
        self.assertIsNone(manager.adjusting)

    def test_needs_a_way_out(self) -> None:
        """Shortcuts with no key to accept or cancel are refused."""
        with self.assertRaises(ShortcutsError):
            Shortcuts({"adjust_accept": [], "adjust_cancel": []})


if __name__ == "__main__":
    unittest.main()
