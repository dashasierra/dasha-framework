"""Tests for the Configuration dialog."""

# Config... runs other dialogs (file dialogs, questions, a key to press)
# through its manager, so these tests answer them from a script.
# pylint: disable=protected-access

import json
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest import mock
import tempfile

from dasha import install, registry, theme
from dasha.client import ClientManager
from dasha.dialog import Dialog
from dasha.filedialog import FileDialog
from dasha.hosting import AppServer
from dasha.manager import PresentationManager
from dasha.registry import AppEntry
from dasha.settings import (
    ColourDialog,
    InstallDialog,
    KeyDialog,
    ConfigurationDialog,
)
from dasha.shortcuts import DEFAULTS, Shortcuts
from dasha.style import RED, Rgb, Style
from dasha.terminal import Terminal
from dasha.widgets import Button, ComboBox, Label, ListBox
from tests.support import hosted, isolated_home, pipe, without_styles
from tests.test_hosting import WELCOME, drain, of_type
from tests.test_manager import FakeTerminal

type Answer = Callable[[Dialog], str | None]
"""Fills in a dialog and returns the answer."""


class Answering(PresentationManager):
    """A desktop answering each dialog from a list."""

    def __init__(self) -> None:
        super().__init__()
        self.answers: list[Answer] = []
        self.asked: list[str] = []

    def execute(self, dialog: Dialog) -> str | None:
        self.asked.append(dialog.title)
        return self.answers.pop(0)(dialog)


def press(dialog: Dialog, name: str) -> None:
    """Press a dialog button.

    :param dialog: The dialog.
    :param name: Button name.
    """
    button = dialog.widget(name)
    assert isinstance(button, Button)
    button.activate()


def choose(dialog: Dialog, name: str, item: str) -> None:
    """Choose a combo box item.

    :param dialog: The dialog.
    :param name: Combo box name.
    :param item: The item.
    """
    box = dialog.widget(name)
    assert isinstance(box, ComboBox)
    box.choose(box.items.index(item))


def file_chosen(path: Path) -> Answer:
    """An answer choosing a file.

    :param path: The file.
    """

    def answer(dialog: Dialog) -> str:
        assert isinstance(dialog, FileDialog)
        dialog.path = str(path)
        return "ok"

    return answer


def answered(result: str) -> Answer:
    """An answer with a result.

    :param result: The result.
    """
    return lambda dialog: result


class Configuration(unittest.TestCase):
    """A desktop whose settings files are in an empty folder."""

    def setUp(self) -> None:
        self.home = isolated_home(self)
        self.manager = Answering()
        self.manager.settings_path = self.home / "settings.toml"
        self.manager.colours_path = self.home / "colours.json"
        self.manager.shortcuts_path = self.home / "shortcuts.json"
        self.manager.themes_folder = self.home / "themes"
        self.manager.handle_resize(80, 24)

    def dialog(self) -> ConfigurationDialog:
        """Config..., as it opens."""
        return ConfigurationDialog(self.manager)

    def settings(self) -> str:
        """What ``settings.toml`` holds."""
        path = self.manager.settings_path
        return path.read_text(encoding="utf-8") if path.exists() else ""


class OpeningTests(Configuration):
    """Config... in the system menu."""

    def test_in_the_system_menu(self) -> None:
        """First on the menu, opening the dialog."""
        labels = [item.label for item in self.manager.system_menu.items]
        self.assertEqual(labels[0], "&Config...")
        item = self.manager.system_menu.items[0]
        assert item.action is not None
        self.manager.answers = [answered("cancel")]
        with mock.patch.object(Answering, "can_show_dialogs", True):
            item.action()
        self.assertEqual(self.manager.asked, ["Configuration"])

    def test_title_and_tabs(self) -> None:
        """It is called Configuration, with Theme and Behaviour tabs."""
        dialog = self.dialog()
        self.assertEqual(dialog.title, "Configuration")
        self.assertEqual(
            [page.label for page in dialog.tabs.pages],
            ["&Theme", "&Shortcuts", "&Behaviour", "Appl&ications"],
        )
        behaviour = dialog.tabs.pages[2]
        texts = [w.text for w in behaviour.children if isinstance(w, Label)]
        self.assertIn("Display Colour Depth", texts)

    def test_from_the_keyboard(self) -> None:
        """From the keyboard."""
        manager = PresentationManager()
        manager.settings_path = self.manager.settings_path
        keys = ["\x1b[21~", "c", "\x1b[6;5~", "\x1b", "", "\x11", "\r"]
        terminal = FakeTerminal(keys, sizes=[(80, 24)])
        manager.run(cast(Terminal, terminal))
        shown = without_styles(terminal.output.getvalue())
        self.assertIn("Configuration", shown)
        self.assertIn("Theme", shown)
        self.assertIn("Action", shown)  # the Shortcuts page's heading
        self.assertEqual(terminal.inputs, [])
        self.assertFalse(manager.settings_path.exists())

    def test_fits_the_smallest_screen(self) -> None:
        """Fits the smallest screen."""
        dialog = self.dialog()
        self.assertLessEqual(dialog.rect.height, self.manager.workspace.height)
        self.assertLessEqual(dialog.rect.width, 80)


