"""Tests for which Python an application's environment is made with."""

import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from dasha import appstore, install, receipts, registry
from dasha.appstore import PythonCheck
from tests.test_appstore import Store, make_entry
from tests.test_browse import Browsing

NEW = (3, 15, 0)
OLD = (3, 12, 1)


class Version(unittest.TestCase):
    """Asking a Python for its version."""

    def test_the_real_one(self) -> None:
        """The Python running these tests says what it is."""
        self.assertEqual(
            install.python_version([sys.executable]), tuple(sys.version_info[:3])
        )

    def test_one_that_is_not_there(self) -> None:
        """No answer."""
        self.assertIsNone(install.python_version(["no-such-python-here"]))

    def test_what_cannot_be_used(self) -> None:
        """An error, nonsense, a hang."""
        cases: list[Any] = [
            mock.Mock(returncode=1, stdout="3 12 1"),
            mock.Mock(returncode=0, stdout="hello"),
            mock.Mock(returncode=0, stdout="3 12"),
            mock.Mock(returncode=0, stdout="3 twelve 1"),
            subprocess.TimeoutExpired("python", 30),
            OSError("denied"),
        ]
        for case in cases:
            with self.subTest(str(case)[:30]):
                options = (
                    {"side_effect": case}
                    if isinstance(case, BaseException)
                    else {"return_value": case}
                )
                with mock.patch.object(subprocess, "run", **options):
                    self.assertIsNone(install.python_version(["python"]))


class Checking(Store):
    """Whether an application's Python is new enough."""

    def setUp(self) -> None:
        super().setUp()
        self.entry = make_entry("pypi", id="stats", min_python="3.14")

    def test_the_python_that_makes_the_environment_decides(self) -> None:
        """Not the Python that runs Dasha."""
        self.python_version = NEW
        self.assertIsNone(PythonCheck().problem(self.entry))
        self.python_version = OLD
        self.assertEqual(
            PythonCheck().problem(self.entry), "it needs Python 3.14 or newer"
        )

    def test_one_that_needs_no_environment_runs_on_the_python_that_runs_dasha(
        self,
    ) -> None:
        """So the other Python is not asked."""
        script = make_entry(id="tool", min_python="99")
        self.python_version = (99, 0, 0)
        check = PythonCheck()
        self.assertEqual(check.problem(script), "it needs Python 99 or newer")
        self.assertIsNone(check.version(script))

    def test_a_python_that_cannot_be_found(self) -> None:
        """Said as it is."""
        self.patch_call(install, "base_python", return_value="no Python found")
        self.assertEqual(PythonCheck().problem(self.entry), "no Python found")

    def test_a_python_that_cannot_be_asked(self) -> None:
        """Said."""
        self.python_version = None
        self.assertEqual(
            PythonCheck().problem(self.entry), "cannot tell which Python python is"
        )

    def test_each_python_is_asked_once(self) -> None:
        """Even for many applications."""
        asked: list[list[str]] = []

        def ask(command: list[str]) -> tuple[int, ...]:
            asked.append(command)
            return NEW

        self.patch_call(install, "python_version", side_effect=ask)
        check = PythonCheck("/some/python")
        for number in range(5):
            check.problem(make_entry("pypi", id=f"app{number}"))
        check.prepare()
        self.assertEqual(len(asked), 1)

    def test_the_python_given_is_the_one_used(self) -> None:
        """``--python`` reaches the lookup."""
        base = self.patch_call(install, "base_python", return_value=["/some/python"])
        PythonCheck("/some/python").problem(self.entry)
        base.assert_called_once_with("/some/python")

    def test_an_environment_that_exists_is_the_one_asked(self) -> None:
        """An update runs on it, whatever a new one would be made with."""
        folder = registry.VENV_FOLDER / "stats"
        interpreter = registry.venv_python(folder)
        interpreter.parent.mkdir(parents=True)
        interpreter.write_text("", encoding="utf-8")
        receipts.write_receipt(
            receipts.Receipt(
                id="stats",
                version="1",
                catalogue="https://c.example/i.json",
                source=self.entry.source,
                installed="2026-01-01T00:00:00Z",
                venv=True,
                files=False,
            )
        )
        seen: list[str] = []

        def ask(command: list[str]) -> tuple[int, ...]:
            seen.append(command[0])
            return OLD if command[0] == str(interpreter) else NEW

        self.patch_call(install, "python_version", side_effect=ask)
        self.assertEqual(
            PythonCheck().problem(self.entry), "it needs Python 3.14 or newer"
        )
        self.assertEqual(seen, [str(interpreter)])


class Commands(Store):
    """The commands use it."""

    def setUp(self) -> None:
        super().setUp()
        self.entries = [make_entry("pypi", id="stats", min_python="3.14")]

    def test_get_refuses_before_asking_or_making_anything(self) -> None:
        """Nothing is created."""
        self.python_version = OLD
        code, _, err = self.command("get-app", "stats", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("cannot be installed: it needs Python 3.14 or newer", err)
        self.assertFalse(registry.VENV_FOLDER.exists())
        self.assertEqual(receipts.read_receipts(), {})

    def test_a_newer_python_can_be_given(self) -> None:
        """``--python`` makes it possible, as it makes the environment."""
        calls: list[Any] = []

        def base(explicit: str | None = None) -> list[str]:
            calls.append(explicit)
            return ["python"]

        self.patch_call(install, "base_python", side_effect=base)
        self.python_version = NEW
        code, _, err = self.command("get-app", "stats", "--yes", "--python", "py314")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("py314", calls)
        self.assertIn("stats", receipts.read_receipts())

    def test_search_says_which_cannot_be_used(self) -> None:
        """In the list."""
        self.python_version = OLD
        _, out, _ = self.command("search-apps")
        self.assertIn("[it needs Python 3.14 or newer]", out)
        self.python_version = NEW
        _, out, _ = self.command("search-apps")
        self.assertNotIn("needs Python", out)

    def test_an_update_that_needs_a_newer_python_is_left(self) -> None:
        """Said, and the old one is kept."""
        self.python_version = NEW
        self.entries = [make_entry("pypi", id="stats", min_python="3.14")]
        self.command("get-app", "stats", "--yes")
        self.entries = [
            make_entry("pypi", id="stats", version="2.0.0", min_python="3.99")
        ]
        _, out, _ = self.command("update-apps", "--check")
        self.assertIn("stats: not updated, as it needs Python 3.99 or newer", out)
        self.assertEqual(receipts.read_receipt("stats").version, "1.0.0")  # type: ignore[union-attr]

    def test_the_install_function_itself_refuses(self) -> None:
        """For a caller that did not look first, such as the Browse dialog."""
        self.python_version = OLD
        with self.assertRaises(appstore.StoreError) as caught:
            appstore.install_entry(
                self.entries[0], catalogue_url="https://c.example/i.json"
            )
        self.assertIn("needs Python 3.14", str(caught.exception))
        self.assertFalse(Path(registry.VENV_FOLDER / "stats").exists())


class Dialog(Browsing):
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
