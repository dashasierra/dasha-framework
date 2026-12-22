"""Tests for installing applications from the catalogue."""

# pylint: disable=too-many-lines
# pylint: disable=protected-access

import copy
import hashlib
import io
import subprocess
import json
import sys
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

from dasha import appstore, catalogue, catalogues, install, net, receipts, registry
from dasha.catalogue import Catalogue, CatalogueEntry, Source, parse_entry
from dasha.receipts import Receipt
from dasha.registry import read_manifest, venv_python
from tests.support import Home

COMMIT = "a" * 40
NEWER = "c" * 40
URL = catalogue.DEFAULT_URL
SCRIPT = b"print('hello')\n"


def zipball(files: dict[str, bytes], commit: str = COMMIT) -> bytes:
    """What GitHub sends for a commit.

    :param files: File contents by path.
    :param commit: The commit.
    """
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zipped:
        for name, content in files.items():
            info = zipfile.ZipInfo(f"repo-{commit}/{name}")
            info.external_attr = 0o100644 << 16
            zipped.writestr(info, content)
    return out.getvalue()


def make_entry(kind: str = "file", **changes: Any) -> CatalogueEntry:
    """A catalogue entry.

    :param kind: ``file``, ``github``, ``github-module`` or ``pypi``.
    :param changes: Fields to set.
    """
    data: dict[str, Any] = {
        "id": "hello",
        "name": "Hello",
        "summary": "Says hello",
        "version": "1.0.0",
    }
    if kind == "file":
        data["source"] = {
            "kind": "file",
            "url": "https://example.com/hello.py",
            "sha256": hashlib.sha256(SCRIPT).hexdigest(),
        }
        data["run"] = {"script": "hello.py", "class": "Hello"}
    elif kind == "github":
        data["source"] = {
            "kind": "github",
            "repo": "someone/hello",
            "commit": COMMIT,
            "subdir": "apps",
        }
        data["run"] = {"script": "hello.py", "class": "Hello"}
    elif kind == "github-module":
        data["source"] = {"kind": "github", "repo": "someone/hello", "commit": COMMIT}
        data["run"] = {"module": "hello.app", "class": "Hello"}
    else:
        data["source"] = {"kind": "pypi", "package": "dasha-hello"}
        data["run"] = {"module": "hello.app", "class": "Hello"}
    data.update(copy.deepcopy(changes))
    return parse_entry(data)


