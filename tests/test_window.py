"""Tests for Window drawing: its shadow, footer and title, and double-clicking the
system menu."""

# pylint: disable=protected-access

import unittest
from typing import cast
from unittest import mock

from dasha.canvas import Canvas, Rect
from dasha.client import ClientManager
from dasha.desktop import Desktop
from dasha.dialog import Dialog
from dasha.events import MouseEvent
from dasha.hosting import AppServer
from dasha.manager import PresentationManager
from dasha.menu import Menu, MenuBar, MenuItem
from dasha.protocol import ProtocolError
from dasha.remote import MAX_FOOTER, MAX_FOOTER_PARTS
from dasha.style import BLACK, BRIGHT_BLACK, Style
from dasha.terminal import Terminal
from dasha.window import DOUBLE, SINGLE, Window
from dasha.widgets import Button

from tests.hosted_apps import Hello
from tests.support import hosted, pipe
from tests.test_dialog import state
from tests.test_hosting import WELCOME, drain, of_type
from tests.test_manager import FakeTerminal


class WindowTests(unittest.TestCase):
    """Frames, titles and content."""

    def test_active_window_has_double_frame_and_title(self) -> None:
        """The active window uses the double border with a centred title."""
        canvas = Canvas(12, 4)
        Window("Hi", Rect(0, 0, 4, 12), ["text"]).paint(canvas, active=True)
        h = DOUBLE.horizontal
        self.assertEqual(
            canvas.text(0),
            DOUBLE.top_left + h * 3 + " Hi " + h * 3 + DOUBLE.top_right,
        )
        self.assertEqual(
            canvas.text(1), DOUBLE.vertical + " text     " + DOUBLE.vertical
        )
        self.assertEqual(
            canvas.text(3), DOUBLE.bottom_left + h * 10 + DOUBLE.bottom_right
        )

    def test_inactive_window_has_single_frame(self) -> None:
        """Windows that are not active use the single border."""
        canvas = Canvas(6, 3)
        Window("", Rect(0, 0, 3, 6)).paint(canvas, active=False)
        self.assertEqual(canvas.text(1), SINGLE.vertical + "    " + SINGLE.vertical)

    def test_content_is_clipped_to_interior(self) -> None:
        """Long lines and extra lines stay inside the frame."""
        canvas = Canvas(8, 4)
        window = Window("", Rect(0, 0, 4, 8), ["a long line", "two", "three"])
        window.paint(canvas, active=True)
        self.assertEqual(canvas.text(1)[1:-1], " a lon")
        self.assertEqual(canvas.text(2)[1:-1], " two  ")
        self.assertEqual(canvas.text(3)[0], DOUBLE.bottom_left)

    def test_window_partly_off_screen(self) -> None:
        """A window hanging off the canvas edge is clipped, not an error."""
        canvas = Canvas(5, 3)
        Window("", Rect(1, 2, 4, 6)).paint(canvas, active=True)
        self.assertEqual(canvas.text(1)[2:], DOUBLE.top_left + DOUBLE.horizontal * 2)

    def test_title_bar_and_move_to(self) -> None:
        """The title bar is the top row; moving keeps the size."""
        window = Window("x", Rect(2, 3, 5, 10))
        self.assertEqual(window.title_bar, Rect(2, 3, 1, 10))
        window.move_to(-1, 70)
        self.assertEqual(window.rect, Rect(-1, 70, 5, 10))

    def test_too_small_window_rejected(self) -> None:
        """A window must be large enough for its frame."""
        with self.assertRaises(ValueError):
            Window("x", Rect(0, 0, 1, 5))


class WindowEdgeTests(unittest.TestCase):
    """Windows on their own."""

    def setUp(self) -> None:
        self.window = Window("W", Rect(1, 2, 8, 30))

    def test_restoring_one_that_is_not_maximised(self) -> None:
        """Left as it is."""
        self.window.unmaximise()
        self.assertEqual(self.window.rect, Rect(1, 2, 8, 30))
        self.assertEqual(self.window.restored_rect, Rect(1, 2, 8, 30))

    def test_focus_with_nothing_to_focus(self) -> None:
        """Nothing happens."""
        self.window.focus_next()
        self.window.focus_next(-1)

    def test_its_shadow(self) -> None:
        """Beside and below it."""
        self.assertEqual(len(self.window.shadow_rects), 2)