class DoubleClickTests(Configuration):
    """Double-clicks in lists."""

    def test_the_lists_keep_it_open(self) -> None:
        """The lists keep it open."""
        self.manager.register(AppEntry(id="notepad", name="Notepad", target="n.py"))
        dialog = self.dialog()
        for name in ("roles", "autostart", "applications"):
            with self.subTest(name=name):
                box = dialog.widget(name)
                assert isinstance(box, ListBox)
                box.choose()
                self.assertIsNone(dialog.result)
        self.assertEqual(self.manager.asked, [])

    def test_an_action_adds_a_key(self) -> None:
        """An action adds a key."""
        dialog = self.dialog()
        self.manager.answers = [answered("cancel")]
        dialog.shortcuts.table.choose()
        self.assertEqual(self.manager.asked, ["Add a key"])
        self.assertIsNone(dialog.result)


class ThemeTests(Configuration):
    """The theme, and the colours of each part of the screen."""

    def test_a_theme_shows_at_once(self) -> None:
        """Choosing Dark changes the colours at once; Cancel puts them back."""
        before = theme.current_theme()
        dialog = self.dialog()
        choose(dialog, "theme", "Dark")
        self.assertEqual(theme.current_theme(), theme.DARK_THEME)
        self.assertEqual(self.manager.theme_name, "dark")
        dialog.cancel()
        self.assertEqual(theme.current_theme(), before)
        self.assertEqual(self.manager.theme_name, "default")
        self.assertEqual(self.settings(), "")

    def test_ok_remembers_the_theme(self) -> None:
        """A theme chosen unchanged is remembered by name."""
        dialog = self.dialog()
        choose(dialog, "theme", "Dark")
        press(dialog, "ok")
        self.assertEqual(dialog.result, "ok")
        self.assertEqual(
            registry.read_theme_setting(self.manager.settings_path), "dark"
        )
        self.assertFalse(self.manager.colours_path.exists())  # type: ignore[union-attr]

    def test_a_colour_changed(self) -> None:
        """A colour changed."""
        dialog = self.dialog()
        dialog.theme.roles.move_to(list(theme.ROLES).index("window.body"))
        choose(dialog, "foreground", "red")
        style = theme.current_theme()["window.body"]
        assert isinstance(style, Style)
        self.assertEqual(style.foreground, RED)
        self.assertIn("Changed", dialog.theme.note.text)
        press(dialog, "apply")
        saved = json.loads(self.home.joinpath("colours.json").read_text("utf-8"))
        self.assertEqual(saved["colours"]["window.body"]["foreground"], "red")
        self.assertIsNone(registry.read_theme_setting(self.manager.settings_path))
        self.assertIsNone(self.manager.theme_name)
        self.assertEqual(dialog.theme.theme_box.selected_item, "Colours file")

    def test_no_shadow(self) -> None:
        """Only a shadow can be turned off."""
        dialog = self.dialog()
        roles = list(theme.ROLES)
        dialog.theme.roles.move_to(roles.index("desktop"))
        self.assertFalse(dialog.theme.no_shadow.is_enabled(0))
        dialog.theme.roles.move_to(roles.index("window.shadow"))
        dialog.theme.no_shadow.press(0)
        self.assertIsNone(theme.current_theme()["window.shadow"])

    def test_save_as_a_theme(self) -> None:
        """Saved in the themes folder, it is offered, and chosen, by name."""
        dialog = self.dialog()
        dialog.theme.roles.move_to(list(theme.ROLES).index("desktop"))
        choose(dialog, "background", "blue")
        path = self.home / "themes" / "ocean.json"
        self.manager.answers = [file_chosen(path)]
        press(dialog, "save_theme")
        self.assertTrue(path.exists())
        self.assertEqual(dialog.theme.choice, "ocean")
        self.assertFalse(dialog.theme.edited)
        self.assertIn("ocean", dialog.theme.theme_box.items)

    def test_load_a_theme(self) -> None:
        """Load a theme."""
        path = self.home / "elsewhere.json"
        path.write_text(theme.theme_to_json(theme.DARK_THEME, "dark"), "utf-8")
        dialog = self.dialog()
        self.manager.answers = [file_chosen(path)]
        press(dialog, "load_theme")
        self.assertEqual(theme.current_theme(), theme.DARK_THEME)
        self.assertTrue(dialog.theme.edited)

    def test_a_theme_that_cannot_be_used(self) -> None:
        """Said, and the colours stay as they were."""
        path = self.home / "broken.json"
        path.write_text("{not json", "utf-8")
        before = theme.current_theme()
        dialog = self.dialog()
        self.manager.answers = [file_chosen(path), answered("ok")]
        press(dialog, "load_theme")
        self.assertEqual(self.manager.asked, ["Load a theme", "Themes"])
        self.assertEqual(theme.current_theme(), before)


