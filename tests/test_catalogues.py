"""Tests for the list of catalogues, using more than one, and the Catalogues dialog."""

# The dialog runs other dialogs (forms, questions) through its desktop, so
# these tests answer them from a script.
# pylint: disable=protected-access

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dasha import catalogue, catalogues, receipts
from dasha.catalogues import CataloguesError, Location
from tests.test_appstore import Store, make_entry

FRIENDS = "https://friends.example/index.json"
OTHERS = "https://others.example/index.json"


class Listing(unittest.TestCase):
    """The file of catalogues that were added."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "catalogues.toml"

    def write(self, text: str) -> None:
        """Write the file.

        :param text: Its contents.
        """
        self.path.write_text(text, encoding="utf-8")

    def test_nothing_added(self) -> None:
        """Only the main catalogue, and no file."""
        self.assertEqual(catalogues.read_custom(self.path), ([], []))
        found, problems = catalogues.all_locations(self.path)
        self.assertEqual((found, problems), ([catalogues.MAIN], []))
        self.assertEqual(catalogues.MAIN.url, catalogue.DEFAULT_URL)
        self.assertTrue(catalogues.MAIN.is_main)

    def test_adding_and_reading(self) -> None:
        """What is added is read back, after the main one."""
        added = catalogues.add("friends", FRIENDS, self.path)
        catalogues.add("others", OTHERS, self.path)
        self.assertEqual(added, Location("friends", FRIENDS))
        self.assertFalse(added.is_main)
        found, problems = catalogues.all_locations(self.path)
        self.assertEqual(problems, [])
        self.assertEqual([one.name for one in found], ["dasha", "friends", "others"])
        text = self.path.read_text(encoding="utf-8")
        self.assertIn(
            '[[catalogue]]\nname = "friends"\nurl = "' + FRIENDS + '"\n', text
        )

    def test_a_loopback_address_is_allowed(self) -> None:
        """For writing a catalogue."""
        catalogues.add("mine", "http://localhost:8000/index.json", self.path)
        self.assertEqual(len(catalogues.read_custom(self.path)[0]), 1)

    def test_refusals(self) -> None:
        """Each says why, and changes nothing."""
        catalogues.add("friends", FRIENDS, self.path)
        before = self.path.read_text(encoding="utf-8")
        cases = [
            (("", FRIENDS + "x"), "a name is"),
            (("Has Space", OTHERS), "a name is"),
            (("x" * 25, OTHERS), "a name is"),
            (("dasha", OTHERS), "main catalogue"),
            (("friends", OTHERS), "called"),
            (("other", FRIENDS), "that address is the catalogue"),
            (("other", catalogue.DEFAULT_URL), "that address is the catalogue"),
            (("other", "http://example.com/i.json"), ""),
            (("other", "file:///etc/passwd"), ""),
            (("other", "ftp://example.com/i.json"), ""),
            (("other", "https://user:pw@example.com/i.json"), ""),
            (("other", "https://example.com/a b.json"), "no spaces"),
            (("other", "https://example.com/a\x1b.json"), "control"),
            (("other", "https://example.com/" + "x" * 300), "at most"),
        ]
        for (name, url), words in cases:
            with self.subTest(name=name, url=url[:30]):
                with self.assertRaises(CataloguesError) as caught:
                    catalogues.add(name, url, self.path)
                self.assertIn(words, str(caught.exception))
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_too_many(self) -> None:
        """There is a limit."""
        for number in range(catalogues.MAX_CUSTOM):
            catalogues.add(f"c{number}", f"https://c{number}.example/i.json", self.path)
        with self.assertRaises(CataloguesError) as caught:
            catalogues.add("more", "https://more.example/i.json", self.path)
        self.assertIn("20 catalogues already", str(caught.exception))

    def test_removing(self) -> None:
        """By name or by address; the others stay."""
        catalogues.add("friends", FRIENDS, self.path)
        catalogues.add("others", OTHERS, self.path)
        self.assertEqual(catalogues.remove("friends", self.path).name, "friends")
        self.assertEqual(catalogues.remove(OTHERS, self.path).name, "others")
        self.assertEqual(catalogues.read_custom(self.path), ([], []))

    def test_removing_what_cannot_be(self) -> None:
        """The main one stays, and so does a name not known."""
        for key in ("dasha", catalogue.DEFAULT_URL):
            with self.assertRaises(CataloguesError) as caught:
                catalogues.remove(key, self.path)
            self.assertIn("cannot be removed", str(caught.exception))
        with self.assertRaises(CataloguesError) as caught:
            catalogues.remove("nobody", self.path)
        self.assertIn('no catalogue "nobody"', str(caught.exception))

    def test_finding(self) -> None:
        """By name or address."""
        found = [catalogues.MAIN, Location("friends", FRIENDS)]
        self.assertEqual(catalogues.find(found, "friends"), found[1])
        self.assertEqual(catalogues.find(found, FRIENDS), found[1])
        self.assertIsNone(catalogues.find(found, "nobody"))

    def test_cleaning_names(self) -> None:
        """Lower case, with hyphens."""
        self.assertEqual(catalogues.clean_name("  My Friends! "), "my-friends")
        self.assertEqual(catalogues.clean_name("a" * 40), "a" * 24)
        self.assertEqual(catalogues.clean_name("***"), "")
        self.assertIsNone(catalogues.name_problem("my-friends"))

    def test_file_problems(self) -> None:
        """What is wrong is said, and the rest is used."""
        self.write(f"""
