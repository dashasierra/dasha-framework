"""Tests for Dasha Desktop's Browse dialog."""

# dasha_desktop is found only once tests.desktop_support has added its folder.
# pylint: disable=wrong-import-order
# pylint: disable=protected-access
# pylint: disable=too-many-lines

import time
import unittest
from collections.abc import Callable
from typing import Any, cast
from unittest import mock

from dasha import appstore, catalogue, catalogues, install, receipts, registry
from dasha.catalogue import Catalogue, CatalogueEntry
from dasha.style import BLACK, BRIGHT_GREEN, Style
from dasha.terminal import Terminal
from dasha.widgets import Button, TextArea

from tests.desktop_support import (
    COMMIT,
    FRIENDS,
    Answering,
    Browsing,
    FakeTerminal,
    Fits,
    Store,
    answered,
    make_entry,
    press,
    sync,
)

from dasha_desktop.manager import DesktopManager
from dasha_desktop import browse
from dasha_desktop.browse import BrowseDialog
from dasha_desktop.settings import ConfigurationDialog


def ignore(text: str) -> None:
    """Take no notice of what is said.

    :param text: What is said.
    """
    del text


class ListingTests(Browsing):
    """What is shown."""

    def test_the_catalogue_is_listed(self) -> None:
        """Each application, with its state."""
        dialog = self.dialog()
        self.assertEqual(
            self.rows(dialog),
            [
                ["Editor", "1.0.0", "", "Edits text"],
                ["Old", "1.0.0", "Unusable", "Too new"],
                ["Stats", "1.0.0", "", "Counts words"],
            ],
        )
        self.assertEqual(dialog.busy, "")
        self.assertEqual(dialog.state.text, "3 applications")

    def test_what_is_installed(self) -> None:
        """An installed application, and one that has an update."""
        for entry in self.entries[:2]:
            appstore.install_entry(
                entry, catalogue_url=catalogue.DEFAULT_URL, progress=ignore
            )
        self.entries[0] = make_entry(
            id="editor", name="Editor", summary="Edits text", version="2.0.0"
        )
        dialog = self.dialog()
        states = {row[0]: row[2] for row in self.rows(dialog)}
        self.assertEqual(
            states, {"Editor": "Update", "Old": "Unusable", "Stats": "Got it"}
        )

    def test_a_saved_copy_and_left_out_entries(self) -> None:
        """Both are said."""
        self.notice = "Showing a saved copy: offline"
        self.problems = ("a: bad", "b: bad")
        dialog = self.dialog()
        self.assertEqual(
            dialog.state.text,
            "Showing a saved copy: offline; 2 entries left out",
        )

    def test_no_catalogue(self) -> None:
        """Why, instead of a list."""
        with mock.patch.object(
            catalogue,
            "load",
            side_effect=catalogue.CatalogueError("cannot get it\x1b[2J"),
        ):
            dialog = self.dialog()
        self.assertEqual(self.rows(dialog), [])
        self.assertEqual(dialog.state.text, "The catalogue could not be fetched")
        self.assertIn("cannot get it", dialog.details.text)
        self.assertNotIn("\x1b", dialog.details.text)
        self.assertEqual(dialog.busy, "")

    def test_refreshing(self) -> None:
        """It asks the server, whatever the copy's age."""
        dialog = self.dialog()
        self.entries.append(make_entry(id="new", name="New", summary="Brand new"))
        with mock.patch.object(catalogue, "load", wraps=self.load) as load:
            press(dialog, "refresh")
        self.assertEqual(load.call_args.kwargs["max_age"], 0.0)
        self.assertEqual(len(dialog.table.data), 4)

    def test_the_first_load_may_use_the_copy(self) -> None:
        """A fresh copy is enough when it opens."""
        with mock.patch.object(catalogue, "load", wraps=self.load) as load:
            self.dialog()
        self.assertEqual(load.call_args.kwargs["max_age"], catalogue.REFRESH_AFTER)

    def test_searching(self) -> None:
        """Words narrow the list, and keep the choice if it still matches."""
        dialog = self.dialog()
        self.choose(dialog, "stats")
        dialog.search.text = "words"
        dialog.search.on_change(dialog.search)  # type: ignore[misc]
        self.assertEqual([row[0] for row in self.rows(dialog)], ["Stats"])
        assert dialog.selected is not None
        self.assertEqual(dialog.selected.entry, self.entries[1])
        dialog.search.text = "zebra"
        dialog.search.on_change(dialog.search)  # type: ignore[misc]
        self.assertEqual(self.rows(dialog), [])
        self.assertEqual(dialog.details.text, "No application matches.")
        self.assertIsNone(dialog.selected)

    def test_it_fits_the_smallest_screen(self) -> None:
        """24 lines of 80 columns."""
        dialog = self.dialog()
        self.assertLessEqual(dialog.rect.height, self.desktop.workspace.height)
        self.assertLessEqual(dialog.rect.width, 80)