class ThemeProblemTests(Configuration):
    """The colours file, themes that cannot be used, and files that cannot
    be written."""

    def test_the_colours_file_is_offered(self) -> None:
        """A colours file is listed, and choosing it uses its colours."""
        self.home.joinpath("colours.json").write_text(
            theme.theme_to_json(theme.DARK_THEME, "dark"), "utf-8"
        )
        dialog = self.dialog()
        choose(dialog, "theme", "Colours file")
        self.assertEqual(theme.current_theme(), theme.DARK_THEME)
        self.assertIsNone(dialog.theme.choice)

    def test_a_theme_set_some_other_way_is_listed(self) -> None:
        """A theme in use but not in the folder is still offered."""
        self.manager.theme_name = "borrowed"
        dialog = self.dialog()
        self.assertEqual(dialog.theme.theme_box.selected_item, "borrowed")

    def test_a_broken_theme_in_the_folder(self) -> None:
        """Choosing it says why, and the colours stay as they were."""
        folder = self.home / "themes"
        folder.mkdir()
        folder.joinpath("broken.json").write_text("{not json", "utf-8")
        before = theme.current_theme()
        dialog = self.dialog()
        self.manager.answers = [answered("ok")]
        choose(dialog, "theme", "broken")
        self.assertEqual(self.manager.asked, ["Themes"])
        self.assertEqual(theme.current_theme(), before)
        self.assertEqual(dialog.theme.theme_box.selected_item, "Default")

    def test_load_and_save_as_cancelled(self) -> None:
        """Cancelling either file dialog changes nothing."""
        dialog = self.dialog()
        self.manager.answers = [answered("cancel"), answered("cancel")]
        press(dialog, "load_theme")
        press(dialog, "save_theme")
        self.assertEqual(self.manager.asked, ["Load a theme", "Save the theme as"])
        self.assertFalse(dialog.theme.edited)
        self.assertEqual(list(self.home.joinpath("themes").iterdir()), [])

    def test_save_as_adds_the_suffix(self) -> None:
        """A name without a suffix is saved as JSON."""
        dialog = self.dialog()
        self.manager.answers = [file_chosen(self.home / "themes" / "plain")]
        press(dialog, "save_theme")
        self.assertTrue(self.home.joinpath("themes", "plain.json").exists())
        self.assertEqual(dialog.theme.choice, "plain")

    def test_save_as_where_nothing_can_be_written(self) -> None:
        """A themes folder that cannot be made offers the home folder; a
        file that cannot be written is said."""
        blocker = self.home / "blocker"
        blocker.write_text("", "utf-8")
        self.manager.themes_folder = blocker / "themes"
        dialog = self.dialog()
        offered: list[str] = []

        def answer(asked: Dialog) -> str:
            assert isinstance(asked, FileDialog)
            offered.append(asked.directory)
            asked.path = str(blocker / "mine.json")
            return "ok"

        self.manager.answers = [answer, answered("ok")]
        press(dialog, "save_theme")
        self.assertEqual(offered, [str(Path.home())])
        self.assertEqual(self.manager.asked, ["Save the theme as", "Themes"])
        self.assertEqual(dialog.theme.choice, "default")

    def test_button_shadow_shape(self) -> None:
        """A shape chosen is shown at once, as an edit."""
        dialog = self.dialog()
        choose(dialog, "button_shadow", "outline")
        self.assertEqual(theme.current_theme()["button_shadow"], "outline")
        self.assertTrue(dialog.theme.edited)
        with mock.patch.object(dialog.theme, "_changed") as changed:
            dialog.theme._shape_chosen(dialog.theme.shadow_shape)
        changed.assert_not_called()

    def test_an_edit_that_changes_nothing(self) -> None:
        """Setting a role to the style it has is no edit."""
        dialog = self.dialog()
        dialog.theme._edit(None)
        self.assertFalse(dialog.theme.edited)

    def test_colours_that_cannot_be_kept(self) -> None:
        """A colours file that cannot be written is said; Apply fails."""
        blocker = self.home / "blocker"
        blocker.write_text("", "utf-8")
        self.manager.colours_path = blocker / "colours.json"
        dialog = self.dialog()
        choose(dialog, "foreground", "red")
        self.manager.answers = [answered("ok")]
        self.assertFalse(dialog.theme.save())
        self.assertEqual(self.manager.asked, ["Themes"])
        self.assertTrue(dialog.theme.edited)

    def test_a_theme_that_cannot_be_remembered(self) -> None:
        """A settings file that cannot be written is said; Apply fails."""
        dialog = self.dialog()
        choose(dialog, "theme", "Dark")
        self.manager.answers = [answered("ok")]
        with mock.patch.object(
            registry, "save_theme_setting", side_effect=OSError("read-only")
        ):
            self.assertFalse(dialog.theme.save())
        self.assertEqual(self.manager.asked, ["Themes"])
        self.assertEqual(dialog.theme._saved_choice, "default")


