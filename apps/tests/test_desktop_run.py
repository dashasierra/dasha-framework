"""Tests for Dasha Desktop's Run dialog."""

# dasha_desktop is found only once tests.desktop_support has added its folder.
# pylint: disable=wrong-import-order
# pylint: disable=protected-access

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dasha.dialog import Dialog
from dasha.filedialog import FileDialog
from dasha.registry import AppEntry, venv_python
from dasha.shortcuts import Shortcuts
from dasha.widgets import Button

from tests.desktop_support import Home
from tests.hosted_apps import Hello
from tests.support import Scripted, run

from dasha_desktop import rundialog
from dasha_desktop.manager import DesktopManager
from dasha_desktop.rundialog import RunDialog, find_classes, find_venv, likely_class


class ScriptedDesktop(Scripted, DesktopManager):
    """The desktop, running the next of ``actions`` each time "x" is pressed."""


class RunMenuTests(unittest.TestCase):
    """Run... on the system menu."""

    def test_run_dialog_starts_what_it_answers(self) -> None:
        """Run dialog starts what it answers."""
        manager = ScriptedDesktop()
        started: list[object] = []
        manager.start = started.append  # type: ignore[method-assign,assignment]
        manager.register(Hello)
        manager.actions += [manager.run_dialog, manager.quit]
        run(manager, ["x", *"tests.hosted_apps:Hello", "\r", "x"])
        self.assertEqual(len(started), 1)
        entry = started[0]
        assert isinstance(entry, AppEntry)
        self.assertEqual(
            (entry.target, entry.name, entry.venv),
            ("tests.hosted_apps:Hello", "Hello", None),
        )

    def test_run_dialog_needs_the_desktop_running(self) -> None:
        """Run dialog needs the desktop running."""
        DesktopManager().run_dialog()  # nothing to show it on: nothing

    def test_run_that_is_cancelled(self) -> None:
        """Nothing is started."""
        manager = DesktopManager()
        with (
            mock.patch.object(DesktopManager, "can_show_dialogs", True),
            mock.patch.object(manager, "execute", return_value="cancel"),
            mock.patch.object(manager, "start") as start,
        ):
            manager.run_dialog()
        start.assert_not_called()

    def test_run_with_no_entry(self) -> None:
        """Nothing is started."""
        manager = DesktopManager()
        with (
            mock.patch.object(DesktopManager, "can_show_dialogs", True),
            mock.patch.object(manager, "execute", return_value="ok"),
            mock.patch.object(manager, "start") as start,
        ):
            manager.run_dialog()
        start.assert_not_called()


class CheckingTests(Home):
    """Checking what Run... was given."""

    def answer(
        self, program: str, class_name: str = "", venv_path: str = ""
    ) -> RunDialog:
        """Answer the Run dialog.

        :param program: The program.
        :param class_name: The class.
        :param venv_path: The virtual environment.
        """
        dialog = RunDialog(program, venv_path)
        dialog.class_box.text = class_name
        dialog.accept()
        return dialog

    def test_scripts(self) -> None:
        """A script, with or without a class named."""
        dialog = self.answer(str(self.script))
        assert dialog.entry is not None
        self.assertEqual(
            (dialog.result, dialog.entry.target, dialog.entry.name),
            ("ok", str(self.script), "script"),
        )
        dialog = self.answer(str(self.script), "Script")
        assert dialog.entry is not None
        self.assertEqual(dialog.entry.target, f"{self.script}:Script")

    def test_modules(self) -> None:
        """module:Class, or the module with the class beside it."""
        for program, class_name in (("pkg.mod:App", ""), ("pkg.mod", "App")):
            dialog = self.answer(program, class_name)
            assert dialog.entry is not None
            self.assertEqual(dialog.entry.target, "pkg.mod:App")

    def test_complaints(self) -> None:
        """What is wrong is said, and nothing is answered."""
        for program, class_name, venv_path, words in (
            ("", "", "", "Name a script"),
            ("nowhere.py", "", "", "No such script"),
            ("pkg.mod", "", "", "Give a module"),
            ("pkg.mod:App", "", str(self.root), "No Python"),
        ):
            dialog = self.answer(program, class_name, venv_path)
            self.assertIsNone(dialog.result)
            self.assertIn(words, dialog.info.text)

    def test_a_venv(self) -> None:
        """A venv."""
        made = self.make_venv()
        dialog = self.answer("pkg.mod:App", "", str(made))
        assert dialog.entry is not None
        self.assertEqual(dialog.entry.venv, str(made.resolve()))


