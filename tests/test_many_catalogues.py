"""Tests for using more than one catalogue."""

from typing import Any

from dasha import catalogue, catalogues, receipts
from dasha.browse import BrowseDialog
from tests.test_appstore import make_entry
from tests.test_browse import Browsing
from tests.test_catalogues import FRIENDS
from tests.test_settings import answered, press


class Many(Browsing):
    """Two catalogues that both have an editor."""

    def setUp(self) -> None:
        super().setUp()
        catalogues.add("friends", FRIENDS)
        self.main = catalogue.DEFAULT_URL
        self.by_url[self.main] = [
            make_entry(id="editor", name="Editor", summary="Edits text"),
            make_entry(id="stats", name="Stats", summary="Counts words"),
        ]
        self.by_url[FRIENDS] = [
            make_entry(
                id="editor", name="Editor", summary="Edits, our way", version="2.0.0"
            ),
            make_entry(id="notes", name="Notes", summary="Jots things down"),
        ]


class SearchTests(Many):
    """dasha search-apps."""

    def test_all_of_them(self) -> None:
        """Both catalogues are looked in, and each result says where it is."""
        code, out, err = self.command("search-apps")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), 4)
        self.assertTrue(
            any("Edits text" in line and "[in dasha]" in line for line in lines)
        )
        self.assertTrue(
            any("Edits, our way" in line and "[in friends]" in line for line in lines)
        )

    def test_one_catalogue(self) -> None:
        """By name or by address; nothing says where, as it is one."""
        for key in ("friends", FRIENDS):
            with self.subTest(key):
                code, out, _ = self.command("search-apps", "--catalogue", key)
                self.assertEqual(code, 0)
                self.assertEqual(len(out.splitlines()), 2)
                self.assertNotIn("[in ", out)
                self.assertIn("Jots things down", out)
                self.assertNotIn("Counts words", out)

    def test_an_address_that_was_not_added(self) -> None:
        """It can be looked in without being added."""
        self.by_url["https://one.example/i.json"] = [make_entry(id="one", name="One")]
        code, out, _ = self.command(
            "search-apps", "--catalogue", "https://one.example/i.json"
        )
        self.assertEqual(code, 0)
        self.assertIn("One", out)
        self.assertEqual(len(catalogues.read_custom()[0]), 1)

    def test_a_catalogue_that_is_not_known(self) -> None:
        """Said, with how to find out."""
        code, _, err = self.command("search-apps", "--catalogue", "nobody")
        self.assertEqual(code, 1)
        self.assertIn('no catalogue "nobody"', err)
        self.assertIn("list-catalogues", err)

    def test_an_address_that_cannot_be_used(self) -> None:
        """The reason, not a fetch."""
        code, _, err = self.command(
            "search-apps", "--catalogue", "http://example.com/i.json"
        )
        self.assertEqual(code, 1)
        self.assertIn("https", err)

    def test_one_that_cannot_be_fetched(self) -> None:
        """The others are still used, and the trouble is said."""
        self.broken[FRIENDS] = "cannot get the catalogue: offline"
        code, out, err = self.command("search-apps")
        self.assertEqual(code, 0)
        self.assertIn("Counts words", out)
        self.assertNotIn("Jots", out)
        self.assertIn("dasha: friends: cannot get the catalogue: offline", err)

    def test_none_can_be_fetched(self) -> None:
        """An error that names each."""
        self.broken[FRIENDS] = "offline"
        self.broken[self.main] = "gone"
        code, out, err = self.command("search-apps")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("dasha: gone; friends: offline", err)

    def test_notices_say_whose_they_are(self) -> None:
        """With several catalogues, a saved copy is named."""
        self.notice = "Showing a saved copy: offline"
        _, _, err = self.command("search-apps")
        self.assertIn("dasha: friends: Showing a saved copy: offline", err)
        _, _, err = self.command("search-apps", "--catalogue", "friends")
        self.assertIn("dasha: Showing a saved copy: offline", err)

    def test_what_was_added_is_not_usable_when_the_file_is_bad(self) -> None:
        """The main catalogue is still used, and the file's trouble is said."""
        (self.root / "catalogues.toml").write_text("x = [", encoding="utf-8")
        code, out, err = self.command("search-apps")
        self.assertEqual(code, 0)
        self.assertIn("Counts words", out)
        self.assertIn("catalogues.toml", err)