class ShortcutsTests(Configuration):
    """The keys of every action."""

    def select(self, dialog: ConfigurationDialog, action: str) -> None:
        """Highlight an action.

        :param dialog: The settings dialog.
        :param action: The action.
        """
        dialog.shortcuts.table.move_to(list(DEFAULTS).index(action))

    def test_a_key_added_works_at_once(self) -> None:
        """The key pressed is added, and works straight away."""
        dialog = self.dialog()
        self.select(dialog, "next_window")

        def press_f7(key_dialog: Dialog) -> str:
            assert isinstance(key_dialog, KeyDialog)
            key_dialog.handle_key("f7", self.manager.shortcuts)
            return str(key_dialog.result)

        self.manager.answers = [press_f7]
        press(dialog, "add_key")
        self.assertEqual(self.manager.shortcuts.keys("next_window"), ("f6", "f7"))
        self.assertEqual(self.manager.menu_bar.shortcuts, self.manager.shortcuts)
        press(dialog, "ok")
        saved = json.loads(self.home.joinpath("shortcuts.json").read_text("utf-8"))
        self.assertEqual(saved, {"next_window": ["f6", "f7"]})

    def test_every_key_counts(self) -> None:
        """Escape and Enter are keys to add, not answers."""
        key_dialog = KeyDialog("exit")
        self.assertTrue(key_dialog.handle_key("escape", Shortcuts()))
        self.assertEqual((key_dialog.key, key_dialog.result), ("escape", "ok"))

    def test_no_way_out_is_refused(self) -> None:
        """No way out is refused."""
        dialog = self.dialog()
        self.select(dialog, "exit")
        press(dialog, "remove_keys")
        self.assertEqual(self.manager.shortcuts.keys("exit"), ())
        self.select(dialog, "open_menu")
        self.manager.answers = [answered("ok")]
        press(dialog, "remove_keys")
        self.assertEqual(self.manager.asked, ["Shortcuts"])
        self.assertEqual(
            self.manager.shortcuts.keys("open_menu"), DEFAULTS["open_menu"]
        )

    def test_default_and_reset_all(self) -> None:
        """Default puts one action's keys back, and Reset all every one's."""
        dialog = self.dialog()
        self.select(dialog, "exit")
        press(dialog, "remove_keys")
        press(dialog, "default")
        self.assertEqual(self.manager.shortcuts.keys("exit"), ("ctrl+q",))
        press(dialog, "remove_keys")
        press(dialog, "reset_all")
        self.assertEqual(self.manager.shortcuts.bindings, DEFAULTS)

    def test_cancel_puts_them_back(self) -> None:
        """Cancel puts the keys back, and saves nothing."""
        before = self.manager.shortcuts
        dialog = self.dialog()
        self.select(dialog, "exit")
        press(dialog, "remove_keys")
        press(dialog, "cancel")
        self.assertEqual(dialog.result, "cancel")
        self.assertIs(self.manager.shortcuts, before)
        self.assertFalse(self.home.joinpath("shortcuts.json").exists())

    def test_menu_modifiers_are_chosen(self) -> None:
        """A modifier for the menus' letters is chosen, not pressed."""
        dialog = self.dialog()
        self.select(dialog, "menu_mnemonic_modifiers")
        self.manager.answers = [answered("ctrl")]
        press(dialog, "add_key")
        self.assertIn("ctrl", self.manager.shortcuts.keys("menu_mnemonic_modifiers"))

    def test_save_as_and_load(self) -> None:
        """Save as and load."""
        dialog = self.dialog()
        self.select(dialog, "exit")
        press(dialog, "remove_keys")
        path = self.home / "mine.json"
        self.manager.answers = [file_chosen(path)]
        press(dialog, "save_shortcuts")
        self.assertEqual(json.loads(path.read_text("utf-8")), {"exit": []})
        press(dialog, "reset_all")
        self.manager.answers = [file_chosen(path)]
        press(dialog, "load_shortcuts")
        self.assertEqual(self.manager.shortcuts.keys("exit"), ())

    def test_applications_are_told(self) -> None:
        """An application in its own process takes the new keys at once."""
        self.manager.server = AppServer(self.manager)
        self.addCleanup(self.manager.server.stop_all, 0)
        _, app_end = hosted(self.manager.server, "Editor")
        client_end, desktop_end = pipe()
        self.addCleanup(desktop_end.close)
        client = ClientManager(client_end, WELCOME)
        dialog = self.dialog()
        self.select(dialog, "exit")
        press(dialog, "remove_keys")
        message = of_type(drain(app_end), "shortcuts")[-1]
        client.handle(message)
        self.assertEqual(client.shortcuts.keys("exit"), ())
        self.assertEqual(client.menu_bar.shortcuts.keys("exit"), ())
        # Only the desktop's own are kept back, so an older application,
        # which would refuse them, still takes the rest.
        self.assertNotIn("applications_menu", message["shortcuts"])
        self.assertNotIn("running_applications", message["shortcuts"])


