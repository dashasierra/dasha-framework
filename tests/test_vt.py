"""Tests for the VT emulator: its sequences, and encoding keys and the mouse for
programs."""

# pylint: disable=protected-access

import time
import unittest

from dasha import vt
from dasha.events import MouseEvent
from dasha.style import DEFAULT, Rgb, Style
from dasha.vt import Screen, char_width, encode_key, encode_mouse


def texts(screen: Screen) -> list[str]:
    """Each row's characters, trimmed.

    :param screen: The screen.
    """
    return ["".join(cell[0] for cell in row).rstrip() for row in screen.rows]


class TextTests(unittest.TestCase):
    """Writing text, line endings and wrapping."""

    def test_writes_and_moves_the_cursor(self) -> None:
        """Text goes where the cursor is; CR LF starts the next line."""
        screen = Screen(columns=10, lines=3)
        screen.feed("one\r\ntwo")
        self.assertEqual(texts(screen), ["one", "two", ""])
        self.assertEqual(screen.cursor, (1, 3))

    def test_wraps_at_the_last_column_only_when_more_comes(self) -> None:
        """Wraps only when more comes."""
        screen = Screen(columns=5, lines=3)
        screen.feed("abcde")
        self.assertEqual(screen.cursor, (0, 4))
        screen.feed("\r\nf")
        self.assertEqual(texts(screen), ["abcde", "f", ""])
        screen.feed("\x1b[H" + "123456")
        self.assertEqual(texts(screen)[:2], ["12345", "6"])
        self.assertTrue(screen.rows[0].wrapped)

    def test_no_autowrap(self) -> None:
        """With autowrap off, text past the end overwrites the last column."""
        screen = Screen(columns=5, lines=2)
        screen.feed("\x1b[?7labcdefg")
        self.assertEqual(texts(screen), ["abcdg", ""])

    def test_scrolls_into_the_scrollback(self) -> None:
        """Lines off the top go into the scrollback, oldest first."""
        screen = Screen(columns=10, lines=2, scrollback=2)
        screen.feed("1\r\n2\r\n3\r\n4")
        self.assertEqual(texts(screen), ["3", "4"])
        self.assertEqual(
            ["".join(c[0] for c in line).rstrip() for line in screen.scrollback],
            ["1", "2"],
        )
        self.assertEqual(screen.scrolled_off, 2)
        shown = screen.shown_rows(back=1)
        self.assertEqual(["".join(c[0] for c in r).rstrip() for r in shown], ["2", "3"])

    def test_tabs_backspace_and_bell(self) -> None:
        """Tab goes to the next stop of eight; backspace moves back."""
        screen = Screen(columns=20, lines=1)
        screen.feed("a\tb\x08c\x07")
        self.assertEqual(texts(screen), ["a       c"])
        self.assertEqual(screen.bells, 1)

    def test_split_sequences_and_characters(self) -> None:
        """Split sequences and characters."""
        screen = Screen(columns=10, lines=2)
        screen.feed("\x1b[")
        screen.feed("31mx")
        self.assertEqual(screen.rows[0][0], ("x", Style(foreground=1)))
        screen.feed_bytes("\N{POUND SIGN}".encode()[:1])
        screen.feed_bytes("\N{POUND SIGN}".encode()[1:])
        self.assertEqual(screen.rows[0][1][0], "\N{POUND SIGN}")

    def test_controls_are_never_text(self) -> None:
        """Unknown sequences and strings are read and dropped."""
        screen = Screen(columns=20, lines=1)
        screen.feed("a\x1bP1$r0m\x1b\\b\x1b[>4;2mc\x1b]52;c;aGk=\x07d\x1b[?2026$pe")
        self.assertEqual(texts(screen), ["abcde"])


class CursorTests(unittest.TestCase):
    """Moving and saving the cursor."""

    def test_movement(self) -> None:
        """CUP, CUU/CUD/CUF/CUB, CHA and VPA, kept on the screen."""
        screen = Screen(columns=10, lines=5)
        screen.feed("\x1b[3;4H")
        self.assertEqual(screen.cursor, (2, 3))
        screen.feed("\x1b[A\x1b[2C")
        self.assertEqual(screen.cursor, (1, 5))
        screen.feed("\x1b[99B\x1b[99D")
        self.assertEqual(screen.cursor, (4, 0))
        screen.feed("\x1b[7G\x1b[2d")
        self.assertEqual(screen.cursor, (1, 6))

    def test_save_and_restore(self) -> None:
        """ESC 7 and ESC 8 keep the place and the colours."""
        screen = Screen(columns=10, lines=5)
        screen.feed("\x1b[2;2H\x1b[32m\x1b7\x1b[H\x1b[0m\x1b8x")
        self.assertEqual(screen.rows[1][1], ("x", Style(foreground=2)))

    def test_reports(self) -> None:
        """Where the cursor is, the terminal's status and attributes."""
        screen = Screen(columns=10, lines=5)
        screen.feed("\x1b[3;7H\x1b[6n\x1b[5n\x1b[c\x1b[>c")
        self.assertEqual(
            screen.take_replies(),
            b"\x1b[3;7R\x1b[0n\x1b[?62;22c\x1b[>1;10;0c",
        )
        self.assertEqual(screen.take_replies(), b"")

    def test_cursor_visibility_and_modes(self) -> None:
        """DECTCEM, DECCKM and bracketed paste are noted."""
        screen = Screen()
        screen.feed("\x1b[?25l\x1b[?1h\x1b[?2004h")
        self.assertFalse(screen.cursor_visible)
        self.assertTrue(screen.app_cursor_keys)
        self.assertTrue(screen.bracketed_paste)
        screen.feed("\x1b[?25h\x1b[?1l\x1b[?2004l")
        self.assertEqual(
            (screen.cursor_visible, screen.app_cursor_keys, screen.bracketed_paste),
            (True, False, False),
        )

    def test_mouse_modes(self) -> None:
        """Mouse modes."""
        screen = Screen()
        screen.feed("\x1b[?1006h")
        self.assertFalse(screen.is_tracking_mouse)
        screen.feed("\x1b[?1002h")
        self.assertTrue(screen.is_tracking_mouse)
        self.assertEqual(screen.mouse_modes, {1002, 1006})
        screen.feed("\x1b[?1002;1006l")
        self.assertFalse(screen.mouse_modes)


