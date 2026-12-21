"""Tests for the cosmetic changes and colour themes, and for changing theme while
running."""

# pylint: disable=too-many-lines

# pylint: disable=protected-access

import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from dasha import theme, registry
from dasha.__main__ import main
from dasha.canvas import SHADOW_BLANKS, Canvas, Rect
from dasha.client import ClientManager
from dasha.dialog import Dialog, MenuPopup
from dasha.events import MouseEvent
from dasha.hosting import AppHost, AppServer
from dasha.manager import PresentationManager
from dasha.menu import Menu, MenuBar, MenuItem
from dasha.protocol import ProtocolError
from dasha.registry import read_theme_setting, save_theme_setting
from dasha.remote import RemoteWindow
from dasha.settings import ConfigurationDialog
from dasha.statusbar import StatusBar
from dasha.style import (
    BLUE,
    RED,
    SHADOW,
    Rgb,
    Style,
    terminal_has_colours,
    BLACK,
    BRIGHT_WHITE,
    GREEN,
    WHITE,
)
from dasha.widgets import (
    AutoCompleteBox,
    Button,
    CheckBoxes,
    Column,
    ColumnBar,
    ComboBox,
    GroupBox,
    Label,
    ListBox,
    Paragraph,
    PasswordBox,
    ProgressBar,
    RadioButtons,
    Slider,
    SpinBox,
    Splitter,
    Switch,
    Table,
    Tabs,
    TextArea,
    TextBox,
    TreeNode,
    TreeView,
)
from dasha.window import Window

from tests.hosted_apps import Hello
from tests.support import hosted, pipe
from tests.test_dialog import state
from tests.test_hosting import WELCOME, drain, of_type


class ThemeIsolation(unittest.TestCase):
    """Restore the theme after each test: themes change class attributes."""

    def setUp(self) -> None:
        saved = theme.current_theme()
        self.addCleanup(theme.apply_theme, saved)


class MenuPaddingTests(unittest.TestCase):
    """Drop-down menus have a blank column outside each side of the frame."""

    def test_padding_is_not_an_item(self) -> None:
        """Clicking the blank side column chooses nothing; inside does."""
        chosen: list[str] = []
        menu_bar = MenuBar()
        menu_bar.set_menus(
            [Menu("&File", [MenuItem("&Open", lambda: chosen.append("o"))])]
        )
        menu_bar.open(0)
        rect = menu_bar.dropdown_rect(40)
        assert rect is not None
        menu_bar.handle_mouse(MouseEvent("press", "left", 2, rect.column), 40)
        menu_bar.handle_mouse(MouseEvent("press", "left", 2, rect.right - 1), 40)
        self.assertEqual(chosen, [])
        self.assertTrue(menu_bar.is_open)
        menu_bar.handle_mouse(MouseEvent("press", "left", 2, rect.column + 2), 40)
        self.assertEqual(chosen, ["o"])


class ShadowBlankingTests(unittest.TestCase):
    """Shadows draw spaces over block characters."""

    def test_blocks_become_spaces(self) -> None:
        """▄▀█▌▐ under a shadow become spaces; other characters stay."""
        canvas = Canvas(12, 3)
        canvas.write(1, 0, "".join(sorted(SHADOW_BLANKS)) + "x\N{LIGHT SHADE}")
        canvas.cast_shadow(Rect(0, -10, 1, 20), SHADOW, width=0, height=1)
        self.assertEqual(canvas.text(1)[:7], "     x\N{LIGHT SHADE}")
        self.assertEqual(canvas.cell(1, 0), (" ", SHADOW))
        self.assertEqual(canvas.cell(1, 5), ("x", SHADOW))

    def test_button_shadow_under_window_shadow(self) -> None:
        """A window's shadow over a button's shadow leaves plain dark spaces."""
        behind = Window("Behind", Rect(1, 0, 8, 30))
        behind.add(Button("OK", 4, 6))  # its shadow row is screen row 6
        front = Window("Front", Rect(1, 0, 5, 12))  # bottom shadow on row 6
        manager = PresentationManager(windows=[behind, front])
        manager.handle_resize(40, 12)
        canvas = Canvas(40, 12)
        manager.compose(canvas)
        self.assertEqual(canvas.cell(6, 8), (" ", SHADOW))


class TitleButtonColourTests(unittest.TestCase):
    """Brackets in the frame's colours, symbols in the button colours."""

    def test_window_and_dialog(self) -> None:
        """[■] and [↓]: the brackets match the frame on windows and dialogs."""
        for window in (
            Window("W", Rect(0, 0, 4, 30), closable=True, minimisable=True),
            Dialog("D", 30, 4),
        ):
            canvas = Canvas(30, 4)
            window.paint(canvas, active=True)
            for action, cells in window.title_buttons:
                self.assertEqual(canvas.cell(0, cells.column)[1], window.frame_style)
                self.assertEqual(canvas.cell(0, cells.right - 1)[1], window.frame_style)
                self.assertEqual(
                    canvas.cell(0, cells.column + 1)[1], window.button_style, action
                )


class ColourParsingTests(unittest.TestCase):
    """Colour values in the colours file."""

    def test_names_numbers_and_default(self) -> None:
        """Names (any case, spaces or underscores), numbers and "default"."""
        self.assertEqual(theme.parse_colour("Bright White"), 15)
        self.assertEqual(theme.parse_colour("bright_blue"), 12)
        self.assertEqual(theme.parse_colour("grey"), 8)
        self.assertEqual(theme.parse_colour(200), 200)
        self.assertIsNone(theme.parse_colour("default"))

    def test_bad_colours(self) -> None:
        """Unknown names, out-of-range numbers and booleans are rejected."""
        for value in ("purple-ish", 256, -1, True, [1]):
            with self.assertRaises(ValueError):
                theme.parse_colour(value)


