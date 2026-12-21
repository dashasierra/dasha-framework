"""Tests for text areas: many lines of text to edit, word wrap, line numbers and big
files."""

import random
import time
import unittest

from dasha.canvas import Canvas, Rect
from dasha.clipboard import Clipboard, ClipboardItem
from dasha.events import MouseEvent
from dasha.manager import PresentationManager
from dasha.shortcuts import Shortcuts
from dasha.theme import DARK_THEME, DEFAULT_THEME, MONOCHROME_THEME
from dasha.widgets import TextArea, TextBox
from dasha.widgets.textarea import NUMBERS_BAR
from dasha.window import Window


def keys(area: TextArea, *names: str, shortcuts: Shortcuts | None = None) -> list[bool]:
    """Offer keys to a text area.

    :param area: The text area.
    :param names: The keys.
    :param shortcuts: Key bindings, or ``None`` for the defaults.
    """
    shortcuts = shortcuts if shortcuts is not None else Shortcuts()
    return [area.handle_key(name, shortcuts) for name in names]


def press(area: TextArea, row: int, column: int, **options: object) -> None:
    """A left press in the window's interior.

    :param area: The text area.
    :param row: Content row.
    :param column: Content column.
    :param options: Mouse event options.
    """
    event = MouseEvent("press", "left", row, column, **options)  # type: ignore[arg-type]
    area.handle_mouse(event, row, column)


def editor(text: str = "", width: int = 20, height: int = 6) -> tuple[Window, TextArea]:
    """A window holding just a text area.

    :param text: The text.
    :param width: Interior width.
    :param height: Interior height.
    """
    window = Window("E", Rect(1, 0, height + 2, width + 2), resizable=True)
    area = window.add(TextArea(0, 0, text=text))
    area.clipboard = Clipboard()
    return window, area


class EditingTests(unittest.TestCase):
    """Typing, new lines and deleting."""

    def test_text_is_cleaned(self) -> None:
        """Text is cleaned."""
        area = TextArea(0, 0, text="a\r\nb\tc\rd\x07e\x1b[2J\udcff")
        self.assertEqual(area.lines, ["a", "b\tc", "d\x07e\x1b[2J"])
        self.assertEqual(area.value, "a\nb\tc\nd\x07e\x1b[2J")

    def test_typing_and_enter(self) -> None:
        """Characters go in at the cursor; Enter splits the line."""
        area = TextArea(0, 0, text="hel")
        keys(area, "end", "l", "o", "home", "right", "right", "enter")
        self.assertEqual(area.lines, ["he", "llo"])
        self.assertEqual(area.cursor, (1, 0))

    def test_backspace_and_delete_join_lines(self) -> None:
        """Backspace and Delete join lines."""
        area = TextArea(0, 0, text="one\ntwo\nthree")
        area.cursor = (1, 0)
        keys(area, "backspace")
        self.assertEqual((area.lines, area.cursor), (["onetwo", "three"], (0, 3)))
        keys(area, "end", "delete")
        self.assertEqual(area.lines, ["onetwothree"])
        keys(area, "home", "backspace", "end", "delete")  # nothing to join
        self.assertEqual(area.lines, ["onetwothree"])

    def test_delete_line(self) -> None:
        """Ctrl+Y deletes the line the cursor is on, the last one too."""
        area = TextArea(0, 0, text="one\ntwo\nthree")
        area.cursor = (1, 1)
        keys(area, "ctrl+y")
        self.assertEqual(area.lines, ["one", "three"])
        keys(area, "down", "ctrl+y")
        self.assertEqual(area.lines, ["one"])
        keys(area, "ctrl+y")
        self.assertEqual(area.lines, [""])

    def test_on_change(self) -> None:
        """on_change hears about edits, not moves."""
        changes: list[str] = []
        area = TextArea(0, 0, text="ab", on_change=lambda a: changes.append(a.text))
        keys(area, "end", "c", "left", "backspace")
        self.assertEqual(changes, ["abc", "ac"])


