"""Tests for Dasha Desktop itself: its menus, its help and how it starts."""

# dasha_desktop is found only once tests.desktop_support has added its folder.
# pylint: disable=wrong-import-order

import re
import unittest
from unittest import mock

from dasha.application import Application
from dasha.canvas import Rect
from dasha.help import HelpBook, HelpWindow, resolve_link
from dasha.markdown import lay_out, parse
from dasha.menu import MenuItem
from dasha.registry import DESKTOP_ID, AppEntry, save_autostart_setting
from dasha.shortcuts import Shortcuts
from dasha.window import Window

from tests.desktop_support import DESKTOP, isolated_home
from tests.hosted_apps import Hello

from dasha_desktop.manager import HELP_PAGES, DesktopManager
from desktop import DashaDesktop


class _Silent(Application):
    """An application with no help."""

    name = "Silent"

    def start(self) -> None:
        self.open(Window("Silent", Rect(2, 2, 6, 30), closable=True))


def labels(items: list[MenuItem]) -> list[str]:
    """The labels of menu items.

    :param items: The items.
    """
    return [item.label for item in items]


def item_called(items: list[MenuItem], label: str) -> MenuItem:
    """The menu item with a label.

    :param items: The items.
    :param label: The label.
    """
    return next(item for item in items if item.label == label)


def choose(item: MenuItem) -> None:
    """Do what choosing a menu item does.

    :param item: The item.
    """
    assert item.action is not None
    item.action()


class MenuTests(unittest.TestCase):
    """The system menu."""

    def setUp(self) -> None:
        self.manager = DesktopManager()

    def test_its_items(self) -> None:
        """Config... and Run..., then what the framework gives."""
        self.assertEqual(
            labels(self.manager.system_menu.items)[:4],
            ["&Config...", "&Run...", "&Prompt", "&Help"],
        )
        self.assertEqual(labels(self.manager.help_menu.items), ["&About", "&Contents"])

    def test_once_however_many_are_registered(self) -> None:
        """Registering applications adds nothing to the system menu."""
        before = labels(self.manager.system_menu.items)
        self.manager.register(Hello)
        self.manager.register({"Silent": _Silent})
        self.assertEqual(labels(self.manager.system_menu.items), before)
        self.assertEqual(
            labels(self.manager.applications_menu.items), ["&Hello", "&Silent"]
        )

    def test_the_desktop_is_not_offered(self) -> None:
        """It cannot run on itself."""
        self.manager.register(
            [
                AppEntry(DESKTOP_ID, "Dasha Desktop", "desktop.py"),
                AppEntry("x", "X", "x.py"),
            ]
        )
        self.assertEqual(list(self.manager.registry), ["x"])
        self.assertEqual(labels(self.manager.applications_menu.items), ["&X"])

    def test_configuration_needs_the_desktop_running(self) -> None:
        """Nothing to show it on: nothing."""
        with mock.patch.object(self.manager, "execute") as execute:
            self.manager.configuration_dialog()
        execute.assert_not_called()

    def test_configuration_is_shown(self) -> None:
        """Where dialogs can be."""
        with (
            mock.patch.object(DesktopManager, "can_show_dialogs", True),
            mock.patch.object(self.manager, "execute") as execute,
        ):
            choose(item_called(self.manager.system_menu.items, "&Config..."))
        self.assertEqual(execute.call_args.args[0].title, "Configuration")

    def test_its_name(self) -> None:
        """What it calls itself."""
        self.assertEqual(self.manager.program_name, "Dasha Desktop")
        self.assertEqual(self.manager.about_title, "About Dasha Desktop")
        self.assertIn("Dasha Desktop", self.manager.exit_message)