class ThemeTests(ThemeIsolation):
    """Building, applying and loading themes."""

    def test_default_theme_is_the_classes(self) -> None:
        """The default theme is exactly the colours the classes define."""
        self.assertEqual(theme.DEFAULT_THEME["window.body"], Window.body_style)
        everything = set(theme.ROLES) | set(theme.SETTINGS)
        self.assertEqual(set(theme.DEFAULT_THEME), everything)
        self.assertEqual(set(theme.MONOCHROME_THEME), everything)
        self.assertEqual(set(theme.DESCRIPTIONS), set(theme.ROLES))

    def test_a_base_that_is_not_text(self) -> None:
        """A base that is not text."""
        for base in (["dark"], {"dark": True}, 1, None):
            with self.subTest(base=base):
                with self.assertRaisesRegex(theme.ThemeError, '"base" must be'):
                    theme.build_theme({"base": base})
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "broken.json").write_text('{"base": ["dark"]}', "utf-8")
            manager = PresentationManager()
            manager.themes_folder = Path(folder)
            before = theme.current_theme()
            self.assertFalse(manager.set_theme("broken"))
            self.assertEqual(theme.current_theme(), before)

    def test_button_shadow_setting(self) -> None:
        """Solid by default, outline in monochrome, and settable in the file."""
        self.assertEqual(theme.DEFAULT_THEME["button_shadow"], "solid")
        self.assertEqual(theme.MONOCHROME_THEME["button_shadow"], "outline")
        built = theme.build_theme({"button_shadow": "outline"})
        self.assertEqual(built["button_shadow"], "outline")
        self.assertEqual(built["window.body"], theme.DEFAULT_THEME["window.body"])
        solid_mono = theme.build_theme({"base": "monochrome", "button_shadow": "solid"})
        self.assertEqual(solid_mono["button_shadow"], "solid")
        with self.assertRaisesRegex(theme.ThemeError, "must be one of solid, outline"):
            theme.build_theme({"button_shadow": "dotted"})
        theme.apply_theme(theme.MONOCHROME_THEME)
        self.assertEqual(Button.shadow_shape, "outline")

    def test_outline_shadow_drawing(self) -> None:
        """The outline frames where the shadow falls, in box characters."""
        window = Window("W", Rect(0, 0, 5, 20))
        window.add(Button("OK", 1, 1))  # face at screen row 2, columns 2-11
        Button.shadow_shape = "outline"
        canvas = Canvas(20, 5)
        window.paint(canvas, active=True)
        self.assertEqual(canvas.cell(2, 12)[0], "\N{BOX DRAWINGS LIGHT DOWN AND LEFT}")
        # Starts right under the button's left edge (column 2), ends under ┐.
        self.assertEqual(
            canvas.text(3)[1:14],
            " "
            + "\N{BOX DRAWINGS LIGHT UP AND RIGHT}"
            + "\N{BOX DRAWINGS LIGHT HORIZONTAL}" * 9
            + "\N{BOX DRAWINGS LIGHT UP AND LEFT}"
            + " ",
        )
        for char in set(canvas.text(3)[2:13]) | {canvas.cell(2, 12)[0]}:
            char.encode("cp437")

    def test_apply_sets_class_attributes(self) -> None:
        """Applying a theme changes what every instance draws with."""
        styled = dict(theme.DEFAULT_THEME, status=Style(foreground=BLUE))
        theme.apply_theme(styled)
        self.assertEqual(StatusBar.style, Style(foreground=BLUE))
        canvas = Canvas(10, 2)
        StatusBar().paint(canvas, "hi")
        self.assertEqual(canvas.cell(1, 1), ("h", Style(foreground=BLUE)))

    def test_overrides_merge_with_base(self) -> None:
        """An override changes only the parts it names."""
        built = theme.build_theme(
            {
                "colours": {
                    "window.body": {"foreground": "yellow"},
                    "window.shadow": None,
                }
            }
        )
        self.assertEqual(
            built["window.body"],
            Style(foreground=3, background=Window.body_style.background),
        )
        self.assertIsNone(built["window.shadow"])
        self.assertEqual(built["menu.bar"], theme.DEFAULT_THEME["menu.bar"])

    def test_every_problem_is_reported(self) -> None:
        """Mistakes are listed together."""
        with self.assertRaises(theme.ThemeError) as context:
            theme.build_theme(
                {
                    "base": "sepia",
                    "colour": {},
                    "colours": {
                        "windw.body": {},
                        "window.body": {"foreground": "purple", "blink": True},
                        "status": None,
                        "menu.bar": {"bold": "yes"},
                    },
                }
            )
        message = str(context.exception)
        for text in (
            '"base" must be one of default, dark, monochrome',
            'unknown setting "colour"',
            'unknown role "windw.body"',
            "'purple' is not a colour",
            'unknown setting "blink"',
            '"status" cannot be null',
            '"menu.bar" bold must be true or false',
        ):
            self.assertIn(text, message)

    def test_to_json_round_trips(self) -> None:
        """The file written by --init-colours rebuilds the same theme."""
        written = json.loads(theme.theme_to_json(theme.DEFAULT_THEME))
        self.assertEqual(theme.build_theme(written), theme.DEFAULT_THEME)
        mono = json.loads(theme.theme_to_json(theme.MONOCHROME_THEME, "monochrome"))
        self.assertEqual(theme.build_theme(mono), theme.MONOCHROME_THEME)

    def test_newer_roles_written_only_where_needed(self) -> None:
        """Newer roles written only where needed."""
        for base, colours in theme.BASES.items():
            written = json.loads(theme.theme_to_json(colours, base))
            self.assertNotIn("tabs.disabled", written["colours"])
            self.assertEqual(theme.build_theme(written), colours)
        changed = theme.DEFAULT_THEME | {"tabs.disabled": Style(foreground=RED)}
        written = json.loads(theme.theme_to_json(changed))
        self.assertEqual(written["colours"]["tabs.disabled"]["foreground"], "red")
        self.assertEqual(theme.build_theme(written), changed)
        for version, sent in ((1, False), (2, True)):
            colours = json.loads(theme.theme_to_json(changed, version=version))
            self.assertEqual("tabs.disabled" in colours["colours"], sent)
        default = json.loads(theme.theme_to_json(theme.DEFAULT_THEME, version=2))
        self.assertIn("tabs.disabled", default["colours"])

    def test_monochrome_choice(self) -> None:
        """--monochrome always wins; NO_COLOR applies unless the file has a base."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "colours.json"
            mono = theme.MONOCHROME_THEME
            self.assertEqual(theme.load_theme(path, no_colour=True), mono)
            path.write_text('{"base": "default"}', encoding="utf-8")
            self.assertEqual(
                theme.load_theme(path, no_colour=True), theme.DEFAULT_THEME
            )
            self.assertEqual(theme.load_theme(path, monochrome=True), mono)


class NoColoursDrawnTests(ThemeIsolation):
    """No colours drawn under a colourless theme."""

    COLOURED = Style(foreground=RED, background=BLUE, bold=True)

    def test_colours_left_out(self) -> None:
        """A background becomes reverse video, and a foreground goes."""
        theme.apply_theme(theme.MONOCHROME_THEME)
        self.assertFalse(theme.has_colours())
        self.assertEqual(self.COLOURED.sgr(), "\x1b[0;1;7m")
        self.assertEqual(Style(foreground=RED).sgr(), "\x1b[0m")
        reversed_already = Style(background=Rgb(1, 2, 3), reverse=True)
        self.assertEqual(reversed_already.sgr(), "\x1b[0;7m")

    def test_colours_come_back(self) -> None:
        """Another theme has colours again."""
        theme.apply_theme(theme.MONOCHROME_THEME)
        theme.apply_theme(theme.DEFAULT_THEME)
        self.assertTrue(theme.has_colours())
        self.assertIn("31", self.COLOURED.sgr())

    def test_colours_added_to_the_theme_are_drawn(self) -> None:
        """Monochrome with colours the user added is not without colours."""
        theme.apply_theme(theme.MONOCHROME_THEME)
        theme.apply_theme({"window.body": Style(foreground=RED)})
        self.assertIn("31", self.COLOURED.sgr())

    def test_no_colour_terminal(self) -> None:
        """A terminal with no colours gets none under any theme."""
        with mock.patch("dasha.theme.terminal_has_colours", return_value=False):
            theme.apply_theme(theme.DEFAULT_THEME)
        self.assertEqual(self.COLOURED.sgr(), "\x1b[0;1;7m")

    def test_a_coloured_window_draws_none(self) -> None:
        """A coloured window draws none."""

        class Coloured(Window):
            """Colours of its own, as an application might have."""

            frame_style = Style(foreground=RED, background=BLUE)
            body_style = Style(foreground=RED, background=BLUE)

        theme.apply_theme(theme.MONOCHROME_THEME)
        manager = PresentationManager()
        manager.handle_resize(40, 12)
        manager.add(Coloured("Mine", Rect(1, 1, 8, 30)))
        canvas = Canvas(40, 12)
        manager.compose(canvas=canvas)
        codes = re.findall(r"\x1b\[([0-9;]*)m", canvas.render())
        self.assertTrue(codes)
        for code in codes:
            self.assertLessEqual(set(code.split(";")), {"", "0", "1", "4", "7"}, code)

    def test_which_terminals_have_colours(self) -> None:
        """By ``TERM``, unless ``COLORTERM`` says so; Windows always has."""
        for term, colour_term, name, expected in (
            ("vt100", "", "posix", False),
            ("dumb", "", "posix", False),
            ("VT220", "", "posix", False),
            ("xterm", "", "posix", True),
            ("vt100", "truecolor", "posix", True),
            ("vt100", "", "nt", True),
        ):
            with (
                mock.patch.dict(os.environ, {"TERM": term, "COLORTERM": colour_term}),
                mock.patch("dasha.style.os.name", name),
            ):
                found = terminal_has_colours()
            self.assertEqual(found, expected, (term, colour_term, name))


class StartingThemeTests(ThemeIsolation):
    """The theme an application running on its own starts with."""

    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.manager = PresentationManager()
        self.manager.settings_path = self.folder / "settings.toml"
        self.colours = self.folder / "colours.json"
        self.manager.colours_path = self.colours
        self.manager.themes_folder = self.folder

    def started(self, no_colour: str = "", *, saved: bool = True) -> str | None:
        """The starting theme's name.

        :param no_colour: The ``NO_COLOR`` value.
        :param saved: Whether a theme is saved.
        """
        self.manager.theme_name = "default"
        with (
            mock.patch.dict(os.environ, {"NO_COLOR": no_colour}),
            mock.patch("dasha.style.terminal_has_colours", return_value=True),
        ):
            self.manager.use_starting_theme(saved=saved)
        return self.manager.theme_name

    def test_nothing_saved(self) -> None:
        """With nothing saved, the Default theme, or Monochrome for NO_COLOR."""
        self.assertEqual(self.started(), "default")
        self.assertEqual(self.started("1"), "monochrome")

    def test_the_saved_theme(self) -> None:
        """The theme chosen last is used, unless NO_COLOR is set."""
        self.manager.settings_path.write_text('theme = "monochrome"\n', "utf-8")
        self.assertEqual(self.started(), "monochrome")
        self.assertFalse(theme.has_colours())
        self.manager.settings_path.write_text('theme = "dark"\n', "utf-8")
        self.assertEqual(self.started(), "dark")
        self.assertEqual(self.started("1"), "monochrome")

    def test_no_colour_comes_before_the_colours_file(self) -> None:
        """``NO_COLOR`` comes before the colours file."""
        self.colours.write_text('{"base": "dark"}', "utf-8")
        self.assertEqual(self.started("1"), "monochrome")
        self.assertFalse(theme.has_colours())

    def test_the_colours_file(self) -> None:
        """The colours file counts, as it does on the desktop."""
        self.colours.write_text('{"base": "monochrome"}', "utf-8")
        self.assertIsNone(self.started())
        self.assertFalse(theme.has_colours())

    def test_what_cannot_be_used_is_passed_over(self) -> None:
        """A saved theme that is not there leaves it to NO_COLOR."""
        self.manager.settings_path.write_text('theme = "missing"\n', "utf-8")
        self.assertEqual(self.started(), "default")
        self.assertEqual(self.started("1"), "monochrome")

    def test_saved_only_when_asked(self) -> None:
        """Without ``saved``, as in a given terminal, the settings go unread."""
        self.manager.settings_path.write_text('theme = "dark"\n', "utf-8")
        self.assertEqual(self.started(saved=False), "default")

    def test_a_terminal_with_no_colours_comes_first(self) -> None:
        """It gets Monochrome, whatever was saved, and that is not saved."""
        self.manager.settings_path.write_text('theme = "dark"\n', "utf-8")
        with mock.patch("dasha.style.terminal_has_colours", return_value=False):
            self.manager.use_starting_theme()
        self.assertEqual(self.manager.theme_name, "monochrome")
        self.assertIn("dark", self.manager.settings_path.read_text("utf-8"))


class MonochromeOutputTests(ThemeIsolation):
    """The monochrome theme sends no colour codes at all."""

    def test_demo_screen_has_no_colours(self) -> None:
        """Every window, menu, dialog and widget: only bold/underline/reverse."""
        theme.apply_theme(theme.MONOCHROME_THEME)
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        long_lines = [f"line {n} " + "wider than the window " * 3 for n in range(30)]
        manager.add(Window("Scrolls", Rect(1, 0, 8, 30), long_lines))
        editor = Window("Edits", Rect(2, 50, 6, 28))
        editor.add(TextArea(0, 0, text="some text"))
        manager.add(editor)
        manager.add(widgets_window())
        manager.add(Dialog("Dialog", 30, 6))
        manager.handle_event("f10")
        canvas = Canvas(80, 24)
        manager.compose(canvas)
        codes = re.findall(r"\x1b\[([0-9;]*)m", canvas.render())
        self.assertTrue(codes)
        parameters = {p for code in codes for p in code.split(";") if p}
        self.assertLessEqual(parameters, {"0", "1", "4", "7"})


def widgets_window() -> Window:
    """A window of every kind of widget."""
    window = Window("Widgets", Rect(3, 2, 20, 60))
    window.add(Label("Label", 0, 0))
    window.add(TextBox(0, 10, 12, text="text"))
    window.add(Button("&OK", 1, 0))
    window.add(Switch("&Switch", 1, 14, on=True))
    window.add(CheckBoxes(["&A", "&B"], 4, 0, checked=[0], disabled=[1]))
    window.add(RadioButtons(["&C", "&D"], 4, 20))
    window.add(ListBox(["one", "two", "three"], 7, 0, 12, 2, multiple=True))
    window.add(ComboBox(["x", "y"], 7, 20, 10))
    window.add(ProgressBar(10, 0, 20, value=50))
    window.add(ColumnBar(10, 40, 5, 4, value=50))
    window.add(Slider(12, 0, 20))
    window.add(SpinBox(13, 0, 8, minimum=0, maximum=9))
    window.add(AutoCompleteBox(14, 0, 20, suggestions=["a"]))
    window.add(PasswordBox(15, 0, 12, text="secret"))
    group = window.add(GroupBox("&Group", 0, 30, 25, 4))
    group.add(Paragraph("wrapped words in a group box, scrolling", 0, 0, 20, 2))
    tabs = window.add(Tabs(4, 30, 25, 5))
    tabs.add_page("&One").add(Label("on a page", 0, 0))
    tabs.add_page("&Two")
    splitter = window.add(Splitter(10, 30, 25, 4, position=10))
    splitter.first.add(Label("left", 0, 0))
    columns = [Column("Name", 8), Column("Size", 4)]
    window.add(Table(columns, 15, 30, 14, 3, rows=[["a", "1"]]))
    window.add(
        TreeView([TreeNode("root", [TreeNode("leaf")], expanded=True)], 16, 14, 14, 2)
    )
    return window


class CommandLineTests(ThemeIsolation):
    """--init-colours, --colours and --monochrome."""

    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "colours.json"

    def run_main(self, *args: str) -> tuple[int, str, str]:
        """Run main; return exit code, stdout and stderr.

        :param args: Command-line arguments.
        """
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_init_colours(self) -> None:
        """``--init-colours``."""
        code, out, _ = self.run_main("--init-colours", "--colours", str(self.path))
        self.assertEqual(code, 0)
        self.assertIn(str(self.path), out)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(
            set(data["colours"]), set(theme.ROLES) - set(theme.NEWER_ROLES)
        )
        code, _, err = self.run_main("--init-colours", "--colours", str(self.path))
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_bad_colours_file_stops_before_starting(self) -> None:
        """A broken colours file is reported, with how to recover."""
        self.path.write_text('{"colours": {"nope": {}}}', encoding="utf-8")
        code, _, err = self.run_main("desktop", "--colours", str(self.path))
        self.assertEqual(code, 1)
        self.assertIn('unknown role "nope"', err)
        self.assertIn("move it aside", err)

    def test_a_base_that_is_not_text_stops_before_starting(self) -> None:
        """Reported as a problem with the file, not with a traceback."""
        self.path.write_text('{"base": ["dark"]}', encoding="utf-8")
        code, _, err = self.run_main("desktop", "--colours", str(self.path))
        self.assertEqual(code, 1)
        self.assertIn('"base" must be one of', err)
        self.assertNotIn("Traceback", err)

    def test_monochrome_option_applies_theme(self) -> None:
        """--monochrome installs the monochrome theme before starting."""
        self.path.write_text("{}", encoding="utf-8")  # a named file must exist
        self.run_main("--monochrome", "--colours", str(self.path), "--key-test")
        self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)

    def test_no_color_option_is_monochrome(self) -> None:
        """--no-color does the same as --monochrome."""
        self.path.write_text("{}", encoding="utf-8")  # a named file must exist
        self.run_main("--no-color", "--colours", str(self.path), "--key-test")
        self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)

    def test_monochrome_leaves_out_the_colours_file(self) -> None:
        """Monochrome leaves out the colours file."""
        colours = {
            "base": "default",
            "colours": {"desktop": {"foreground": "#6699cc", "background": "blue"}},
        }
        self.path.write_text(json.dumps(colours), encoding="utf-8")
        self.run_main("--monochrome", "--colours", str(self.path), "--key-test")
        self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)


class ThemeFileTests(unittest.TestCase):
    """Themes that cannot be used."""

    def test_colours_that_are_not_an_object(self) -> None:
        """Said so."""
        with self.assertRaisesRegex(theme.ThemeError, "must be an object of roles"):
            theme.build_theme({"colours": ["red"]})

    def test_roles_that_are_not_objects(self) -> None:
        """Said so, for null and for others."""
        role = next(iter(theme.ROLES))
        with self.assertRaisesRegex(theme.ThemeError, "cannot be null"):
            theme.build_theme({"colours": {role: None}})
        with self.assertRaisesRegex(theme.ThemeError, "must be an object"):
            theme.build_theme({"colours": {role: "red"}})

    def test_a_theme_folder_that_cannot_be_listed(self) -> None:
        """Only the built-in themes."""
        with mock.patch.object(Path, "glob", side_effect=OSError):
            self.assertEqual(theme.theme_names(Path("nowhere")), list(theme.BASES))

    def test_a_colour_with_no_name(self) -> None:
        """Its number."""
        self.assertEqual(theme._colour_name(200), 200)

    def test_a_role_that_is_not_a_style(self) -> None:
        """Written as null."""
        changed = dict(theme.DEFAULT_THEME)
        changed["window.shadow"] = None
        written = theme.theme_to_json(changed)
        self.assertIn('"window.shadow": null', written)


OCEAN = {"base": "dark", "colours": {"window.body": {"background": "blue"}}}


class Folder(ThemeIsolation):
    """A themes folder with an ``ocean`` theme, and a settings file."""

    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.folder = self.root / "themes"
        self.folder.mkdir()
        self.write("ocean", OCEAN)
        self.settings = self.root / "settings.toml"

    def write(self, name: str, data: object) -> Path:
        """Write a theme file in the folder.

        :param name: File name.
        :param data: Its JSON contents.
        """
        path = self.folder / f"{name}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def desktop(self) -> PresentationManager:
        """A desktop using the folder and the settings file."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        manager.themes_folder = self.folder
        manager.settings_path = self.settings
        manager.colours_path = self.root / "colours.json"
        return manager


