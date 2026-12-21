"""Tests for editing installed applications from Configuration."""

# dasha_desktop is found only once tests.desktop_support has added its folder.
# pylint: disable=wrong-import-order
# pylint: disable=protected-access

import tempfile
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest import mock

from dasha import install, receipts, registry
from dasha.catalogue import Source
from dasha.dialog import Dialog, MenuPopup
from dasha.events import MouseEvent
from dasha.menu import split_mnemonic
from dasha.receipts import Receipt
from dasha.registry import AppEntry
from dasha.shortcuts import Shortcuts
from dasha.widgets import Button, Label

from tests.desktop_support import (
    Answer,
    Answering,
    Configuration,
    Fits,
    answered,
    file_chosen,
    press,
)

from dasha_desktop.settings import ConfigurationDialog, EditDialog


def button_names(dialog: Dialog) -> list[str]:
    """The names of a dialog's buttons.

    :param dialog: The dialog.
    """
    return [w.name or "" for w in dialog.widgets if isinstance(w, Button)]


class EditTests(Configuration):
    """Changing an installed application's settings, at once."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(receipts, "RECEIPT_FOLDER", self.home / "receipts")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.entry = AppEntry(
            id="snake", name="Snake", target=str(self.home / "snake.py:Snake")
        )
        registry.write_manifest(self.entry, registry.MANIFEST_FOLDER)

    def venv(self, name: str) -> Path:
        """A folder that looks like a virtual environment.

        :param name: Folder name.
        """
        interpreter = registry.venv_python(self.home / name)
        interpreter.parent.mkdir(parents=True)
        interpreter.write_bytes(b"")
        return self.home / name

    def receipt(self, *, venv: bool = False) -> None:
        """Say that the application came from a catalogue.

        :param venv: Whether the catalogue made its environment.
        """
        receipts.write_receipt(
            Receipt(
                id="snake",
                version="1",
                catalogue="https://example.com/index.json",
                source=Source(kind="pypi", package="snake"),
                installed="2026-12-20T10:00:00Z",
                venv=venv,
            )
        )

    def edit(
        self, fill: Callable[[EditDialog], None], *then: Answer
    ) -> ConfigurationDialog:
        """Choose the application and press Edit.

        :param fill: Changes the dialog, which is then accepted.
        :param then: Answers to later dialogs.
        """
        dialog = self.dialog()
        self.manager.register(registry.read_manifest(self.home / "apps" / "snake.toml"))

        def answer(asked: Dialog) -> str | None:
            assert isinstance(asked, EditDialog)
            fill(asked)
            asked.accept()
            return asked.result

        self.manager.answers = [answer, *then]
        press(dialog, "edit")
        return dialog

    def saved(self) -> AppEntry:
        """The manifest, as it is now."""
        return registry.read_manifest(self.home / "apps" / "snake.toml")

    def test_single_instance_is_laid_out_like_the_fields(self) -> None:
        """A label on the left, and Enabled in the column of the boxes."""
        dialog = EditDialog(self.entry)
        self.assertEqual(dialog.single.labels, ["&Enabled"])
        self.assertEqual(dialog.single.rect.column, dialog.name_box.rect.column)
        self.assertEqual(dialog.single.rect.column, dialog.group_box.rect.column)
        label = next(
            w for w in dialog.widgets if isinstance(w, Label) and "Single" in w.text
        )
        self.assertEqual(label.text, "Single Instance")
        self.assertEqual(label.rect.row, dialog.single.rect.row)
        self.assertFalse(dialog.single.checked[0])  # as the application has it
        on = EditDialog(replace(self.entry, single_instance=True))
        self.assertTrue(on.single.checked[0])

    def test_change_everything(self) -> None:
        """The manifest, the menu and the list all change; the id does not."""
        venv = self.venv("venv")

        def fill(asked: EditDialog) -> None:
            asked.name_box.text = "Snake Game"
            asked.group_box.text = "Games"
            asked.single.checked[0] = True
            assert asked.venv_box is not None
            asked.venv_box.text = str(venv)

        dialog = self.edit(fill)
        saved = self.saved()
        self.assertEqual(
            (saved.id, saved.name, saved.group, saved.single_instance, saved.venv),
            ("snake", "Snake Game", "Games", True, str(venv.resolve())),
        )
        self.assertEqual(saved.target, self.entry.target)
        self.assertEqual(self.manager.registry["snake"].name, "Snake Game")
        self.assertEqual(
            dialog.applications.table.data[0][:3], ["snake", "Snake Game", "Games"]
        )
        self.assertEqual(dialog.behaviour.autostart.items, ["Snake Game"])

    def test_choosing_an_application_edits_it(self) -> None:
        """A double-click, or Enter, does what Edit does; Configuration stays open."""
        dialog = self.dialog()
        self.manager.answers = [answered("cancel")]
        dialog.applications.table.choose()
        self.assertEqual(self.manager.asked, ["Edit"])
        self.assertIsNone(dialog.result)

    def test_the_choice_is_kept_in_the_list(self) -> None:
        """The cursor stays on the application that was edited."""
        for name in ("zebra", "yak"):
            registry.write_manifest(
                AppEntry(name, name, "x.py"), registry.MANIFEST_FOLDER
            )
        dialog = self.dialog()
        dialog.applications.table.move_to(2)
        self.manager.answers = [lambda asked: "cancel"]
        press(dialog, "edit")
        self.assertEqual(self.manager.asked, ["Edit"])
        self.assertEqual(dialog.applications.table.value, 2)

    def test_it_starts_with_what_it_has(self) -> None:
        """The dialog shows the settings now."""
        registry.write_manifest(
            replace(self.entry, group="Games", single_instance=True),
            registry.MANIFEST_FOLDER,
        )
        shown: list[object] = []

        def look(asked: Dialog) -> str:
            assert isinstance(asked, EditDialog)
            shown.extend(
                [asked.name_box.text, asked.group_box.text, asked.single.checked[0]]
            )
            return "cancel"

        dialog = self.dialog()
        self.manager.answers = [look]
        press(dialog, "edit")
        self.assertEqual(shown, ["Snake", "Games", True])

    def test_cancelled(self) -> None:
        """Nothing is written."""
        before = (self.home / "apps" / "snake.toml").read_text("utf-8")
        dialog = self.dialog()
        self.manager.answers = [answered("cancel")]
        press(dialog, "edit")
        self.assertEqual((self.home / "apps" / "snake.toml").read_text("utf-8"), before)

    def test_nothing_chosen(self) -> None:
        """With no applications, Edit asks nothing."""
        (self.home / "apps" / "snake.toml").unlink()
        dialog = self.dialog()
        press(dialog, "edit")
        self.assertEqual(self.manager.asked, [])

    def test_nothing_changed_writes_nothing(self) -> None:
        """OK with no change leaves the manifest as it was."""
        path = self.home / "apps" / "snake.toml"
        path.write_text(path.read_text("utf-8") + "# mine\n", "utf-8")
        self.edit(lambda asked: None)
        self.assertTrue(path.read_text("utf-8").endswith("# mine\n"))

    def test_a_name_is_needed(self) -> None:
        """A blank name is said, and the dialog stays."""
        results: list[tuple[str | None, str]] = []

        def fill(asked: EditDialog) -> None:
            asked.name_box.text = "  "
            asked.accept()
            results.append((asked.result, asked.info.text))

        self.edit(fill, answered("cancel"))
        self.assertEqual(results, [(None, "A name is needed")])
        self.assertEqual(self.saved().name, "Snake")

    def test_an_environment_without_a_python(self) -> None:
        """Said, and not saved."""
        (self.home / "empty").mkdir()
        results: list[tuple[str | None, str]] = []

        def fill(asked: EditDialog) -> None:
            assert asked.venv_box is not None
            asked.venv_box.text = str(self.home / "empty")
            asked.accept()
            results.append((asked.result, asked.info.text))

        self.edit(fill)
        self.assertEqual(results, [(None, "No Python in that virtual environment")])
        self.assertIsNone(self.saved().venv)

    def test_a_module_that_the_environment_cannot_import(self) -> None:
        """An application that is a module must be importable in its environment."""
        registry.write_manifest(
            AppEntry("snake", "Snake", "snake_game:Snake"), registry.MANIFEST_FOLDER
        )
        venv = self.venv("venv")
        results: list[tuple[str | None, str]] = []

        def fill(asked: EditDialog) -> None:
            assert asked.venv_box is not None
            asked.venv_box.text = str(venv)
            asked.accept()
            results.append((asked.result, asked.info.text))

        with mock.patch.object(install, "module_found", return_value=False) as found:
            self.edit(fill)
        self.assertEqual(results, [(None, "That environment cannot import it")])
        found.assert_called_with("snake_game", registry.venv_python(venv.resolve()))
        self.assertIsNone(self.saved().venv)

    def test_taking_the_environment_away(self) -> None:
        """A blank environment is the Python that runs Dasha."""
        venv = self.venv("venv")
        registry.write_manifest(
            replace(self.entry, venv=str(venv)), registry.MANIFEST_FOLDER
        )
        with mock.patch.object(install, "module_found") as found:
            self.edit(lambda asked: setattr(asked.venv_box, "text", ""))
        found.assert_not_called()  # it is a script
        self.assertIsNone(self.saved().venv)

    def test_an_environment_that_is_not_changed_is_not_checked(self) -> None:
        """One that has gone since is not a reason to refuse a new name."""
        registry.write_manifest(
            AppEntry(
                "snake", "Snake", "snake_game:Snake", venv=str(self.home / "gone")
            ),
            registry.MANIFEST_FOLDER,
        )
        self.edit(lambda asked: setattr(asked.name_box, "text", "Snake 2"))
        self.assertEqual(self.saved().name, "Snake 2")
        self.assertEqual(self.saved().venv, str(self.home / "gone"))

    def test_browse_for_an_environment(self) -> None:
        """Its pyvenv.cfg is chosen, and its folder goes in the box."""
        dialog = EditDialog(self.entry)
        dialog.manager = self.manager
        self.manager.answers = [file_chosen(self.home / "venv" / "pyvenv.cfg")]
        press(dialog, "browse")
        assert dialog.venv_box is not None
        self.assertEqual(dialog.venv_box.text, str(self.home / "venv"))
        self.manager.answers = [answered("cancel")]
        press(dialog, "browse")
        self.assertEqual(dialog.venv_box.text, str(self.home / "venv"))

    def test_browsing_off_the_desktop(self) -> None:
        """With no desktop, Browse... does nothing."""
        dialog = EditDialog(self.entry)
        press(dialog, "browse")
        assert dialog.venv_box is not None
        self.assertEqual(dialog.venv_box.text, "")

    def test_a_long_target_is_cut_at_the_front(self) -> None:
        """The end of a path is what tells it apart."""
        dialog = EditDialog(replace(self.entry, target="x" * 100 + "/snake.py:Snake"))
        runs = dialog.widget("runs")
        self.assertIsInstance(runs, Label)
        assert isinstance(runs, Label)
        self.assertTrue(runs.text.startswith("Runs: ..."))
        self.assertTrue(runs.text.endswith("snake.py:Snake"))
        self.assertLessEqual(len(runs.text), 56)

    def test_a_catalogue_application(self) -> None:
        """What you change is remembered, so that an update keeps it."""
        self.receipt()
        self.edit(lambda asked: setattr(asked.group_box, "text", "Mine"))
        found = receipts.read_receipt("snake")
        assert found is not None
        self.assertEqual(found.edited, ("group",))
        self.assertEqual(self.saved().group, "Mine")

    def test_a_catalogue_application_says_so(self) -> None:
        """You are told that updates keep your changes."""
        self.receipt()
        self.assertEqual(
            EditDialog(self.entry, from_catalogue=True).info.text,
            "Updates keep what you change here",
        )
        self.assertEqual(EditDialog(self.entry).info.text, "")

    def test_its_own_environment_is_not_yours_to_change(self) -> None:
        """An environment that the catalogue made is shown, but not editable."""
        venv = self.venv("venvs/snake")
        registry.write_manifest(
            replace(self.entry, venv=str(venv)), registry.MANIFEST_FOLDER
        )
        self.receipt(venv=True)
        shown: list[object] = []

        def fill(asked: EditDialog) -> None:
            shown.extend([asked.venv_box, asked.info.text])
            asked.name_box.text = "Snake 2"

        self.edit(fill)
        self.assertEqual(shown, [None, "The catalogue looks after its environment"])
        self.assertEqual(self.saved().venv, str(venv))
        self.assertEqual(self.saved().name, "Snake 2")
        found = receipts.read_receipt("snake")
        assert found is not None
        self.assertEqual(found.edited, ("name",))

    def test_a_change_that_cannot_be_saved(self) -> None:
        """Said, and the application stays as it was."""
        with mock.patch.object(
            install, "write_manifest", side_effect=OSError("disk full")
        ):
            self.edit(
                lambda asked: setattr(asked.name_box, "text", "Snake 2"), answered("ok")
            )
        self.assertEqual(self.manager.asked, ["Edit", "Edit"])
        self.assertEqual(self.manager.registry["snake"].name, "Snake")

    def test_an_environment_that_another_uses_is_not_offered(self) -> None:
        """Uninstall does not offer to delete what another application runs in."""
        patcher = mock.patch.object(registry, "VENV_FOLDER", self.home / "venvs")
        patcher.start()
        self.addCleanup(patcher.stop)
        venv = registry.VENV_FOLDER / "snake"
        offered: list[list[str]] = []

        def answer(asked: Dialog) -> str:
            offered.append(button_names(asked))
            return "cancel"

        registry.write_manifest(
            AppEntry("a", "A", "a.py", venv=str(venv)), registry.MANIFEST_FOLDER
        )
        registry.write_manifest(
            AppEntry("b", "B", "b.py", venv=str(venv)), registry.MANIFEST_FOLDER
        )
        dialog = self.dialog()
        dialog.applications.table.move_to(1)
        self.manager.answers = [answer]
        press(dialog, "uninstall")
        self.assertEqual(offered, [["uninstall", "cancel"]])


class ContextMenuTests(Configuration):
    """The menu that a right-click on an application pops up."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(receipts, "RECEIPT_FOLDER", self.home / "receipts")
        patcher.start()
        self.addCleanup(patcher.stop)
        showing = mock.patch.object(Answering, "can_show_dialogs", True)
        showing.start()
        self.addCleanup(showing.stop)
        for name in ("Snake", "Tetris"):
            entry = AppEntry(name.lower(), name, f"{name.lower()}.py")
            registry.write_manifest(entry, registry.MANIFEST_FOLDER)
        self.dialog_ = self.dialog()
        self.dialog_.manager = self.manager
        self.dialog_.tabs.select(3)
        self.table = self.dialog_.applications.table

    def labels(self) -> list[str]:
        """What the menu for the highlighted application says."""
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        return [item.label for item in menu.items]

    def right_click(self, n: int) -> list[MenuPopup]:
        """Right-click an application, answering the menu with Cancel.

        :param n: Which row, from 0; one past the last is off the rows.
        :returns: The menus shown.
        """
        shown: list[MenuPopup] = []

        def look(asked: Dialog) -> str:
            assert isinstance(asked, MenuPopup)
            shown.append(asked)
            return "cancel"

        self.manager.answers = [look]
        rect = self.table.rect
        event = MouseEvent("press", "right", 0, 0)
        self.dialog_._pop_up_for_click(event, rect.row + 1 + n, rect.column + 2)
        return shown

    def test_it_names_the_application(self) -> None:
        """A heading that cannot be chosen, a line, then Edit and Uninstall."""
        self.assertEqual(self.labels(), ["Snake", "", "&Edit...", "&Uninstall"])
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        self.assertEqual(
            [item.is_available for item in menu.items], [False, False, True, True]
        )
        self.assertTrue(menu.items[1].is_separator)

    def test_a_right_click_chooses_the_application(self) -> None:
        """The menu is for the one clicked, and the highlight moves to it."""
        shown = self.right_click(1)
        self.assertEqual(self.table.value, 1)
        self.assertEqual(
            [item.label for item in shown[0].menu.items],
            ["Tetris", "", "&Edit...", "&Uninstall"],
        )

    def test_nothing_is_offered_off_the_applications(self) -> None:
        """Below the last one, there is no menu for an application."""
        self.assertEqual(self.right_click(5), [])

    def test_nothing_is_offered_with_none_installed(self) -> None:
        """An empty list has no menu."""
        for path in (self.home / "apps").glob("*.toml"):
            path.unlink()
        self.table = self.dialog().applications.table
        self.assertEqual(self.labels(), [])

    def test_nothing_is_offered_when_none_is_highlighted(self) -> None:
        """With no application highlighted, there is nothing to name."""
        for path in (self.home / "apps").glob("*.toml"):
            path.unlink()
        page = self.dialog().applications
        # pylint: disable-next=protected-access
        self.assertIsNone(page._menu_for())

    def test_a_long_name_is_cut_short(self) -> None:
        """At 20 characters at most, shown cut off."""
        registry.write_manifest(
            AppEntry("long", "A" * 21, "long.py"), registry.MANIFEST_FOLDER
        )
        registry.write_manifest(
            AppEntry("exact", "B" * 20, "exact.py"), registry.MANIFEST_FOLDER
        )
        self.table = self.dialog().applications.table
        names = {}
        for n in range(len(self.table.data)):
            self.table.move_to(n)
            names[self.table.data[self.table.order[n]][0]] = self.labels()[0]
        self.assertEqual(names["long"], "A" * 19 + "\u2026")
        self.assertEqual(names["exact"], "B" * 20)

    def test_an_ampersand_in_a_name_is_shown(self) -> None:
        """It is not taken to mark a mnemonic."""
        registry.write_manifest(
            AppEntry("tom", "Tom & Jerry", "tom.py"), registry.MANIFEST_FOLDER
        )
        self.table = self.dialog().applications.table
        self.table.move_to(2)
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        self.assertEqual(split_mnemonic(menu.items[0].label)[0], "Tom & Jerry")

    def test_edit_edits_it(self) -> None:
        """Edit opens the Edit dialog for the application."""
        self.manager.answers = [answered("cancel")]
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        action = menu.items[2].action
        assert action is not None
        action()
        self.assertEqual(self.manager.asked, ["Edit"])

    def test_uninstall_uninstalls_it(self) -> None:
        """Uninstall asks first, as the button does, then removes it."""
        self.table.move_to(1)
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        action = menu.items[3].action
        assert action is not None
        self.manager.answers = [answered("uninstall")]
        action()
        self.assertEqual(self.manager.asked, ["Uninstall"])
        self.assertFalse((self.home / "apps" / "tetris.toml").exists())
        self.assertTrue((self.home / "apps" / "snake.toml").exists())