class HelpTests(unittest.TestCase):
    """The desktop's help."""

    def setUp(self) -> None:
        self.manager = DesktopManager()
        self.manager.handle_resize(80, 24)

    def contents(self) -> MenuItem:
        """Help -> Contents."""
        return item_called(self.manager.help_menu.items, "&Contents")

    def help_windows(self) -> list[HelpWindow]:
        """The help windows on the desktop."""
        return [w for w in self.manager.windows if isinstance(w, HelpWindow)]

    def test_contents_opens_the_index(self) -> None:
        """A system menu item."""
        self.assertEqual(self.manager.help_folder, HELP_PAGES)
        choose(self.contents())
        window = self.help_windows()[0]
        self.assertEqual(window.view.topic, "index")
        self.assertEqual(window.title, "Dasha Desktop Help")

    def test_the_key_on_an_empty_desktop(self) -> None:
        """F1 shows it."""
        self.manager.handle_event("f1")
        self.assertEqual(len(self.help_windows()), 1)

    def test_the_key_is_shown_not_taken(self) -> None:
        """An application with no help has none of the desktop's."""
        self.assertEqual(self.contents().shortcut, "F1")
        self.assertTrue(self.contents().shows_key_only)
        self.manager.launch(_Silent)
        self.manager.handle_event("f1")
        self.assertEqual(self.help_windows(), [])

    def test_the_shown_key_follows_the_shortcuts(self) -> None:
        """Contents shows the help key, whichever it is."""
        self.manager.set_shortcuts(Shortcuts({"help": ["ctrl+h"]}))
        self.assertEqual(self.contents().shortcut, "Ctrl+H")


class ShippedPagesTests(unittest.TestCase):
    """The pages that come with Dasha Desktop."""

    def setUp(self) -> None:
        self.book = HelpBook(HELP_PAGES)

    def test_every_page_is_there(self) -> None:
        """Every page is there."""
        self.assertEqual(
            self.book.topics(),
            [
                "applications",
                "configuration",
                "index",
                "keyboard",
                "menus",
                "running",
                "windows",
            ],
        )

    def test_every_link_goes_somewhere(self) -> None:
        """Every link goes somewhere."""
        for topic in self.book.topics():
            document = lay_out(parse(self.book.page(topic)), 60)
            for link in document.links:
                with self.subTest(topic=topic, target=link.target):
                    name, anchor = resolve_link(topic, link.target)
                    text = self.book.read(name)
                    assert text is not None
                    if anchor:
                        self.assertIn(anchor, lay_out(parse(text), 60).anchors)

    def test_the_topics_that_dialogs_name_are_there(self) -> None:
        """The topics that dialogs name are there."""
        anchors = lay_out(parse(self.book.page("configuration")), 60).anchors
        for slug in ("theme", "shortcuts", "behaviour", "applications"):
            self.assertIn(slug, anchors)
        self.assertIsNotNone(self.book.read("running"))

    def test_they_use_code_page_437(self) -> None:
        """They use code page 437."""
        for topic in self.book.topics():
            text = self.book.read(topic) or ""
            with self.subTest(topic=topic):
                self.assertEqual(
                    {char for char in text if not _on_code_page_437(char)}, set()
                )


def _on_code_page_437(char: str) -> bool:
    """Whether code page 437 has a character.

    :param char: The character.
    """
    try:
        char.encode("cp437")
        return True
    except UnicodeEncodeError:
        return re.match("[\u2190-\u2195]", char) is not None


class StartingTests(unittest.TestCase):
    """``desktop.py``."""

    def setUp(self) -> None:
        self.home = isolated_home(self)

    def test_the_manager_it_runs_on(self) -> None:
        """A desktop manager with the given keys."""
        shortcuts = Shortcuts({"help": ["ctrl+h"]})
        manager = DashaDesktop.presentation_manager(shortcuts)
        self.assertIsInstance(manager, DesktopManager)
        self.assertIs(manager.shortcuts, shortcuts)

    def test_autostart(self) -> None:
        """Read from ``settings.toml``."""
        self.assertEqual(list(DashaDesktop.autostart()), [])
        save_autostart_setting(["hello"], self.home / "settings.toml")
        self.assertEqual(list(DashaDesktop.autostart()), ["hello"])

    def test_run_is_the_command_line(self) -> None:
        """``python desktop.py`` takes the options of ``dasha desktop``."""
        with (
            mock.patch("sys.argv", ["desktop.py", "--monochrome"]),
            mock.patch("dasha.__main__.main", return_value=0) as main,
        ):
            self.assertEqual(DashaDesktop().run(), 0)
        main.assert_called_once_with(["desktop", "--monochrome"], desktop=DashaDesktop)

    def test_it_can_be_installed(self) -> None:
        """The script that the catalogue runs is there, with its package."""
        self.assertTrue((DESKTOP / "desktop.py").is_file())
        self.assertTrue((DESKTOP / "dasha_desktop" / "__init__.py").is_file())


if __name__ == "__main__":
    unittest.main()