class CustomColourTests(Configuration):
    """Custom... in the foreground and background boxes: an RGB colour."""

    def body(self) -> Style:
        """The window body's colours, as they are now."""
        found = theme.current_theme()["window.body"]
        assert isinstance(found, Style)
        return found

    def test_a_custom_colour(self) -> None:
        """A custom colour."""
        dialog = self.dialog()
        dialog.theme.roles.move_to(list(theme.ROLES).index("window.body"))

        def typed(asked: Dialog) -> str:
            assert isinstance(asked, ColourDialog)
            asked.text.text = "#FF8800"
            asked._typed()
            self.assertEqual([box.value for box in asked.parts], [255, 136, 0])
            press(asked, "ok")
            return asked.result or ""

        self.manager.answers = [typed]
        choose(dialog, "background", "Custom...")
        self.assertEqual(self.manager.asked, ["Custom colour"])
        self.assertEqual(self.body().background, Rgb(255, 136, 0))
        box = dialog.theme.background
        self.assertEqual(box.selected_item, "#ff8800")
        self.assertEqual(box.items[-1], "Custom...")
        press(dialog, "ok")
        saved = json.loads(self.home.joinpath("colours.json").read_text("utf-8"))
        self.assertEqual(saved["colours"]["window.body"]["background"], "#ff8800")

    def test_cancelled(self) -> None:
        """Cancel leaves the colour as it was."""
        dialog = self.dialog()
        before = self.body()
        dialog.theme.roles.move_to(list(theme.ROLES).index("window.body"))
        shown = dialog.theme.foreground.selected_item
        self.manager.answers = [answered("cancel")]
        choose(dialog, "foreground", "Custom...")
        self.assertEqual(self.body(), before)
        self.assertEqual(dialog.theme.foreground.selected_item, shown)
        self.assertFalse(dialog.theme.edited)

    def test_the_parts_set_the_text(self) -> None:
        """The parts set the text."""
        asked = ColourDialog(Rgb(1, 2, 3))
        self.assertEqual(asked.text.text, "#010203")
        asked.parts[0].set(255)
        self.assertEqual(asked.text.text, "#ff0203")
        self.assertEqual(asked.swatch.style, Style(foreground=Rgb(255, 2, 3)))
        asked.text.text = "#ff02"
        press(asked, "ok")
        self.assertIsNone(asked.result)
        self.assertIn("six digits", asked.problem.text)


