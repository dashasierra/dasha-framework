"""Tests for Window drawing: its shadow, footer, title and colours, double-clicking the
system menu, and maximising, minimising, restoring, resizing and moving windows."""

# pylint: disable=too-many-lines

# pylint: disable=protected-access

import unittest
from typing import cast
from unittest import mock

from dasha import theme
from dasha.canvas import Canvas, Rect
from dasha.client import ClientManager, colours_of
from dasha.desktop import Desktop
from dasha.dialog import Dialog
from dasha.events import MouseEvent, PasteEvent
from dasha.hosting import AppServer, AppHost
from dasha.manager import PresentationManager
from dasha.menu import Menu, MenuBar, MenuItem
from dasha.protocol import ProtocolError, encode_style
from dasha.remote import MAX_FOOTER, MAX_FOOTER_PARTS, RemoteWindow
from dasha.shortcuts import Shortcuts, ShortcutsError
from dasha.style import BLACK, BRIGHT_BLACK, Style, BRIGHT_WHITE, RED
from dasha.terminal import Terminal
from dasha.window import DOUBLE, SINGLE, Window
from dasha.widgets import Button, TextBox

from tests.hosted_apps import Hello
from tests.support import hosted, pipe
from tests.test_dialog import state
from tests.test_hosting import WELCOME, drain, of_type
from tests.test_manager import FakeTerminal
from tests.test_theme import ThemeIsolation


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


DARK = Style(foreground=BRIGHT_WHITE, background=BLACK)
LOUD = Style(foreground=RED, background=BLACK)


class _DarkWindow(Window):
    """A window whose class chooses its frame and body colours."""

    frame_style = DARK
    body_style = DARK


class ColoursSentTests(unittest.TestCase):
    """What the application tells the desktop."""

    def test_none_unless_chosen(self) -> None:
        """Windows and dialogs in the theme's colours send none."""
        self.assertEqual(colours_of(Window("W", Rect(0, 0, 5, 20))), {})
        self.assertEqual(colours_of(Dialog("D", 20, 5)), {})

    def test_a_class_or_a_window_chooses(self) -> None:
        """From a subclass's attributes, or one window's."""
        self.assertEqual(
            colours_of(_DarkWindow("W", Rect(0, 0, 5, 20))),
            {"frame_style": encode_style(DARK), "body_style": encode_style(DARK)},
        )
        dialog = Dialog("D", 20, 5)
        dialog.button_style = LOUD
        self.assertEqual(colours_of(dialog), {"button_style": encode_style(LOUD)})

    def test_sent_with_the_window_and_as_they_change(self) -> None:
        """They go with the window, and again when they change."""
        desktop, app_end = pipe()
        manager = ClientManager(app_end, WELCOME)
        self.addCleanup(manager.stop_listening)
        window = manager.launch(Hello).windows[0]
        manager.flush()
        self.assertEqual(of_type(drain(desktop), "window")[0]["colours"], {})
        window.frame_style = DARK
        manager.flush()
        self.assertEqual(
            of_type(drain(desktop), "window")[0]["colours"],
            {"frame_style": encode_style(DARK)},
        )


class ColoursShownTests(ThemeIsolation):
    """What the desktop does with them."""

    def setUp(self) -> None:
        super().setUp()
        self.manager = PresentationManager()
        self.manager.handle_resize(80, 24)
        server = AppServer(self.manager)
        self.manager.server = server
        self.addCleanup(server.stop_all)
        self.host: AppHost = hosted(server, "Hello")[0]

    def window(self, **changes: object) -> RemoteWindow:
        """The window after an application message.

        :param changes: Fields to change.
        """
        self.host.handle(state(id=1, **changes))
        window = self.host.windows[1]
        assert isinstance(window, RemoteWindow)
        return window

    def frame(self, window: RemoteWindow) -> Style:
        """The top edge's style, drawn active.

        :param window: The window.
        """
        canvas = Canvas(80, 24)
        window.paint(canvas, True)
        return canvas.cell(window.rect.row, window.rect.column + 6)[1]

    def test_the_frame_is_drawn_in_them(self) -> None:
        """Frame, body and the rest, each only as chosen."""
        window = self.window(colours={"frame_style": encode_style(DARK)})
        self.assertEqual(self.frame(window), DARK)
        self.assertEqual(window.body_style, Window.body_style)

    def test_with_none_sent_the_theme(self) -> None:
        """With none sent, the theme's."""
        window = self.window()
        self.assertEqual(self.frame(window), Window.frame_style)
        self.window(colours={"frame_style": encode_style(DARK)})
        self.window(colours={})
        self.assertEqual(self.frame(window), Window.frame_style)

    def test_a_dialogs_others_stay_a_dialogs(self) -> None:
        """Whatever a dialog does not choose is the theme's for a dialog."""
        window = self.window(
            look="dialog", colours={"button_style": encode_style(LOUD)}
        )
        self.assertEqual(window.button_style, LOUD)
        self.assertEqual(window.frame_style, Dialog.frame_style)

    def test_a_new_theme_changes_only_the_others(self) -> None:
        """Its own colours stay through a change of theme."""
        window = self.window(colours={"frame_style": encode_style(DARK)})
        self.manager.set_theme("dark")
        self.assertEqual(window.frame_style, DARK)
        self.assertEqual(window.body_style, theme.DARK_THEME["window.body"])

    def test_only_the_frames_colours_are_taken(self) -> None:
        """Only frame colours are taken."""
        window = self.window(colours={"modal": encode_style(DARK), "host": "x"})
        self.assertFalse(window.modal)
        self.assertIs(window.host, self.host)

    def test_bad_colours_are_refused(self) -> None:
        """Bad colours are refused."""
        self.window()
        with self.assertRaises(ProtocolError):
            self.window(colours="black")
        with self.assertRaises(ProtocolError):
            self.window(colours={"frame_style": [999, 0, False, False, False]})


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
