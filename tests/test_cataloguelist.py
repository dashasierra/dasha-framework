"""Tests for the Catalogues dialog."""

# The dialog runs other dialogs (forms, questions) through its desktop, so
# these tests answer them from a script.
# pylint: disable=protected-access

from collections.abc import Callable
from typing import Any

from dasha import catalogue, catalogues
from dasha.catalogues import Location
from dasha.dialog import Dialog
from dasha.settings import ConfigurationDialog
from dasha.settings.cataloguelist import AddCatalogueDialog, CataloguesDialog
from tests.test_browse import sync
from tests.test_catalogues import FRIENDS, OTHERS
from tests.test_appstore import Store
from tests.test_settings import Answering, answered, press

type Answer = Callable[[Dialog], str | None]


def filled(name: str, url: str) -> Answer:
    """An answer that fills in the form and presses OK.

    :param name: What to put in the name box.
    :param url: What to put in the address box.
    """

    def answer(dialog: Dialog) -> str | None:
        assert isinstance(dialog, AddCatalogueDialog)
        dialog.name_box.text = name
        dialog.url_box.text = url
        press(dialog, "ok")
        return dialog.result

    return answer


class Cataloguing(Store):
    """A dialog answered from a script, with work done at once."""

    def setUp(self) -> None:
        super().setUp()
        self.desktop = Answering()
        self.desktop.handle_resize(80, 24)

    def dialog(self) -> CataloguesDialog:
        """Open the dialog."""
        return CataloguesDialog(self.desktop, spawn=sync)

    def rows(self, dialog: CataloguesDialog) -> list[list[str]]:
        """The rows of the list.

        :param dialog: The dialog.
        """
        return [dialog.table.data[index] for index in dialog.table.order]

    def choose(self, dialog: CataloguesDialog, name: str) -> None:
        """Choose a catalogue in the list.

        :param dialog: The dialog.
        :param name: Its name.
        """
        number = [one.name for one in dialog.locations].index(name)
        dialog.table.move_to(dialog.table.order.index(number))


class FormTests(Cataloguing):
    """Asking for a name and an address."""

    def form(self, name: str, url: str) -> AddCatalogueDialog:
        """Fill in the form, and press OK.

        :param name: What to put in the name box.
        :param url: What to put in the address box.
        """
        form = AddCatalogueDialog()
        form.name_box.text = name
        form.url_box.text = url
        press(form, "ok")
        return form

    def test_a_good_one(self) -> None:
        """The name is made into one."""
        form = self.form("My Friends", FRIENDS)
        self.assertEqual(form.result, "ok")
        self.assertEqual(form.location, Location("my-friends", FRIENDS))

    def test_what_is_wrong(self) -> None:
        """Said in the form, which stays open."""
        cases = [
            (("", FRIENDS), "A name is"),
            (("dasha", FRIENDS), "main catalogue"),
            (("ok", ""), "https"),
            (("ok", "http://example.com/i.json"), "https"),
            (("ok", "https://example.com/a b"), "no spaces"),
        ]
        for (name, url), words in cases:
            with self.subTest(name=name, url=url):
                form = self.form(name, url)
                self.assertIsNone(form.result)
                self.assertIn(words, form.info.text)

    def test_cancelled(self) -> None:
        """Cancel answers without a catalogue."""
        form = AddCatalogueDialog()
        press(form, "cancel")
        self.assertEqual(form.result, "cancel")
        self.assertIsNone(form.location)


class ListingTests(Cataloguing):
    """What is shown."""

    def test_the_catalogues(self) -> None:
        """The main one first."""
        catalogues.add("friends", FRIENDS)
        dialog = self.dialog()
        self.assertEqual(
            self.rows(dialog),
            [["dasha", catalogue.DEFAULT_URL], ["friends", FRIENDS]],
        )

    def test_a_bad_file(self) -> None:
        """Said, with the main catalogue still there."""
        (self.root / "catalogues.toml").write_text("x = [", encoding="utf-8")
        dialog = self.dialog()
        self.assertEqual(len(self.rows(dialog)), 1)
        self.assertIn("not usable", dialog.state.text)

    def test_it_fits_the_smallest_screen(self) -> None:
        """24 lines of 80 columns."""
        dialog = self.dialog()
        self.assertLessEqual(dialog.rect.height, self.desktop.workspace.height)
        self.assertLessEqual(dialog.rect.width, 80)