class EraseTests(unittest.TestCase):
    """Erasing, inserting and deleting."""

    def setUp(self) -> None:
        self.screen = Screen(columns=6, lines=3)
        self.screen.feed("abcdef\r\nghijkl\r\nmnopqr")

    def test_erase_in_line(self) -> None:
        """EL 0, 1 and 2."""
        self.screen.feed("\x1b[1;3H\x1b[K\x1b[2;3H\x1b[1K\x1b[3;3H\x1b[2K")
        self.assertEqual(texts(self.screen), ["ab", "   jkl", ""])

    def test_erase_in_display(self) -> None:
        """ED 0 and 2; erased cells take the background colour."""
        self.screen.feed("\x1b[2;3H\x1b[J")
        self.assertEqual(texts(self.screen), ["abcdef", "gh", ""])
        self.screen.feed("\x1b[44m\x1b[2J")
        self.assertEqual(self.screen.rows[0][0], (" ", Style(background=4)))

    def test_insert_and_delete_characters(self) -> None:
        """ICH, DCH and ECH."""
        self.screen.feed("\x1b[1;2H\x1b[2@\x1b[2;2H\x1b[2P\x1b[3;2H\x1b[2X")
        self.assertEqual(texts(self.screen), ["a  bcd", "gjkl", "m  pqr"])

    def test_insert_and_delete_lines(self) -> None:
        """IL and DL, within the scroll region."""
        self.screen.feed("\x1b[1;1H\x1b[L")
        self.assertEqual(texts(self.screen), ["", "abcdef", "ghijkl"])
        self.screen.feed("\x1b[M")
        self.assertEqual(texts(self.screen), ["abcdef", "ghijkl", ""])

    def test_insert_mode(self) -> None:
        """IRM pushes text right."""
        self.screen.feed("\x1b[1;1H\x1b[4hXY\x1b[4l")
        self.assertEqual(texts(self.screen)[0], "XYabcd")


class ScrollRegionTests(unittest.TestCase):
    """Scroll regions (DECSTBM)."""

    def test_region_scrolls_alone(self) -> None:
        """Only the region's lines move, and none reach the scrollback."""
        screen = Screen(columns=5, lines=4)
        screen.feed("top\r\na\r\nb\r\nfoot\x1b[2;3r\x1b[3;1H\n")
        self.assertEqual(texts(screen), ["top", "b", "", "foot"])
        self.assertEqual(len(screen.scrollback), 0)

    def test_reverse_index_and_scroll_down(self) -> None:
        """RI at the top, and SD, move the lines down."""
        screen = Screen(columns=5, lines=3)
        screen.feed("a\r\nb\r\nc\x1b[H\x1bM")
        self.assertEqual(texts(screen), ["", "a", "b"])
        screen.feed("\x1b[S")
        self.assertEqual(texts(screen), ["a", "b", ""])

    def test_origin_mode(self) -> None:
        """In origin mode, addresses count from the region's top."""
        screen = Screen(columns=5, lines=5)
        screen.feed("\x1b[2;4r\x1b[?6h\x1b[1;1Hx\x1b[9;1Hy")
        self.assertEqual(texts(screen), ["", "x", "", "y", ""])


class StyleTests(unittest.TestCase):
    """SGR: colours and attributes."""

    def style_after(self, sgr: str) -> Style:
        """The style after an SGR sequence.

        :param sgr: The SGR parameters.
        """
        screen = Screen(columns=5, lines=1)
        screen.feed(f"\x1b[{sgr}mx")
        return screen.rows[0][0][1]

    def test_colours(self) -> None:
        """16, 256 and 24-bit colours, written with ; or :."""
        self.assertEqual(self.style_after("31;42"), Style(foreground=1, background=2))
        self.assertEqual(self.style_after("91;104"), Style(foreground=9, background=12))
        self.assertEqual(self.style_after("38;5;208"), Style(foreground=208))
        self.assertEqual(self.style_after("48:5:17"), Style(background=17))
        self.assertEqual(
            self.style_after("38;2;10;20;30"), Style(foreground=Rgb(10, 20, 30))
        )
        self.assertEqual(
            self.style_after("38:2::10:20:30;1"),
            Style(foreground=Rgb(10, 20, 30), bold=True),
        )

    def test_attributes(self) -> None:
        """Bold, underline and reverse on and off; unsupported ones dropped."""
        self.assertEqual(
            self.style_after("1;4;7;3;5;9"),
            Style(bold=True, underline=True, reverse=True),
        )
        self.assertEqual(self.style_after("1;4;7;22;24;27"), DEFAULT)
        self.assertEqual(self.style_after("31;1;0"), DEFAULT)
        self.assertEqual(self.style_after("31;39"), DEFAULT)

    def test_hidden(self) -> None:
        """Hidden text is written as blanks."""
        screen = Screen(columns=5, lines=1)
        screen.feed("\x1b[8msecret")
        self.assertEqual(texts(screen), [""])

    def test_bad_colours_are_ignored(self) -> None:
        """A colour out of range sets nothing."""
        self.assertEqual(self.style_after("38;5;999"), DEFAULT)
        self.assertEqual(self.style_after("38;2;300;0;0"), DEFAULT)