class Store(Home):
    """A test with a catalogue, a fake network and a fake pip."""

    def setUp(self) -> None:
        super().setUp()
        self.patch(catalogue, "CACHE_FOLDER", self.root / "cache")
        self.patch(catalogues, "CATALOGUES_PATH", self.root / "catalogues.toml")
        self.entries: list[CatalogueEntry] = [make_entry()]
        self.by_url: dict[str, list[CatalogueEntry]] = {}
        # Entries of the catalogues that are not given ``entries``.
        self.broken: dict[str, str] = {}
        # Addresses that cannot be fetched, and why.
        self.notice: str | None = None
        self.problems: tuple[str, ...] = ()
        self.remote: dict[str, bytes] = {
            "https://example.com/hello.py": SCRIPT,
            appstore.github_archive_url(
                Source(kind="github", repo="someone/hello", commit=COMMIT)
            ): zipball(
                {"apps/hello.py": SCRIPT, "README.md": b"x", "hello/app.py": b""}
            ),
        }
        self.downloads: list[str] = []
        self.pip_code = 0
        self.patch_call(catalogue, "load", side_effect=self.load)
        self.patch_call(net, "download", side_effect=self.download)
        self.patch_call(install, "make_venv", side_effect=self.make_venv_here)
        self.patch_call(install, "base_python", return_value=["python"])
        # Others installed on this computer, which a test must not depend on.
        self.others = self.patch_call(install, "installed_pythons", return_value=[])
        self.python_version: tuple[int, ...] | None = tuple(sys.version_info[:3])
        # What the Python that makes environments says its version is.
        self.patch_call(
            install, "python_version", side_effect=lambda command: self.python_version
        )
        self.module_found = self.patch_call(install, "module_found", return_value=True)
        self.pip = self.patch_call(
            subprocess,
            "run",
            side_effect=lambda *a, **k: mock.Mock(returncode=self.pip_code),
        )

    def patch(self, target: object, name: str, value: object) -> None:
        """Replace an attribute until the test ends.

        :param target: The object.
        :param name: The attribute.
        :param value: What to put there.
        """
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def patch_call(self, target: object, name: str, **options: Any) -> mock.Mock:
        """Replace a function with a mock until the test ends.

        :param target: The object.
        :param name: The function.
        :param options: Options for the mock.
        """
        patcher = mock.patch.object(target, name, **options)
        found = patcher.start()
        self.addCleanup(patcher.stop)
        assert isinstance(found, mock.Mock)
        return found

    def load(self, url: str, *, folder: Path, **_: object) -> Catalogue:
        """The fake ``catalogue.load``.

        :param url: The index.
        :param folder: Where it is kept.
        """
        self.assertEqual(folder, self.root / "cache")
        if url in self.broken:
            raise catalogue.CatalogueError(self.broken[url])
        return Catalogue(
            url=url,
            entries=tuple(self.by_url.get(url, self.entries)),
            notice=self.notice,
            problems=self.problems,
        )

    def download(
        self, url: str, destination: Path, *, sha256: str | None, **_: object
    ) -> int:
        """The fake ``net.download``.

        :param url: The address.
        :param destination: Where to put it.
        :param sha256: The digest it must have.
        """
        self.downloads.append(url)
        if url not in self.remote:
            raise net.NetError(f"{url}: not found")
        body = self.remote[url]
        if sha256 is not None and hashlib.sha256(body).hexdigest() != sha256:
            raise net.NetError(f"{url}: not the file that was expected")
        destination.write_bytes(body)
        return len(body)

    @staticmethod
    def make_venv_here(
        path: Path, with_pip: bool, python: list[str], *, quiet: bool = False
    ) -> None:
        """The fake ``install.make_venv``: a folder with a Python in it.

        :param path: Where.
        :param with_pip: Whether pip is wanted.
        :param python: The Python that makes it.
        :param quiet: Whether it is to say nothing.
        """
        del quiet
        assert with_pip and python == ["python"]
        interpreter = venv_python(path)
        interpreter.parent.mkdir(parents=True)
        interpreter.write_bytes(b"")

    def get(self, *args: str) -> tuple[int, str, str]:
        """Run ``dasha get-app`` and the like.

        :param args: The command line after the command.
        """
        return self.command("get-app", *args)

    def only_apps_remain(self) -> list[str]:
        """What is in the files folder."""
        folder = receipts.FILES_FOLDER
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def pip_arguments(self) -> list[list[str]]:
        """The arguments that pip was run with, after ``install``."""
        calls = [call.args[0] for call in self.pip.call_args_list]
        return [call[call.index("install") + 1 :] for call in calls]


class ReceiptTests(Store):
    """What is kept of an install."""

    def receipt(self, **changes: Any) -> Receipt:
        """A receipt.

        :param changes: Fields to set.
        """
        data: dict[str, Any] = {
            "id": "hello",
            "version": "1.0.0",
            "catalogue": URL,
            "source": Source(kind="pypi", package="dasha-hello"),
            "installed": "2026-12-19T10:00:00Z",
        }
        return Receipt(**{**data, **changes})

    def test_round_trip(self) -> None:
        """A receipt is read as it was written."""
        written = self.receipt(venv=True, files=True)
        path = receipts.write_receipt(written)
        self.assertEqual(path, self.root / "receipts" / "hello.json")
        self.assertEqual(receipts.read_receipt("hello"), written)
        self.assertEqual(receipts.read_receipts(), {"hello": written})
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["source"], {"kind": "pypi", "package": "dasha-hello"})

    def test_a_github_source(self) -> None:
        """Every field of a source comes back."""
        source = Source(kind="github", repo="a/b", commit=COMMIT, subdir="x/y")
        receipts.write_receipt(self.receipt(source=source))
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(found.source, source)

    def test_nothing_there(self) -> None:
        """No receipt, and no folder."""
        self.assertIsNone(receipts.read_receipt("hello"))
        self.assertEqual(receipts.read_receipts(), {})

    def test_unusable_receipts(self) -> None:
        """A receipt that is wrong in any way is no receipt."""
        good = json.loads(receipts.receipt_text(self.receipt()))
        cases: dict[str, Any] = {
            "not json": "{",
            "a list": [],
            "no source": {**good, "source": None},
            "source a list": {**good, "source": []},
            "other id": {**good, "id": "other"},
            "newer schema": {**good, "schema": 2},
            "no version": {k: v for k, v in good.items() if k != "version"},
        }
        folder = self.root / "receipts"
        folder.mkdir()
        for label, data in cases.items():
            with self.subTest(label):
                text = data if isinstance(data, str) else json.dumps(data)
                (folder / "hello.json").write_text(text, encoding="utf-8")
                self.assertIsNone(receipts.read_receipt("hello"))
        (folder / "hello.json").write_bytes(b"\xff\xfe")
        self.assertIsNone(receipts.read_receipt("hello"))
        self.assertEqual(receipts.read_receipts(), {})

    def test_ids_that_are_paths(self) -> None:
        """An id that is not a slug reaches no file."""
        (self.root / "secret.json").write_text("{}", encoding="utf-8")
        self.assertIsNone(receipts.read_receipt("../secret"))
        self.assertEqual(receipts.forget("../secret"), [])
        self.assertTrue((self.root / "secret.json").exists())

    def test_forget(self) -> None:
        """The receipt and the files go; the rest stays."""
        receipts.write_receipt(self.receipt(files=True))
        folder = receipts.files_path("hello")
        folder.mkdir(parents=True)
        (folder / "hello.py").write_bytes(SCRIPT)
        other = receipts.files_path("other")
        other.mkdir()
        done = receipts.forget("hello")
        self.assertEqual(len(done), 2)
        self.assertFalse(folder.exists())
        self.assertIsNone(receipts.read_receipt("hello"))
        self.assertTrue(other.exists())
        self.assertEqual(receipts.forget("hello"), [])


