"""Unpacking a downloaded zip archive safely."""

import re
import shutil
import stat
import zipfile
from pathlib import Path

MAX_FILES = 2000
"""Most files taken from an archive."""
MAX_BYTES = 50 * 1024 * 1024
"""Most bytes, all together, taken from an archive."""
_CHUNK = 64 * 1024
_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f-\x9f<>:"|?*\\]')
_DEVICE = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", re.IGNORECASE)


class ArchiveError(Exception):
    """An archive cannot be unpacked; the message says why."""


def _part_problem(part: str) -> str | None:
    """Why a name in a path cannot be used on every system, or ``None``.

    :param part: One folder or file name.
    """
    if part in ("", ".", ".."):
        return "a path that leaves its folder"
    if _FORBIDDEN.search(part) or part != part.rstrip(". "):
        return "a name that some systems cannot hold"
    if _DEVICE.fullmatch(part):
        return "a name that Windows reserves"
    return None


def _name_problem(name: str) -> str | None:
    """Why an archive's name for a file cannot be used, or ``None``.

    :param name: The path inside the archive.
    """
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return "an absolute path"
    for part in name.rstrip("/").split("/"):
        if problem := _part_problem(part):
            return problem
    return None


def _kind_problem(info: zipfile.ZipInfo) -> str | None:
    """Why a member is not a plain file or folder, or ``None``.

    :param info: The member.
    """
    if info.flag_bits & 0x1:
        return "is encrypted"
    # Archives made on some systems say nothing of the type: those are files.
    kind = stat.S_IFMT(info.external_attr >> 16)
    if kind and kind not in (stat.S_IFREG, stat.S_IFDIR):
        return "is a link or another special file"
    return None


def extract(
    archive: Path,
    destination: Path,
    *,
    subdir: str = "",
    max_files: int = MAX_FILES,
    max_bytes: int = MAX_BYTES,
) -> int:
    """Unpack a GitHub archive's files; return how many.

    The archive's one top folder (``repo-commit/``) is dropped. If ``subdir``
    is given only the files under it are taken, as if it were the top.
    ``destination`` must be a folder made for this, with nothing in it.

    :param archive: The zip file.
    :param destination: The folder to unpack into.
    :param subdir: A folder of the archive to take, or ``""`` for all.
    :param max_files: Most files to take.
    :param max_bytes: Most bytes to take, together.
    """
    try:
        with zipfile.ZipFile(archive) as zipped:
            return _extract(
                zipped,
                destination,
                subdir=subdir,
                max_files=max_files,
                max_bytes=max_bytes,
            )
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, RuntimeError) as error:
        raise ArchiveError(f"the archive is not a usable zip file: {error}") from error
    except OSError as error:
        raise ArchiveError(f"cannot unpack the archive: {error}") from error


def _members(
    zipped: zipfile.ZipFile, subdir: str, max_files: int, max_bytes: int
) -> list[tuple[zipfile.ZipInfo, str]]:
    """The files to take, with the paths to take them to.

    :param zipped: The open archive.
    :param subdir: A folder of the archive, or ``""``.
    :param max_files: Most files.
    :param max_bytes: Most bytes.
    """
    wanted: list[tuple[zipfile.ZipInfo, str]] = []
    tops: set[str] = set()
    seen: set[str] = set()
    total = 0
    for info in zipped.infolist():
        if problem := _name_problem(info.filename):
            raise ArchiveError(f"{info.filename[:60]!r} is {problem}")
        if problem := _kind_problem(info):
            raise ArchiveError(f"{info.filename[:60]!r} {problem}")
        top, _, inside = info.filename.partition("/")
        tops.add(top)
        if len(tops) > 1:
            raise ArchiveError("the archive does not have one folder to unpack")
        if info.is_dir():
            continue
        if not inside:
            raise ArchiveError("the archive has a file outside its one folder")
        under = f"{subdir}/" if subdir else ""
        if not inside.startswith(under):
            continue
        path = inside[len(under) :]
        if path.casefold() in seen:
            raise ArchiveError(f"{path[:60]!r} is in the archive twice")
        seen.add(path.casefold())
        total += info.file_size
        if len(wanted) >= max_files:
            raise ArchiveError(f"the archive has more than {max_files:,} files")
        if total > max_bytes:
            raise ArchiveError(f"the archive holds more than {max_bytes:,} bytes")
        wanted.append((info, path))
    if not wanted:
        raise ArchiveError(
            f"the archive has no folder {subdir}" if subdir else "the archive is empty"
        )
    return wanted


def _extract(
    zipped: zipfile.ZipFile,
    destination: Path,
    *,
    subdir: str,
    max_files: int,
    max_bytes: int,
) -> int:
    """Unpack an open archive.

    :param zipped: The archive.
    :param destination: The folder to unpack into.
    :param subdir: A folder of the archive, or ``""``.
    :param max_files: Most files.
    :param max_bytes: Most bytes.
    """
    wanted = _members(zipped, subdir, max_files, max_bytes)
    root = destination.resolve()
    for info, path in wanted:
        target = (root / path).resolve()
        if root not in target.parents:
            raise ArchiveError(f"{path[:60]!r} would leave the folder")
        target.parent.mkdir(parents=True, exist_ok=True)
        # zipfile reads no more than the size a member declares, and those
        # sizes were added up and checked against the limit already.
        with zipped.open(info) as source, target.open("xb") as output:
            shutil.copyfileobj(source, output, _CHUNK)
    return len(wanted)