class ScreenTests(unittest.TestCase):
    """The alternate screen, titles, character sets and resizing."""

    def test_alternate_screen(self) -> None:
        """1049 saves the main screen and cursor, and gives them back."""
        screen = Screen(columns=5, lines=2)
        screen.feed("main\x1b[?1049h")
        self.assertTrue(screen.is_alternate)
        self.assertEqual(texts(screen), ["", ""])
        screen.feed("full\r\n\n\n")
        self.assertEqual(len(screen.scrollback), 0)
        screen.feed("\x1b[?1049l")
        self.assertFalse(screen.is_alternate)
        self.assertEqual(texts(screen), ["main", ""])
        self.assertEqual(screen.cursor, (0, 4))

    def test_title(self) -> None:
        """Title."""
        screen = Screen()
        screen.feed("\x1b]2;one\x07")
        self.assertEqual(screen.title, "one")
        screen.feed("\x1b]0;two\x1b\\")
        self.assertEqual(screen.title, "two")
        screen.feed("\x1b]0;" + "x" * 5000 + "\x07")
        self.assertEqual(len(screen.title), 1000)

    def test_line_drawing(self) -> None:
        """The DEC special graphics set draws boxes, and is put away again."""
        screen = Screen(columns=10, lines=1)
        screen.feed("\x1b(0lqk\x1b(Bq\x0e")
        self.assertEqual(
            texts(screen),
            [
                "\N{BOX DRAWINGS LIGHT DOWN AND RIGHT}"
                "\N{BOX DRAWINGS LIGHT HORIZONTAL}"
                "\N{BOX DRAWINGS LIGHT DOWN AND LEFT}q"
            ],
        )

    def test_wide_and_combining_characters(self) -> None:
        """Wide and combining characters."""
        screen = Screen(columns=6, lines=2)
        screen.feed("\N{CJK UNIFIED IDEOGRAPH-5BEC}xe\N{COMBINING ACUTE ACCENT}")
        row = screen.rows[0]
        self.assertEqual(
            [cell[0] for cell in row[:4]],
            [
                "\N{CJK UNIFIED IDEOGRAPH-5BEC}",
                "",
                "x",
                "\N{LATIN SMALL LETTER E WITH ACUTE}",
            ],
        )
        self.assertEqual(screen.cursor, (0, 4))
        screen.feed("\x1b[1;2Hy")
        self.assertEqual([cell[0] for cell in row[:2]], [" ", "y"])
        self.assertEqual(
            (char_width("a"), char_width("\N{CJK UNIFIED IDEOGRAPH-5BEC}")), (1, 2)
        )

    def test_resize_keeps_the_cursor_line(self) -> None:
        """Resize keeps the cursor line."""
        screen = Screen(columns=5, lines=4)
        screen.feed("1\r\n2\r\n3\r\n4")
        screen.resize(columns=3, lines=2)
        self.assertEqual(texts(screen), ["3", "4"])
        self.assertEqual(screen.cursor, (1, 1))
        self.assertEqual(len(screen.scrollback), 2)
        screen.resize(columns=8, lines=4)
        self.assertEqual(texts(screen), ["1", "2", "3", "4"])
        self.assertEqual(screen.cursor, (3, 1))
        self.assertTrue(all(len(row) == 8 for row in screen.rows))

    def test_copying_text(self) -> None:
        """Copied text drops trailing blanks and joins wrapped lines."""
        screen = Screen(columns=4, lines=3)
        screen.feed("abcdef\r\ngh")
        self.assertEqual(screen.text(screen.rows), "abcdef\ngh")

    def test_reset(self) -> None:
        """ESC c clears the screen and the modes."""
        screen = Screen(columns=5, lines=2)
        screen.feed("x\x1b[?25l\x1b[31m\x1bc")
        self.assertEqual(texts(screen), ["", ""])
        self.assertTrue(screen.cursor_visible)
        self.assertEqual(screen.style, DEFAULT)


WIDE = "\N{CJK UNIFIED IDEOGRAPH-5BEC}"
ACUTE = "\N{COMBINING ACUTE ACCENT}"