class EditDialogGapTests(unittest.TestCase):
    """Editing an application, in the rarer cases."""

    def setUp(self) -> None:
        self.entry = AppEntry(id="snake", name="Snake", target="snake_game:Snake")

    def test_the_ok_button(self) -> None:
        """Accepts what was asked for."""
        dialog = EditDialog(self.entry)
        dialog.button_pressed(Button("&OK", 0, 0, name="ok"))
        self.assertEqual(dialog.result, "ok")

    def test_an_environment_that_can_import_it(self) -> None:
        """Used."""
        dialog = EditDialog(self.entry)
        with tempfile.TemporaryDirectory() as folder:
            python = registry.venv_python(folder)
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_bytes(b"")
            assert dialog.venv_box is not None
            dialog.venv_box.text = folder
            with mock.patch.object(install, "module_found", return_value=True):
                dialog.accept()
            self.assertEqual(dialog.result, "ok")
            assert dialog.entry is not None
            self.assertEqual(dialog.entry.venv, str(Path(folder).resolve()))


class EditFitTests(Fits):
    """The Edit dialog, with an environment to choose or not."""

    def test_edit(self) -> None:
        """Fits its frame, whichever way the environment is shown."""
        entry = AppEntry("x", "X", "x.py", venv="/some/venv")
        for own_venv in (False, True):
            with self.subTest(own_venv=own_venv):
                self.assert_fits(
                    EditDialog(entry, from_catalogue=own_venv, own_venv=own_venv)
                )


if __name__ == "__main__":
    unittest.main()