class DescribingTests(Browsing):
    """What is said of the application chosen."""

    def test_the_details(self) -> None:
        """Its description, where from, and tags."""
        self.entries[0] = make_entry(
            id="editor",
            name="Editor",
            summary="Edits text",
            author="Someone",
            description="Edits text, gently.\nTwo lines.",
            tags=["text", "editor"],
        )
        dialog = self.dialog()
        self.choose(dialog, "editor")
        text = dialog.details.text
        for words in (
            "Editor 1.0.0 by Someone",
            "Edits text, gently.",
            "Two lines.",
            "Code from: https://example.com/hello.py",
            "Tags: text, editor",
            "runs this application's code",
        ):
            self.assertIn(words, text)

    def test_what_cannot_be_installed(self) -> None:
        """Said, with the reason."""
        dialog = self.dialog()
        self.choose(dialog, "old")
        self.assertIn(
            "It cannot be installed here: it needs Python 99", dialog.details.text
        )

    def test_the_button_says_what_it_does(self) -> None:
        """Get, Update or Reinstall."""
        appstore.install_entry(
            self.entries[1], catalogue_url=catalogue.DEFAULT_URL, progress=ignore
        )
        self.entries[0] = make_entry(
            id="editor", name="Editor", summary="x", version="2.0.0"
        )
        appstore.install_entry(
            make_entry(id="editor", name="Editor", summary="x"),
            catalogue_url=catalogue.DEFAULT_URL,
            progress=ignore,
        )
        dialog = self.dialog()
        labels = {}
        for app_id in ("editor", "stats", "old"):
            self.choose(dialog, app_id)
            labels[app_id] = dialog.act_button.label
        self.assertEqual(
            labels, {"editor": "&Update", "stats": "Re&install", "old": "&Get"}
        )