class ThemeFilesTests(Folder):
    """Finding themes: built in, in the folder, or at a path."""

    def test_names(self) -> None:
        """Theme names."""
        self.write("default", {})
        self.write("aaa", {})
        self.assertEqual(
            theme.theme_names(self.folder),
            ["default", "dark", "monochrome", "vision", "aaa", "ocean"],
        )
        self.assertEqual(theme.theme_names(self.root / "none"), list(theme.BASES))

    def test_loading(self) -> None:
        """Loading themes."""
        self.assertEqual(theme.load_named_theme("dark", self.folder), theme.DARK_THEME)
        ocean = theme.load_named_theme("ocean", self.folder)
        self.assertEqual(ocean["window.body"].background, 4)  # type: ignore[union-attr]
        self.assertEqual(ocean["dialog.body"], theme.DARK_THEME["dialog.body"])
        by_path = theme.load_named_theme(self.folder / "ocean.json")
        self.assertEqual(by_path, ocean)
        self.assertEqual(theme.load_named_theme(str(self.folder / "ocean.json")), ocean)
        with self.assertRaisesRegex(theme.ThemeError, 'no theme "sepia"'):
            theme.load_named_theme("sepia", self.folder)
        self.write("broken", {"colours": {"nope": {}}})
        with self.assertRaisesRegex(theme.ThemeError, "unknown role"):
            theme.load_named_theme("broken", self.folder)

    def test_too_large(self) -> None:
        """A theme file larger than MAX_THEME_SIZE is refused, unread."""
        big = {"base": "dark", "padding": "x" * theme.MAX_THEME_SIZE}
        path = self.write("big", big)
        for load in (
            lambda: theme.load_named_theme("big", self.folder),
            lambda: theme.load_theme(path),
            lambda: theme.theme_file_settings(path),
        ):
            with self.assertRaisesRegex(theme.ThemeError, "larger than"):
                load()

    def test_only_an_ordinary_file_by_name(self) -> None:
        """A folder named as a theme is refused."""
        (self.folder / "odd.json").mkdir()
        with self.assertRaises(theme.ThemeError):
            theme.theme_file_settings(self.folder / "odd.json")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes")
    def test_a_named_pipe_is_not_waited_on(self) -> None:
        """A named pipe with no writer is refused at once, not waited on."""
        fifo = self.folder / "pipe.json"
        getattr(os, "mkfifo")(fifo)  # POSIX only
        with self.assertRaisesRegex(theme.ThemeError, "not an ordinary file"):
            theme.theme_file_settings(fifo)
        with self.assertRaisesRegex(theme.ThemeError, "not an ordinary file"):
            theme.load_theme(fifo, regular_only=True)

    def test_names_and_paths(self) -> None:
        """What names a file, and what can only be a name."""
        for name in ("a/b", "a\\b", "ocean.json", Path("ocean")):
            self.assertTrue(theme.is_theme_path(name), name)
        for name in ("ocean", "dark", "my theme"):
            self.assertFalse(theme.is_theme_path(name), name)
            self.assertTrue(theme.is_plain_theme_name(name), name)
        for name in ("", "C:ocean", "a:b", "a\0b", "a/b", "b.json"):
            self.assertFalse(theme.is_plain_theme_name(name), name)

    def test_dark_has_every_role(self) -> None:
        """Dark is a whole theme: light text on black and dark grey."""
        self.assertEqual(set(theme.DARK_THEME), set(theme.DEFAULT_THEME))
        body = theme.DARK_THEME["window.body"]
        self.assertEqual((body.foreground, body.background), (7, 0))  # type: ignore[union-attr]

    def test_dark_buttons_and_highlights_are_green(self) -> None:
        """Dark's buttons and highlights are green, whatever the default's are."""
        roles = (
            "button.face",
            "button.focused",
            "button.mnemonic",
            "button.focused.mnemonic",
            "combobox.button",
            "listbox.focused",
            "menu.selected",
            "spinbox.arrows",
            "table.focused",
            "textarea.selected",
            "textbox.selected",
            "tree.focused",
        )
        for role in roles:
            with self.subTest(role=role):
                style = theme.DARK_THEME[role]
                assert isinstance(style, Style)
                self.assertEqual(style.background, GREEN)

    def test_vision_has_every_role(self) -> None:
        """Vision is a whole theme: grey dialogs and green buttons."""
        vision = theme.VISION_THEME
        self.assertEqual(set(vision), set(theme.DEFAULT_THEME))
        expected = {
            "desktop": (BLUE, WHITE),
            "window.body": (WHITE, BLUE),
            "dialog.body": (BLACK, WHITE),
            "menu.mnemonic": (RED, WHITE),
            "button.face": (BLACK, GREEN),
            "listbox.focused": (BRIGHT_WHITE, GREEN),
        }
        for role, colours in expected.items():
            with self.subTest(role=role):
                style = vision[role]
                assert isinstance(style, Style)
                self.assertEqual((style.foreground, style.background), colours)
        self.assertEqual(vision["button_shadow"], "solid")
        self.assertEqual(theme.load_named_theme("vision", self.folder), vision)

    def test_vision_as_a_base(self) -> None:
        """A theme file can start from Vision."""
        self.write("lake", {"base": "vision", "colours": {"desktop": {"bold": True}}})
        lake = theme.load_named_theme("lake", self.folder)
        self.assertEqual(lake["dialog.body"], theme.VISION_THEME["dialog.body"])
        self.assertEqual(
            lake["desktop"], Style(foreground=BLUE, background=WHITE, bold=True)
        )
        text = theme.theme_to_json(theme.VISION_THEME, base="vision")
        self.assertEqual(theme.build_theme(json.loads(text)), theme.VISION_THEME)