class AddingTests(Cataloguing):
    """Add..."""

    def add(self, dialog: CataloguesDialog, *answers: Answer) -> None:
        """Press Add... and answer what is asked.

        :param dialog: The dialog.
        :param answers: Answers to the form, and the question.
        """
        self.desktop.answers = list(answers)
        press(dialog, "add")

    def test_adding(self) -> None:
        """It asks, looks at the catalogue, and adds it."""
        dialog = self.dialog()
        self.add(dialog, filled("friends", FRIENDS), answered("ok"))
        self.assertEqual(self.desktop.asked, ["Add a catalogue", "Add a catalogue"])
        self.assertEqual(catalogues.read_custom()[0], [Location("friends", FRIENDS)])
        self.assertEqual([row[0] for row in self.rows(dialog)], ["dasha", "friends"])
        self.assertEqual(dialog.state.text, "Added friends, with 1 application.")
        self.assertFalse(dialog.busy)

    def test_the_question_warns(self) -> None:
        """What a catalogue can do, before it is added."""
        dialog = self.dialog()
        said: list[str] = []

        def look(question: Dialog) -> str:
            said.append(
                "\n".join(w.text for w in question.widgets if hasattr(w, "text"))
            )
            return "cancel"

        self.add(dialog, filled("friends", FRIENDS), look)
        self.assertIn("runs its own code", " ".join(said[0].split()))
        self.assertIn("Add friends?", said[0])
        self.assertEqual(catalogues.read_custom()[0], [])

    def test_the_form_cancelled(self) -> None:
        """Nothing happens."""
        dialog = self.dialog()
        self.add(dialog, answered("cancel"))
        self.assertEqual(self.desktop.asked, ["Add a catalogue"])
        self.assertEqual(catalogues.read_custom()[0], [])

    def test_one_that_cannot_be_used(self) -> None:
        """It is not added, and why is said."""
        self.broken[FRIENDS] = "not valid JSON"
        dialog = self.dialog()
        self.add(dialog, filled("friends", FRIENDS), answered("ok"))
        self.assertEqual(catalogues.read_custom()[0], [])
        self.assertIn("friends was not added", dialog.state.text)
        self.assertIn("not valid JSON", dialog.state.text)
        self.assertFalse(dialog.busy)

    def test_a_name_taken_meanwhile(self) -> None:
        """The change is checked again, as it is made."""
        dialog = self.dialog()
        catalogues.add("friends", OTHERS)
        self.add(dialog, filled("friends", FRIENDS), answered("ok"))
        self.assertEqual(catalogues.read_custom()[0], [Location("friends", OTHERS)])
        self.assertIn("was not added: a catalogue is called", dialog.state.text)

    def test_closed_while_it_was_checked(self) -> None:
        """What was being added is dropped."""
        held: list[Callable[[Any], None]] = []

        def later(manager: object, work: object, done: Callable[[Any], None]) -> None:
            del manager, work
            held.append(done)

        dialog = CataloguesDialog(self.desktop, spawn=later)
        self.add(dialog, filled("friends", FRIENDS), answered("ok"))
        self.assertTrue(dialog.busy)
        self.assertEqual(dialog.state.text, "Checking friends ...")
        dialog.cancel()
        held[0](3)
        self.assertEqual(catalogues.read_custom()[0], [])

    def test_nothing_else_while_checking(self) -> None:
        """Add... and Remove wait."""
        dialog = self.dialog()
        dialog.busy = True
        self.add(dialog)
        press(dialog, "remove")
        self.assertEqual(self.desktop.asked, [])


class RemovingTests(Cataloguing):
    """Remove."""

    def test_removing(self) -> None:
        """It asks, and then it is gone."""
        catalogues.add("friends", FRIENDS)
        dialog = self.dialog()
        self.choose(dialog, "friends")
        self.desktop.answers = [answered("ok")]
        press(dialog, "remove")
        self.assertEqual(self.desktop.asked, ["Remove a catalogue"])
        self.assertEqual(catalogues.read_custom()[0], [])
        self.assertEqual([row[0] for row in self.rows(dialog)], ["dasha"])
        self.assertEqual(dialog.state.text, "Removed friends.")

    def test_changed_mind(self) -> None:
        """Cancel keeps it."""
        catalogues.add("friends", FRIENDS)
        dialog = self.dialog()
        self.choose(dialog, "friends")
        self.desktop.answers = [answered("cancel")]
        press(dialog, "remove")
        self.assertEqual(len(catalogues.read_custom()[0]), 1)

    def test_the_main_one(self) -> None:
        """It is not asked about, and stays."""
        dialog = self.dialog()
        self.choose(dialog, "dasha")
        press(dialog, "remove")
        self.assertEqual(self.desktop.asked, [])
        self.assertIn("cannot be removed", dialog.state.text)
        self.assertEqual(len(self.rows(dialog)), 1)

    def test_one_that_went_already(self) -> None:
        """Said, and the list is not changed under it."""
        catalogues.add("friends", FRIENDS)
        dialog = self.dialog()
        self.choose(dialog, "friends")
        catalogues.remove("friends")
        self.desktop.answers = [answered("ok")]
        press(dialog, "remove")
        self.assertIn('no catalogue "friends"', dialog.state.text)

    def test_with_nothing_chosen(self) -> None:
        """Nothing to remove."""
        dialog = self.dialog()
        dialog.table.set_rows([])
        dialog.locations = []
        press(dialog, "remove")
        self.assertEqual(self.desktop.asked, [])


class FromConfiguration(Cataloguing):
    """Catalogues... on the Applications page."""

    def setUp(self) -> None:
        super().setUp()
        self.desktop.settings_path = self.root / "settings.toml"
        self.desktop.colours_path = self.root / "colours.json"
        self.desktop.shortcuts_path = self.root / "shortcuts.json"
        self.desktop.themes_folder = self.root / "themes"

    def test_the_button_opens_the_dialog(self) -> None:
        """It is shown over Configuration."""
        dialog = ConfigurationDialog(self.desktop)
        seen: list[Any] = []

        def look(asked: Dialog) -> str:
            seen.append(asked)
            return "cancel"

        self.desktop.answers = [look]
        press(dialog, "catalogues")
        self.assertIsInstance(seen[0], CataloguesDialog)