class Picking(DesktopManager):
    """Answers file dialogs from a list.

    :param answers: Paths, or ``None`` for Cancel.
    """

    def __init__(self, answers: list[str | None]) -> None:
        super().__init__()
        self.answers = answers
        self.started_in: list[str] = []
        self.titles: list[str] = []

    def execute(self, dialog: Dialog) -> str | None:
        assert isinstance(dialog, FileDialog)
        self.started_in.append(dialog.directory)
        self.titles.append(dialog.title)
        answer = self.answers.pop(0)
        if answer is None:
            return "cancel"
        dialog.path = answer
        return "ok"


class RunBrowseTests(unittest.TestCase):
    """Browse... beside the program and the virtual environment."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.script = self.root / "hello.py"
        self.script.write_text("", encoding="utf-8")

    def press(self, dialog: RunDialog, name: str) -> None:
        """Press a dialog button.

        :param dialog: The dialog.
        :param name: Button name.
        """
        button = dialog.widget(name)
        assert isinstance(button, Button)
        button.activate()

    def test_browse_for_a_script(self) -> None:
        """Browse for a script."""
        dialog = RunDialog(program=str(self.script))
        manager = Picking([str(self.root / "other.py")])
        dialog.manager = manager
        self.press(dialog, "browse")
        self.assertEqual(dialog.program.text, str(self.root / "other.py"))
        self.assertEqual(manager.started_in, [str(self.root)])
        self.assertEqual(manager.titles, ["Choose a script"])

    def test_browse_for_a_venv(self) -> None:
        """Its pyvenv.cfg is chosen, and its folder goes in the box."""
        dialog = RunDialog(venv=str(self.root))
        manager = Picking([str(self.root / "venv" / "pyvenv.cfg")])
        dialog.manager = manager
        self.press(dialog, "browse_venv")
        self.assertEqual(dialog.venv.text, str(self.root / "venv"))
        self.assertEqual(manager.started_in, [str(self.root)])

    def test_cancelled_browsing_changes_nothing(self) -> None:
        """Cancelled browsing changes nothing."""
        dialog = RunDialog(program="pkg.mod:App")
        manager = Picking([None, None])
        dialog.manager = manager
        self.press(dialog, "browse")
        self.press(dialog, "browse_venv")
        self.assertEqual((dialog.program.text, dialog.venv.text), ("pkg.mod:App", ""))
        self.assertEqual(manager.started_in, [os.path.abspath(".")] * 2)

    def test_browse_without_a_manager(self) -> None:
        """Not on a desktop, Browse... does nothing."""
        dialog = RunDialog()
        self.press(dialog, "browse")
        self.assertEqual(dialog.program.text, "")

    def test_cancel(self) -> None:
        """Cancel answers "cancel", with nothing to start."""
        dialog = RunDialog(program=str(self.script))
        self.press(dialog, "cancel")
        self.assertEqual((dialog.result, dialog.entry), ("cancel", None))


NOTEPAD = """
from dasha.application import Application
import dasha.application


class Helper:
    pass


class Notepad(Application):
    pass


class Big(Notepad):
    pass


class Other(dasha.application.Application):
    pass