class SwitchingTests(Folder):
    """``set_theme`` while running: everything takes it on at once."""

    def test_every_window_takes_it_on(self) -> None:
        """Windows, and the whole screen drawn afresh."""
        manager = self.desktop()
        manager.add(Window("W", Rect(2, 2, 6, 30)))
        canvas = Canvas(80, 24)
        manager.compose(canvas)
        self.assertTrue(manager.set_theme("dark"))
        self.assertEqual(Window.body_style, theme.DARK_THEME["window.body"])
        self.assertEqual(manager.theme_name, "dark")
        manager.compose(canvas)
        self.assertEqual(canvas.cell(3, 5)[1], theme.DARK_THEME["window.body"])
        self.assertIsNone(manager._on_screen)  # pylint: disable=protected-access

    def test_a_theme_that_is_not_there(self) -> None:
        """Nothing changes; it says no."""
        manager = self.desktop()
        before = theme.current_theme()
        self.assertFalse(manager.set_theme("sepia"))
        self.assertEqual(theme.current_theme(), before)
        self.assertEqual(manager.theme_name, "default")

    def test_copies_of_styles_follow(self) -> None:
        """Copies of styles follow."""
        manager = self.desktop()
        server = AppServer(manager)
        self.addCleanup(server.stop_all, 0)
        manager.server = server
        host = AppHost(server, "x:Y", "App")
        server.hosts.append(host)  # so that stop_all ends it
        _, desktop_end = pipe()
        host.connected(desktop_end)
        host.handle(state(look="dialog", modal=True))
        remote = host.windows[1]
        assert isinstance(remote, RemoteWindow)
        popup = MenuPopup(Menu("M", [MenuItem("&A", lambda: None)]))
        manager.add(popup)
        manager.set_theme("dark")
        self.assertEqual(remote.body_style, Dialog.body_style)
        self.assertEqual(remote.body_style, theme.DARK_THEME["dialog.body"])
        self.assertEqual(popup.body_style, theme.DARK_THEME["menu.bar"])

    def test_from_an_application(self) -> None:
        """From an application."""
        manager = self.desktop()
        app = manager.launch(Hello)
        self.assertTrue(app.set_theme("dark"))
        self.assertEqual(manager.theme_name, "dark")
        self.assertFalse(Hello().set_theme("dark"))

    def test_remembered_only_when_asked(self) -> None:
        """Remembered only when asked."""
        manager = self.desktop()
        manager.set_theme("dark")
        self.assertFalse(self.settings.exists())
        manager.remember_theme = True
        manager.set_theme("ocean")
        self.assertEqual(read_theme_setting(self.settings), "ocean")
        manager.set_theme("dark", remember=False)
        self.assertEqual(read_theme_setting(self.settings), "ocean")


