"""Tests for unpacking archives."""

# pylint: disable=protected-access

import os
import stat
import tempfile
import unittest
from unittest import mock
import zipfile
from pathlib import Path

from dasha import archive
from dasha.archive import ArchiveError

TOP = "repo-abc123"


class Unpacking(unittest.TestCase):
    """Archives are unpacked, or refused whole."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.zip = self.root / "source.zip"
        self.out = self.root / "out"
        self.out.mkdir()

    def make(self, members: dict[str, bytes | zipfile.ZipInfo]) -> Path:
        """Write the archive.

        :param members: Contents by name, or ready-made members (with no contents).
        """
        with zipfile.ZipFile(self.zip, "w") as zipped:
            for name, content in members.items():
                if isinstance(content, zipfile.ZipInfo):
                    zipped.writestr(content, b"x")
                else:
                    # Not by name: that turns backslashes into slashes here.
                    info = zipfile.ZipInfo("x")
                    info.filename = name
                    info.external_attr = stat.S_IFREG << 16
                    zipped.writestr(info, content)
        return self.zip

    def refused(self, words: str, **options: int | str) -> None:
        """Check that unpacking fails, and leaves nothing it should not.

        :param words: What the message says.
        :param options: Options for ``extract``.
        """
        with self.assertRaises(ArchiveError) as caught:
            archive.extract(self.zip, self.out, **options)  # type: ignore[arg-type]
        self.assertIn(words, str(caught.exception))

    def test_unpacks_without_the_top_folder(self) -> None:
        """The one folder is dropped, and folders are made."""
        self.make(
            {
                f"{TOP}/": b"",
                f"{TOP}/a.py": b"A",
                f"{TOP}/pkg/b.py": b"B",
                f"{TOP}/pkg/data/c.txt": b"C",
            }
        )
        self.assertEqual(archive.extract(self.zip, self.out), 3)
        self.assertEqual((self.out / "a.py").read_bytes(), b"A")
        self.assertEqual((self.out / "pkg" / "data" / "c.txt").read_bytes(), b"C")

    def test_a_subfolder(self) -> None:
        """Only a subfolder is taken, as the top."""
        self.make({f"{TOP}/a.py": b"A", f"{TOP}/apps/b.py": b"B"})
        self.assertEqual(archive.extract(self.zip, self.out, subdir="apps"), 1)
        self.assertEqual([p.name for p in self.out.iterdir()], ["b.py"])

    def test_a_subfolder_is_not_a_prefix(self) -> None:
        """``apps`` does not take ``apps2``."""
        self.make({f"{TOP}/apps2/a.py": b"A"})
        self.refused("no folder apps", subdir="apps")

    def test_nothing_to_take(self) -> None:
        """An archive of nothing is refused."""
        self.make({f"{TOP}/": b""})
        self.refused("is empty")

    def test_unsafe_names(self) -> None:
        """Names that leave the folder, or that some systems cannot hold."""
        cases = {
            "traversal": f"{TOP}/../evil.py",
            "deeper traversal": f"{TOP}/a/../../evil.py",
            "absolute": "/etc/evil.py",
            "drive": "C:/evil.py",
            "device": f"{TOP}/con.txt",
            "device again": f"{TOP}/LPT1",
            "trailing dot": f"{TOP}/a.py.",
            "trailing space": f"{TOP}/a.py ",
            "colon": f"{TOP}/a:b.py",
            "control": f"{TOP}/a\x01.py",
            "double slash": f"{TOP}//a.py",
        }
        if os.sep == "/":  # elsewhere zipfile has turned them into slashes
            cases["backslash"] = f"{TOP}\\evil.py"
        for label, name in cases.items():
            with self.subTest(label):
                self.make({name: b"x"})
                self.refused("")
                self.assertEqual(list(self.out.iterdir()), [])
                self.assertFalse((self.root / "evil.py").exists())

    def test_links_are_refused(self) -> None:
        """A symbolic link could point anywhere."""
        link = zipfile.ZipInfo(f"{TOP}/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.make({"link": link})
        self.refused("link")

    def test_special_files_are_refused(self) -> None:
        """A device or a pipe is not a file."""
        fifo = zipfile.ZipInfo(f"{TOP}/pipe")
        fifo.external_attr = (stat.S_IFIFO | 0o666) << 16
        self.make({"pipe": fifo})
        self.refused("another special file")

    def test_ordinary_modes_are_accepted(self) -> None:
        """An executable file is a file."""
        script = zipfile.ZipInfo(f"{TOP}/run.py")
        script.external_attr = (stat.S_IFREG | 0o755) << 16
        self.make({"run.py": script})
        self.assertEqual(archive.extract(self.zip, self.out), 1)

    def test_encrypted_is_refused(self) -> None:
        """A password-protected member cannot be read."""
        locked = zipfile.ZipInfo(f"{TOP}/a.py")
        locked.flag_bits |= 0x1
        # zipfile does not write the flag, so ask about the member directly.
        problem = archive._kind_problem(locked)  # pylint: disable=protected-access
        self.assertEqual(problem, "is encrypted")

    def test_more_than_one_top_folder(self) -> None:
        """GitHub's archives have one."""
        self.make({"one/a.py": b"A", "two/b.py": b"B"})
        self.refused("one folder")

    def test_a_file_outside_the_folder(self) -> None:
        """A file at the top has no folder."""
        self.make({"a.py": b"A"})
        self.refused("outside its one folder")

    def test_names_that_differ_only_by_case(self) -> None:
        """They would be one file on Windows and macOS."""
        self.make({f"{TOP}/A.py": b"1", f"{TOP}/a.PY": b"2"})
        self.refused("twice")

    def test_a_name_used_twice(self) -> None:
        """The same name twice is one too many."""
        with zipfile.ZipFile(self.zip, "w") as zipped:
            zipped.writestr(f"{TOP}/a.py", b"1")
            with self.assertWarns(UserWarning):
                zipped.writestr(f"{TOP}/a.py", b"2")
        self.refused("twice")

    def test_limits(self) -> None:
        """Too many files, or too many bytes."""
        self.make({f"{TOP}/{n}.py": b"12345" for n in range(4)})
        self.refused("more than 3 files", max_files=3)
        self.refused("more than 19 bytes", max_bytes=19)
        self.assertEqual(
            archive.extract(self.zip, self.out, max_files=4, max_bytes=20), 4
        )

    def test_a_file_where_a_folder_goes(self) -> None:
        """Conflicting paths are an error, not a crash."""
        self.make({f"{TOP}/a": b"file", f"{TOP}/a/b": b"inside"})
        self.refused("cannot unpack")

    def test_not_a_zip(self) -> None:
        """Rubbish, and a missing file."""
        self.zip.write_bytes(b"this is not a zip file")
        self.refused("not a usable zip")
        self.zip.unlink()
        self.refused("cannot unpack")


class ArchiveTests(unittest.TestCase):
    """Unpacking."""

    def test_a_path_that_leaves_the_folder(self) -> None:
        """Refused, whatever the checks before said."""
        with tempfile.TemporaryDirectory() as folder:
            made = Path(folder, "a.zip")
            with zipfile.ZipFile(made, "w") as zipped:
                zipped.writestr("top/file.txt", "x")
            with zipfile.ZipFile(made) as zipped:
                member = zipped.infolist()[0]
                with mock.patch.object(
                    archive, "_members", return_value=[(member, "../escape.txt")]
                ):
                    with self.assertRaises(archive.ArchiveError):
                        archive._extract(
                            zipped,
                            Path(folder, "out"),
                            subdir="",
                            max_files=10,
                            max_bytes=100,
                        )