class GetTests(Many):
    """dasha get-app and update-apps."""

    def test_an_id_in_both(self) -> None:
        """It is not guessed."""
        code, _, err = self.command("get-app", "editor", "--yes")
        self.assertEqual(code, 1)
        self.assertIn('"editor" is in more than one catalogue (dasha, friends)', err)
        self.assertIn("--catalogue chooses one", err)
        self.assertEqual(receipts.read_receipts(), {})

    def test_choosing_one(self) -> None:
        """From the friends' catalogue, naming it."""
        code, out, _ = self.command(
            "get-app", "editor", "--catalogue", "friends", "--yes"
        )
        self.assertEqual(code, 0)
        self.assertIn("In the catalogue: friends", out)
        found = receipts.read_receipt("editor")
        assert found is not None
        self.assertEqual((found.catalogue, found.version), (FRIENDS, "2.0.0"))

    def test_the_main_catalogue_is_not_named(self) -> None:
        """It is the one that is trusted by default."""
        code, out, _ = self.command(
            "get-app", "editor", "--catalogue", "dasha", "--yes"
        )
        self.assertEqual(code, 0)
        self.assertNotIn("In the catalogue", out)

    def test_an_id_in_one(self) -> None:
        """No need to choose."""
        code, out, _ = self.command("get-app", "notes", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("In the catalogue: friends", out)

    def test_replacing_one_from_another_catalogue(self) -> None:
        """It says so, and the receipt follows."""
        self.command("get-app", "editor", "--catalogue", "dasha", "--yes")
        code, out, _ = self.command(
            "get-app", "editor", "--catalogue", "dasha", "--yes"
        )
        self.assertIn("is installed already", out)
        code, out, _ = self.command(
            "get-app", "editor", "--catalogue", "friends", "--yes"
        )
        self.assertEqual(code, 0)
        self.assertIn("It replaces editor 1.0.0, from another catalogue.", out)
        found = receipts.read_receipt("editor")
        assert found is not None
        self.assertEqual(found.catalogue, FRIENDS)

    def test_updates_from_each(self) -> None:
        """An application is updated from the catalogue it came from."""
        self.command("get-app", "editor", "--catalogue", "dasha", "--yes")
        self.command("get-app", "notes", "--yes")
        self.by_url[self.main][0] = make_entry(
            id="editor", name="Editor", summary="Edits text", version="1.1.0"
        )
        self.by_url[FRIENDS][1] = make_entry(
            id="notes", name="Notes", summary="Jots", version="3.0.0"
        )
        code, out, _ = self.command("update-apps", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("editor: 1.0.0 -> 1.1.0", out)
        self.assertIn("notes: 1.0.0 -> 3.0.0", out)
        editor, notes = receipts.read_receipt("editor"), receipts.read_receipt("notes")
        assert editor is not None and notes is not None
        self.assertEqual((editor.catalogue, editor.version), (self.main, "1.1.0"))
        self.assertEqual((notes.catalogue, notes.version), (FRIENDS, "3.0.0"))

    def test_updating_from_one_catalogue(self) -> None:
        """The others are left alone, and it says so."""
        self.command("get-app", "editor", "--catalogue", "dasha", "--yes")
        self.command("get-app", "notes", "--yes")
        self.by_url[self.main][0] = make_entry(
            id="editor", name="Editor", summary="Edits text", version="1.1.0"
        )
        self.by_url[FRIENDS][1] = make_entry(
            id="notes", name="Notes", summary="Jots", version="3.0.0"
        )
        code, out, _ = self.command("update-apps", "--catalogue", "friends", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("notes: 1.0.0 -> 3.0.0", out)
        self.assertIn("editor: its catalogue was not looked in", out)
        found = receipts.read_receipt("editor")
        assert found is not None
        self.assertEqual(found.version, "1.0.0")

    def test_a_catalogue_that_is_down(self) -> None:
        """What came from it is left, with a note; the rest is updated."""
        self.command("get-app", "editor", "--catalogue", "dasha", "--yes")
        self.command("get-app", "notes", "--yes")
        self.by_url[self.main][0] = make_entry(
            id="editor", name="Editor", summary="Edits text", version="1.1.0"
        )
        self.broken[FRIENDS] = "offline"
        code, out, err = self.command("update-apps", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("editor: 1.0.0 -> 1.1.0", out)
        self.assertIn("notes: its catalogue was not looked in", out)
        self.assertIn("friends: offline", err)


class BrowsingMany(Many):
    """The Browse dialog, with two catalogues."""

    def dialog_of_both(self, **options: Any) -> BrowseDialog:
        """Open the dialog on every catalogue.

        :param options: Options for it.
        """
        return self.dialog(**options)

    def test_both_are_listed_with_where_from(self) -> None:
        """A column says which."""
        dialog = self.dialog_of_both()
        rows = self.rows(dialog)
        self.assertEqual(len(rows), 4)
        self.assertEqual(
            sorted((row[0], row[3]) for row in rows),
            [
                ("Editor", "dasha"),
                ("Editor", "friends"),
                ("Notes", "friends"),
                ("Stats", "dasha"),
            ],
        )
        self.assertEqual(dialog.state.text, "4 applications")
        self.assertEqual(len(dialog.table.table_columns), 5)

    def test_one_catalogue_has_no_column(self) -> None:
        """It was not needed."""
        dialog = self.dialog(locations=[catalogues.MAIN])
        self.assertEqual(len(dialog.table.table_columns), 4)
        self.assertEqual(len(self.rows(dialog)), 2)

    def test_the_details_name_the_catalogue(self) -> None:
        """Whose application it is."""
        dialog = self.dialog_of_both()
        self.choose_from(dialog, "notes", "friends")
        self.assertIn("In the catalogue: friends", dialog.details.text)

    def choose_from(self, dialog: BrowseDialog, app_id: str, name: str) -> None:
        """Choose an application from a catalogue.

        :param dialog: The dialog.
        :param app_id: Its id.
        :param name: The catalogue's name.
        """
        for number, offer in enumerate(dialog.shown):
            if (offer.entry.id, offer.name) == (app_id, name):
                dialog.table.move_to(dialog.table.order.index(number))
                return
        self.fail(f"{app_id} from {name} is not listed")

    def test_installing_from_the_one_chosen(self) -> None:
        """The receipt has that catalogue's address."""
        dialog = self.dialog_of_both()
        self.choose_from(dialog, "editor", "friends")
        self.desktop.answers = [answered("ok")]
        press(dialog, "get")
        found = receipts.read_receipt("editor")
        assert found is not None
        self.assertEqual((found.catalogue, found.version), (FRIENDS, "2.0.0"))

    def test_the_other_catalogues_application_is_in_use(self) -> None:
        """Its id is taken, and getting it replaces."""
        self.command("get-app", "editor", "--catalogue", "dasha", "--yes")
        dialog = self.dialog_of_both()
        states = {(row[0], row[3]): row[2] for row in self.rows(dialog)}
        self.assertEqual(states[("Editor", "dasha")], "Got it")
        self.assertEqual(states[("Editor", "friends")], "In use")
        self.choose_from(dialog, "editor", "friends")
        self.assertEqual(dialog.act_button.label, "Re&place")
        asked: list[str] = []

        def look(question: Any) -> str:
            asked.append(
                "\n".join(w.text for w in question.widgets if hasattr(w, "text"))
            )
            return "ok"

        self.desktop.answers = [look]
        press(dialog, "get")
        self.assertIn("It replaces editor, installed from another catalogue.", asked[0])
        self.assertIn("Replace Editor?", asked[0])
        found = receipts.read_receipt("editor")
        assert found is not None
        self.assertEqual(found.catalogue, FRIENDS)

    def test_one_that_cannot_be_fetched(self) -> None:
        """The rest are listed, and the trouble is said."""
        self.broken[FRIENDS] = "offline"
        dialog = self.dialog_of_both()
        self.assertTrue(dialog.loaded)
        self.assertEqual(len(self.rows(dialog)), 2)
        self.assertEqual(dialog.state.text, "1 of 2 catalogues failed")
        self.assertEqual(dialog.trouble, "friends: offline")

    def test_none_can_be_fetched(self) -> None:
        """Why, for each, in the details."""
        self.broken[FRIENDS] = "offline"
        self.broken[self.main] = "gone"
        dialog = self.dialog_of_both()
        self.assertFalse(dialog.loaded)
        self.assertEqual(self.rows(dialog), [])
        self.assertIn("dasha: gone", dialog.details.text)
        self.assertIn("friends: offline", dialog.details.text)
        self.assertEqual(dialog.state.text, "2 of 2 catalogues failed")

    def test_the_catalogues_in_use_are_the_ones_added(self) -> None:
        """Without a choice, it uses the list."""
        dialog = self.dialog_of_both()
        self.assertEqual([one.name for one in dialog.locations], ["dasha", "friends"])
        catalogues.remove("friends")
        self.assertEqual([one.name for one in self.dialog().locations], ["dasha"])