class WindowFocusAndScrollTests(unittest.TestCase):
    """Windows, in the rarer cases."""

    def test_the_first_focus(self) -> None:
        """Nothing loses it."""
        window = Window("W", Rect(1, 2, 8, 30))
        button = window.add(Button("&Go", 1, 1))
        window._focus = None
        window.focus(button)
        self.assertIs(window.focused, button)

    def test_a_horizontal_scroll_bar_pressed(self) -> None:
        """Scrolls sideways."""
        window = Window("W", Rect(1, 2, 8, 30))
        scroll_bar = mock.Mock()
        scroll_bar.vertical = False
        scroll_bar.step.return_value = 2
        with mock.patch.object(window, "scroll_by") as scrolled:
            window.press_scroll_bar(scroll_bar, "arrow")
        scrolled.assert_called_once_with(0, 2)


SHADE = Desktop.pattern
SHADOW = Style(foreground=BRIGHT_BLACK, background=BLACK)


class RestyleTests(unittest.TestCase):
    """Canvas.restyle keeps characters and changes styles."""

    def test_restyle_keeps_characters(self) -> None:
        """Only the style changes, and only inside the (clipped) rectangle."""
        canvas = Canvas(4, 2)
        canvas.write(0, 0, "abcd")
        canvas.restyle(Rect(0, 2, 5, 5), SHADOW)
        self.assertEqual(canvas.text(0), "abcd")
        self.assertEqual(canvas.cell(0, 1)[1], Style())
        self.assertEqual(canvas.cell(0, 2), ("c", SHADOW))
        self.assertEqual(canvas.cell(1, 3), (" ", SHADOW))


class ShadowShapeTests(unittest.TestCase):
    """The shadow's position and look."""

    def setUp(self) -> None:
        # A 3x5 window at row 1, column 1 on a desktop-patterned canvas.
        self.canvas = Canvas(10, 6)
        self.canvas.fill(self.canvas.bounds, SHADE)
        self.window = Window("", Rect(1, 1, 3, 5))
        self.window.paint(self.canvas, active=True)

    def shadowed(self) -> list[str]:
        """The canvas as a map: '#' for shadow cells, '.' otherwise."""
        return [
            "".join(
                "#" if self.canvas.cell(row, column)[1] == SHADOW else "."
                for column in range(self.canvas.width)
            )
            for row in range(self.canvas.height)
        ]

    def test_shadow_is_one_row_below_and_two_columns_right(self) -> None:
        """A square-looking shadow: offset one row down and two columns right."""
        self.assertEqual(
            self.shadowed(),
            [
                "..........",
                "..........",
                "......##..",
                "......##..",
                "...#####..",
                "..........",
            ],
        )

    def test_shadow_keeps_what_is_underneath(self) -> None:
        """Shadowed cells keep their character, in dark grey on black."""
        self.assertEqual(self.canvas.cell(4, 3), (SHADE, SHADOW))
        self.assertEqual(self.canvas.cell(2, 7), (SHADE, SHADOW))

    def test_shadow_can_be_turned_off(self) -> None:
        """A shadow_style of None draws no shadow."""

        class Flat(Window):
            """A window without a shadow."""

            shadow_style = None

        canvas = Canvas(10, 6)
        Flat("", Rect(1, 1, 3, 5)).paint(canvas, active=True)
        self.assertEqual(canvas.cell(4, 3)[1], Style())


class ShadowLayeringTests(unittest.TestCase):
    """Shadows fall on windows behind, but never on the bars."""

    def setUp(self) -> None:
        self.back = Window("Back", Rect(1, 0, 6, 20))
        self.front = Window("Front", Rect(2, 2, 3, 6))
        self.manager = PresentationManager(windows=[self.back, self.front])
        self.manager.handle_resize(30, 8)
        self.canvas = Canvas(30, 8)

    def test_shadow_falls_on_window_behind(self) -> None:
        """The front window's shadow darkens the back window's body."""
        self.manager.compose(self.canvas)
        self.assertEqual(self.canvas.cell(5, 5), (" ", SHADOW))
        self.assertEqual(self.canvas.cell(3, 8), (" ", SHADOW))

    def test_window_in_front_covers_shadow_of_window_behind(self) -> None:
        """A shadow is painted before the windows in front of it."""
        self.manager.bring_to_front(self.back)
        self.manager.compose(self.canvas)
        self.assertNotEqual(self.canvas.cell(5, 5)[1], SHADOW)

    def test_status_bar_is_on_top_of_shadows(self) -> None:
        """A shadow reaching the bottom row leaves the status bar untouched."""
        self.manager.compose(self.canvas)
        bottom_row = self.canvas.height - 1
        status_bar = self.manager.status_bar
        styles = (status_bar.style, status_bar.key_style)
        for column in range(self.canvas.width):  # the bar's own colours only
            self.assertIn(self.canvas.cell(bottom_row, column)[1], styles)
        # The back window's shadow is just above the bar, on the desktop.
        self.assertEqual(self.canvas.cell(bottom_row - 1, 21), (SHADE, SHADOW))

    def test_open_menu_is_on_top_of_shadows(self) -> None:
        """A drop-down covers any shadow beneath it."""
        self.manager.compose(self.canvas)
        self.assertEqual(self.canvas.cell(3, 8)[1], SHADOW)  # front's shadow
        self.manager.handle_event("f10")  # system menu: rows 1-3, columns 0-15
        self.manager.compose(self.canvas)
        self.assertNotEqual(self.canvas.cell(3, 8)[1], SHADOW)