class ControlTests(unittest.TestCase):
    """C0 controls and simple escapes."""

    def test_newline_mode(self) -> None:
        """With LNM (mode 20) on, LF also returns the carriage."""
        screen = Screen(columns=5, lines=3)
        screen.feed("\x1b[20hab\ncd\x1b[20l\nef")
        self.assertEqual(texts(screen), ["ab", "cd", "  ef"])
        self.assertFalse(screen.newline)

    def test_backspace_at_the_edges(self) -> None:
        """Backspace cancels a pending wrap, and stops at column 0."""
        screen = Screen(columns=3, lines=2)
        screen.feed("abc\x08x")
        self.assertEqual(texts(screen), ["abx", ""])
        screen.feed("\r\x08\x08y")
        self.assertEqual(texts(screen), ["ybx", ""])

    def test_shift_out_and_in(self) -> None:
        """SO uses G1, SI goes back to G0."""
        screen = Screen(columns=5, lines=1)
        screen.feed("\x1b)0\x0eq\x0fq")
        self.assertEqual(texts(screen), ["\N{BOX DRAWINGS LIGHT HORIZONTAL}q"])

    def test_escapes_within_escapes(self) -> None:
        """ESC ESC starts again; controls in a sequence are carried out; long
        intermediates are cut short."""
        screen = Screen(columns=5, lines=2)
        screen.feed("\x1b\x1b[2Ca")
        self.assertEqual(texts(screen), ["  a", ""])
        screen.feed("\x1b\r(0q")
        self.assertEqual(texts(screen), ["\N{BOX DRAWINGS LIGHT HORIZONTAL} a", ""])
        screen.feed("\x1b(((((Bq")
        self.assertEqual(screen.rows[0][1][0], "\N{BOX DRAWINGS LIGHT HORIZONTAL}")

    def test_alignment_pattern(self) -> None:
        """ESC # 8 fills the screen with Es."""
        screen = Screen(columns=3, lines=2)
        screen.feed("\x1b#8")
        self.assertEqual(texts(screen), ["EEE", "EEE"])

    def test_index_next_line_and_tab_set(self) -> None:
        """ESC D, ESC E and ESC H."""
        screen = Screen(columns=20, lines=3)
        screen.feed("ab\x1bDc\x1bEd")
        self.assertEqual(texts(screen), ["ab", "  c", "d"])
        screen.feed("\x1b[3g\x1b[1;4H\x1bH\r\tx")
        self.assertEqual(texts(screen)[0], "ab x")

    def test_keypad_modes(self) -> None:
        """ESC = and ESC > turn the application keypad on and off."""
        screen = Screen()
        screen.feed("\x1b=")
        self.assertTrue(screen.app_keypad)
        screen.feed("\x1b>")
        self.assertFalse(screen.app_keypad)

    def test_unknown_controls_and_escapes_are_ignored(self) -> None:
        """NUL, unknown escapes and designations change nothing."""
        screen = Screen(columns=5, lines=1)
        screen.feed("a\x00\x1bZ\x1b#3\x1b%Gb")
        self.assertEqual(texts(screen), ["ab"])
        self.assertEqual(screen.cursor, (0, 2))

    def test_replies_are_capped(self) -> None:
        """A program that asks without reading gets 100 replies at most."""
        screen = Screen()
        screen.feed("\x1b[5n" * 150)
        self.assertEqual(screen.take_replies(), b"\x1b[0n" * 100)


class StringTests(unittest.TestCase):
    """OSC and other strings."""

    def test_escape_in_a_string_starts_a_sequence(self) -> None:
        """ESC then anything but a backslash ends the string and begins a
        new sequence."""
        screen = Screen(columns=10, lines=1)
        screen.feed("\x1b]2;name\x1b[3Cx")
        self.assertEqual(screen.title, "")
        self.assertEqual(texts(screen), ["   x"])

    def test_other_osc_numbers_are_ignored(self) -> None:
        """Only OSC 0 and 2 set the title."""
        screen = Screen()
        screen.feed("\x1b]7;file:///tmp\x07")
        self.assertEqual(screen.title, "")


