"""Tests of finding an installed Python for an application."""

import subprocess
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from dasha import install, registry
from dasha.appstore import PythonCheck
from tests.test_appstore import Store, make_entry

NEW = (3, 15, 0)
OLD = (3, 12, 1)


class Choosing(Store):
    """Finding an installed Python for an application that needs one."""

    VERSIONS = {"python": NEW, "old": OLD, "older": (3, 12, 0), "ancient": (3, 8, 0)}

    def setUp(self) -> None:
        super().setUp()
        self.entries = [make_entry("pypi", id="stats", max_python="3.12")]
        self.others.return_value = [["ancient"], ["python"], ["older"], ["old"]]
        self.patch_call(
            install,
            "python_version",
            side_effect=lambda command: self.VERSIONS.get(command[0]),
        )
        self.made: list[list[str]] = []
        self.patch_call(install, "make_venv", side_effect=self.make)

    def make(
        self, path: Path, with_pip: bool, python: list[str], **options: Any
    ) -> str | None:
        """Note which Python makes the environment.

        :param path: Where to make it.
        :param with_pip: Whether to include pip.
        :param python: The Python command.
        :param options: The rest.
        """
        del options
        self.made.append(python)
        return self.make_venv_here(path, with_pip, ["python"])

    def test_get_takes_the_newest_that_will_do(self) -> None:
        """And says so before asking."""
        code, out, err = self.command("get-app", "stats", "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Its environment is made with Python 3.12.1: old", out)
        self.assertEqual(self.made, [["old"]])

    def test_the_usual_one_is_kept_if_it_will_do(self) -> None:
        """Nothing else is looked for."""
        check = PythonCheck()
        entry = make_entry("pypi", id="stats", min_python="3.14")
        self.assertIsNone(check.problem(entry))
        self.assertEqual(check.note(entry), [])
        self.others.assert_not_called()

    def test_a_python_given_is_not_replaced(self) -> None:
        """``--python`` is what is used, or nothing is."""
        code, _, err = self.command("get-app", "stats", "--yes", "--python", "py")
        self.assertEqual(code, 1)
        self.assertIn("it needs Python 3.12 or older", err)
        self.assertEqual(self.made, [])

    def test_none_that_will_do(self) -> None:
        """Said, of the usual one."""
        self.others.return_value = [["ancient"], ["missing"]]
        check = PythonCheck()
        self.assertEqual(
            check.problem(self.entries[0]), "it needs Python 3.12 or older"
        )
        self.assertEqual(check.note(self.entries[0]), [])

    def test_an_environment_that_exists_has_nothing_to_note(self) -> None:
        """It keeps the Python it has."""
        self.command("get-app", "stats", "--yes")
        interpreter = registry.venv_python(registry.VENV_FOLDER / "stats")
        self.assertTrue(interpreter.exists())
        self.assertEqual(PythonCheck().note(self.entries[0]), [])

    def test_they_are_looked_for_ahead(self) -> None:
        """So that a desktop does not wait when it shows them."""
        check = PythonCheck()
        check.prepare()
        check.problem(self.entries[0])
        self.others.assert_called_once_with()


class InstalledPythons(unittest.TestCase):
    """Looking for the Pythons on this computer."""

    LISTED = (
        " -V:3.14 *        C:\\Python314\\python.exe\n"
        " -V:3.14t         C:\\Python314\\python3.14t.exe\n"
        " -V:3.12          C:\\Program Files\\Python312\\python.exe\n"
        "Installed Pythons found\n"
    )

    def find(self, **run: Any) -> list[list[str]]:
        """What is found with ``python3.12`` and ``py`` on PATH.

        :param run: How the launcher behaves, for the mock.
        """
        on_path = {"python3.12": "/bin/python3.12", "py": "py"}
        with (
            mock.patch("dasha.install.which", side_effect=on_path.get),
            mock.patch.object(subprocess, "run", **run),
        ):
            return install.installed_pythons()

    def test_on_path_and_from_the_launcher(self) -> None:
        """Free-threaded ones are left out."""
        done = mock.Mock(returncode=0, stdout=self.LISTED)
        self.assertEqual(
            self.find(return_value=done),
            [
                ["/bin/python3.12"],
                ["C:\\Python314\\python.exe"],
                ["C:\\Program Files\\Python312\\python.exe"],
            ],
        )

    def test_without_the_launcher(self) -> None:
        """Only PATH is looked in."""
        with mock.patch("dasha.install.which", return_value=None):
            self.assertEqual(install.installed_pythons(), [])

    def test_a_launcher_that_fails(self) -> None:
        """What is on PATH is still found."""
        for error in (OSError("gone"), subprocess.TimeoutExpired("py", 30)):
            self.assertEqual(self.find(side_effect=error), [["/bin/python3.12"]])


if __name__ == "__main__":
    unittest.main()