class InstallingTests(Browsing):
    """Getting an application."""

    def press_get(self, dialog: BrowseDialog, app_id: str, *answers: Any) -> None:
        """Press Get on an application.

        :param dialog: The dialog.
        :param app_id: Its id.
        :param answers: Answers to the questions it asks.
        """
        self.choose(dialog, app_id)
        self.desktop.answers = list(answers)
        press(dialog, "get")

    def test_get(self) -> None:
        """It asks, installs, and says so."""
        dialog = self.dialog()
        self.press_get(dialog, "editor", answered("ok"))
        self.assertEqual(self.desktop.asked, ["Get"])
        self.assertTrue((self.root / "apps" / "editor.toml").exists())
        found = receipts.read_receipt("editor")
        assert found is not None
        self.assertEqual(found.catalogue, catalogue.DEFAULT_URL)
        self.assertEqual(self.installed, ["editor"])
        self.assertEqual(dialog.state.text, "Installed Editor 1.0.0")
        self.assertEqual(self.rows(dialog)[0][2], "Got it")
        self.assertEqual(dialog.act_button.label, "Re&install")
        self.assertEqual(dialog.busy, "")

    def test_it_installs_quietly(self) -> None:
        """Nothing is printed over the screen, and nothing reads the keyboard."""
        dialog = self.dialog()
        with mock.patch.object(
            appstore, "install_entry", wraps=appstore.install_entry
        ) as installing:
            self.press_get(dialog, "stats", answered("ok"))
        self.assertTrue(installing.call_args.kwargs["quiet"])
        self.assertFalse(installing.call_args.kwargs["force"])
        self.assertTrue(self.pip.call_args.kwargs["capture_output"])

    def test_the_question_says_what_it_is(self) -> None:
        """Where the code is from, in the question."""
        dialog = self.dialog()
        asked: list[str] = []

        def look(question: Any) -> str:
            asked.append(
                "\n".join(w.text for w in question.widgets if hasattr(w, "text"))
            )
            return "cancel"

        self.press_get(dialog, "stats", look)
        self.assertIn("the PyPI package dasha-hello 1.0.0", asked[0])
        self.assertIn("Get Stats?", asked[0])
        self.assertFalse((self.root / "apps").exists())

    def test_declined(self) -> None:
        """Nothing is installed without a yes."""
        dialog = self.dialog()
        self.press_get(dialog, "editor", answered("cancel"))
        self.assertFalse((self.root / "apps").exists())
        self.assertEqual(receipts.read_receipts(), {})
        self.assertEqual(self.installed, [])

    def test_enter_gets_it(self) -> None:
        """Choosing a row is the same as pressing Get."""
        dialog = self.dialog()
        self.choose(dialog, "editor")
        self.desktop.answers = [answered("ok")]
        dialog.table.choose()
        self.assertEqual(self.installed, ["editor"])

    def test_an_update_is_called_one(self) -> None:
        """The question and the button say Update."""
        appstore.install_entry(
            self.entries[0], catalogue_url=catalogue.DEFAULT_URL, progress=ignore
        )
        self.entries[0] = make_entry(
            id="editor", name="Editor", summary="Edits text", version="2.0.0"
        )
        dialog = self.dialog()
        self.press_get(dialog, "editor", answered("ok"))
        self.assertEqual(self.desktop.asked, ["Update"])
        found = receipts.read_receipt("editor")
        assert found is not None
        self.assertEqual(found.version, "2.0.0")
        self.assertEqual(self.rows(dialog)[0][2], "Got it")

    def test_one_that_was_not_from_the_catalogue(self) -> None:
        """Replacing it is asked, and only done if agreed."""
        registry.write_manifest(
            registry.AppEntry("editor", "Mine", "mine.py"), registry.MANIFEST_FOLDER
        )
        dialog = self.dialog()
        self.press_get(dialog, "editor", answered("cancel"))
        self.assertEqual(self.desktop.asked, ["Get"])
        self.assertEqual(
            registry.read_manifest(registry.MANIFEST_FOLDER / "editor.toml").name,
            "Mine",
        )
        self.desktop.asked.clear()
        self.press_get(dialog, "editor", answered("ok"), answered("ok"))
        self.assertEqual(self.desktop.asked, ["Get", "Get"])
        self.assertEqual(self.installed, ["editor"])
        self.assertEqual(
            registry.read_manifest(registry.MANIFEST_FOLDER / "editor.toml").name,
            "Editor",
        )

    def test_it_fails(self) -> None:
        """What went wrong is shown, and nothing is left."""
        self.pip_code = 1
        self.pip.side_effect = lambda *a, **k: mock.Mock(
            returncode=1, stdout="", stderr="ERROR: no such version\n"
        )
        dialog = self.dialog()
        self.press_get(dialog, "stats", answered("ok"))
        self.assertEqual(dialog.state.text, "Stats could not be installed")
        self.assertIn("Stats could not be installed:", dialog.details.text)
        self.assertIn("ERROR: no such version", dialog.details.text)
        self.assertEqual(self.installed, [])
        self.assertEqual(dialog.busy, "")
        self.assertFalse((self.root / "apps").exists())
        dialog.cancel()
        self.assertEqual(dialog.result, "cancel")

    def test_what_cannot_be_installed_here(self) -> None:
        """No question, and the reason."""
        dialog = self.dialog()
        self.press_get(dialog, "old")
        self.assertEqual(self.desktop.asked, [])
        self.assertIn("needs Python 99", dialog.state.text)

    def test_nothing_chosen(self) -> None:
        """Pressing Get with nothing in the list does nothing."""
        self.entries = []
        dialog = self.dialog()
        press(dialog, "get")
        self.assertEqual(self.desktop.asked, [])

    def test_progress_is_shown(self) -> None:
        """What is being done, while it is."""
        dialog = self.dialog()
        said: list[str] = []

        def slowly(entry: CatalogueEntry, **options: Any) -> None:
            del entry
            options["progress"]("Downloading it ...")
            self.desktop._running = True  # so the desktop runs what was queued
            self.desktop._call_from_threads()
            said.append(dialog.state.text)
            raise appstore.StoreError("stopped")

        with mock.patch.object(appstore, "install_entry", side_effect=slowly):
            self.press_get(dialog, "editor", answered("ok"))
        self.assertEqual(said, ["Downloading it ..."])

    def test_progress_that_arrives_late(self) -> None:
        """Said after it ended, it does not overwrite the outcome."""
        dialog = self.dialog()
        dialog._progress("Too late")
        self.assertNotEqual(dialog.state.text, "Too late")

    def test_the_commit_in_the_question(self) -> None:
        """A github application names its commit."""
        self.entries = [make_entry("github")]
        dialog = self.dialog()
        asked: list[str] = []

        def look(question: Any) -> str:
            asked.append(
                "\n".join(w.text for w in question.widgets if hasattr(w, "text"))
            )
            return "cancel"

        self.press_get(dialog, "hello", look)
        self.assertIn(COMMIT[:12], asked[0])