def shadow_map(canvas: Canvas) -> list[str]:
    """The canvas as a map of shadow cells.

    :param canvas: The canvas.
    """
    return [
        "".join(
            "#" if canvas.cell(row, column)[1] == SHADOW else "."
            for column in range(canvas.width)
        )
        for row in range(canvas.height)
    ]


class MenuShadowTests(unittest.TestCase):
    """Drop-down menus cast the same shadow as windows; the bar casts none."""

    def setUp(self) -> None:
        self.menu_bar = MenuBar()
        self.menu_bar.set_menus(
            [Menu("&File", [MenuItem("&Open", print), MenuItem("&Save", print)])]
        )
        self.canvas = Canvas(14, 7)
        self.canvas.fill(self.canvas.bounds, SHADE)

    def paint(self) -> None:
        """Paint the shadow and then the bar, as the manager does."""
        self.menu_bar.paint_shadow(self.canvas)
        self.menu_bar.paint(self.canvas)

    def test_open_menu_shadow_shape(self) -> None:
        """One row below and two columns right of the drop-down."""
        self.menu_bar.open(0)
        self.paint()
        rect = self.menu_bar.dropdown_rect(14)
        self.assertEqual(rect, Rect(1, 0, 4, 10))  # with its blank side columns
        self.assertEqual(
            shadow_map(self.canvas),
            [
                "..............",  # the bar: no shadow
                "..............",
                "..........##..",
                "..........##..",
                "..........##..",
                "..##########..",
                "..............",
            ],
        )
        self.assertEqual(self.canvas.cell(5, 4), (SHADE, SHADOW))

    def test_closed_menu_casts_no_shadow(self) -> None:
        """With no drop-down open there is nothing to cast a shadow."""
        self.paint()
        self.assertNotIn("#", "".join(shadow_map(self.canvas)))

    def test_menu_shadow_can_be_turned_off(self) -> None:
        """shadow_style = None on a subclass removes the shadow."""

        class FlatMenuBar(MenuBar):
            """A menu bar without drop-down shadows."""

            shadow_style = None

        self.menu_bar = FlatMenuBar()
        self.menu_bar.set_menus([Menu("&File", [MenuItem("&Open", print)])])
        self.menu_bar.open(0)
        self.paint()
        self.assertNotIn("#", "".join(shadow_map(self.canvas)))


class MenuShadowLayeringTests(unittest.TestCase):
    """The drop-down's shadow falls on windows but never on the status bar."""

    def test_shadow_on_window_but_not_status_bar(self) -> None:
        """On a short screen the shadow stops at the status bar."""
        window = Window("W", Rect(1, 0, 5, 40))
        manager = PresentationManager(windows=[window])
        manager.handle_resize(40, 9)
        # The system menu (Config..., Prompt, Help, -, Shutdown):
        # rows 1-7.
        manager.handle_event("f10")
        rect = manager.menu_bar.dropdown_rect(40)
        assert rect is not None
        canvas = Canvas(40, 9)
        manager.compose(canvas)
        # The right-hand strip darkens the window's body...
        self.assertEqual(canvas.cell(2, rect.right)[1], SHADOW)
        # ...but the bottom strip would be on the status bar row: untouched.
        status_row = 8
        self.assertEqual(rect.bottom, status_row)
        for column in range(40):
            self.assertEqual(
                canvas.cell(status_row, column)[1], manager.status_bar.style
            )


SUN = "\N{WHITE SUN WITH RAYS}"


def bottom(window: Window, active: bool = True) -> str:
    """The window's bottom edge.

    :param window: The window.
    :param active: Whether it is drawn active.
    """
    canvas = Canvas(window.rect.right, window.rect.bottom)
    window.paint(canvas, active)
    return canvas.text(window.rect.bottom - 1)[window.rect.column :]


