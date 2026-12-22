"""Tests for the catalogue of applications."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dasha import catalogue, net
from dasha.catalogue import CatalogueError, CatalogueEntry, parse_entry

COMMIT = "a" * 40
DIGEST = "b" * 64

PYPI_SOURCE: dict[str, object] = {"kind": "pypi", "package": "dasha-textstats"}
PYPI_RUN: dict[str, object] = {"module": "textstats.app", "class": "TextStats"}
GITHUB_SOURCE: dict[str, object] = {
    "kind": "github",
    "repo": "dashasierra/dasha-framework",
    "commit": COMMIT,
    "subdir": "apps",
}
GITHUB_RUN: dict[str, object] = {"script": "notepad.py", "class": "Notepad"}
FILE_SOURCE: dict[str, object] = {
    "kind": "file",
    "url": "https://example.com/hello.py",
    "sha256": DIGEST,
}
FILE_RUN: dict[str, object] = {"script": "hello.py"}

PYPI: dict[str, object] = {
    "id": "textstats",
    "name": "Text Stats",
    "summary": "Counts words",
    "version": "1.2.0",
    "source": PYPI_SOURCE,
    "run": PYPI_RUN,
}
GITHUB: dict[str, object] = {
    "id": "notepad",
    "name": "Notepad",
    "summary": "A text editor",
    "version": "0.0.2",
    "source": GITHUB_SOURCE,
    "run": GITHUB_RUN,
}
FILE: dict[str, object] = {
    "id": "hello",
    "name": "Hello",
    "summary": "Says hello",
    "version": "1",
    "source": FILE_SOURCE,
    "run": FILE_RUN,
}


def entry(**changes: object) -> dict[str, object]:
    """A valid entry with changes.

    :param changes: Fields to set; ``None`` removes one.
    """
    data = copy.deepcopy(GITHUB)
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return data


def index(*apps: object, schema: object = 1) -> bytes:
    """An index file.

    :param apps: The entries.
    :param schema: The format number.
    """
    return json.dumps({"schema": schema, "apps": list(apps)}).encode()


class EntryTests(unittest.TestCase):
    """Reading one entry."""

    def test_the_three_sources(self) -> None:
        """A pypi, a github and a file entry are all read."""
        found = parse_entry(PYPI)
        self.assertEqual(
            found.source, catalogue.Source(kind="pypi", package="dasha-textstats")
        )
        self.assertEqual(found.target, "textstats.app:TextStats")
        self.assertTrue(found.needs_venv)
        found = parse_entry(GITHUB)
        self.assertEqual(found.source.commit, COMMIT)
        self.assertEqual(found.source.subdir, "apps")
        self.assertEqual(found.target, "notepad.py:Notepad")
        self.assertFalse(found.needs_venv)
        found = parse_entry(FILE)
        self.assertEqual(found.source.sha256, DIGEST)
        self.assertEqual(found.target, "hello.py")

    def test_everything_given(self) -> None:
        """Every optional field is read."""
        found = parse_entry(
            entry(
                description="Line one\nLine two",
                author="Someone",
                homepage="https://example.com/notepad",
                license="Apache-2.0",
                tags=["editor", "text-tools"],
                preview="+--+\n|  |\n+--+",
                min_dasha="0.0.2",
                min_python="3.12",
                platforms=["linux", "windows"],
                requirements=["rich==13.7.0", "requests[socks]==2.31.0"],
                group="Office",
                single_instance=True,
            )
        )
        self.assertEqual(found.description, "Line one\nLine two")
        self.assertEqual(found.tags, ("editor", "text-tools"))
        self.assertEqual(found.compatibility.platforms, ("windows", "linux"))
        self.assertEqual(found.compatibility.min_dasha, "0.0.2")
        self.assertEqual(
            found.requirements, ("rich==13.7.0", "requests[socks]==2.31.0")
        )
        self.assertEqual((found.group, found.single_instance), ("Office", True))
        self.assertTrue(found.needs_venv)

    def test_defaults(self) -> None:
        """The optional fields have defaults."""
        found = parse_entry(GITHUB)
        self.assertEqual(found.compatibility.platforms, catalogue.PLATFORMS)
        self.assertEqual((found.tags, found.requirements, found.group), ((), (), ""))
        self.assertFalse(found.single_instance)

    def test_text_is_trimmed(self) -> None:
        """Spaces round a text are dropped."""
        self.assertEqual(parse_entry(entry(name="  Notepad \n")).name, "Notepad")

    def assert_refused(
        self, data: object, text: str = "", *, strict: bool = False
    ) -> None:
        """Check that an entry is refused.

        :param data: The entry.
        :param text: Text its problem must hold.
        :param strict: Whether to read it strictly.
        """
        with self.assertRaises(CatalogueError) as caught:
            parse_entry(data, strict=strict)
        self.assertIn(text, str(caught.exception))

    def test_not_a_table(self) -> None:
        """Anything but a table is refused."""
        for data in (None, [], "text", 3, [1]):
            self.assert_refused(data, "table")

    def test_missing_fields(self) -> None:
        """Each required field must be there."""
        for key in ("id", "name", "summary", "version", "source", "run"):
            self.assert_refused(entry(**{key: None}), key)
        self.assert_refused(entry(name="   "), "name")

    def test_wrong_types(self) -> None:
        """Fields of the wrong type are refused."""
        self.assert_refused(entry(name=3), "text")
        self.assert_refused(entry(tags="editor"), "list")
        self.assert_refused(entry(tags=[1]), "list")
        self.assert_refused(entry(single_instance="yes"), "true or false")
        self.assert_refused(entry(source="github"), "table")
        self.assert_refused(entry(run=["x"]), "table")
        self.assert_refused(entry(platforms="linux"), "platforms")

    def test_ids(self) -> None:
        """An id must be a plain slug."""
        for bad in ("Notepad", "note pad", "-a", "a-", "a--b", "../x", "x" * 41, ""):
            self.assert_refused(entry(id=bad), "id")

    def test_lengths(self) -> None:
        """Texts have their limits."""
        self.assert_refused(entry(name="n" * 61), "longer")
        self.assert_refused(entry(summary="s" * 121), "longer")
        self.assert_refused(entry(description="d" * 4001), "longer")
        self.assert_refused(entry(tags=["t"] * 9), "more than")
        self.assert_refused(entry(tags=["t" * 25]), "tags")
        self.assert_refused(entry(requirements=["a==1"] * 51), "more than")

    def test_control_characters(self) -> None:
        """Text that could send commands to the terminal is refused."""
        for text in ("\x1b[2Jboom", "a\x07b", "a\x9bb", "a\x7fb", "a\u2028b", "a\nb"):
            self.assert_refused(entry(name=text), "control", strict=True)
        for field in ("summary", "author", "license", "group"):
            self.assert_refused(entry(**{field: "x\x1b[31m"}), "control")
        self.assert_refused(entry(description="x\x1b]0;title\x07"), "control")
        self.assert_refused(entry(preview="x\ry"), "control")
        parse_entry(entry(description="a\nb"))  # a line break is fine here

    def test_text_that_hides_or_reorders(self) -> None:
        """A name cannot be made to read differently from what it is."""
        for char in ("\u202e", "\u202a", "\u2066", "\u2069", "\u200b", "\u200f"):
            self.assert_refused(entry(name=f"abc{char}def"), "control")
        self.assertEqual(parse_entry(entry(name="Café 日本語")).name, "Café 日本語")

    def test_what_needs_an_environment_and_keeps_files(self) -> None:
        """A module needs an environment; a script is kept where it is run."""
        module = parse_entry(
            entry(
                source={"kind": "github", "repo": "a/b", "commit": COMMIT},
                run={"module": "pkg.app", "class": "App"},
            )
        )
        self.assertEqual((module.needs_venv, module.keeps_files), (True, False))
        script = parse_entry(GITHUB)
        self.assertEqual((script.needs_venv, script.keeps_files), (False, True))
        packaged = parse_entry(entry(requirements=["rich==13.7.0"]))
        self.assertEqual((packaged.needs_venv, packaged.keeps_files), (True, True))
        self.assertEqual(parse_entry(PYPI).keeps_files, False)

    def test_tags_and_versions(self) -> None:
        """Tags and versions must be in the forms expected."""
        self.assert_refused(entry(tags=["Has Space"]), "tags")
        self.assert_refused(entry(version="1 2"), "version")
        self.assert_refused(entry(version="../1"), "version")
        self.assert_refused(entry(min_dasha="newest"), "min_dasha")
        self.assert_refused(entry(min_python="3.x"), "min_python")

    def test_python_limits_that_cross(self) -> None:
        """A newest older than the oldest is refused."""
        self.assert_refused(entry(max_python="3.x"), "max_python")
        self.assert_refused(entry(min_python="3.13", max_python="3.12"), "older than")
        parse_entry(entry(min_python="3.12.4", max_python="3.12"))

    def test_addresses(self) -> None:
        """Addresses must be https."""
        for bad in ("http://example.com/", "ftp://x/", "https://u:p@example.com/", "x"):
            self.assert_refused(entry(homepage=bad), "https")
        self.assert_refused(
            entry(homepage="https://example.com/" + "x" * 300), "longer"
        )

    def test_requirements(self) -> None:
        """Requirements are exact versions, and cannot be options or addresses."""
        for bad in (
            "rich",
            "rich>=13",
            "--index-url=https://evil.example",
            "-r other.txt",
            "rich==13 --hash=sha256:x",
            "rich @ https://evil.example/rich.zip",
            "https://evil.example/rich.zip",
            "./local",
            "rich==13; python_version>'3'",
            "",
        ):
            self.assert_refused(entry(requirements=[bad]), "requirements")
        parse_entry(entry(requirements=["Rich_Text.pkg-2==1.0.0.post1+local"]))

    def test_unknown_settings(self) -> None:
        """Unknown settings are refused to authors, and ignored by readers."""
        self.assert_refused(entry(colour="red"), "colour", strict=True)
        self.assertEqual(parse_entry(entry(colour="red")).id, "notepad")

    def test_platforms(self) -> None:
        """Platforms are known ones, in a fixed order."""
        self.assert_refused(entry(platforms=[]), "platforms")
        self.assert_refused(entry(platforms=["beos"]), "platforms")
        found = parse_entry(entry(platforms=["linux", "macos", "linux"]))
        self.assertEqual(found.compatibility.platforms, ("macos", "linux"))


class SourceTests(unittest.TestCase):
    """The checks on sources and what is run."""

    def refused(
        self, source: dict[str, object] | None, run: dict[str, object] | None, text: str
    ) -> None:
        """Check that a source and run are refused.

        :param source: The source, or ``None`` to keep the github one.
        :param run: What to run, or ``None`` to keep the github one.
        :param text: Text the problem must hold.
        """
        changes: dict[str, object] = {}
        if source is not None:
            changes["source"] = source
        if run is not None:
            changes["run"] = run
        with self.assertRaises(CatalogueError) as caught:
            parse_entry(entry(**changes))
        self.assertIn(text, str(caught.exception))

    def github(self, **changes: object) -> dict[str, object]:
        """The github source, changed.

        :param changes: Fields to set; ``None`` removes one.
        """
        source = dict(GITHUB_SOURCE)
        for key, value in changes.items():
            if value is None:
                source.pop(key, None)
            else:
                source[key] = value
        return source

    def test_unknown_kind(self) -> None:
        """An unknown kind is refused."""
        self.refused({"kind": "ftp"}, None, "kind")
        self.refused({}, None, "kind")

    def test_unknown_source_settings(self) -> None:
        """A setting that does not belong to the kind is refused."""
        self.refused(
            {"kind": "pypi", "package": "x", "commit": COMMIT}, PYPI_RUN, "commit"
        )

    def test_github(self) -> None:
        """A github source needs a repository and a full commit."""
        self.refused(self.github(repo=None), None, "repo")
        self.refused(self.github(repo="no-slash"), None, "repo")
        self.refused(self.github(repo="a/b/c"), None, "repo")
        self.refused(self.github(commit=None), None, "commit")
        self.refused(self.github(commit="main"), None, "commit")
        self.refused(self.github(commit="a" * 39), None, "commit")
        self.refused(self.github(commit="A" * 40), None, "commit")

    def test_github_subdirectories(self) -> None:
        """A subdirectory stays inside the repository."""
        for bad in ("..", "../x", "a/../b", "/abs", "a//b", ".", "a/./b", "C:\\x"):
            self.refused(self.github(subdir=bad), None, "subdir")
        self.assertEqual(
            parse_entry(entry(source=self.github(subdir="a/b"))).source.subdir, "a/b"
        )
        self.assertEqual(
            parse_entry(entry(source=self.github(subdir=None))).source.subdir, ""
        )

    def test_pypi(self) -> None:
        """A pypi source needs a plain package name and a module."""
        run = PYPI_RUN
        self.refused({"kind": "pypi"}, run, "package")
        for bad in ("-e git+https://x", "a b", "a==1", "../x", "x@y"):
            self.refused({"kind": "pypi", "package": bad}, run, "package")
        self.refused({"kind": "pypi", "package": "x"}, {"script": "a.py"}, "module")

    def test_file(self) -> None:
        """A file source needs an https address, a hash and a plain script name."""
        source = FILE_SOURCE
        run = FILE_RUN
        for bad in ("http://example.com/a.py", "file:///a.py", "https://u:p@x/a.py"):
            self.refused({**source, "url": bad}, run, "url")
        self.refused({**source, "sha256": None}, run, "sha256")
        self.refused({**source, "sha256": "b" * 63}, run, "sha256")
        self.refused({**source, "sha256": "B" * 64}, run, "sha256")
        self.refused(source, {"script": "sub/hello.py"}, "file name")
        self.refused(source, {"module": "m", "class": "C"}, "script")

    def test_run(self) -> None:
        """What is run must be one thing, safely named."""
        self.refused(None, {}, "module")
        self.refused(None, {"module": "a", "script": "a.py", "class": "C"}, "not both")
        self.refused(None, {"module": "a.b"}, "class")
        self.refused(None, {"module": "a-b", "class": "C"}, "module")
        self.refused(None, {"module": "a..b", "class": "C"}, "module")
        self.refused(None, {"module": "a", "class": "not a class"}, "class")
        self.refused(None, {"script": "app.txt"}, "script")
        self.refused(None, {"script": "../app.py"}, "script")
        self.refused(None, {"script": "a/../app.py"}, "script")
        self.refused(None, {"script": "/app.py"}, "script")
        self.refused(None, {"script": "app.py", "extra": "x"}, "extra")

    def test_scripts_in_folders(self) -> None:
        """A github entry may run a script in a folder."""
        found = parse_entry(entry(run={"script": "pkg/app.py", "class": "App"}))
        self.assertEqual(found.target, "pkg/app.py:App")


class IndexTests(unittest.TestCase):
    """Reading an index."""

    def test_an_index(self) -> None:
        """The entries are read, in order."""
        entries, problems = catalogue.read_index(index(PYPI, GITHUB, FILE))
        self.assertEqual([e.id for e in entries], ["textstats", "notepad", "hello"])
        self.assertEqual(problems, [])

    def test_a_byte_order_mark(self) -> None:
        """A byte order mark is tolerated."""
        entries, _ = catalogue.read_index(b"\xef\xbb\xbf" + index(GITHUB))
        self.assertEqual(len(entries), 1)

    def test_bad_entries_are_left_out(self) -> None:
        """A bad entry is reported and does not stop the others."""
        entries, problems = catalogue.read_index(
            index(GITHUB, entry(id="bad id"), "text", entry(id="ok", name=None), FILE)
        )
        self.assertEqual([e.id for e in entries], ["notepad", "hello"])
        self.assertEqual(len(problems), 3)
        self.assertTrue(problems[0].startswith("bad id:"), problems)
        self.assertTrue(problems[1].startswith("entry 3:"), problems)
        self.assertTrue(problems[2].startswith("ok:"), problems)

    def test_problems_cannot_carry_control_characters(self) -> None:
        """An id with a control code is not repeated in a problem."""
        _, problems = catalogue.read_index(index(entry(id="\x1b[2Jx")))
        self.assertEqual(len(problems), 1)
        self.assertNotIn("\x1b", problems[0])

    def test_duplicates(self) -> None:
        """The first of two entries with an id is kept."""
        entries, problems = catalogue.read_index(index(GITHUB, entry(name="Other")))
        self.assertEqual([e.name for e in entries], ["Notepad"])
        self.assertIn("twice", problems[0])

    def test_newer_format(self) -> None:
        """An index in a newer format is refused with a reason."""
        with self.assertRaisesRegex(CatalogueError, "newer Dasha Framework"):
            catalogue.read_index(index(GITHUB, schema=catalogue.SCHEMA + 1))

    def test_newer_entries_are_not_a_problem(self) -> None:
        """A setting added later is ignored by this version."""
        entries, problems = catalogue.read_index(index(entry(rating=5)))
        self.assertEqual((len(entries), problems), (1, []))

    def test_shapes(self) -> None:
        """Anything but an index is refused."""
        for body in (
            b"[]",
            b'"x"',
            b"{}",
            b'{"schema": true, "apps": []}',
            b'{"schema": "1", "apps": []}',
            b'{"schema": 1}',
            b'{"schema": 1, "apps": {}}',
            b"not json",
            b"\xff\xfe",
            b"",
            b"[" * 100_000,
        ):
            with self.assertRaises(CatalogueError, msg=body[:20]):
                catalogue.read_index(body)

    def test_too_many_and_too_large(self) -> None:
        """An index past its limits is refused."""
        with mock.patch.object(catalogue, "MAX_ENTRIES", 2):
            with self.assertRaisesRegex(CatalogueError, "more than 2"):
                catalogue.read_index(index(GITHUB, FILE, PYPI))
        with mock.patch.object(catalogue, "MAX_INDEX_SIZE", 10):
            with self.assertRaisesRegex(CatalogueError, "larger"):
                catalogue.read_index(index(GITHUB))


class LoadTests(unittest.TestCase):
    """Getting a catalogue."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_cache_paths(self) -> None:
        """Each catalogue has a file of its own in the folder."""
        one = catalogue.cache_path("https://a.example/index.json", self.folder)
        two = catalogue.cache_path("https://b.example/index.json", self.folder)
        self.assertNotEqual(one, two)
        self.assertEqual(
            one, catalogue.cache_path("https://a.example/index.json", self.folder)
        )
        self.assertEqual(one.parent, self.folder)

    def test_load(self) -> None:
        """A catalogue is fetched, kept, and read."""
        got = net.Cached(body=index(GITHUB, FILE, entry(id="bad id")))
        with mock.patch.object(net, "fetch_cached", return_value=got) as fetch:
            loaded = catalogue.load("https://a.example/i.json", folder=self.folder)
        self.assertEqual([e.id for e in loaded.entries], ["notepad", "hello"])
        self.assertEqual(len(loaded.problems), 1)
        self.assertIsNone(loaded.notice)
        self.assertIs(loaded.get("hello"), loaded.entries[1])
        self.assertIsNone(loaded.get("nothing"))
        args, kwargs = fetch.call_args
        self.assertEqual(args[0], "https://a.example/i.json")
        self.assertEqual(args[1], catalogue.cache_path(args[0], self.folder))
        self.assertEqual(kwargs["limit"], catalogue.MAX_INDEX_SIZE)
        kwargs["check"](index(GITHUB))  # an index that reads is accepted
        with self.assertRaises(ValueError):
            kwargs["check"](b"not an index")  # and one that does not is not

    def test_a_kept_copy_is_noticed(self) -> None:
        """A kept copy shown because the server failed carries a notice."""
        got = net.Cached(body=index(GITHUB), problem="the server answered 503")
        with mock.patch.object(net, "fetch_cached", return_value=got):
            loaded = catalogue.load("https://a.example/i.json", folder=self.folder)
        self.assertIn("503", loaded.notice or "")
        self.assertIn("saved copy", loaded.notice or "")

    def test_failure(self) -> None:
        """A failure to get any copy is a catalogue error."""
        with mock.patch.object(
            net, "fetch_cached", side_effect=net.NetError("no route")
        ):
            with self.assertRaisesRegex(CatalogueError, "no route"):
                catalogue.load("https://a.example/i.json", folder=self.folder)

    def test_through_the_cache(self) -> None:
        """The whole path works, with the network replaced by one file."""
        responses = [
            net.Fetched(body=index(GITHUB), etag='"1"'),
            net.Fetched(body=b"", etag='"1"', not_modified=True),
        ]
        url = "https://a.example/i.json"
        with mock.patch.object(net, "fetch", side_effect=responses) as fetch:
            first = catalogue.load(url, folder=self.folder, max_age=0)
            second = catalogue.load(url, folder=self.folder, max_age=0)
        self.assertEqual(len(first.entries), 1)
        self.assertEqual(len(second.entries), 1)
        self.assertEqual(fetch.call_args.kwargs["etag"], '"1"')