class ClosingTests(Browsing):
    """Closing the dialog."""

    def test_close_while_installing_is_refused(self) -> None:
        """It will not leave an install half done."""
        dialog = self.dialog()
        dialog.busy = "installing"
        dialog.cancel()
        self.assertIsNone(dialog.result)
        self.assertIn("Wait", dialog.state.text)
        dialog.request_close()
        self.assertIsNone(dialog.result)

    def test_close_while_loading_is_allowed(self) -> None:
        """Nothing is lost."""
        dialog = self.dialog()
        dialog.busy = "loading"
        dialog.cancel()
        self.assertEqual(dialog.result, "cancel")

    def test_a_late_catalogue_is_ignored(self) -> None:
        """What arrives after it was closed is dropped."""
        held: list[Callable[[Any], None]] = []

        def later(manager: object, work: object, done: Callable[[Any], None]) -> None:
            del manager, work
            held.append(done)

        dialog = BrowseDialog(self.desktop, spawn=later)
        self.assertEqual(dialog.busy, "loading")
        self.assertEqual(dialog.state.text, "Getting the catalogue ...")
        dialog.cancel()
        held[0](Catalogue(url="u", entries=tuple(self.entries)))
        self.assertEqual(dialog.table.data, [])


class ThreadTests(unittest.TestCase):
    """Work in a thread, finished on the desktop's."""

    def run_it(self, work: Callable[[], object]) -> list[object]:
        """Run work in a thread, and collect what it gives.

        :param work: The work.
        """
        manager = DesktopManager()
        manager._running = True
        done: list[object] = []
        browse.in_background(manager, work, done.append)
        end = time.monotonic() + 10
        while not manager._from_threads and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(done, [])  # not on the thread itself
        manager._call_from_threads()
        return done

    def test_the_result(self) -> None:
        """What the work returns."""
        self.assertEqual(self.run_it(lambda: 42), [42])

    def test_the_failure(self) -> None:
        """What it raises, rather than a thread that dies."""
        found = self.run_it(lambda: 1 / 0)
        self.assertEqual(len(found), 1)
        self.assertIsInstance(found[0], ZeroDivisionError)


class BrowseFromConfiguration(Store):
    """Browse... on the Applications page."""

    def setUp(self) -> None:
        super().setUp()
        self.desktop = Answering()
        self.desktop.settings_path = self.root / "settings.toml"
        self.desktop.colours_path = self.root / "colours.json"
        self.desktop.shortcuts_path = self.root / "shortcuts.json"
        self.desktop.themes_folder = self.root / "themes"
        self.desktop.handle_resize(80, 24)
        patcher = mock.patch.object(browse, "in_background", sync)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_installing_offers_it_at_once(self) -> None:
        """It is in the list, and in the Applications menu."""
        dialog = ConfigurationDialog(self.desktop)

        def browsing(asked: Any) -> str:
            assert isinstance(asked, BrowseDialog)
            self.assertEqual(asked.locations, [catalogues.MAIN])
            asked.table.move_to(0)
            press(asked, "get")
            self.assertIn("hello", self.desktop.registry)
            return "cancel"

        self.desktop.answers = [browsing, answered("ok")]
        press(dialog, "browse")
        self.assertEqual(self.desktop.asked, ["Browse applications", "Get"])
        self.assertEqual(dialog.applications.table.data[0][:2], ["hello", "Hello"])

    def test_nothing_chosen(self) -> None:
        """Closing it changes nothing."""
        dialog = ConfigurationDialog(self.desktop)
        self.desktop.answers = [answered("cancel")]
        press(dialog, "browse")
        self.assertEqual(dialog.applications.table.data, [])

    def test_a_manifest_that_went_missing(self) -> None:
        """An application that is not there is not offered."""
        dialog = ConfigurationDialog(self.desktop)
        dialog.applications._installed("ghost")
        self.assertNotIn("ghost", self.desktop.registry)