class _Footed(Window):
    """A window with a computed footer.

    :param rect: Position and size.
    :param lines: Lines of text.
    """

    def __init__(self, rect: Rect, lines: list[str]) -> None:
        super().__init__("W", rect, lines, resizable=True)
        self.place = "1:1"

    def footer_parts(self) -> list[str]:
        return [self.place]


class FooterTests(unittest.TestCase):
    """The footer on the frame."""

    def test_none_by_default(self) -> None:
        """A window has no footer unless given one."""
        window = Window("W", Rect(0, 0, 4, 20), resizable=True)
        self.assertEqual(window.footer, [])
        self.assertEqual(bottom(window), "╚" + "═" * 17 + "─┘")

    def test_shown_at_the_left(self) -> None:
        """``╚═ text ═══─┘``, in the frame's colours."""
        window = Window("W", Rect(0, 0, 4, 20), resizable=True)
        window.footer = ["12:3"]
        self.assertEqual(bottom(window), "╚═ 12:3 " + "═" * 10 + "─┘")

    def test_parts_parted_by_the_frame_line(self) -> None:
        """Parts are separated by the frame line."""
        window = Window("W", Rect(0, 0, 4, 24), resizable=True)
        window.footer = [SUN, "", "1:1"]
        self.assertTrue(bottom(window).startswith(f"╚═ {SUN} ═ 1:1 ═"))
        inactive = window.inactive_border.horizontal
        self.assertTrue(
            bottom(window, active=False).startswith(
                f"{window.inactive_border.bottom_left}{inactive} {SUN} {inactive} 1:1"
            )
        )
        window.adjusting = True
        moving = window.adjusting_border.horizontal
        self.assertIn(f" {SUN} {moving} 1:1 ", bottom(window))
        canvas = Canvas(24, 4)
        window.paint(canvas, True)
        self.assertEqual(canvas.cell(3, 5)[1], window.adjusting_frame_style)

    def test_scroll_bar_after_it(self) -> None:
        """The scroll bar follows the footer."""
        window = Window("W", Rect(0, 0, 4, 26), ["x" * 40], resizable=True)
        window.footer = [SUN, "1:1"]
        edge = bottom(window)
        self.assertTrue(edge.startswith(f"╚═ {SUN} ═ 1:1 ═◄"), edge)
        self.assertTrue(edge.endswith("►─┘"), edge)
        _, horizontal = window.scroll_bars
        assert horizontal is not None
        self.assertEqual(horizontal.column, 12)
        self.assertEqual(window.scroll_bar_at(3, 12), (horizontal, "back"))

    def test_grows_with_its_text(self) -> None:
        """A longer footer takes more of the edge, the bar the rest."""
        window = _Footed(Rect(0, 0, 4, 30), ["x" * 60])
        short = bottom(window)
        window.place = "1000:2000"
        long = bottom(window)
        self.assertTrue(long.startswith("╚═ 1000:2000 ═◄"), long)
        self.assertEqual(len(short), len(long))
        track = "▒■"
        self.assertLess(
            sum(long.count(c) for c in track), sum(short.count(c) for c in track)
        )

    def test_gone_when_too_narrow(self) -> None:
        """The footer goes when too narrow."""
        window = Window("W", Rect(0, 0, 4, 18), ["x" * 40], resizable=True)
        window.footer = [SUN, "123:45"]  # 10 cells: needs 10 + 9 = 19 with a bar
        self.assertEqual(window.shown_footer, [])
        self.assertTrue(bottom(window).startswith("╚═◄"))
        window.resize(19, 4)
        self.assertEqual(window.shown_footer, [SUN, "123:45"])
        alone = Window("W", Rect(0, 0, 4, 16), resizable=True)
        alone.footer = [SUN, "123:45"]  # needs 10 + 7 = 17 without a bar
        self.assertEqual(alone.shown_footer, [])
        alone.resize(17, 4)
        self.assertEqual(bottom(alone), f"╚═ {SUN} ═ 123:45 ═─┘")