class CsiTests(unittest.TestCase):
    """Control sequences."""

    def test_escape_and_controls_within_a_sequence(self) -> None:
        """ESC abandons a sequence; a control is carried out in it."""
        screen = Screen(columns=10, lines=2)
        screen.feed("\x1b[3\x1b[2Ca")
        self.assertEqual(texts(screen), ["  a", ""])
        screen.feed("\x1b[\r2Cb")
        self.assertEqual(texts(screen), ["  b", ""])

    def test_overlong_sequences_are_dropped(self) -> None:
        """A sequence past the longest kept is garbage."""
        screen = Screen(columns=10, lines=1)
        screen.feed("\x1b[" + ";" * 257 + "x")
        self.assertEqual(texts(screen), ["x"])

    def test_soft_reset_keeps_the_screen(self) -> None:
        """CSI ! p resets the modes but keeps the text and the cursor."""
        screen = Screen(columns=5, lines=3)
        screen.feed("ab\x1b[31m\x1b[?25l\x1b[2;3r\x1b[2;2H\x1b[!p")
        self.assertEqual(texts(screen), ["ab", "", ""])
        self.assertEqual(screen.cursor, (1, 1))
        self.assertTrue(screen.cursor_visible)
        self.assertEqual(screen.style, DEFAULT)
        self.assertEqual((screen.top, screen.bottom), (0, 2))

    def test_line_movement(self) -> None:
        """CPL and CNL move lines and go to column 0."""
        screen = Screen(columns=10, lines=5)
        screen.feed("\x1b[3;5H\x1b[F")
        self.assertEqual(screen.cursor, (1, 0))
        screen.feed("\x1b[4G\x1b[2E")
        self.assertEqual(screen.cursor, (3, 0))

    def test_scroll_down(self) -> None:
        """SD moves the lines down."""
        screen = Screen(columns=5, lines=3)
        screen.feed("a\r\nb\r\nc\x1b[2T")
        self.assertEqual(texts(screen), ["", "", "a"])

    def test_tab_forward_and_back(self) -> None:
        """CHT and CBT; without stops, to the edges."""
        screen = Screen(columns=20, lines=1)
        screen.feed("\x1b[2I")
        self.assertEqual(screen.cursor, (0, 16))
        screen.feed("\x1b[Z")
        self.assertEqual(screen.cursor, (0, 8))
        screen.feed("\x1b[3g\x1b[Z")
        self.assertEqual(screen.cursor, (0, 0))
        screen.feed("\x1b[I")
        self.assertEqual(screen.cursor, (0, 19))

    def test_a_huge_tab_count_is_not_a_long_wait(self) -> None:
        """CHT and CBT by a billion take no longer than by a line's width."""
        screen = Screen(columns=20, lines=1)
        started = time.monotonic()
        for _ in range(20):
            screen.feed("\x1b[999999999I")
            self.assertEqual(screen.cursor, (0, 19))
            screen.feed("\x1b[999999999Z")
            self.assertEqual(screen.cursor, (0, 0))
        self.assertLess(time.monotonic() - started, 5)

    def test_clearing_one_tab_stop(self) -> None:
        """TBC 0 clears the stop under the cursor."""
        screen = Screen(columns=20, lines=1)
        screen.feed("\x1b[9G\x1b[g\r\t")
        self.assertEqual(screen.cursor, (0, 16))

    def test_repeat(self) -> None:
        """REP writes the last character again."""
        screen = Screen(columns=10, lines=1)
        screen.feed("x\x1b[3b")
        self.assertEqual(texts(screen), ["xxxx"])

    def test_save_and_restore_with_csi(self) -> None:
        """CSI s and CSI u save and restore the cursor."""
        screen = Screen(columns=10, lines=3)
        screen.feed("\x1b[2;3H\x1b[s\x1b[H\x1b[ux")
        self.assertEqual(texts(screen), ["", "  x", ""])

    def test_unknown_parameters_are_ignored(self) -> None:
        """TBC 2, SM 3, ED 4 and DEC mode 9999 change nothing."""
        screen = Screen(columns=20, lines=2)
        screen.feed("ab\x1b[2g\x1b[3h\x1b[4J\x1b[?9999h\r\t")
        self.assertEqual(texts(screen), ["ab", ""])
        self.assertEqual(screen.cursor, (0, 8))
        self.assertFalse(screen.insert)

    def test_other_reports_are_ignored(self) -> None:
        """A report not known gets no answer."""
        screen = Screen()
        screen.feed("\x1b[99n\x1b[1c")
        self.assertEqual(screen.take_replies(), b"")

    def test_cursor_report_in_origin_mode(self) -> None:
        """In origin mode, the place is counted from the region's top."""
        screen = Screen(columns=10, lines=5)
        screen.feed("\x1b[2;4r\x1b[?6h\x1b[2;3H\x1b[6n")
        self.assertEqual(screen.take_replies(), b"\x1b[2;3R")

    def test_bad_scroll_region_is_ignored(self) -> None:
        """A region whose top is not above its bottom changes nothing."""
        screen = Screen(columns=5, lines=5)
        screen.feed("\x1b[2;2H\x1b[4;2r")
        self.assertEqual((screen.top, screen.bottom), (0, 4))
        self.assertEqual(screen.cursor, (1, 1))


class ModeTests(unittest.TestCase):
    """DEC private modes."""

    def test_autowrap_back_on(self) -> None:
        """Turning autowrap on again wraps as before."""
        screen = Screen(columns=3, lines=2)
        screen.feed("\x1b[?7l\x1b[?7habcd")
        self.assertEqual(texts(screen), ["abc", "d"])

    def test_mode_47_keeps_the_alternate_screen(self) -> None:
        """Mode 47 switches screens without clearing; 1047 clears on the way
        back."""
        screen = Screen(columns=5, lines=1)
        screen.feed("main\x1b[?47h\ralt\x1b[?47l")
        self.assertEqual(texts(screen), ["main"])
        screen.feed("\x1b[?47h")
        self.assertEqual(texts(screen), ["alt"])
        screen.feed("\x1b[?47h\x1b[?1047l\x1b[?47h")
        self.assertEqual(texts(screen), [""])

    def test_mode_1048_saves_the_cursor(self) -> None:
        """Mode 1048 saves and restores the cursor."""
        screen = Screen(columns=10, lines=3)
        screen.feed("\x1b[2;4H\x1b[?1048h\x1b[H\x1b[?1048lx")
        self.assertEqual(texts(screen), ["", "   x", ""])