class MovingTests(unittest.TestCase):
    """The cursor keys."""

    def setUp(self) -> None:
        self.area = TextArea(0, 0, text="a long line\nshort\nanother long line")

    def test_left_and_right_wrap(self) -> None:
        """Left and Right wrap."""
        self.area.cursor = (1, 0)
        keys(self.area, "left")
        self.assertEqual(self.area.cursor, (0, 11))
        keys(self.area, "right")
        self.assertEqual(self.area.cursor, (1, 0))

    def test_up_and_down_remember_the_column(self) -> None:
        """Through a short line, the cursor comes back to its column."""
        self.area.cursor = (0, 9)
        keys(self.area, "down")
        self.assertEqual(self.area.cursor, (1, 5))
        keys(self.area, "down")
        self.assertEqual(self.area.cursor, (2, 9))
        keys(self.area, "down", "up", "up", "up", "up")
        self.assertEqual(self.area.cursor, (0, 9))

    def test_ends(self) -> None:
        """Home and End for the line; Ctrl+Home and Ctrl+End for the text."""
        self.area.cursor = (1, 2)
        keys(self.area, "end")
        self.assertEqual(self.area.cursor, (1, 5))
        keys(self.area, "ctrl+end")
        self.assertEqual(self.area.cursor, (2, 17))
        keys(self.area, "ctrl+home")
        self.assertEqual(self.area.cursor, (0, 0))

    def test_page_keys(self) -> None:
        """PgDn and PgUp move by what the window shows, less one."""
        window, area = editor("\n".join(str(n) for n in range(30)), height=6)
        del window
        keys(area, "pagedown")
        self.assertEqual(area.cursor, (5, 0))
        keys(area, "pagedown", "pageup")
        self.assertEqual(area.cursor, (5, 0))


class SelectionTests(unittest.TestCase):
    """Selecting, and what typing and pasting do to a selection."""

    def setUp(self) -> None:
        self.window, self.area = editor("first line\nsecond line\nthird")

    def test_shift_keys_select_across_lines(self) -> None:
        """Shift with the arrows selects, over line breaks too."""
        self.area.cursor = (0, 6)
        keys(self.area, "shift+down", "shift+right")
        self.assertEqual(self.area.selection, ((0, 6), (1, 7)))
        self.assertEqual(self.area.selected_text, "line\nsecond ")

    def test_typing_replaces_the_selection(self) -> None:
        """Typing replaces the selection."""
        self.area.select((0, 6), (1, 6))
        keys(self.area, "a")
        self.assertEqual(self.area.lines, ["first a line", "third"])
        self.assertIsNone(self.area.selection)

    def test_ctrl_a_selects_everything(self) -> None:
        """Ctrl+A selects all the text, and typing replaces it."""
        keys(self.area, "ctrl+a")
        self.assertEqual(self.area.selected_text, "first line\nsecond line\nthird")
        keys(self.area, "x")
        self.assertEqual(self.area.lines, ["x"])

    def test_cut_copy_paste(self) -> None:
        """Cut, copy and paste."""
        self.area.select((0, 0), (1, 6))
        keys(self.area, "ctrl+c")
        self.assertEqual(self.area.clipboard.text, "first line\nsecond")
        keys(self.area, "ctrl+x")
        self.assertEqual(self.area.lines, [" line", "third"])
        self.area.select((1, 0), (1, 5))
        keys(self.area, "ctrl+v")
        self.assertEqual(self.area.lines, [" line", "first line", "second"])
        self.area.clipboard.copy(ClipboardItem("text/uri-list", ["file:///x"]))
        keys(self.area, "ctrl+v")
        self.assertEqual(self.area.lines, [" line", "first line", "second"])

    def test_terminal_paste(self) -> None:
        """Text pasted through the terminal replaces the selection too."""
        self.area.select_line(2)
        self.area.handle_paste("one\ntwo")
        self.assertEqual(self.area.lines, ["first line", "second line", "one", "two"])

    def test_double_click_selects_the_line(self) -> None:
        """A double-click selects the whole line it lands on."""
        press(self.area, 1, 3)
        press(self.area, 1, 3, clicks=2)
        self.assertEqual(self.area.selected_text, "second line")
        keys(self.area, "a")
        self.assertEqual(self.area.lines, ["first line", "a", "third"])

    def test_click_drag_and_shift_click(self) -> None:
        """Click, drag and Shift+click."""
        press(self.area, 2, 15)
        self.assertEqual(self.area.cursor, (2, 5))
        press(self.area, 0, 2)
        self.area.handle_mouse(MouseEvent("drag", "left", 1, 4), 1, 4)
        self.assertEqual(self.area.selected_text, "rst line\nseco")
        press(self.area, 0, 0)
        press(self.area, 0, 5, shift=True)
        self.assertEqual(self.area.selected_text, "first")

    def test_selection_is_drawn(self) -> None:
        """The selection is drawn."""
        self.area.select((0, 6), (1, 2))
        canvas = Canvas(30, 10)
        self.window.paint(canvas, active=True)
        top, left = 2, 1  # the window's interior on screen
        styles = [canvas.cell(top, left + column)[1] for column in (5, 6, 10)]
        selected = self.area.selected_style
        self.assertEqual(styles, [self.area.style, selected, selected])
        self.assertEqual(canvas.cell(top + 1, left + 1)[1], selected)
        self.assertEqual(canvas.cell(top + 1, left + 2)[1], self.area.style)
        self.assertEqual(canvas.cursor, (top + 1, left + 2))