class RemoteFooterTests(unittest.TestCase):
    """An application in a process of its own sends its footer."""

    def test_sent_with_the_window(self) -> None:
        """The client sends ``footer_parts``, and again as they change."""
        desktop, app_end = pipe()
        manager = ClientManager(app_end, WELCOME)
        self.addCleanup(manager.stop_listening)
        window = manager.launch(Hello).windows[0]
        window.footer = ["1:1"]
        manager.flush()
        (sent,) = of_type(drain(desktop), "window")
        self.assertEqual(sent["footer"], ["1:1"])
        window.footer = [SUN, "1:1"]
        manager.flush()
        self.assertEqual(of_type(drain(desktop), "window")[0]["footer"], [SUN, "1:1"])

    def test_shown_on_the_desktop(self) -> None:
        """A hosted footer on the desktop."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        server = AppServer(manager)
        manager.server = server
        self.addCleanup(server.stop_all)
        host, _ = hosted(server, "Hello")
        parts = ["7:\n9" + "x" * 100] * (MAX_FOOTER_PARTS + 3)
        host.handle({**state(id=1), "footer": parts})
        window = host.windows[1]
        self.assertEqual(
            window.footer, [("7: 9" + "x" * 100)[:MAX_FOOTER]] * MAX_FOOTER_PARTS
        )
        with self.assertRaises(ProtocolError):  # which ends it, as any does
            host.handle({**state(id=1), "footer": "1:1"})


def title_at(window: Window, active: bool = True) -> int:
    """The column the title starts at.

    :param window: The window.
    :param active: Whether it is drawn active.
    """
    canvas = Canvas(window.rect.right + 1, window.rect.bottom + 1)
    window.paint(canvas, active)
    return canvas.text(window.rect.row).index(f" {window.title} ")


class TitleTests(unittest.TestCase):
    """Titles sit in the middle of the frame, whatever the buttons."""

    def test_dialog_title_is_centred(self) -> None:
        """A dialog's close button no longer pushes its title right."""
        dialog = Dialog("Exit", 40, 8)
        start = title_at(dialog)
        self.assertEqual(start, (40 - len(" Exit ")) // 2)
        self.assertEqual(start + len(" Exit ") // 2, 20)  # its middle

    def test_same_place_active_or_not(self) -> None:
        """The title does not move as buttons come and go."""
        window = Window("Notes", Rect(0, 0, 6, 30), closable=True, maximisable=True)
        self.assertEqual(title_at(window, True), title_at(window, False))
        self.assertEqual(title_at(window), (30 - len(" Notes ")) // 2)

    def test_moves_aside_for_a_button(self) -> None:
        """A long title in a narrow window keeps clear of the buttons."""
        window = Window("A longer title", Rect(0, 0, 4, 22), closable=True)
        start = title_at(window)
        self.assertGreaterEqual(start, 5)  # past ╔═[■]
        self.assertLessEqual(start + len(" A longer title "), 21)


class SystemMenuDoubleClickTests(unittest.TestCase):
    """Double-clicking ≡ asks to shut down, like its Exit item."""

    def run_with(self, inputs: list[str], confirm_exit: bool = True) -> FakeTerminal:
        """Run a manager on scripted input.

        :param inputs: Input to read.
        :param confirm_exit: Whether exit asks first.
        """
        terminal = FakeTerminal(inputs, sizes=[(60, 20)])
        manager = PresentationManager()
        manager.double_click_time, manager.confirm_exit = 60.0, confirm_exit
        manager.run(cast(Terminal, terminal))
        self.assertFalse(manager.is_running)
        return terminal

    CLICK = "\x1b[<0;3;1M\x1b[<0;3;1m"  # on ≡, row 0 column 2

    def test_double_click_asks_then_shuts_down(self) -> None:
        """The Shutdown dialog appears; Enter (Shutdown) leaves."""
        terminal = self.run_with([self.CLICK, self.CLICK, "\r", "never read"])
        self.assertEqual(terminal.inputs, ["never read"])
        self.assertIn("Shutdown", terminal.output.getvalue())

    def test_cancel_stays(self) -> None:
        """Cancelling the dialog stays in Dasha Framework, with the menu closed."""
        terminal = self.run_with([self.CLICK, self.CLICK, "\x1b", "", "\x11", "\r"])
        self.assertEqual(terminal.inputs, [])

    def test_without_confirmation(self) -> None:
        """With confirm_exit off, a double-click leaves at once."""
        terminal = self.run_with(
            [self.CLICK, self.CLICK, "never read"], confirm_exit=False
        )
        self.assertEqual(terminal.inputs, ["never read"])

    def test_single_click_just_opens_the_menu(self) -> None:
        """One click opens the system menu as before."""
        manager = PresentationManager()
        manager.handle_resize(60, 20)
        manager.handle_event(MouseEvent("press", "left", 0, 2))
        self.assertTrue(manager.menu_bar.is_open)
        self.assertIs(manager.menu_bar.open_menu, manager.system_menu)


if __name__ == "__main__":
    unittest.main()