class ApplicationsTests(Folder):
    """Applications in processes of their own."""

    def setUp(self) -> None:
        super().setUp()
        self.manager = self.desktop()
        self.server = AppServer(self.manager)
        self.addCleanup(self.server.stop_all, 0)
        self.manager.server = self.server
        self.hosts = [hosted(self.server, "Back"), hosted(self.server, "Front")]

    def test_every_application_is_given_it(self) -> None:
        """The theme, and its name, to each."""
        self.manager.set_theme("dark")
        for _, end in self.hosts:
            sent = of_type(drain(end), "theme")
            self.assertEqual(sent[0]["name"], "dark")
            colours = theme.build_theme(json.loads(sent[0]["theme"]))
            self.assertEqual(colours, theme.DARK_THEME)

    def test_the_active_application_may_ask(self) -> None:
        """Only the one the user is working in."""
        (back, _), (front, _) = self.hosts
        back.handle({"type": "theme", "name": "dark"})
        back.handle({"type": "theme", "colours": OCEAN})
        self.assertEqual(self.manager.theme_name, "default")
        front.handle({"type": "theme", "name": "ocean"})
        self.assertEqual(self.manager.theme_name, "ocean")

    def test_a_theme_files_contents(self) -> None:
        """From version 3, a theme file's contents, used but not remembered."""
        (_, _), (front, _) = self.hosts
        self.manager.remember_theme = True
        self.manager.set_theme("dark")
        front.handle({"type": "theme", "colours": OCEAN})
        self.assertEqual(theme.current_theme(), theme.build_theme(OCEAN))
        self.assertIsNone(self.manager.theme_name)
        self.assertEqual(read_theme_setting(self.settings), "dark")
        front.handle({"type": "theme", "colours": {"colours": {"no.such": {}}}})
        self.assertEqual(theme.current_theme(), theme.build_theme(OCEAN))

    def test_a_version_3_application_never_sends_a_path(self) -> None:
        """A path, or colours that are not an object, end it."""
        (_, _), (front, _) = self.hosts
        for message in (
            {"type": "theme", "name": str(self.folder / "ocean.json")},
            {"type": "theme", "colours": "ocean"},
        ):
            with self.subTest(message=message):
                with self.assertRaises(ProtocolError):
                    front.handle(message)
        self.assertEqual(self.manager.theme_name, "default")

    def test_an_earlier_application_sends_a_path(self) -> None:
        """Versions 1 and 2 send a path: a whole one of this computer's."""
        (_, _), (front, _) = self.hosts
        self.manager.remember_theme = True
        ocean = str(self.folder / "ocean.json")
        for version in (1, 2):
            with self.subTest(version=version):
                front.version = version
                self.manager.set_theme("default")
                # Contents are not part of versions 1 and 2: only the name counts.
                front.handle({"type": "theme", "name": "dark", "colours": OCEAN})
                self.assertEqual(self.manager.theme_name, "dark")
                self.manager.set_theme("default")
                front.handle({"type": "theme", "name": "themes/ocean.json"})
                self.assertEqual(self.manager.theme_name, "default")
                front.handle({"type": "theme", "name": ocean})
                self.assertEqual(self.manager.theme_name, ocean)
                self.assertEqual(read_theme_setting(self.settings), ocean)

    def test_a_name_is_only_a_name(self) -> None:
        """A name cannot reach outside the themes folder."""
        (_, _), (front, _) = self.hosts
        for version in (2, 3):
            front.version = version
            for name in ("C:ocean", "ocean:stream", "oce\0an"):
                with self.subTest(version=version, name=name):
                    front.handle({"type": "theme", "name": name})
                    self.assertEqual(self.manager.theme_name, "default")

    @unittest.skipUnless(sys.platform == "win32", "shares are named so on Windows")
    def test_never_another_computers_file(self) -> None:
        """A share or device path from an earlier application is not opened."""
        (_, _), (front, _) = self.hosts
        front.version = 2
        for name in (
            r"\\server\share\ocean.json",
            "//server/share/ocean.json",
            "\\\\?\\" + str(self.folder / "ocean.json"),
            "\\\\.\\" + str(self.folder / "ocean.json"),
        ):
            with self.subTest(name=name):
                with mock.patch.object(theme, "load_named_theme") as load:
                    front.handle({"type": "theme", "name": name})
                load.assert_not_called()
                self.assertEqual(self.manager.theme_name, "default")