class BehaviourTests(Configuration):
    """Animations, and the applications to start with the desktop."""

    def setUp(self) -> None:
        super().setUp()
        self.manager.register(
            [
                AppEntry(id="notepad", name="Notepad", target="notepad.py"),
                AppEntry(id="demo", name="Demo", target="demo.py"),
            ]
        )

    def test_animations(self) -> None:
        """On or off at once; OK keeps the choice."""
        self.manager.animations = True
        dialog = self.dialog()
        dialog.behaviour.animations.set(False)
        self.assertFalse(self.manager.animations)
        press(dialog, "ok")
        self.assertIn("animations = false", self.settings())

    def test_autostart(self) -> None:
        """The applications chosen start with the desktop next time."""
        dialog = self.dialog()
        self.assertEqual(dialog.behaviour.autostart.items, ["Demo", "Notepad"])
        dialog.behaviour.autostart.toggle(1)
        press(dialog, "ok")
        self.assertEqual(
            registry.read_autostart(self.manager.settings_path), ["notepad"]
        )
        dialog = self.dialog()
        self.assertEqual(dialog.behaviour.chosen, ["notepad"])
        dialog.behaviour.autostart.toggle(1)
        press(dialog, "ok")
        self.assertNotIn("autostart", self.settings())

    def test_colour_depth(self) -> None:
        """Colour depth."""
        dialog = self.dialog()
        self.assertEqual(dialog.behaviour.depth.selected_item, "Automatic")
        choose(dialog, "colour_depth", "16 colours (CGA)")
        self.assertEqual(self.manager.colour_depth, "16")
        self.assertEqual(Style(foreground=200).sgr(), "\x1b[0;95m")
        choose(dialog, "colour_depth", "256 colours")
        self.assertEqual(self.manager.colour_depth, "256")
        self.assertIn(";5;", Style(foreground=Rgb(255, 0, 0)).sgr())
        dialog.cancel()
        self.assertEqual(self.manager.colour_depth, "auto")
        dialog = self.dialog()
        choose(dialog, "colour_depth", "24-bit colour")
        self.assertIn(";2;", Style(foreground=Rgb(255, 0, 0)).sgr())
        press(dialog, "ok")
        self.assertIn('colour_depth = "24bit"', self.settings())

    def test_escape_wait(self) -> None:
        """Escape wait."""
        dialog = self.dialog()
        self.assertEqual(dialog.behaviour.escape_wait.value, 100)
        dialog.behaviour.escape_wait.set(300)
        self.assertEqual(self.manager.escape_timeout, 0.3)
        dialog.cancel()
        self.assertEqual(self.manager.escape_timeout, 0.1)
        self.assertEqual(self.settings(), "")
        dialog = self.dialog()
        dialog.behaviour.escape_wait.set(300)
        press(dialog, "ok")
        self.assertIn("escape_timeout = 300", self.settings())

    def test_submenu_delay(self) -> None:
        """Submenu delay."""
        dialog = self.dialog()
        self.assertEqual(dialog.behaviour.submenu_delay.value, 400)
        dialog.behaviour.submenu_delay.set(150)
        self.assertEqual(self.manager.submenu_delay, 0.15)
        dialog.cancel()
        self.assertEqual(self.manager.submenu_delay, 0.4)
        self.assertEqual(self.settings(), "")
        dialog = self.dialog()
        dialog.behaviour.submenu_delay.set(150)
        press(dialog, "ok")
        self.assertIn("submenu_delay = 150", self.settings())
        dialog = self.dialog()
        self.assertEqual(self.manager.submenu_delay, 0.15)
        dialog.behaviour.submenu_delay.set(400)
        press(dialog, "ok")
        self.assertNotIn("submenu_delay", self.settings())

    def test_show_the_mouse(self) -> None:
        """Show the mouse."""
        dialog = self.dialog()
        self.assertFalse(dialog.behaviour.show_mouse.on)
        dialog.behaviour.show_mouse.set(True)
        self.assertTrue(self.manager.show_mouse)
        dialog.cancel()
        self.assertFalse(self.manager.show_mouse)
        self.assertEqual(self.settings(), "")
        dialog = self.dialog()
        dialog.behaviour.show_mouse.set(True)
        press(dialog, "ok")
        self.assertIn("show_mouse = true", self.settings())

    def test_nothing_changed_writes_nothing(self) -> None:
        """OK with nothing changed leaves the settings file alone."""
        press(self.dialog(), "ok")
        self.assertFalse(self.manager.settings_path.exists())


class ApplicationsTests(Configuration):
    """Installing and uninstalling, at once."""

    def install(
        self, dialog: ConfigurationDialog, script: Path, name: str, *then: Answer
    ) -> None:
        """Install a script through Install.

        :param dialog: The settings dialog.
        :param script: The script.
        :param name: Application name.
        :param then: Answers to later dialogs.
        """

        def fill(asked: Dialog) -> str | None:
            assert isinstance(asked, InstallDialog)
            asked.program.text = str(script)
            asked.name_box.text = name
            asked.group_box.text = "Games"
            asked.accept()
            return asked.result

        self.manager.answers = [fill, *then]
        press(dialog, "install")

    def test_install_and_uninstall(self) -> None:
        """Install and uninstall."""
        script = self.home / "snake.py"
        script.write_text("", "utf-8")
        dialog = self.dialog()
        self.install(dialog, script, "Snake")
        manifest = self.home / "apps" / "snake.toml"
        entry = registry.read_manifest(manifest)
        self.assertEqual((entry.name, entry.group), ("Snake", "Games"))
        self.assertIn("snake", self.manager.registry)
        self.assertEqual(
            dialog.applications.table.data[0][:3], ["snake", "Snake", "Games"]
        )
        self.assertEqual(dialog.behaviour.autostart.items, ["Snake"])
        self.manager.answers = [answered("uninstall")]
        press(dialog, "uninstall")
        self.assertFalse(manifest.exists())
        self.assertNotIn("snake", self.manager.registry)
        self.assertEqual(dialog.applications.table.data, [])

    def test_replacing_asks_first(self) -> None:
        """An application of the same id is replaced only once agreed."""
        script = self.home / "snake.py"
        script.write_text("", "utf-8")
        dialog = self.dialog()
        self.install(dialog, script, "Snake")
        manifest = self.home / "apps" / "snake.toml"
        kept = "# kept\n"
        manifest.write_text(manifest.read_text("utf-8") + kept, "utf-8")
        self.install(dialog, script, "Snake", answered("cancel"))
        self.assertEqual(self.manager.asked, ["Install", "Install", "Install"])
        self.assertTrue(manifest.read_text("utf-8").endswith(kept))
        self.install(dialog, script, "Snake", answered("ok"))
        self.assertFalse(manifest.read_text("utf-8").endswith(kept))

    def test_a_module_that_cannot_be_imported(self) -> None:
        """Said, and nothing installed."""
        dialog = self.dialog()

        def fill(asked: Dialog) -> str | None:
            assert isinstance(asked, InstallDialog)
            asked.program.text = "no_such_module_here:App"
            asked.accept()
            return asked.result

        self.manager.answers = [fill, answered("ok")]
        press(dialog, "install")
        self.assertEqual(self.manager.asked, ["Install", "Install"])
        self.assertFalse((self.home / "apps").exists())

    def test_never_called_desktop(self) -> None:
        """Never called desktop."""
        script = self.home / "desktop.py"
        script.write_text("", "utf-8")
        dialog = self.dialog()
        self.install(dialog, script, "Desktop", answered("ok"))
        self.assertEqual(self.manager.asked, ["Install", "Install"])
        self.assertFalse((self.home / "apps").exists())
        self.assertNotIn("desktop", self.manager.registry)


