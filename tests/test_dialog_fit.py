"""Dialogs hold what is in them: no button, or its shadow, is cut off by the frame."""

import unittest
from collections.abc import Callable

from dasha.canvas import Rect
from dasha.dialog import (
    Dialog,
    confirm,
    information,
    question,
)
from dasha.registry import AppEntry
from dasha.settings import EditDialog, ConfigurationDialog
from dasha.widgets import Label
from dasha.settings.cataloguelist import AddCatalogueDialog
from tests.test_browse import Browsing
from tests.test_cataloguelist import Cataloguing


class Fits(unittest.TestCase):
    """A check that a dialog's widgets lie within its interior."""

    def assert_fits(self, dialog: Dialog) -> None:
        """Every widget, on every page, and a button's shadow too.

        :param dialog: The dialog.
        """
        interior = dialog.interior
        for widget in dialog.widgets:
            if widget.parent is not None:
                continue  # placed by its container, which is checked
            with self.subTest(dialog=dialog.title, widget=widget.name):
                self.assertLessEqual(widget.rect.bottom, interior.height)
                self.assertLessEqual(widget.rect.right, interior.width)
        self.assertEqual(dialog.max_scroll, (0, 0), dialog.title)


SMALL = Rect(1, 0, 22, 80)
"""The workspace of an 80 by 24 terminal."""

LARGE = Rect(1, 0, 58, 200)
"""The workspace of a big one."""


def texts(dialog: Dialog) -> list[str]:
    """The text of a dialog's labels.

    :param dialog: The dialog.
    """
    return [w.text for w in dialog.widgets if hasattr(w, "text")]


class MessageDialogs(Fits):
    """Message dialogs, whatever the message and the screen."""

    MESSAGES = [
        "",
        "Short",
        "word " * 60,
        "x" * 300,
        "\n".join("line" * 5 for _ in range(40)),
        "C:\\" + "folder\\" * 30 + "file.json: cannot read it",
    ]

    def makers(self) -> list[Callable[[str], Dialog]]:
        """The ways to make a message dialog."""
        return [
            lambda m: confirm("T", m),
            lambda m: question("T", m, [("&Yes", "y"), ("&No", "n"), ("&Maybe", "m")]),
            lambda m: information("T", m),
        ]

    def test_the_dialog_fits_the_screen_it_is_shown_on(self) -> None:
        """With its shadow, on a small screen and a big one."""
        for area in (SMALL, LARGE):
            for message in self.MESSAGES:
                for make in self.makers():
                    dialog = make(message)
                    dialog.centre(area)
                    self.assert_fits(dialog)
                    with self.subTest(area=area.height, message=message[:12]):
                        self.assertGreaterEqual(dialog.rect.row, area.row)
                        self.assertLessEqual(dialog.rect.bottom + 1, area.bottom)
                        self.assertLessEqual(dialog.rect.right + 2, area.right)

    def test_a_big_screen_loses_nothing(self) -> None:
        """A long message is shown whole, with its lines as they were."""
        lines = [f"{n}: " + "w" * 90 for n in range(30)]
        dialog = information("T", "\n".join(lines))
        dialog.centre(LARGE)
        self.assertEqual(texts(dialog)[:30], lines)
        self.assertNotIn("...", texts(dialog))

    def test_a_small_screen_wraps_and_cuts(self) -> None:
        """The words are kept when wrapped; too many lines end with dots."""
        dialog = information("T", "alpha " * 40)
        dialog.centre(SMALL)
        self.assertEqual(" ".join(texts(dialog)).split().count("alpha"), 40)
        dialog = information("T", "\n".join(str(n) for n in range(50)))
        dialog.centre(SMALL)
        self.assertIn("...", texts(dialog))
        self.assertNotIn("49", texts(dialog))

    def test_it_is_laid_out_again_for_the_next_screen(self) -> None:
        """Moving to a bigger area gets the whole message back."""
        message = "\n".join(str(n) for n in range(50))
        dialog = information("T", message)
        dialog.centre(SMALL)
        dialog.centre(LARGE)
        self.assertEqual(texts(dialog)[:50], [str(n) for n in range(50)])

    def test_a_message_that_fits_is_as_it_was(self) -> None:
        """Nothing is changed that fits."""
        dialog = information("T", "  indented\nsecond")
        before = (dialog.rect.height, dialog.rect.width)
        dialog.centre(SMALL)
        self.assertEqual((dialog.rect.height, dialog.rect.width), before)
        self.assertIn("  indented", texts(dialog))

    def test_what_was_added_stays(self) -> None:
        """A widget a caller put in the dialog is kept, with the buttons."""
        dialog = confirm("T", "Sure?")
        dialog.add(Label("Extra", 3, 2, name="extra"))
        dialog.centre(SMALL)
        self.assertIsNotNone(dialog.widget("extra"))
        self.assertIsNotNone(dialog.widget("ok"))
        self.assertEqual(texts(dialog)[0], "Sure?")

    def test_the_buttons_still_work(self) -> None:
        """The first button has the focus, as before."""
        dialog = confirm("T", "x" * 300)
        dialog.centre(SMALL)
        self.assertIs(dialog.focused, dialog.widget("ok"))


class Catalogues(Cataloguing, Fits):
    """The catalogue dialogs."""

    def test_the_list(self) -> None:
        """Its buttons' shadows are inside the frame."""
        self.assert_fits(self.dialog())

    def test_the_form(self) -> None:
        """Likewise."""
        self.assert_fits(AddCatalogueDialog())


class Applications(Browsing, Fits):
    """The Browse dialog."""

    def test_browse(self) -> None:
        """Fits its frame."""
        self.assert_fits(self.dialog())


class Editing(Fits):
    """The Edit dialog, with an environment to choose or not."""

    def test_edit(self) -> None:
        """Fits its frame, whichever way the environment is shown."""
        entry = AppEntry("x", "X", "x.py", venv="/some/venv")
        for own_venv in (False, True):
            with self.subTest(own_venv=own_venv):
                self.assert_fits(
                    EditDialog(entry, from_catalogue=own_venv, own_venv=own_venv)
                )


class Configuration(Cataloguing, Fits):
    """Every page of Configuration is checked, shown or not."""

    def test_settings(self) -> None:
        """Fits its frame."""
        self.desktop.settings_path = self.root / "settings.toml"
        self.desktop.colours_path = self.root / "colours.json"
        self.desktop.shortcuts_path = self.root / "shortcuts.json"
        self.desktop.themes_folder = self.root / "themes"
        self.assert_fits(ConfigurationDialog(self.desktop))

    def test_the_applications_page_needs_no_scrolling(self) -> None:
        """Its row of buttons is no wider than the page."""
        self.desktop.settings_path = self.root / "settings.toml"
        dialog = ConfigurationDialog(self.desktop)
        dialog.tabs.select(3)
        self.assert_fits(dialog)