"""


def make_venv(folder: Path) -> Path:
    """A folder that looks like a virtual environment.

    :param folder: The folder.
    """
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    python = venv_python(folder)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("", encoding="utf-8")
    return folder


class Script(unittest.TestCase):
    """A script, ``notepad.py``, in a folder of its own."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.script = self.root / "notepad.py"
        self.script.write_text(NOTEPAD, encoding="utf-8")


class FindingTests(Script):
    """What a script is found to hold, and what is beside it."""

    def test_applications_first(self) -> None:
        """Applications first."""
        self.assertEqual(
            find_classes(self.script), ["Notepad", "Big", "Other", "Helper"]
        )
        self.assertEqual(likely_class(self.script), "Notepad")

    def test_never_run(self) -> None:
        """Read, not run: a script that would do something does not."""
        self.script.write_text(
            "raise SystemExit('ran')\nclass App(Application): pass\n", encoding="utf-8"
        )
        self.assertEqual(find_classes(self.script), ["App"])

    def test_nothing_to_find(self) -> None:
        """No application, not Python, not there: nothing likely."""
        self.script.write_text("class Plain: pass\n", encoding="utf-8")
        self.assertEqual(
            (find_classes(self.script), likely_class(self.script)), (["Plain"], "")
        )
        self.script.write_text("def (:\n", encoding="utf-8")
        self.assertEqual(find_classes(self.script), [])
        self.assertEqual(find_classes(self.root / "missing.py"), [])

    def test_too_deep_to_parse(self) -> None:
        """A script nested past the parser's limits has nothing to find."""
        for text in ("x = " + "+".join(["1"] * 300_000), "-" * 200_000 + "1"):
            self.script.write_text(text, encoding="utf-8")
            self.assertEqual(find_classes(self.script), [])
            self.assertEqual(likely_class(self.script), "")

    def test_a_venv_beside_it(self) -> None:
        """A venv beside it."""
        self.assertIsNone(find_venv(self.script))
        (self.root / "venv").mkdir()
        (self.root / "venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
        self.assertIsNone(find_venv(self.script))  # no Python in it
        made = make_venv(self.root / ".venv")
        self.assertEqual(find_venv(self.script), made)
        make_venv(self.root)
        self.assertEqual(find_venv(self.script), self.root)

    def test_a_venv_one_folder_up(self) -> None:
        """A venv one folder up."""
        src = self.root / "project" / "src"
        src.mkdir(parents=True)
        script = src / "app.py"
        script.write_text("", encoding="utf-8")
        self.assertIsNone(find_venv(script))
        make_venv(self.root / ".venv")  # two folders up
        self.assertIsNone(find_venv(script))
        root_venv = make_venv(self.root / "project" / ".venv")
        self.assertEqual(find_venv(script), root_venv)
        beside = make_venv(src / "venv")
        self.assertEqual(find_venv(script), beside)


class FillingInTests(Script):
    """The dialog fills in what it finds."""

    def test_naming_the_script_is_enough(self) -> None:
        """The class and the venv filled in, and said under the program."""
        make_venv(self.root / ".venv")
        dialog = RunDialog(program=str(self.script))
        self.assertEqual(dialog.class_box.text, "Notepad")
        self.assertEqual(
            dialog.class_box.suggestions, ["Notepad", "Big", "Other", "Helper"]
        )
        self.assertEqual(dialog.venv.text, str(self.root / ".venv"))
        self.assertEqual(
            dialog.summary.text, "Runs Notepad, with the virtual environment .venv"
        )
        dialog.accept()
        assert dialog.entry is not None
        self.assertEqual(dialog.entry.target, f"{self.script.resolve()}:Notepad")
        self.assertEqual(dialog.entry.venv, str((self.root / ".venv").resolve()))

    def test_typed_in(self) -> None:
        """Typed in."""
        dialog = RunDialog()
        for char in str(self.script):
            dialog.program.handle_key(char, Shortcuts())
        self.assertEqual(dialog.class_box.text, "Notepad")
        dialog.class_box.text = "Big"  # the user's choice
        other = self.root / "other.py"
        other.write_text("class Clock(Application): pass\n", encoding="utf-8")
        dialog.program.text = str(other)
        dialog._program_changed()  # pylint: disable=protected-access
        self.assertEqual(dialog.class_box.text, "Big")
        self.assertEqual(dialog.class_box.suggestions, ["Clock"])

    def test_a_module_after_a_script(self) -> None:
        """A module after a script."""
        make_venv(self.root / ".venv")
        dialog = RunDialog(program=str(self.script))
        dialog.program.text = "pkg.mod"
        dialog._program_changed()  # pylint: disable=protected-access
        self.assertEqual((dialog.class_box.text, dialog.venv.text), ("", ""))

    def test_the_options_open_and_close(self) -> None:
        """The options open and close."""
        dialog = RunDialog(program=str(self.script))
        self.assertFalse(dialog.options.expanded)
        self.assertFalse(dialog.class_box.is_shown)
        height = dialog.rect.height
        dialog.options.expand()
        self.assertTrue(dialog.class_box.is_shown and dialog.venv.is_shown)
        self.assertEqual(dialog.rect.height, height + RunDialog.OPTIONS_HEIGHT)
        ok = dialog.widget("ok")
        assert ok is not None
        self.assertLessEqual(ok.rect.bottom, dialog.interior.height)  # shadow too
        dialog.options.collapse()
        self.assertEqual(dialog.rect.height, height)

    def test_a_module_or_nothing(self) -> None:
        """For a module, nothing to read; with nothing named, nothing said."""
        dialog = RunDialog(program="pkg.mod:App")
        self.assertEqual(dialog.summary.text, "Runs pkg.mod:App")
        self.assertEqual(RunDialog().summary.text, "")
        missing = RunDialog(program=str(self.root / "missing.py"))
        self.assertEqual(missing.summary.text, "No such script")


class ReadingTests(unittest.TestCase):
    """Reading a script to guess its class."""

    def test_a_script_too_large_to_read(self) -> None:
        """Nothing is guessed."""
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder, "app.py")
            script.write_text("x = 1\n", encoding="utf-8")
            with mock.patch.object(rundialog, "LARGEST_SCRIPT", 1):
                self.assertEqual(rundialog._read_classes(script), ([], set()))

    def test_a_base_that_is_neither_a_name_nor_an_attribute(self) -> None:
        """No name."""
        base = ast.parse("class A(make()): pass").body[0]
        assert isinstance(base, ast.ClassDef)
        self.assertEqual(rundialog._base_name(base.bases[0]), "")