class UseTests(unittest.TestCase):
    """Judging and finding applications."""

    def compatible(self, **needs: object) -> CatalogueEntry:
        """An entry with needs.

        :param needs: Compatibility fields.
        """
        return parse_entry(entry(**needs))

    def test_compatible(self) -> None:
        """An entry with no needs fits anywhere."""
        self.assertIsNone(catalogue.incompatibility(parse_entry(GITHUB)))

    def test_platform(self) -> None:
        """An entry names its platforms."""
        found = self.compatible(platforms=["linux"])
        self.assertIsNone(catalogue.incompatibility(found, system="linux"))
        self.assertIn(
            "windows", catalogue.incompatibility(found, system="windows") or ""
        )

    def test_dasha_version(self) -> None:
        """An entry may need a newer Dasha Framework."""
        found = self.compatible(min_dasha="0.1")
        self.assertIn(
            "0.1", catalogue.incompatibility(found, dasha_version="0.0.9") or ""
        )
        for fine in ("0.1", "0.1.0", "0.1.1", "1.0", "0.10"):
            self.assertIsNone(
                catalogue.incompatibility(found, dasha_version=fine), fine
            )

    def test_a_dasha_version_that_is_not_numbers(self) -> None:
        """A development version is not held against an entry."""
        found = self.compatible(min_dasha="9.0")
        self.assertIsNone(catalogue.incompatibility(found, dasha_version="0.1.dev3"))

    def test_python_version(self) -> None:
        """An entry may need a newer Python."""
        found = self.compatible(min_python="3.13")
        self.assertIn(
            "3.13", catalogue.incompatibility(found, python_version=(3, 12, 4)) or ""
        )
        self.assertIsNone(catalogue.incompatibility(found, python_version=(3, 13, 0)))
        self.assertIsNone(catalogue.incompatibility(found, python_version=(3, 14, 1)))

    def test_newest_python_version(self) -> None:
        """A limit is as precise as it is written, and means a venv."""
        found = self.compatible(max_python="3.12")
        self.assertTrue(found.needs_venv)
        self.assertIsNone(catalogue.incompatibility(found, python_version=(3, 12, 9)))
        self.assertEqual(
            catalogue.incompatibility(found, python_version=(3, 13, 0)),
            "it needs Python 3.12 or older",
        )
        exact = self.compatible(max_python="3.12.4")
        self.assertIsNone(catalogue.incompatibility(exact, python_version=(3, 12, 4)))
        self.assertIsNotNone(
            catalogue.incompatibility(exact, python_version=(3, 12, 5))
        )

    def test_current_platform(self) -> None:
        """The platform is one that entries can name."""
        self.assertIn(catalogue.current_platform(), catalogue.PLATFORMS)
        for system, name in (
            ("Windows", "windows"),
            ("Darwin", "macos"),
            ("Linux", "linux"),
            ("FreeBSD", "linux"),
        ):
            with mock.patch.object(catalogue, "platform") as fake:
                fake.system.return_value = system
                self.assertEqual(catalogue.current_platform(), name)

    def test_search(self) -> None:
        """Every word must match; better matches come first."""
        entries = [
            parse_entry(
                entry(id="notes", name="Notes", summary="Jot things", tags=["text"])
            ),
            parse_entry(entry(id="pad", name="Notepad", summary="Edit text")),
            parse_entry(
                entry(id="calc", name="Calculator", summary="Adds up", tags=["notes"])
            ),
            parse_entry(
                entry(id="edit", name="Editor", summary="A text editor", group="Notes")
            ),
        ]

        def names(found: list[CatalogueEntry]) -> list[str]:
            return [e.id for e in found]

        self.assertEqual(
            names(catalogue.search(entries, "")), ["calc", "edit", "pad", "notes"]
        )
        self.assertEqual(
            names(catalogue.search(entries, "NOTES")), ["notes", "calc", "edit"]
        )
        self.assertEqual(names(catalogue.search(entries, "text editor")), ["edit"])
        self.assertEqual(names(catalogue.search(entries, "zzz")), [])
        self.assertEqual(
            names(catalogue.search(entries, "  notes   ")),
            names(catalogue.search(entries, "notes")),
        )


class CatalogueSearchTests(unittest.TestCase):
    """Ranking the matches."""

    def test_the_start_of_a_name_comes_before_the_middle(self) -> None:
        """A name that starts with the word is the better match."""
        entries = [
            parse_entry(entry(id="pad", name="Notepad", summary="Edit")),
            parse_entry(entry(id="notes", name="Notes", summary="Jot")),
            parse_entry(entry(id="other", name="Other", summary="Jot a note")),
        ]
        found = [match.id for match in catalogue.search(entries, "note")]
        self.assertEqual(found[-1], "other")
        found = [match.id for match in catalogue.search(entries, "ote")]
        self.assertEqual(sorted(found), ["notes", "other", "pad"])
        found = [match.id for match in catalogue.search(entries, "pad")]
        self.assertEqual(found, ["pad"])


if __name__ == "__main__":
    unittest.main()