class WindowTests(unittest.TestCase):
    """Filling the window, and its scroll bars."""

    def test_fills_the_window(self) -> None:
        """Fills the window."""
        window, area = editor("hi", width=20, height=6)
        self.assertEqual((area.rect.width, area.rect.height), (20, 6))
        self.assertEqual(window.scroll_bars, (None, None))
        window.resize(40, 12)
        self.assertEqual((area.rect.width, area.rect.height), (38, 10))

    def test_bigger_text_brings_the_window_scroll_bars(self) -> None:
        """Bigger text brings scroll bars."""
        window, area = editor("x" * 30 + "\n" * 10, width=20, height=6)
        vertical, horizontal = window.scroll_bars
        self.assertIsNotNone(vertical)
        self.assertIsNotNone(horizontal)
        keys(area, "ctrl+a", "backspace")
        self.assertEqual(window.scroll_bars, (None, None))

    def test_window_scrolls_to_the_cursor(self) -> None:
        """The window scrolls to the cursor."""
        window, area = editor("\n".join(f"line {n} {'y' * 30}" for n in range(20)))
        keys(area, "ctrl+end")
        self.assertEqual(window.scroll_row, 14)  # 20 lines, 6 showing
        self.assertGreater(window.scroll_column, 0)
        keys(area, "home")
        self.assertEqual(window.scroll_column, 0)
        keys(area, "ctrl+home")
        self.assertEqual((window.scroll_row, window.scroll_column), (0, 0))

    def test_maximise(self) -> None:
        """Maximised, the text area fills the bigger window."""
        window, area = editor("hi")
        manager = PresentationManager(windows=[window])
        manager.handle_resize(80, 24)
        manager.maximise(window)
        self.assertEqual((area.rect.width, area.rect.height), (78, 20))

    def test_keys_left_for_the_window(self) -> None:
        """Keys left for the window."""
        area = TextArea(0, 0)
        passed = keys(area, "ctrl+tab", "shift+ctrl+tab", "shift+tab", "escape")
        self.assertEqual(passed, [False] * 4)
        self.assertEqual(keys(area, "tab", "enter"), [True, True])
        self.assertEqual(area.lines, ["\t", ""])

    def test_remapped_keys(self) -> None:
        """The text area's keys are shortcuts like any other."""
        area = TextArea(0, 0, text="a\nb")
        shortcuts = Shortcuts({"area_down": ["ctrl+n"], "area_newline": ["ctrl+j"]})
        keys(area, "ctrl+n", "ctrl+j", shortcuts=shortcuts)
        self.assertEqual(area.lines, ["a", "", "b"])