[[catalogue]]
name = "good"
url = "{FRIENDS}"

[[catalogue]]
name = "good"
url = "{OTHERS}"

[[catalogue]]
name = "twin"
url = "{FRIENDS}"

[[catalogue]]
name = "Bad Name"
url = "{OTHERS}"

[[catalogue]]
name = "badurl"
url = "http://example.com/i.json"

[[catalogue]]
name = "nourl"

[[catalogue]]
name = "main"
url = "{catalogue.DEFAULT_URL}"
""")
        found, problems = catalogues.read_custom(self.path)
        self.assertEqual([one.name for one in found], ["good"])
        self.assertEqual(len(problems), 6)
        self.assertIn("good: it is listed twice", problems[0])
        self.assertIn("a name is", problems[2])
        self.assertIn('give "name" and "url"', problems[4])
        self.assertIn("main catalogue", problems[5])

    def test_unusable_files(self) -> None:
        """A file that cannot be read gives no catalogues, and says why."""
        for text in ("this is = not [ toml", 'catalogue = "x"', "catalogue = [1]"):
            with self.subTest(text):
                self.write(text)
                found, problems = catalogues.read_custom(self.path)
                self.assertEqual(found, [])
                self.assertEqual(len(problems), 1)
        self.path.write_bytes(b"\xff\xfe\x00")
        self.assertEqual(len(catalogues.read_custom(self.path)[1]), 1)

    def test_too_many_in_the_file(self) -> None:
        """Those over the limit are left out."""
        blocks = "".join(
            f'[[catalogue]]\nname = "c{n}"\nurl = "https://c{n}.example/i.json"\n'
            for n in range(25)
        )
        self.write(blocks)
        found, problems = catalogues.read_custom(self.path)
        self.assertEqual(len(found), 20)
        self.assertIn("more than 20", problems[0])

    def test_a_name_with_control_characters_is_not_repeated(self) -> None:
        """A problem does not carry what could be sent to the terminal."""
        self.write(f'[[catalogue]]\nname = "a\\u001b[2J"\nurl = "{FRIENDS}"\n')
        _, problems = catalogues.read_custom(self.path)
        self.assertEqual(len(problems), 1)
        self.assertNotIn("\x1b", problems[0])


class Commands(Store):
    """dasha list-catalogues, add-catalogue and remove-catalogue."""

    def test_listing(self) -> None:
        """The main catalogue, then the others."""
        catalogues.add("friends", FRIENDS)
        code, out, _ = self.command("list-catalogues")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertRegex(lines[0], rf"^dasha\s+{catalogue.DEFAULT_URL}$")
        self.assertRegex(lines[1], rf"^friends\s+{FRIENDS}$")

    def test_listing_says_what_is_wrong_with_the_file(self) -> None:
        """On stderr."""
        (self.root / "catalogues.toml").write_text("not = [toml", encoding="utf-8")
        code, out, err = self.command("list-catalogues")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn("catalogues.toml", err)

    def test_adding(self) -> None:
        """It tells what to be careful of, looks at it, and adds it."""
        code, out, err = self.command("add-catalogue", "friends", FRIENDS, "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("runs its own code", out)
        self.assertIn("The catalogue has 1 application.", out)
        self.assertIn("Added the catalogue friends", out)
        self.assertEqual(catalogues.read_custom()[0], [Location("friends", FRIENDS)])

    def test_asking_first(self) -> None:
        """Only a yes adds it."""
        with mock.patch.object(catalogues, "ask_yes", return_value=False) as ask:
            code, out, _ = self.command("add-catalogue", "friends", FRIENDS)
        self.assertEqual(code, 1)
        self.assertIn("Nothing was added.", out)
        ask.assert_called_once_with("Add the catalogue friends?")
        self.assertEqual(catalogues.read_custom()[0], [])
        with mock.patch.object(catalogues, "ask_yes", return_value=True):
            code, _, _ = self.command("add-catalogue", "friends", FRIENDS)
        self.assertEqual(code, 0)

    def test_no_terminal_to_ask_at(self) -> None:
        """Without one, it will not guess."""
        with mock.patch.object(sys, "stdin", io.StringIO()):
            code, _, err = self.command("add-catalogue", "friends", FRIENDS)
        self.assertEqual(code, 1)
        self.assertIn("--yes goes ahead", err)
        self.assertEqual(catalogues.read_custom()[0], [])

    def test_a_catalogue_that_cannot_be_used(self) -> None:
        """It is not added, unless told not to look."""
        self.broken[FRIENDS] = "not valid JSON"
        code, _, err = self.command("add-catalogue", "friends", FRIENDS, "--yes")
        self.assertEqual(code, 1)
        self.assertIn("not valid JSON", err)
        self.assertEqual(catalogues.read_custom()[0], [])
        code, _, _ = self.command(
            "add-catalogue", "friends", FRIENDS, "--yes", "--no-check"
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(catalogues.read_custom()[0]), 1)

    def test_what_is_refused(self) -> None:
        """A name or address that cannot be used."""
        cases = [
            (("Friends", FRIENDS), 'would be "friends"'),
            (("dasha", FRIENDS), "main catalogue"),
            (("friends", "http://example.com/i.json"), ""),
            (("friends", catalogue.DEFAULT_URL), "that address is the catalogue"),
        ]
        for args, words in cases:
            with self.subTest(args):
                code, _, err = self.command("add-catalogue", *args, "--yes")
                self.assertEqual(code, 1)
                self.assertIn(words, err)
        self.assertEqual(catalogues.read_custom()[0], [])

    def test_removing(self) -> None:
        """It is gone from the list."""
        catalogues.add("friends", FRIENDS)
        code, out, _ = self.command("remove-catalogue", "friends")
        self.assertEqual(code, 0)
        self.assertIn("Removed the catalogue friends.", out)
        self.assertEqual(catalogues.read_custom()[0], [])
        code, _, err = self.command("remove-catalogue", "friends")
        self.assertEqual(code, 1)
        self.assertIn('no catalogue "friends"', err)
        code, _, err = self.command("remove-catalogue", "dasha")
        self.assertEqual(code, 1)
        self.assertIn("cannot be removed", err)

    def test_removing_keeps_what_was_installed(self) -> None:
        """Its applications are still there."""
        catalogues.add("friends", FRIENDS)
        self.command("get-app", "hello", "--catalogue", "friends", "--yes")
        self.command("remove-catalogue", "friends")
        self.assertTrue((self.root / "apps" / "hello.toml").exists())
        code, out, _ = self.command("update-apps", "--check")
        self.assertEqual(code, 0)
        self.assertIn("hello: its catalogue was not looked in", out)


class Many(Store):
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