class WhileModalTests(Store):
    """The desktop's own loop takes what a thread hands it, while the dialog waits."""

    def test_the_catalogue_arrives_from_a_thread(self) -> None:
        """Fetched in a real thread, shown in the open dialog."""
        manager = DesktopManager()
        dialog = BrowseDialog(manager)

        class Waiting(FakeTerminal):
            """Waits as a real terminal does, then closes the dialog."""

            pressed = False

            def read(self, timeout: float | None = None) -> str:
                time.sleep(0.02)
                if not dialog.loaded or self.pressed:
                    return ""  # nothing yet: a timeout
                self.pressed = True
                return "\x1b"

        def show() -> None:
            manager.execute(dialog)
            manager.quit()

        manager.call_when_running(show)
        manager.run(cast(Terminal, Waiting([], sizes=[(80, 24)])))
        self.assertEqual(dialog.result, "cancel")
        self.assertTrue(dialog.loaded)
        self.assertEqual([offer.entry.id for offer in dialog.shown], ["hello"])
        self.assertEqual(dialog.state.text, "1 application")


class Looks(Browsing):
    """How the dialog looks."""

    def test_the_description_is_coloured_as_a_text_area(self) -> None:
        """So that it stands apart from the count and the buttons below it."""
        dialog = self.dialog()
        self.assertEqual(dialog.details.style, TextArea.style)
        self.assertIsNone(dialog.state.style)
        self.assertNotEqual(dialog.details.style, dialog.body_style)

    def test_it_follows_the_theme(self) -> None:
        """The text area's colours, whichever they are."""
        mine = Style(foreground=BRIGHT_GREEN, background=BLACK)
        with mock.patch.object(TextArea, "style", mine):
            self.assertEqual(self.dialog().details.style, mine)


class BrowseGapTests(Browsing):
    """Browsing, in the rarer cases."""

    def test_a_catalogue_that_cannot_be_had_at_all(self) -> None:
        """Said for every catalogue."""
        dialog = self.dialog()
        dialog._loaded(RuntimeError("no network"))
        self.assertEqual(dialog.offers, [])
        self.assertIn("no network", dialog.trouble)

    def test_refreshing_while_busy(self) -> None:
        """Not started again."""
        dialog = self.dialog()
        dialog.busy = "installing"
        dialog._refresh(Button("&Refresh", 0, 0))
        self.assertEqual(dialog.busy, "installing")

    def test_typing_in_the_search_before_anything_is_loaded(self) -> None:
        """Nothing to filter."""
        dialog = self.dialog()
        dialog.loaded = False
        dialog._filter()

    def test_nothing_chosen_before_anything_is_loaded(self) -> None:
        """Nothing to say."""
        dialog = self.dialog()
        dialog.loaded = False
        dialog.trouble = ""
        dialog.shown = []
        dialog.details.text = "kept"
        dialog._selected()
        self.assertEqual(dialog.details.text, "kept")

    def test_installing_with_no_one_to_tell(self) -> None:
        """Said, and that is all."""
        dialog = self.dialog()
        dialog.on_installed = None
        dialog._installed(self.entries[0], object())
        self.assertEqual(dialog.busy, "")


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


NEW = (3, 15, 0)


OLD = (3, 12, 1)


class BrowsePythonTests(Browsing):
    """The Browse dialog uses it."""

    def test_unusable_follows_the_python_that_makes_environments(self) -> None:
        """An application that its Python is too old for is Unusable."""
        self.entries = [make_entry("pypi", id="stats", name="Stats", min_python="3.14")]
        self.python_version = OLD
        dialog = self.dialog()
        self.assertEqual(self.rows(dialog)[0][2], "Unusable")
        self.assertTrue(dialog.pythons.problem(dialog.shown[0].entry))
        self.python_version = NEW
        self.assertEqual(self.rows(self.dialog())[0][2], "")

    def test_it_is_asked_in_the_background(self) -> None:
        """Not by the screen's own thread: the work asks it first."""
        asked: list[str] = []

        def ask(command: list[str]) -> tuple[int, ...]:
            asked.append(command[0])
            return NEW

        self.patch_call(install, "python_version", side_effect=ask)
        dialog = self.dialog()
        self.assertEqual(asked, ["python"])
        self.assertTrue(dialog.loaded)


class BrowseFitTests(Browsing, Fits):
    """The Browse dialog."""

    def test_browse(self) -> None:
        """Fits its frame."""
        self.assert_fits(self.dialog())


if __name__ == "__main__":
    unittest.main()