class RunDialogGapTests(unittest.TestCase):
    """The Run dialog, in the rarer cases."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.script = Path(folder.name, "app.py")
        self.script.write_text(
            "from dasha import Application\nclass App(Application): pass\n",
            encoding="utf-8",
        )

    def test_the_same_script_again(self) -> None:
        """Nothing is read again."""
        dialog = RunDialog()
        dialog.program.text = str(self.script)
        dialog._program_changed()
        read = dialog._read
        dialog._program_changed()
        self.assertEqual(dialog._read, read)

    def test_a_class_and_environment_typed_first(self) -> None:
        """Not replaced by guesses."""
        dialog = RunDialog()
        dialog.class_box.text = "Mine"
        dialog.venv.text = "my-venv"
        dialog.program.text = str(self.script)
        dialog._program_changed()
        self.assertEqual(dialog.class_box.text, "Mine")
        self.assertEqual(dialog.venv.text, "my-venv")

    def test_fitting_the_options_on_a_desktop(self) -> None:
        """Kept within reach."""
        manager = DesktopManager()
        manager.handle_resize(80, 24)
        dialog = RunDialog()
        manager.add(dialog)
        options = mock.Mock()
        options.expanded = True
        with mock.patch.object(manager, "keep_reachable") as keep:
            dialog._fit(options)
        keep.assert_called_once_with(dialog)


if __name__ == "__main__":
    unittest.main()