class NoColourTests(Folder):
    """With ``NO_COLOR`` set."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.dict(os.environ, {"NO_COLOR": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.manager = self.desktop()
        self.manager.remember_theme = True
        save_theme_setting("ocean", self.settings)
        self.manager.use_starting_theme()

    def test_it_starts_and_stays_monochrome(self) -> None:
        """It starts and stays monochrome."""
        manager = self.manager
        self.assertTrue(manager.colours_locked)
        self.assertEqual(manager.theme_name, "monochrome")
        self.assertFalse(manager.set_theme("dark"))
        self.assertFalse(manager.set_theme(self.folder / "ocean.json"))
        self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)
        self.assertFalse(theme.has_colours())
        self.assertTrue(manager.set_theme("monochrome"))
        self.assertEqual(read_theme_setting(self.settings), "ocean")

    def test_nor_any_colours_put_on_the_screen(self) -> None:
        """No colours put on the screen."""
        self.manager.use_theme(theme.DARK_THEME, "dark")
        self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)
        self.assertEqual(self.manager.theme_name, "monochrome")

    def test_an_application_cannot_change_it(self) -> None:
        """An application cannot change it."""
        app = self.manager.launch(Hello)
        self.assertFalse(app.set_theme("dark"))
        server = AppServer(self.manager)
        self.addCleanup(server.stop_all, 0)
        self.manager.server = server
        host, _ = hosted(server, "Front")
        host.handle({"type": "theme", "name": "dark"})
        self.assertEqual(self.manager.theme_name, "monochrome")
        self.assertFalse(theme.has_colours())
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            host.handle({"type": "theme", "name": "dark"})  # as it would
        self.assertEqual(self.manager.theme_name, "dark")

    def test_configuration_theme_page_cannot_be_chosen(self) -> None:
        """Config... opens on Shortcuts, with Theme greyed out."""
        dialog = ConfigurationDialog(self.manager)
        tabs = dialog.tabs
        self.assertFalse(tabs.is_enabled(0))
        self.assertEqual(tabs.selected, 1)
        tabs.select(0)
        tabs.activate_mnemonic("t")
        self.assertEqual(tabs.selected, 1)
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            self.assertTrue(ConfigurationDialog(self.manager).tabs.is_enabled(0))

    def test_monochrome_alone_holds_nothing(self) -> None:
        """Monochrome alone holds nothing."""
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            self.assertTrue(self.manager.set_theme("monochrome"))
            self.assertFalse(self.manager.colours_locked)
            self.assertTrue(self.manager.set_theme("dark"))
            self.assertEqual(theme.current_theme(), theme.DARK_THEME)


class ClientTests(ThemeIsolation):
    """The application's side."""

    def setUp(self) -> None:
        super().setUp()
        self.desktop, app_end = pipe()
        self.manager = ClientManager(app_end, {**WELCOME, "theme_name": "dark"})
        self.addCleanup(self.manager.stop_listening)
        self.manager.launch(Hello)

    def theme_file(self, data: object) -> Path:
        """A theme file of the test's own.

        :param data: Its JSON contents.
        """
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "ocean.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_asks_the_desktop(self) -> None:
        """A name is sent; a file is read here, and its contents sent."""
        self.assertEqual(self.manager.theme_name, "dark")
        path = self.theme_file(OCEAN)
        self.assertTrue(self.manager.set_theme("ocean"))
        self.assertTrue(self.manager.set_theme(path))
        self.assertTrue(self.manager.set_theme(str(path)))
        sent = of_type(drain(self.desktop), "theme")
        self.assertEqual(sent[0], {"type": "theme", "name": "ocean"})
        self.assertEqual(sent[1], {"type": "theme", "colours": OCEAN})
        self.assertEqual(sent[2], sent[1])

    def test_a_file_that_cannot_be_used(self) -> None:
        """One missing or not a theme is told of here, and nothing is sent."""
        bad = self.theme_file({"colours": {"no.such": {}}})
        with mock.patch.object(self.manager, "_theme_problem") as problem:
            self.assertFalse(self.manager.set_theme(bad.parent / "missing.json"))
            self.assertFalse(self.manager.set_theme(bad))
        self.assertEqual(problem.call_count, 2)
        self.assertIn("unknown role", problem.call_args.args[0])
        self.assertEqual(of_type(drain(self.desktop), "theme"), [])

    def test_an_earlier_desktop_is_sent_the_path(self) -> None:
        """A desktop of version 1 or 2 reads the file itself."""
        for version in (1, 2):
            desktop, app_end = pipe()
            manager = ClientManager(app_end, {**WELCOME, "version": version})
            self.addCleanup(manager.stop_listening)
            manager.set_theme(Path("themes/ocean.json"))
            sent = of_type(drain(desktop), "theme")
            self.assertEqual(Path(sent[0]["name"]), Path("themes/ocean.json").resolve())

    def test_takes_the_desktops(self) -> None:
        """A theme from the desktop is put on at once."""
        colours = theme.theme_to_json(theme.DARK_THEME)
        self.manager.handle({"type": "theme", "theme": colours, "name": "dark"})
        self.assertEqual(Window.body_style, theme.DARK_THEME["window.body"])