class ApplicationProblemTests(Configuration):
    """Installing and uninstalling that is cancelled or fails."""

    def snake(self, dialog: ConfigurationDialog, *then: Answer) -> None:
        """Install a script called Snake through Install.

        :param dialog: The settings dialog.
        :param then: Answers to later dialogs.
        """
        script = self.home / "snake.py"
        script.write_text("", "utf-8")

        def fill(asked: Dialog) -> str | None:
            assert isinstance(asked, InstallDialog)
            asked.program.text = str(script)
            asked.accept()
            return asked.result

        self.manager.answers = [fill, *then]
        press(dialog, "install")

    def test_install_cancelled_or_left_blank(self) -> None:
        """Cancelling installs nothing; a blank program is asked for again."""
        dialog = self.dialog()

        def blank(asked: Dialog) -> str | None:
            assert isinstance(asked, InstallDialog)
            asked.accept()
            self.assertIsNone(asked.entry)
            return "cancel"

        self.manager.answers = [blank]
        press(dialog, "install")
        self.assertEqual(self.manager.asked, ["Install"])
        self.assertFalse((self.home / "apps").exists())

    def test_install_that_cannot_be_written(self) -> None:
        """A manifest that cannot be written is said."""
        dialog = self.dialog()
        with mock.patch.object(
            registry, "write_manifest", side_effect=OSError("disk full")
        ):
            self.snake(dialog, answered("ok"))
        self.assertEqual(self.manager.asked, ["Install", "Install"])
        self.assertNotIn("snake", self.manager.registry)

    def test_uninstall_with_nothing_chosen(self) -> None:
        """With nothing installed, Uninstall asks nothing."""
        dialog = self.dialog()
        press(dialog, "uninstall")
        self.assertEqual(self.manager.asked, [])

    def test_uninstall_cancelled(self) -> None:
        """Cancelling keeps the application."""
        dialog = self.dialog()
        self.snake(dialog)
        self.manager.answers = [answered("cancel")]
        press(dialog, "uninstall")
        self.assertIn("snake", self.manager.registry)
        self.assertTrue(self.home.joinpath("apps", "snake.toml").exists())

    def test_uninstall_that_fails(self) -> None:
        """An application that cannot be uninstalled is said, and kept."""
        dialog = self.dialog()
        self.snake(dialog)
        self.manager.answers = [answered("uninstall"), answered("ok")]
        with mock.patch.object(
            install, "remove_application", side_effect=OSError("in use")
        ):
            press(dialog, "uninstall")
        self.assertEqual(self.manager.asked[-2:], ["Uninstall", "Uninstall"])
        self.assertIn("snake", self.manager.registry)

    def test_an_environment_made_for_it_can_go_too(self) -> None:
        """An application with its own environment offers to delete it."""
        dialog = self.dialog()
        self.snake(dialog)
        offered: list[str] = []

        def answer(asked: Dialog) -> str:
            offered.extend(
                widget.name or ""
                for widget in asked.widgets
                if isinstance(widget, Button)
            )
            return "cancel"

        self.manager.answers = [answer]
        with mock.patch.object(install, "made_venv", return_value=self.home / "venv"):
            press(dialog, "uninstall")
        self.assertEqual(offered, ["uninstall", "venv", "cancel"])