class InstallTests(Store):
    """Installing each kind of source."""

    def test_a_script(self) -> None:
        """A file source is downloaded, checked, and run in place."""
        code, out, err = self.get("hello", "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Installed Hello 1.0.0 as hello", out)
        script = self.root / "files" / "hello" / "hello.py"
        self.assertEqual(script.read_bytes(), SCRIPT)
        manifest = read_manifest(self.root / "apps" / "hello.toml")
        self.assertEqual(manifest.target, f"{script}:Hello")
        self.assertIsNone(manifest.venv)
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(
            (found.version, found.catalogue, found.venv, found.files),
            ("1.0.0", URL, False, True),
        )
        self.assertEqual(found.source, self.entries[0].source)
        self.assertEqual(self.only_apps_remain(), ["hello"])
        self.pip.assert_not_called()

    def test_the_description_is_shown_first(self) -> None:
        """What it is, and where from, before it is installed."""
        self.entries = [
            make_entry(
                author="Someone", license="MIT", homepage="https://example.com/h"
            )
        ]
        _, out, _ = self.get("hello", "--yes")
        self.assertIn("Hello 1.0.0 by Someone (MIT)", out)
        self.assertIn("Says hello", out)
        self.assertIn("Home page: https://example.com/h", out)
        self.assertIn("Code from: https://example.com/hello.py", out)
        self.assertIn("runs this application's code", out)

    def test_a_github_script(self) -> None:
        """A commit's files are unpacked, from the subfolder."""
        self.entries = [make_entry("github", group="Fun", single_instance=True)]
        code, _, _ = self.get("hello", "--yes")
        self.assertEqual(code, 0)
        folder = self.root / "files" / "hello"
        self.assertEqual([p.name for p in folder.iterdir()], ["hello.py"])
        manifest = read_manifest(self.root / "apps" / "hello.toml")
        self.assertEqual(manifest.target, f"{folder / 'hello.py'}:Hello")
        self.assertEqual((manifest.group, manifest.single_instance), ("Fun", True))
        self.assertEqual(
            self.downloads,
            ["https://github.com/someone/hello/archive/" + COMMIT + ".zip"],
        )

    def test_a_script_with_requirements(self) -> None:
        """Packages go in a virtual environment made for it."""
        self.entries = [make_entry(requirements=["rich==13.7.0"])]
        code, _, _ = self.get("hello", "--yes")
        self.assertEqual(code, 0)
        manifest = read_manifest(self.root / "apps" / "hello.toml")
        self.assertEqual(manifest.venv, str(self.root / "venvs" / "hello"))
        self.assertEqual(
            self.pip_arguments(), [["--disable-pip-version-check", "rich==13.7.0"]]
        )
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertTrue(found.venv)
        self.module_found.assert_not_called()

    def test_a_pypi_package(self) -> None:
        """The package at the entry's version, and its requirements."""
        self.entries = [make_entry("pypi", requirements=["rich==13.7.0"])]
        code, _, _ = self.get("hello", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual(
            self.pip_arguments(),
            [["--disable-pip-version-check", "dasha-hello==1.0.0", "rich==13.7.0"]],
        )
        manifest = read_manifest(self.root / "apps" / "hello.toml")
        self.assertEqual(manifest.target, "hello.app:Hello")
        self.assertEqual(manifest.venv, str(self.root / "venvs" / "hello"))
        self.assertEqual(list((self.root / "files").glob("hello")), [])
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual((found.venv, found.files), (True, False))
        self.module_found.assert_called_once_with(
            "hello.app", venv_python(self.root / "venvs" / "hello")
        )

    def test_a_github_module(self) -> None:
        """The unpacked folder is installed by pip, and not kept."""
        self.entries = [make_entry("github-module")]
        code, _, _ = self.get("hello", "--yes")
        self.assertEqual(code, 0)
        [arguments] = self.pip_arguments()
        self.assertEqual(arguments[0], "--disable-pip-version-check")
        self.assertEqual(Path(arguments[1]).name, "files")
        self.assertEqual(self.only_apps_remain(), [])

    def test_refusals(self) -> None:
        """Each says why, and installs nothing."""
        self.entries = [
            make_entry(),
            make_entry("pypi", id="newer", min_python="99.0"),
        ]
        cases = [
            (("missing",), 'no application "missing"'),
            (("newer", "--yes"), "needs Python 99.0 or newer"),
        ]
        for args, words in cases:
            with self.subTest(words):
                code, out, err = self.get(*args)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(words, err)
        self.assertEqual(list((self.root / "apps").glob("*")), [])
        self.assertEqual(self.only_apps_remain(), [])

    def test_an_application_that_is_not_from_a_catalogue(self) -> None:
        """It is not replaced unless asked."""
        self.command("install-app", str(self.script), "--id", "hello")
        before = (self.root / "apps" / "hello.toml").read_text(encoding="utf-8")
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("not from a catalogue (--force replaces it)", err)
        self.assertEqual(
            (self.root / "apps" / "hello.toml").read_text(encoding="utf-8"), before
        )
        code, _, _ = self.get("hello", "--yes", "--force")
        self.assertEqual(code, 0)
        self.assertIsNotNone(receipts.read_receipt("hello"))

    def test_already_installed(self) -> None:
        """The same version is not fetched again, unless forced."""
        self.get("hello", "--yes")
        self.downloads.clear()
        code, out, _ = self.get("hello")
        self.assertEqual((code, out), (0, "Hello 1.0.0 is installed already.\n"))
        self.assertEqual(self.downloads, [])
        self.get("hello", "--yes", "--force")
        self.assertEqual(len(self.downloads), 1)

    def test_asking_first(self) -> None:
        """Nothing happens without a yes."""
        with mock.patch.object(appstore, "confirm", return_value=False) as ask:
            code, out, _ = self.get("hello")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was installed.", out)
        ask.assert_called_once_with("Install Hello?")
        self.assertIsNone(receipts.read_receipt("hello"))
        with mock.patch.object(appstore, "confirm", return_value=True):
            code, _, _ = self.get("hello")
        self.assertEqual(code, 0)

    def test_no_terminal_to_ask_at(self) -> None:
        """Without a terminal it will not guess."""
        with mock.patch.object(sys, "stdin", io.StringIO()):
            code, _, err = self.get("hello")
        self.assertEqual(code, 1)
        self.assertIn("--yes goes ahead", err)
        self.assertIsNone(receipts.read_receipt("hello"))

    def test_answers(self) -> None:
        """Only yes is yes."""
        terminal = mock.Mock()
        terminal.isatty.return_value = True
        with mock.patch.object(sys, "stdin", terminal):
            for answer, wanted in (
                ("y", True),
                (" YES ", True),
                ("", False),
                ("n", False),
            ):
                with mock.patch("builtins.input", return_value=answer):
                    self.assertEqual(appstore.confirm("Go?"), wanted)
            with mock.patch("builtins.input", side_effect=EOFError):
                self.assertFalse(appstore.confirm("Go?"))

    def test_a_catalogue_that_cannot_be_had(self) -> None:
        """Its trouble is reported."""
        with mock.patch.object(
            catalogue, "load", side_effect=catalogue.CatalogueError("cannot get it")
        ):
            code, _, err = self.get("hello", "--yes")
        self.assertEqual((code, err), (1, "dasha: cannot get it\n"))

    def test_a_saved_copy_and_problems_are_said(self) -> None:
        """A kept copy is shown with why, and bad entries are counted."""
        self.notice = "Showing a saved copy: offline"
        self.problems = tuple(f"p{n}: bad" for n in range(8))
        _, _, err = self.command("search-apps")
        self.assertIn("dasha: Showing a saved copy: offline", err)
        self.assertIn("dasha: catalogue: p4: bad", err)
        self.assertNotIn("p5: bad", err)
        self.assertIn("and 3 more problems", err)

    def test_another_catalogue(self) -> None:
        """``--catalogue`` names its index."""
        code, _, _ = self.get(
            "hello", "--yes", "--catalogue", "http://localhost:1/i.json"
        )
        self.assertEqual(code, 0)
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(found.catalogue, "http://localhost:1/i.json")


class FailureTests(Store):
    """When it goes wrong, nothing is left."""

    def assert_nothing_left(self) -> None:
        """Check that no application, files or environment remain."""
        self.assertEqual(list((self.root / "apps").glob("*")), [])
        self.assertEqual(self.only_apps_remain(), [])
        self.assertEqual(list((self.root / "venvs").glob("*")), [])
        self.assertEqual(receipts.read_receipts(), {})

    def test_the_wrong_file(self) -> None:
        """A script that is not the one that was reviewed."""
        self.remote["https://example.com/hello.py"] = b"print('evil')\n"
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("not the file that was expected", err)
        self.assert_nothing_left()

    def test_no_such_file(self) -> None:
        """A download that fails."""
        self.remote.clear()
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("not found", err)
        self.assert_nothing_left()

    def test_a_bad_archive(self) -> None:
        """An archive that is refused whole."""
        self.entries = [make_entry("github")]
        for url in self.remote:
            self.remote[url] = zipball({"apps/../../evil.py": b"x"})
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("leaves its folder", err)
        self.assert_nothing_left()

    def test_no_script_in_the_files(self) -> None:
        """The entry says to run a file that is not there."""
        self.entries = [make_entry("github", run={"script": "gone.py"})]
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("has no gone.py to run", err)
        self.assert_nothing_left()

    def test_pip_fails(self) -> None:
        """The environment made for it goes too."""
        self.entries = [make_entry("pypi")]
        self.pip_code = 1
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("pip could not install everything", err)
        self.assert_nothing_left()

    def test_pip_cannot_run(self) -> None:
        """A Python that cannot start."""
        self.entries = [make_entry("pypi")]
        self.pip.side_effect = OSError("gone")
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("cannot run pip: gone", err)
        self.assert_nothing_left()

    def test_the_module_is_not_there(self) -> None:
        """A package that does not have the module that the entry runs."""
        self.entries = [make_entry("pypi")]
        self.module_found.return_value = False
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("hello.app cannot be imported once it is installed", err)
        self.assert_nothing_left()

    def test_no_python(self) -> None:
        """No Python to make the environment with."""
        self.entries = [make_entry("pypi")]
        self.patch_call(install, "base_python", return_value="no Python found")
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("no Python found", err)
        self.assert_nothing_left()

    def test_the_environment_cannot_be_made(self) -> None:
        """The reason is passed on."""
        self.entries = [make_entry("pypi")]
        self.patch_call(install, "make_venv", return_value="no room")
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("no room", err)
        self.assert_nothing_left()

    def test_something_is_in_the_way(self) -> None:
        """A folder that it did not make is not touched."""
        self.entries = [make_entry("pypi")]
        mine = self.root / "venvs" / "hello"
        mine.mkdir(parents=True)
        (mine / "keep.txt").write_text("mine", encoding="utf-8")
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("is in the way", err)
        self.assertEqual((mine / "keep.txt").read_text(encoding="utf-8"), "mine")

    def test_the_files_folder_cannot_be_made(self) -> None:
        """A file where the folder goes."""
        (self.root / "files").write_text("in the way", encoding="utf-8")
        code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("cannot make a folder", err)

    def test_the_manifest_cannot_be_written(self) -> None:
        """An update that fails at the end keeps the old files."""
        self.get("hello", "--yes")
        self.entries = [make_entry(version="2.0.0")]
        with mock.patch.object(registry, "write_manifest", side_effect=OSError("full")):
            code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("full", err)
        script = self.root / "files" / "hello" / "hello.py"
        self.assertEqual(script.read_bytes(), SCRIPT)
        self.assertEqual(self.only_apps_remain(), ["hello"])
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(found.version, "1.0.0")

    def test_a_first_install_that_fails_at_the_end(self) -> None:
        """Files that were put in place are taken out again."""
        with mock.patch.object(receipts, "write_receipt", side_effect=OSError("full")):
            code, _, _ = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertEqual(self.only_apps_remain(), [])

    def test_stopped_by_the_user(self) -> None:
        """Ctrl+C leaves nothing either."""
        self.entries = [make_entry("pypi")]
        self.pip.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.get("hello", "--yes")
        self.assert_nothing_left()


class UpdateTests(Store):
    """Updating what was installed."""

    def newer(self, version: str = "2.0.0") -> None:
        """Put a newer version in the catalogue.

        :param version: Its version.
        """
        self.entries = [make_entry(version=version)]

    def test_up_to_date(self) -> None:
        """Nothing to do."""
        self.get("hello", "--yes")
        code, out, _ = self.command("update-apps")
        self.assertEqual((code, out), (0, "Everything is up to date.\n"))

    def test_nothing_installed(self) -> None:
        """No receipts at all."""
        code, out, _ = self.command("update-apps")
        self.assertEqual((code, out), (0, "Everything is up to date.\n"))

    def test_check_only(self) -> None:
        """It says what could be updated and changes nothing."""
        self.get("hello", "--yes")
        self.newer()
        self.downloads.clear()
        code, out, _ = self.command("update-apps", "--check")
        self.assertEqual(code, 0)
        self.assertIn("hello: 1.0.0 -> 2.0.0  (Hello)", out)
        self.assertEqual(self.downloads, [])

    def test_a_new_version(self) -> None:
        """The files are replaced, and the receipt follows."""
        self.get("hello", "--yes")
        script = self.root / "files" / "hello" / "hello.py"
        (script.parent / "stale.txt").write_text("old", encoding="utf-8")
        self.newer()
        code, out, _ = self.command("update-apps", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("Updated Hello to 2.0.0", out)
        self.assertEqual([p.name for p in script.parent.iterdir()], ["hello.py"])
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(found.version, "2.0.0")
        self.assertEqual(self.only_apps_remain(), ["hello"])

    def test_the_same_version_from_another_commit(self) -> None:
        """A changed source is an update, whatever the version says."""
        self.entries = [make_entry("github")]
        self.get("hello", "--yes")
        moved = {"kind": "github", "repo": "someone/hello", "commit": NEWER}
        self.entries = [make_entry("github", source={**moved, "subdir": "apps"})]
        self.remote[
            appstore.github_archive_url(
                Source(kind="github", repo="someone/hello", commit=NEWER)
            )
        ] = zipball({"apps/hello.py": b"print('new')\n"}, NEWER)
        code, out, _ = self.command("update-apps", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("hello: 1.0.0 -> 1.0.0", out)
        script = self.root / "files" / "hello" / "hello.py"
        self.assertEqual(script.read_bytes(), b"print('new')\n")

    def test_asking_first(self) -> None:
        """No yes, no update."""
        self.get("hello", "--yes")
        self.newer()
        with mock.patch.object(appstore, "confirm", return_value=False) as ask:
            code, out, _ = self.command("update-apps")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was updated.", out)
        ask.assert_called_once_with("Update 1 application(s)?")
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(found.version, "1.0.0")

    def test_a_failed_update_keeps_the_old_one(self) -> None:
        """One failing does not stop the rest, and loses nothing."""
        self.get("hello", "--yes")
        self.entries = [
            make_entry(
                version="2.0.0",
                source={
                    "kind": "file",
                    "url": "https://example.com/gone.py",
                    "sha256": "d" * 64,
                },
            )
        ]
        code, _, err = self.command("update-apps", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("dasha: hello: https://example.com/gone.py: not found", err)
        script = self.root / "files" / "hello" / "hello.py"
        self.assertEqual(script.read_bytes(), SCRIPT)
        self.assertEqual(self.only_apps_remain(), ["hello"])

    def test_chosen_applications(self) -> None:
        """Only those named, and only those that are installed from a catalogue."""
        self.get("hello", "--yes")
        self.newer()
        code, _, err = self.command("update-apps", "other", "--yes")
        self.assertEqual(code, 1)
        self.assertIn('"other" was not installed from a catalogue', err)
        code, out, _ = self.command("update-apps", "hello", "--check")
        self.assertEqual(code, 0)
        self.assertIn("1.0.0 -> 2.0.0", out)

    def test_updating_reuses_the_environment(self) -> None:
        """The environment it has is kept, and packages are updated in it."""
        self.entries = [make_entry("pypi")]
        self.get("hello", "--yes")
        self.newer()
        self.entries = [make_entry("pypi", version="1.1.0")]
        with mock.patch.object(install, "make_venv") as make:
            code, _, _ = self.command("update-apps", "--yes")
        self.assertEqual(code, 0)
        make.assert_not_called()
        self.assertEqual(
            self.pip_arguments()[-1],
            ["--disable-pip-version-check", "dasha-hello==1.1.0"],
        )

    def test_a_failed_update_keeps_the_environment(self) -> None:
        """An environment that was there before is not deleted."""
        self.entries = [make_entry("pypi")]
        self.get("hello", "--yes")
        self.entries = [make_entry("pypi", version="1.1.0")]
        self.pip_code = 1
        code, _, _ = self.command("update-apps", "--yes")
        self.assertEqual(code, 1)
        self.assertTrue(venv_python(self.root / "venvs" / "hello").exists())

    def test_what_is_left_alone(self) -> None:
        """Each is said, and none is updated."""
        for app_id in ("gone", "uninstalled", "elsewhere", "old", "fine"):
            receipts.write_receipt(
                Receipt(
                    id=app_id,
                    version="1",
                    catalogue=(
                        "https://other.example/i.json" if app_id == "elsewhere" else URL
                    ),
                    source=Source(kind="pypi", package=app_id),
                    installed="2026-12-19T10:00:00Z",
                )
            )
            if app_id != "uninstalled":
                registry.write_manifest(
                    registry.AppEntry(app_id, app_id, "m:C"), registry.MANIFEST_FOLDER
                )
        self.entries = [
            make_entry("pypi", id="elsewhere", version="2"),
            make_entry("pypi", id="uninstalled", version="2"),
            make_entry("pypi", id="old", version="2", min_python="99"),
            make_entry(
                "pypi",
                id="fine",
                version="1",
                source={"kind": "pypi", "package": "fine"},
            ),
        ]
        code, out, _ = self.command("update-apps", "--check")
        self.assertEqual(code, 0)
        self.assertIn("gone: no longer in the catalogue", out)
        self.assertIn("uninstalled: no longer installed", out)
        self.assertIn("elsewhere: its catalogue was not looked in", out)
        self.assertIn("old: not updated, as it needs Python 99 or newer", out)
        self.assertIn("Everything is up to date.", out)
        self.assertNotIn("->", out)


class SearchTests(Store):
    """Finding applications."""

    def setUp(self) -> None:
        super().setUp()
        self.entries = [
            make_entry(id="editor", name="Editor", summary="Edits text"),
            make_entry("pypi", id="stats", name="Stats", summary="Counts words"),
            make_entry(
                "pypi", id="old", name="Old", summary="Needs more", min_python="99"
            ),
        ]

    def test_all_of_them(self) -> None:
        """Every application, one to a line."""
        code, out, _ = self.command("search-apps")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertRegex(lines[0], r"^editor\s+1\.0\.0\s+Editor: Edits text$")
        self.assertIn("[it needs Python 99 or newer]", out)

    def test_words(self) -> None:
        """Those that match."""
        _, out, _ = self.command("search-apps", "counts", "words")
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn("stats", out)

    def test_none(self) -> None:
        """No match."""
        code, out, _ = self.command("search-apps", "zebra")
        self.assertEqual((code, out), (0, "No applications found.\n"))

    def test_what_is_installed(self) -> None:
        """Installed ones say so, and when there is an update."""
        self.get("editor", "--yes")
        _, out, _ = self.command("search-apps", "editor")
        self.assertIn("[installed 1.0.0]", out)
        self.entries[0] = make_entry(
            id="editor", name="Editor", summary="x", version="2"
        )
        _, out, _ = self.command("search-apps", "editor")
        self.assertIn("[installed 1.0.0; update available]", out)

    def test_no_catalogue(self) -> None:
        """Its trouble is reported."""
        with mock.patch.object(
            catalogue, "load", side_effect=catalogue.CatalogueError("offline")
        ):
            code, _, err = self.command("search-apps")
        self.assertEqual((code, err), (1, "dasha: offline\n"))


class RemovalTests(Store):
    """Uninstalling what the catalogue installed."""

    def test_everything_goes(self) -> None:
        """Its files, receipt and environment, without being asked."""
        self.entries = [make_entry(requirements=["rich==13.7.0"])]
        self.get("hello", "--yes")
        venv = self.root / "venvs" / "hello"
        self.assertTrue(venv.exists())
        code, out, _ = self.command("uninstall-app", "hello")
        self.assertEqual(code, 0)
        self.assertIn("Uninstalled hello", out)
        self.assertIn("Deleted the receipt", out)
        self.assertFalse(venv.exists())
        self.assertEqual(self.only_apps_remain(), [])
        self.assertEqual(receipts.read_receipts(), {})
        self.assertFalse((self.root / "apps" / "hello.toml").exists())

    def test_an_environment_that_was_not_made_for_it_stays(self) -> None:
        """A receipt without one does not delete the manifest's."""
        self.get("hello", "--yes")
        own = self.make_venv("mine")
        registry.write_manifest(
            registry.AppEntry("hello", "Hello", "hello.py", venv=str(own)),
            registry.MANIFEST_FOLDER,
        )
        self.command("uninstall-app", "hello")
        self.assertTrue(own.exists())

    def test_installing_it_yourself_forgets_the_receipt(self) -> None:
        """Updates must not replace what you put there."""
        self.get("hello", "--yes")
        code, _, _ = self.command(
            "install-app", str(self.script), "--id", "hello", "--force"
        )
        self.assertEqual(code, 0)
        self.assertIsNone(receipts.read_receipt("hello"))
        self.assertEqual(self.only_apps_remain(), [])
        self.entries = [make_entry(version="2.0.0")]
        _, out, _ = self.command("update-apps", "--yes")
        self.assertEqual(out, "Everything is up to date.\n")


class HelperTests(Store):
    """Small pieces."""

    def test_the_archive_address(self) -> None:
        """GitHub's address for a commit's files."""
        source = Source(kind="github", repo="a/b", commit=COMMIT)
        self.assertEqual(
            appstore.github_archive_url(source),
            f"https://github.com/a/b/archive/{COMMIT}.zip",
        )

    def test_what_counts_as_an_update(self) -> None:
        """A different version or a different source."""
        entry = make_entry()
        same = Receipt("hello", "1.0.0", URL, entry.source, "now")
        self.assertFalse(appstore.update_available(same, entry))
        self.assertTrue(
            appstore.update_available(
                Receipt("hello", "0.9", URL, entry.source, "now"), entry
            )
        )
        other = Source(kind="file", url="https://example.com/x.py", sha256="e" * 64)
        self.assertTrue(
            appstore.update_available(
                Receipt("hello", "1.0.0", URL, other, "now"), entry
            )
        )

    def test_describing_each_kind(self) -> None:
        """Where the code is from, and what it needs."""
        pypi = "\n".join(
            appstore.describe(make_entry("pypi", requirements=["a==1", "b==2"]))
        )
        self.assertIn("the PyPI package dasha-hello 1.0.0", pypi)
        self.assertIn("virtual environment of its own: a==1, b==2", pypi)
        github = "\n".join(appstore.describe(make_entry("github")))
        self.assertIn(
            "GitHub someone/hello, commit aaaaaaaaaaaa, the folder apps", github
        )
        self.assertNotIn("virtual environment", github)

    def test_the_commands_are_reached_from_dasha(self) -> None:
        """Each is a subcommand of the ``dasha`` command."""
        self.assertEqual(appstore.COMMANDS, ("search-apps", "get-app", "update-apps"))
        for command in appstore.COMMANDS:
            with self.subTest(command), self.assertRaises(SystemExit) as stopped:
                self.command(command, "--help")
            self.assertEqual(stopped.exception.code, 0)


class PipTests(Store):
    """Installing packages."""

    def test_no_packages(self) -> None:
        """Nothing is run."""
        appstore._pip(Path("python"), [], print, True)
        self.pip.assert_not_called()


class EnvironmentTests(Store):
    """Making environments."""

    def test_no_python_to_make_it_with(self) -> None:
        """Said."""
        with mock.patch.object(install, "base_python", return_value="no Python found"):
            with self.assertRaisesRegex(appstore.StoreError, "no Python found"):
                appstore._environment(
                    make_entry("pypi"),
                    previous=None,
                    pythons=appstore.PythonCheck(),
                    quiet=True,
                )


class UpdateGapTests(Store):
    """Updating some of what is installed."""

    def test_one_of_two(self) -> None:
        """Only the one named is looked at."""
        self.entries = [make_entry(), make_entry(id="other", name="Other")]
        self.get("hello", "--yes")
        self.get("other", "--yes")
        self.entries = [
            make_entry(version="2.0.0"),
            make_entry(id="other", name="Other", version="2.0.0"),
        ]
        code, out, _ = self.command("update-apps", "hello", "--check")
        self.assertEqual(code, 0)
        self.assertIn("hello: 1.0.0 -> 2.0.0", out)
        self.assertNotIn("other", out)


class FailureGapTests(Store):
    """When it goes wrong, with no files to keep."""

    def test_a_manifest_that_cannot_be_written(self) -> None:
        """The environment made for it goes too."""
        self.entries = [make_entry("pypi")]
        with mock.patch.object(registry, "write_manifest", side_effect=OSError("full")):
            code, _, err = self.get("hello", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("full", err)
        self.assertEqual(list((self.root / "apps").glob("*")), [])
        self.assertEqual(list((self.root / "venvs").glob("*")), [])
        self.assertEqual(receipts.read_receipts(), {})