class AttributeTests(unittest.TestCase):
    """SGR edge cases."""

    def style_after(self, sgr: str) -> Style:
        """The style of a character written after ``CSI sgr m``.

        :param sgr: The SGR parameters.
        """
        screen = Screen(columns=5, lines=1)
        screen.feed(f"\x1b[{sgr}mx")
        return screen.rows[0][0][1]

    def test_underline_colour_is_read_and_dropped(self) -> None:
        """SGR 58 is taken in, parameters and all, and sets nothing."""
        self.assertEqual(self.style_after("58;5;9;1"), Style(bold=True))
        self.assertEqual(self.style_after("58:2::1:2:3;4"), Style(underline=True))

    def test_default_background_and_reveal(self) -> None:
        """SGR 49 drops the background; SGR 28 shows hidden text again."""
        self.assertEqual(self.style_after("41;49"), DEFAULT)
        screen = Screen(columns=5, lines=1)
        screen.feed("\x1b[8ma\x1b[28mb")
        self.assertEqual(texts(screen), [" b"])

    def test_extended_colours_without_enough_parameters(self) -> None:
        """38 with nothing after it, or too little, sets nothing."""
        self.assertEqual(self.style_after("38"), DEFAULT)
        self.assertEqual(self.style_after("38;2;1;2"), DEFAULT)
        self.assertEqual(self.style_after("38:2:1:2:3"), Style(foreground=Rgb(1, 2, 3)))

    def test_hidden_combining_marks_write_nothing(self) -> None:
        """A hidden combining mark takes no cell."""
        screen = Screen(columns=5, lines=1)
        screen.feed("a\x1b[8m" + ACUTE)
        self.assertEqual(texts(screen), ["a"])
        self.assertEqual(screen.cursor, (0, 1))


class WideCharacterTests(unittest.TestCase):
    """Wide characters and combining marks at the edges."""

    def test_wide_character_at_the_last_column_wraps(self) -> None:
        """A wide character with no room goes onto the next line."""
        screen = Screen(columns=3, lines=2)
        screen.feed("ab" + WIDE)
        self.assertEqual([cell[0] for cell in screen.rows[0]], ["a", "b", " "])
        self.assertEqual([cell[0] for cell in screen.rows[1][:2]], [WIDE, ""])
        self.assertTrue(screen.rows[0].wrapped)

    def test_wide_character_without_autowrap_is_dropped(self) -> None:
        """With autowrap off, a wide character with no room is not written."""
        screen = Screen(columns=3, lines=2)
        screen.feed("\x1b[?7lab" + WIDE)
        self.assertEqual(texts(screen), ["ab", ""])

    def test_wrapping_wide_text(self) -> None:
        """Wide text fills the line, then wraps; without autowrap it
        overwrites the end."""
        screen = Screen(columns=4, lines=2)
        screen.feed(WIDE * 3)
        self.assertEqual(screen.rows[1][0][0], WIDE)
        self.assertEqual(screen.cursor, (1, 2))
        screen = Screen(columns=4, lines=2)
        screen.feed("\x1b[?7l" + WIDE * 2 + "\N{POUND SIGN}")
        self.assertEqual(
            [cell[0] for cell in screen.rows[0]], [WIDE, "", " ", "\N{POUND SIGN}"]
        )

    def test_combining_marks_at_the_edges(self) -> None:
        """A mark joins a wide character, does nothing at column 0, and
        joins only short clusters."""
        screen = Screen(columns=5, lines=1)
        screen.feed(WIDE + ACUTE)
        self.assertEqual(screen.rows[0][0][0], WIDE + ACUTE)
        screen.feed("\r" + ACUTE)
        self.assertEqual(screen.rows[0][0][0], WIDE + ACUTE)
        screen.feed("\x1b[4Gx" + ACUTE * 12)
        self.assertEqual(len(screen.rows[0][3][0]), 8)

    def test_combining_mark_at_the_end_of_the_line(self) -> None:
        """With a wrap pending, a mark joins the last column."""
        screen = Screen(columns=2, lines=1)
        screen.feed("ae" + ACUTE)
        self.assertEqual(screen.rows[0][1][0], "\N{LATIN SMALL LETTER E WITH ACUTE}")

    def test_overwriting_the_left_half_of_a_wide_character(self) -> None:
        """Writing over a wide character's left half blanks its right."""
        screen = Screen(columns=5, lines=1)
        screen.feed(WIDE + "\rx")
        self.assertEqual([cell[0] for cell in screen.rows[0][:2]], ["x", " "])

    def test_inserting_pushes_a_wide_character_half_off(self) -> None:
        """A wide character pushed half off the end is blanked."""
        screen = Screen(columns=4, lines=1)
        screen.feed("ab" + WIDE + "\r\x1b[@")
        self.assertEqual([cell[0] for cell in screen.rows[0]], [" ", "a", "b", " "])

    def test_inserting_keeps_a_wide_character_that_fits(self) -> None:
        """A wide character pushed to the very end is kept whole."""
        screen = Screen(columns=4, lines=1)
        screen.feed("a" + WIDE + "b\r\x1b[@")
        self.assertEqual([cell[0] for cell in screen.rows[0]], [" ", "a", WIDE, ""])

    def test_width_cache_stops_growing(self) -> None:
        """The width cache holds 4096 characters at most."""
        saved = dict(vt._width_cache)
        try:
            vt._width_cache.clear()
            for number in range(0x4E00, 0x4E00 + 4100):
                self.assertEqual(char_width(chr(number)), 2)
            self.assertEqual(len(vt._width_cache), 4096)
            self.assertEqual(char_width(ACUTE), 0)
        finally:
            vt._width_cache.clear()
            vt._width_cache.update(saved)