class SettingsProblemTests(Configuration):
    """Settings that cannot be read, kept or loaded, and files replaced."""

    def test_an_autostart_setting_that_cannot_be_read(self) -> None:
        """A broken autostart setting starts as none chosen."""
        with mock.patch.object(
            registry, "read_autostart", side_effect=registry.ManifestError("bad")
        ):
            dialog = self.dialog()
        self.assertEqual(dialog.behaviour.chosen, [])

    def test_desktop_settings_that_cannot_be_saved(self) -> None:
        """A settings file that cannot be written is said; OK stays open."""
        dialog = self.dialog()
        dialog.behaviour.escape_wait.set(300)
        self.manager.answers = [answered("ok")]
        with mock.patch.object(
            registry, "save_escape_timeout_setting", side_effect=OSError("read-only")
        ):
            press(dialog, "ok")
        self.assertEqual(self.manager.asked, ["Configuration"])
        self.assertIsNone(dialog.result)

    def test_a_submenu_delay_that_cannot_be_saved(self) -> None:
        """A settings file that cannot be written is said; OK stays open."""
        dialog = self.dialog()
        dialog.behaviour.submenu_delay.set(150)
        self.manager.answers = [answered("ok")]
        with mock.patch.object(
            registry, "save_submenu_delay_setting", side_effect=OSError("read-only")
        ):
            press(dialog, "ok")
        self.assertEqual(self.manager.asked, ["Configuration"])
        self.assertIsNone(dialog.result)

    def test_installing_is_single_instance_unless_unchecked(self) -> None:
        """Single Instance: Enabled is on, in the column of the name and group."""
        dialog = InstallDialog()
        self.assertEqual(dialog.single.labels, ["&Enabled"])
        self.assertEqual([dialog.single.checked[0]], [True])
        self.assertEqual(dialog.single.rect.column, dialog.name_box.rect.column)
        self.assertEqual(dialog.single.rect.column, dialog.group_box.rect.column)
        label = next(
            w
            for w in dialog.options.children
            if isinstance(w, Label) and w.text == "Single Instance"
        )
        self.assertEqual(label.rect.row, dialog.single.rect.row)

    def test_replacing_a_file_is_asked_first(self) -> None:
        """Saving over a file asks first; No keeps it."""
        path = self.home / "mine.json"
        path.write_text("kept\n", "utf-8")
        dialog = self.dialog()
        self.manager.answers = [file_chosen(path), answered("cancel")]
        press(dialog, "save_shortcuts")
        self.assertEqual(self.manager.asked, ["Save the shortcuts as", "Shortcuts"])
        self.assertEqual(path.read_text("utf-8"), "kept\n")

    def test_shortcut_files_cancelled_or_broken(self) -> None:
        """Cancelling loads and saves nothing; a broken file is said."""
        broken = self.home / "broken.json"
        broken.write_text("{not json", "utf-8")
        dialog = self.dialog()
        self.manager.answers = [
            answered("cancel"),
            answered("cancel"),
            file_chosen(broken),
            answered("ok"),
        ]
        press(dialog, "load_shortcuts")
        press(dialog, "save_shortcuts")
        press(dialog, "load_shortcuts")
        self.assertEqual(
            self.manager.asked,
            ["Load shortcuts", "Save the shortcuts as", "Load shortcuts", "Shortcuts"],
        )
        self.assertEqual(self.manager.shortcuts.bindings, DEFAULTS)

    def test_shortcuts_that_cannot_be_kept(self) -> None:
        """A shortcuts file that cannot be written is said."""
        blocker = self.home / "blocker"
        blocker.write_text("", "utf-8")
        self.manager.shortcuts_path = blocker / "shortcuts.json"
        dialog = self.dialog()
        dialog.shortcuts.table.move_to(list(DEFAULTS).index("exit"))
        press(dialog, "remove_keys")
        self.manager.answers = [answered("ok")]
        self.assertFalse(dialog.shortcuts.save())
        self.assertEqual(self.manager.asked, ["Shortcuts"])

    def test_a_custom_colour_mistyped_then_cancelled(self) -> None:
        """Text that is no colour yet changes nothing; Cancel answers cancel."""
        asked = ColourDialog(Rgb(1, 2, 3))
        asked.text.text = "#ff02"
        asked._typed()
        self.assertEqual([box.value for box in asked.parts], [1, 2, 3])
        press(asked, "cancel")
        self.assertEqual(asked.result, "cancel")


class RemoveApplicationTests(Configuration):
    """install.remove_application, shared with dasha uninstall-app."""

    def test_unknown(self) -> None:
        """An id that is not installed, or not an id at all."""
        with self.assertRaises(registry.ManifestError):
            install.remove_application("../outside")


class SettingsGapTests(unittest.TestCase):
    """The configuration dialog."""

    def test_replacing_a_file_that_is_there(self) -> None:
        """Asked about, and written when the answer is yes."""
        manager = PresentationManager()
        dialog = ConfigurationDialog(manager)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "settings.json")
            path.write_text("old", encoding="utf-8")
            with mock.patch.object(dialog, "ask", return_value="ok"):
                self.assertTrue(dialog.write(path, "new", "Shortcuts"))
            self.assertEqual(path.read_text(encoding="utf-8"), "new\n")


if __name__ == "__main__":
    unittest.main()