class WheelThenClickTests(unittest.TestCase):
    """Clicking after scrolling with the wheel."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(80, 24)
        self.window = Window("Long", Rect(2, 2, 15, 60), closable=True)
        text = "\n".join(f"line {number}" for number in range(100))
        self.area = self.window.add(TextArea(0, 0, text=text))
        self.manager.add(self.window)
        for _ in range(5):
            self.manager.handle_event(MouseEvent("scroll", "down", 8, 20))
        self.scrolled = self.window.scroll_row

    def mouse(self, action: str, row: int, column: int) -> None:
        """A left button event.

        :param action: Mouse action.
        :param row: Screen row.
        :param column: Screen column.
        """
        self.manager.handle_event(MouseEvent(action, "left", row, column))

    def test_the_click_lands_where_it_was_made(self) -> None:
        """The cursor goes to the line under the pointer; nothing scrolls."""
        self.assertGreater(self.scrolled, 0)
        self.mouse("press", 8, 6)
        self.mouse("release", 8, 6)
        line = self.scrolled + 8 - self.window.interior.row
        self.assertEqual(self.area.cursor, (line, 3))
        self.assertEqual(self.window.scroll_row, self.scrolled)
        self.assertIsNone(self.area.selection)

    def test_a_shaky_click_selects_nothing(self) -> None:
        """A shaky click selects nothing."""
        self.mouse("press", 8, 6)
        self.mouse("drag", 8, 6)
        self.mouse("release", 8, 6)
        self.assertIsNone(self.area.selection)
        self.assertEqual(self.window.scroll_row, self.scrolled)

    def test_tab_into_it_keeps_the_view(self) -> None:
        """Tabbing in keeps the view."""
        other = Window("Two", Rect(2, 2, 15, 60))
        area = other.add(TextArea(0, 0, text="\n".join("x" * 100)))
        box = other.add(TextBox(0, 0, 5))
        other.focus(box)
        other.scroll_to(20, 0)
        other.focus(area)
        self.assertEqual(other.scroll_row, 20)


FOX = "The quick brown fox jumps over the lazy dog"


def wrapping_editor(
    text: str, width: int = 12, wrap: bool = True
) -> tuple[Window, TextArea]:
    """A window holding a text area.

    :param text: The text.
    :param width: Interior width.
    :param wrap: Whether lines wrap.
    """
    window = Window("W", Rect(0, 0, 8, width + 2), resizable=True)
    area = window.add(TextArea(0, 0, text=text, word_wrap=wrap))
    return window, area


def wrapped_rows(window: Window) -> list[str]:
    """The text area's rows as shown.

    :param window: The window.
    """
    canvas = Canvas(window.rect.width, window.rect.height)
    window.paint(canvas, True)
    interior = window.interior
    return [
        canvas.text(row)[interior.column : interior.right].rstrip()
        for row in range(interior.row, interior.bottom)
    ]


class _Keys(unittest.TestCase):
    """Pressing keys in a text area."""

    def setUp(self) -> None:
        self.keys = Shortcuts()

    def key(self, area: TextArea, *names: str) -> None:
        """Press keys in the text area.

        :param area: The text area.
        :param names: The keys.
        """
        for name in names:
            area.handle_key(name, self.keys)


class WrapTests(_Keys):
    """How lines are broken into rows."""

    def test_off_by_default(self) -> None:
        """Off by default."""
        window = Window("W", Rect(0, 0, 8, 14))
        area = window.add(TextArea(0, 0, text=FOX))
        self.assertFalse(area.word_wrap)
        self.assertEqual(area.rect.width, len(FOX) + 1)
        self.assertEqual(wrapped_rows(window)[:2], [FOX[:12], ""])

    def test_breaks_after_spaces(self) -> None:
        """Breaks after spaces."""
        window, area = wrapping_editor(FOX)
        self.assertEqual(
            wrapped_rows(window),
            ["The quick", "brown fox", "jumps over", "the lazy", "dog", ""],
        )
        self.assertEqual(area.rect.width, 12)
        self.assertEqual(area.lines, [FOX])  # the text is as it was

    def test_long_word_broken_within(self) -> None:
        """A word longer than a row is broken where the row ends."""
        window, _ = wrapping_editor("a supercalifragilistic word")
        self.assertEqual(
            wrapped_rows(window)[:4], ["a", "supercalifr", "agilistic", "word"]
        )

    def test_tabs_measured(self) -> None:
        """A tab takes the columns it is drawn as."""
        window, _ = wrapping_editor("\tone two three")
        self.assertEqual(wrapped_rows(window)[:2], ["    one two", "three"])

    def test_typing_wraps_again(self) -> None:
        """Typing wraps again."""
        window, area = wrapping_editor("one two")
        self.assertEqual(area.rect.height, 6)
        area.cursor = (0, 7)
        for char in " three four five six seven eight nine":
            self.key(area, char)
        self.assertEqual(
            wrapped_rows(window),
            ["one two", "three four", "five six", "seven eight", "nine", ""],
        )
        self.key(area, "enter", *"ten eleven twelve")
        self.assertEqual(area.rect.height, 7)
        self.assertEqual(area.cursor, (1, 17))
        self.assertEqual(window.scroll_row, 1)  # the cursor's row in view
        area.text = "short"
        self.assertEqual(area.rect.height, 6)

    def test_resizing_wraps_again(self) -> None:
        """A wider window takes more on each row."""
        window, area = wrapping_editor(FOX)
        window.resize(22, 8)
        self.assertEqual(area.rect.width, 20)
        self.assertEqual(
            wrapped_rows(window)[:3],
            ["The quick brown fox", "jumps over the lazy", "dog"],
        )

    def test_turned_on_and_off(self) -> None:
        """Turning word wrap off lets the line run on again."""
        window, area = wrapping_editor(FOX, wrap=False)
        area.word_wrap = True
        self.assertEqual(wrapped_rows(window)[1], "brown fox")
        area.word_wrap = False
        self.assertEqual(area.rect.width, len(FOX) + 1)
        self.assertEqual(wrapped_rows(window)[1], "")


class CursorTests(_Keys):
    """Moving about wrapped lines."""

    def test_cursor_on_its_row(self) -> None:
        """The cursor on its row."""
        window, area = wrapping_editor(FOX)
        area.cursor = (0, 12)  # in "brown"
        canvas = Canvas(14, 8)
        window.paint(canvas, True)
        self.assertEqual(canvas.cursor, (2, 3))
        area.cursor = (0, 10)  # just after "quick ": the next row
        window.paint(canvas, True)
        self.assertEqual(canvas.cursor, (2, 1))

    def test_up_and_down_go_by_rows(self) -> None:
        """Up and Down go by rows."""
        _, area = wrapping_editor(FOX)
        area.cursor = (0, 7)  # "The qui|ck"
        self.key(area, "down")
        self.assertEqual(area.cursor, (0, 17))  # "brown f|ox"
        self.key(area, "down", "down")
        self.assertEqual(area.cursor, (0, 38))  # "the laz|y dog"
        self.key(area, "up")
        self.assertEqual(area.cursor, (0, 27))  # "jumps o|ver"
        area.cursor = (0, 30)  # "jumps over| ", before the space ending its row
        self.key(area, "up")
        self.assertEqual(area.cursor, (0, 19))  # "brown fox| ": that row is shorter

    def test_down_onto_the_next_line(self) -> None:
        """From a line's last row, Down goes to the next line's first."""
        _, area = wrapping_editor(FOX + "\nend")
        area.cursor = (0, 41)  # "d|og"
        self.key(area, "down")
        self.assertEqual(area.cursor, (1, 1))
        self.key(area, "up")
        self.assertEqual(area.cursor, (0, 41))

    def test_home_and_end_take_the_line(self) -> None:
        """Home and End take the line."""
        _, area = wrapping_editor(FOX)
        area.cursor = (0, 17)
        self.key(area, "end")
        self.assertEqual(area.cursor, (0, len(FOX)))
        self.key(area, "home")
        self.assertEqual(area.cursor, (0, 0))

    def test_click_on_a_row(self) -> None:
        """A click on a row."""
        window, area = wrapping_editor(FOX)
        window.handle_mouse(MouseEvent("press", "left", 3, 3))
        self.assertEqual(area.cursor, (0, 22))  # "ju|mps"
        window.handle_mouse(MouseEvent("press", "left", 5, 12))
        self.assertEqual(area.cursor, (0, len(FOX)))

    def test_selection_across_rows(self) -> None:
        """Selection across rows."""
        window, area = wrapping_editor(FOX)
        area.select((0, 12), (0, 22))  # "own fox ju"
        canvas = Canvas(14, 8)
        window.paint(canvas, True)
        selected = [
            (row, column)
            for row in range(1, 7)
            for column in range(1, 13)
            if canvas.cell(row, column)[1] == TextArea.selected_style
        ]
        self.assertEqual(selected[0], (2, 3))
        self.assertIn((2, 10), selected)  # the space at the row's end
        self.assertEqual(selected[-1], (3, 2))
        self.assertNotIn((2, 11), selected)


class LargeWrappedTextTests(unittest.TestCase):
    """Word wrap on a big text keeps typing quick."""

    def test_typing_is_quick(self) -> None:
        """Typing is quick."""
        line = "The quick brown fox jumps over the lazy dog, now and again.\t1234"
        window = Window("Big", Rect(0, 0, 25, 42), resizable=True)
        area = window.add(
            TextArea(0, 0, text="\n".join([line] * 100_000), word_wrap=True)
        )
        canvas = Canvas(42, 25)
        shortcuts = Shortcuts()
        area.cursor = (50_000, 10)
        start = time.perf_counter()
        for char in "typing ":
            area.handle_key(char, shortcuts)
        window.paint(canvas, True)
        self.assertLess(time.perf_counter() - start, 0.25)
        self.assertEqual(area.cursor, (50_000, 17))


TEXT = "The quick brown fox jumps over the lazy dog\nshort\n\nlast"


def numbered_editor(
    text: str = TEXT, word_wrap: bool = False
) -> tuple[Window, TextArea]:
    """A window with a numbered text area.

    :param text: The text.
    :param word_wrap: Whether lines wrap.
    """
    window = Window("W", Rect(0, 0, 8, 26), resizable=True)
    area = window.add(TextArea(0, 0, text=text, line_numbers=True, word_wrap=word_wrap))
    return window, area


def painted(window: Window) -> Canvas:
    """The window, painted.

    :param window: The window.
    """
    canvas = Canvas(window.rect.width, window.rect.height)
    window.paint(canvas, True)
    return canvas


def numbered_rows(window: Window) -> list[str]:
    """The interior's rows, trimmed.

    :param window: The window.
    """
    canvas = painted(window)
    interior = window.interior
    return [
        canvas.text(row)[interior.column : interior.right].rstrip()
        for row in range(interior.row, interior.bottom)
    ]


class NumbersTests(unittest.TestCase):
    """The column of numbers."""

    def test_off_by_default(self) -> None:
        """A text area has no numbers unless asked."""
        window = Window("W", Rect(0, 0, 8, 24))
        area = window.add(TextArea(0, 0, text=TEXT))
        self.assertFalse(area.line_numbers)
        self.assertEqual(area.numbers_width, 0)
        self.assertEqual(numbered_rows(window)[0], "The quick brown fox ju")

    def test_numbers_right_aligned_before_a_bar(self) -> None:
        """Numbers are right-aligned before a bar."""
        window, _ = numbered_editor()
        edge = NUMBERS_BAR
        self.assertEqual(
            numbered_rows(window),
            [
                f"  1{edge}The quick brown fox",
                f"  2{edge}short",
                f"  3{edge}",
                f"  4{edge}last",
                f"   {edge}",
                f"   {edge}",
            ],
        )

    def test_wider_from_line_1000(self) -> None:
        """999 lines fit three digits; the thousandth makes it four."""
        _, area = numbered_editor("\n".join("x" * 999))
        self.assertEqual(area.numbers_width, 4)
        area.insert("\n")
        self.assertEqual(len(area.lines), 1000)
        self.assertEqual(area.numbers_width, 5)
        area.handle_key("backspace", Shortcuts())
        self.assertEqual(area.numbers_width, 4)

    def test_wrapped_line_numbered_on_its_first_row(self) -> None:
        """A wrapped line is numbered once."""
        window, area = numbered_editor(word_wrap=True)
        edge = NUMBERS_BAR
        self.assertEqual(
            numbered_rows(window)[:5],
            [
                f"  1{edge}The quick brown fox",
                f"   {edge}jumps over the lazy",
                f"   {edge}dog",
                f"  2{edge}short",
                f"  3{edge}",
            ],
        )
        self.assertEqual(area.rect.width, 24)

    def test_widening_wraps_again(self) -> None:
        """Widening the numbers rewraps."""
        _, area = numbered_editor("word " * 4 + "\n" * 998, word_wrap=True)
        self.assertEqual(area.lines[0], "word " * 4)
        self.assertEqual(area.rect.width, 24)
        self.assertEqual(area.numbers_width, 4)  # 999 lines
        area.cursor = (998, 0)
        area.insert("\n")
        self.assertEqual(area.numbers_width, 5)

    def test_cursor_after_the_numbers(self) -> None:
        """The cursor shows in the text, past the numbers."""
        window, area = numbered_editor()
        area.cursor = (1, 2)
        self.assertEqual(painted(window).cursor, (2, 1 + 4 + 2))

    def test_numbers_stay_as_the_window_scrolls_sideways(self) -> None:
        """Numbers stay while scrolling sideways."""
        window, area = numbered_editor()
        area.handle_key("end", Shortcuts())
        self.assertGreater(window.scroll_column, 0)
        first = numbered_rows(window)[0]
        self.assertTrue(first.startswith(f"  1{NUMBERS_BAR}"))
        self.assertTrue(first.endswith("lazy dog"))
        canvas = painted(window)
        assert canvas.cursor is not None
        self.assertEqual(canvas.cursor[0], 1)
        self.assertGreater(canvas.cursor[1], 4)

    def test_clicks(self) -> None:
        """Clicks on text and numbers."""
        window, area = numbered_editor()
        window.handle_mouse(MouseEvent("press", "left", 1, 7))
        self.assertEqual(area.cursor, (0, 2))
        window.handle_mouse(MouseEvent("press", "left", 2, 2))
        self.assertEqual(area.cursor, (1, 0))

    def test_turned_on_and_off(self) -> None:
        """Turning numbers off gives their columns back to the text."""
        window, area = numbered_editor(word_wrap=True)
        area.line_numbers = False
        self.assertEqual(numbered_rows(window)[0], "The quick brown fox")
        self.assertEqual(
            numbered_rows(window)[1], "jumps over the lazy dog"
        )  # room now
        area.line_numbers = True
        self.assertEqual(
            numbered_rows(window)[0], f"  1{NUMBERS_BAR}The quick brown fox"
        )

    def test_colours(self) -> None:
        """The numbers have a colour of their own, in every theme."""
        window, _ = numbered_editor()
        canvas = painted(window)
        self.assertEqual(canvas.cell(1, 3), ("1", TextArea.number_style))
        self.assertEqual(canvas.cell(1, 4), (NUMBERS_BAR, TextArea.number_style))
        for colours in (DEFAULT_THEME, DARK_THEME, MONOCHROME_THEME):
            self.assertIn("textarea.numbers", colours)


LINES = 100_000
LINE = "The quick brown fox jumps over the lazy dog, now and again.\t1234"

BOUND = 0.25
"""Most seconds per step."""


def big_editor() -> tuple[Window, TextArea]:
    """A window of 80 by 25 holding 100,000 lines of text."""
    window = Window("Big", Rect(0, 0, 25, 80), resizable=True)
    area = window.add(TextArea(0, 0, text="\n".join([LINE] * LINES)))
    area.clipboard = Clipboard()
    return window, area


class LargeTextTests(unittest.TestCase):
    """Editing a big text takes no longer than editing a short one."""

    def setUp(self) -> None:
        self.window, self.area = big_editor()
        self.shortcuts = Shortcuts()
        self.canvas = Canvas(80, 25)

    def timed(self, label: str, action: object) -> None:
        """Run an action and check it was quick.

        :param label: What it does.
        :param action: The callable.
        """
        assert callable(action)
        start = time.perf_counter()
        action()
        took = time.perf_counter() - start
        self.assertLess(took, BOUND, f"{label} took {took:.3f}s")

    def key(self, name: str, times: int = 1) -> None:
        """Press a key in the text area.

        :param name: The key.
        :param times: How many times.
        """
        for _ in range(times):
            self.area.handle_key(name, self.shortcuts)

    def paint(self) -> None:
        """Paint the window."""
        self.window.paint(self.canvas, True)

    def test_loading_is_quick(self) -> None:
        """Loading the text takes about as long as splitting it into lines."""
        text = "\n".join([LINE] * LINES)
        self.assertGreater(len(text), 5_000_000)
        start = time.perf_counter()
        TextArea(0, 0, text=text)
        self.assertLess(time.perf_counter() - start, 8 * BOUND)

    def test_typing_moving_and_painting(self) -> None:
        """Typing, moving and painting are quick."""
        self.timed("painting", self.paint)
        # A hundred together, so even a few milliseconds each of work in
        # proportion to the text adds up to more than the bound.
        self.timed("typing", lambda: self.key("x", times=100))
        self.timed("a new line", lambda: self.key("enter"))
        self.timed("Backspace", lambda: self.key("backspace"))
        self.timed("moving to the end", lambda: self.key("ctrl+end"))
        self.timed("painting at the end", self.paint)
        self.timed("typing at the end", lambda: self.key("z"))
        self.timed("moving up a page", lambda: self.key("pageup"))
        self.timed("undoing", lambda: self.key("ctrl+z"))
        self.timed("moving to the start", lambda: self.key("ctrl+home"))
        self.timed("painting at the start", self.paint)
        self.assertEqual(self.area.lines[0], "x" * 100 + LINE)
        self.assertEqual(self.area.cursor, (0, 0))
        self.assertEqual(len(self.area.lines), LINES)

    def test_width_follows_the_widest_line(self) -> None:
        """The width follows the widest line."""
        interior = self.window.interior.width
        self.assertEqual(self.area.rect.width, interior)  # the lines fit
        self.key("end")
        for _ in range(40):
            self.key("x")
        widest = len(self.area.lines[0].expandtabs(self.area.tab_size))
        self.assertGreater(widest, interior)
        self.assertEqual(self.area.rect.width, widest + 1)
        self.key("ctrl+y")  # the widest line goes
        self.assertEqual(self.area.rect.width, interior)
        self.area.select((0, 0), (LINES - 1, len(LINE)))
        self.key("delete")
        self.assertEqual(self.area.lines, [""])
        self.assertEqual(self.area.rect.width, interior)

    def test_random_edits_keep_the_width_right(self) -> None:
        """Random edits keep the width right."""
        rng = random.Random(1)
        window = Window("Small", Rect(0, 0, 12, 30), resizable=True)
        area = window.add(TextArea(0, 0, text="one\ntwo\tthree\n\nfour"))
        area.clipboard = Clipboard()
        typed = ("x", "\t", "enter", "backspace", "delete", "ctrl+y", "ctrl+z",
                "alt+z", "up", "down", "end", "home", "shift+down", "shift+end",
                "ctrl+x", "ctrl+v", "ctrl+a")  # fmt: skip
        for _ in range(2000):
            area.handle_key(rng.choice(typed), self.shortcuts)
            widest = max(len(line.expandtabs(area.tab_size)) for line in area.lines)
            expected = max(widest + 1, window.interior.width)
            self.assertEqual(area.rect.width, expected, area.lines)


if __name__ == "__main__":
    unittest.main()