class CursorEdgeTests(unittest.TestCase):
    """Moving the cursor outside the scroll region."""

    def test_index_below_the_region(self) -> None:
        """Below the region, LF moves down and stops at the last line."""
        screen = Screen(columns=5, lines=4)
        screen.feed("\x1b[1;2r\x1b[3;1Ha\n\n\nb")
        self.assertEqual(texts(screen), ["", "", "a", " b"])

    def test_reverse_index_within_the_region(self) -> None:
        """RI below the region's top moves up a line."""
        screen = Screen(columns=5, lines=3)
        screen.feed("\x1b[3;1H\x1bM")
        self.assertEqual(screen.cursor, (1, 0))
        screen.feed("\x1b[2;3r\x1b[1;1H\x1bM")
        self.assertEqual(screen.cursor, (0, 0))

    def test_lines_outside_the_region(self) -> None:
        """IL and DL outside the region do nothing."""
        screen = Screen(columns=5, lines=3)
        screen.feed("a\r\nb\r\nc\x1b[2;3r\x1b[1;1H\x1b[L\x1b[M")
        self.assertEqual(texts(screen), ["a", "b", "c"])


class EraseEdgeTests(unittest.TestCase):
    """Erasing above and the scrollback."""

    def test_erase_above(self) -> None:
        """ED 1 erases from the top to the cursor."""
        screen = Screen(columns=4, lines=3)
        screen.feed("abcd\r\nefgh\r\nijkl\x1b[2;2H\x1b[1J")
        self.assertEqual(texts(screen), ["", "  gh", "ijkl"])
        self.assertTrue(screen.rows[1].wrapped is False)

    def test_erase_scrollback(self) -> None:
        """ED 3 forgets the scrollback."""
        screen = Screen(columns=4, lines=1)
        screen.feed("a\r\nb\x1b[3J")
        self.assertEqual(len(screen.scrollback), 0)
        self.assertEqual(texts(screen), ["b"])


class ResizeTests(unittest.TestCase):
    """Resizing edge cases."""

    def test_same_size_changes_nothing(self) -> None:
        """Resizing to the same size keeps everything."""
        screen = Screen(columns=5, lines=3)
        screen.feed("\x1b[1;2rab")
        screen.resize(columns=5, lines=3)
        self.assertEqual((screen.top, screen.bottom), (0, 1))
        self.assertEqual(texts(screen), ["ab", "", ""])

    def test_narrowing_through_a_wide_character(self) -> None:
        """A wide character cut in half by narrowing is blanked."""
        screen = Screen(columns=5, lines=1)
        screen.feed("ab" + WIDE)
        screen.resize(columns=3, lines=1)
        self.assertEqual([cell[0] for cell in screen.rows[0]], ["a", "b", " "])

    def test_narrowing_to_just_after_a_wide_character(self) -> None:
        """A wide character that still fits is kept whole."""
        screen = Screen(columns=6, lines=1)
        screen.feed("ab" + WIDE)
        screen.resize(columns=4, lines=1)
        self.assertEqual([cell[0] for cell in screen.rows[0]], ["a", "b", WIDE, ""])

    def test_shrinking_without_scrollback(self) -> None:
        """With no scrollback, lines off the top are dropped."""
        screen = Screen(columns=5, lines=3, scrollback=0)
        screen.feed("1\r\n2\r\n3")
        screen.resize(columns=5, lines=1)
        self.assertEqual(texts(screen), ["3"])
        self.assertEqual(screen.scrolled_off, 0)

    def test_growing_on_the_alternate_screen(self) -> None:
        """On the alternate screen, growing brings back the main screen's
        scrollback but leaves the cursor where it was."""
        screen = Screen(columns=5, lines=2)
        screen.feed("1\r\n2\r\n3\x1b[?1049h\x1b[2;1H")
        screen.resize(columns=5, lines=3)
        self.assertEqual(screen.cursor, (1, 0))
        screen.feed("\x1b[?1049l")
        self.assertEqual(texts(screen), ["1", "2", "3"])

    def test_saved_cursors_are_kept_on_the_screen(self) -> None:
        """A saved cursor off the new screen is brought onto it."""
        screen = Screen(columns=10, lines=5)
        screen.feed("\x1b[5;10H\x1b7")
        screen.resize(columns=4, lines=2)
        screen.feed("\x1b8")
        self.assertEqual(screen.cursor, (1, 3))


class EncodeEdgeTests(unittest.TestCase):
    """Keys and mouse events with nothing, or something odd, to send."""

    def test_plus_key(self) -> None:
        """A key name ending in ``++`` is the plus key with modifiers."""
        self.assertEqual(encode_key("alt++"), b"\x1b+")
        self.assertEqual(encode_key("shift+a"), b"A")
        self.assertEqual(encode_key("alt+space"), b"\x1b ")
        self.assertIsNone(encode_key("ctrl+"))

    def test_mouse_events_with_no_report(self) -> None:
        """An unknown wheel or button sends nothing."""
        modes = {1000, 1006}
        self.assertIsNone(
            encode_mouse(MouseEvent("scroll", "sideways", 0, 0), 0, 0, modes)
        )
        self.assertIsNone(encode_mouse(MouseEvent("press", "back", 0, 0), 0, 0, modes))
        self.assertEqual(
            encode_mouse(MouseEvent("drag", "left", 0, 0), 0, 0, {1002}),
            b"\x1b[M@!!",
        )