class SettingsTests(Folder):
    """``theme`` in ``settings.toml``."""

    def test_only_its_line_changes(self) -> None:
        """Comments and other settings stay; forgetting takes the line out."""
        self.settings.write_text('# mine\nautostart = ["notepad"]\n', encoding="utf-8")
        save_theme_setting("dark", self.settings)
        save_theme_setting("ocean", self.settings)
        text = self.settings.read_text(encoding="utf-8")
        self.assertIn("# mine", text)
        self.assertEqual(text.count("theme ="), 1)
        self.assertEqual(read_theme_setting(self.settings), "ocean")
        self.assertEqual(registry.read_autostart(self.settings), ["notepad"])
        save_theme_setting(None, self.settings)
        self.assertIsNone(read_theme_setting(self.settings))
        self.assertEqual(registry.read_autostart(self.settings), ["notepad"])

    def test_not_a_name(self) -> None:
        """Not a name."""
        self.settings.write_text("theme = 3\n", encoding="utf-8")
        with self.assertRaises(registry.ManifestError):
            read_theme_setting(self.settings)


class StartingTests(Folder):
    """Starting with the theme chosen last."""

    def run_main(self, *args: str) -> tuple[int, str, str]:
        """Run main; return exit code, stdout and stderr.

        :param args: Command-line arguments.
        """
        out, err = StringIO(), StringIO()
        with (
            mock.patch.object(registry, "SETTINGS_PATH", self.settings),
            mock.patch.object(theme, "THEMES_FOLDER", self.folder),
            mock.patch.object(theme, "DEFAULT_PATH", self.root / "colours.json"),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_the_remembered_theme(self) -> None:
        """Used to start with, unless --colours or --monochrome say otherwise."""
        save_theme_setting("ocean", self.settings)
        self.run_main("--key-test")
        self.assertEqual(Window.body_style.background, 4)
        (self.root / "mine.json").write_text("{}", encoding="utf-8")
        self.run_main("--colours", str(self.root / "mine.json"), "--key-test")
        self.assertEqual(theme.current_theme(), theme.DEFAULT_THEME)
        self.run_main("--monochrome", "--key-test")
        self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)

    def test_no_colour_comes_before_the_remembered_theme(self) -> None:
        """``NO_COLOR`` comes before the remembered theme."""
        save_theme_setting("ocean", self.settings)
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.run_main("--key-test")
        self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)
        self.assertEqual(read_theme_setting(self.settings), "ocean")

    def test_no_colour_comes_before_any_colours_file(self) -> None:
        """``NO_COLOR`` comes before any colours file."""
        mine = self.root / "mine.json"
        mine.write_text('{"base": "dark"}', encoding="utf-8")
        (self.root / "colours.json").write_text('{"base": "dark"}', encoding="utf-8")
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.run_main("--colours", str(mine), "--key-test")
            self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)
            self.run_main("--key-test")
            self.assertEqual(theme.current_theme(), theme.MONOCHROME_THEME)

    def test_a_remembered_theme_gone(self) -> None:
        """Said before the screen is taken, with what to do about it."""
        save_theme_setting("sepia", self.settings)
        code, _, err = self.run_main("--key-test")
        self.assertEqual(code, 1)
        self.assertIn('the theme "sepia"', err)
        self.assertIn("Config...", err)

    def test_init_theme(self) -> None:
        """``--init-theme``."""
        code, out, _ = self.run_main("--init-theme", "Deep Sea")
        self.assertEqual(code, 0)
        self.assertIn("deep-sea", out)
        self.assertIn("deep-sea", theme.theme_names(self.folder))


if __name__ == "__main__":
    unittest.main()