class EncodeKeyTests(unittest.TestCase):
    """``encode_key``, in normal and application cursor key modes."""

    def test_characters(self) -> None:
        """Characters are sent as UTF-8."""
        self.assertEqual(encode_key("a"), b"a")
        self.assertEqual(encode_key("A"), b"A")
        self.assertEqual(encode_key(" "), b" ")
        self.assertEqual(encode_key("\N{POUND SIGN}"), "\N{POUND SIGN}".encode())

    def test_plain_keys(self) -> None:
        """Enter, Tab, Backspace and Escape."""
        table = {
            "enter": b"\r",
            "tab": b"\t",
            "shift+tab": b"\x1b[Z",
            "backspace": b"\x7f",
            "ctrl+backspace": b"\x08",
            "escape": b"\x1b",
            "alt+enter": b"\x1b\r",
        }
        for key, sent in table.items():
            with self.subTest(key=key):
                self.assertEqual(encode_key(key), sent)

    def test_ctrl_and_alt(self) -> None:
        """Ctrl gives the C0 controls; Alt puts ESC in front."""
        table = {
            "ctrl+a": b"\x01",
            "ctrl+c": b"\x03",
            "ctrl+z": b"\x1a",
            "ctrl+space": b"\x00",
            "ctrl+]": b"\x1d",
            "ctrl+_": b"\x1f",
            "alt+b": b"\x1bb",
            "alt+B": b"\x1bB",
            "alt+.": b"\x1b.",
            "alt+ctrl+d": b"\x1b\x04",
        }
        for key, sent in table.items():
            with self.subTest(key=key):
                self.assertEqual(encode_key(key), sent)

    def test_cursor_keys(self) -> None:
        """CSI normally, SS3 in application mode, CSI 1;m with modifiers."""
        self.assertEqual(encode_key("up"), b"\x1b[A")
        self.assertEqual(encode_key("left", app_cursor_keys=True), b"\x1bOD")
        self.assertEqual(encode_key("home"), b"\x1b[H")
        self.assertEqual(encode_key("end", app_cursor_keys=True), b"\x1bOF")
        self.assertEqual(encode_key("shift+up"), b"\x1b[1;2A")
        self.assertEqual(encode_key("ctrl+right", app_cursor_keys=True), b"\x1b[1;5C")
        self.assertEqual(encode_key("shift+alt+ctrl+down"), b"\x1b[1;8B")

    def test_editing_and_function_keys(self) -> None:
        """Insert, Delete, PgUp, PgDn and F1 to F12, with modifiers."""
        table = {
            "insert": b"\x1b[2~",
            "delete": b"\x1b[3~",
            "pageup": b"\x1b[5~",
            "ctrl+pagedown": b"\x1b[6;5~",
            "f1": b"\x1bOP",
            "f4": b"\x1bOS",
            "shift+f1": b"\x1b[1;2P",
            "f5": b"\x1b[15~",
            "f10": b"\x1b[21~",
            "f12": b"\x1b[24~",
            "alt+f5": b"\x1b[15;3~",
        }
        for key, sent in table.items():
            with self.subTest(key=key):
                self.assertEqual(encode_key(key), sent)

    def test_keys_with_no_bytes(self) -> None:
        """Unknown keys and modifiers send nothing."""
        for key in ("unknown(99x)", "hyper+a", "ctrl+\N{POUND SIGN}", "f99"):
            with self.subTest(key=key):
                self.assertIsNone(encode_key(key))


class EncodeMouseTests(unittest.TestCase):
    """``encode_mouse``: mouse reports, as a program asked for them."""

    SGR = {1000, 1002, 1006}

    def test_sgr_reports(self) -> None:
        """SGR reports."""
        table = [
            (MouseEvent("press", "left", 0, 0), b"\x1b[<0;6;3M"),
            (MouseEvent("release", "left", 0, 0), b"\x1b[<0;6;3m"),
            (MouseEvent("press", "right", 0, 0), b"\x1b[<2;6;3M"),
            (MouseEvent("drag", "middle", 0, 0), b"\x1b[<33;6;3M"),
            (MouseEvent("scroll", "up", 0, 0), b"\x1b[<64;6;3M"),
            (MouseEvent("scroll", "down", 0, 0), b"\x1b[<65;6;3M"),
            (
                MouseEvent("press", "left", 0, 0, shift=True, alt=True, ctrl=True),
                b"\x1b[<28;6;3M",
            ),
        ]
        for event, sent in table:
            with self.subTest(event=event):
                self.assertEqual(encode_mouse(event, 2, 5, self.SGR), sent)

    def test_original_form(self) -> None:
        """The original form."""
        modes = {1000}
        press = MouseEvent("press", "left", 0, 0)
        self.assertEqual(encode_mouse(press, 2, 5, modes), b"\x1b[M &#")
        release = MouseEvent("release", "right", 0, 0)
        self.assertEqual(encode_mouse(release, 0, 0, modes), b"\x1b[M#!!")
        self.assertIsNone(encode_mouse(press, 0, 223, modes))
        self.assertEqual(encode_mouse(press, 0, 223, {1000, 1006}), b"\x1b[<0;224;1M")

    def test_only_what_was_asked_for(self) -> None:
        """Only what was asked for."""
        drag = MouseEvent("drag", "left", 0, 0)
        move = MouseEvent("move", "none", 0, 0)
        self.assertIsNone(encode_mouse(MouseEvent("press", "left", 0, 0), 0, 0, {1006}))
        self.assertIsNone(encode_mouse(drag, 0, 0, {1000, 1006}))
        self.assertIsNone(encode_mouse(move, 0, 0, {1002, 1006}))
        self.assertEqual(encode_mouse(move, 0, 0, {1003, 1006}), b"\x1b[<35;1;1M")


if __name__ == "__main__":
    unittest.main()
