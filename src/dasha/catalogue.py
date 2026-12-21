"""The catalogue of applications that can be installed."""

import hashlib
import json
import platform
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import dasha
from dasha import net
from dasha.registry import SETTINGS_FOLDER

SCHEMA = 1
"""The newest index format that this version reads."""
DEFAULT_URL = "https://dashasierra.github.io/dasha-apps/index.json"
"""Where the main catalogue's index is.

:meta hide-value:
"""
CACHE_FOLDER = SETTINGS_FOLDER / "cache"
"""Folder of kept catalogue indexes.

:meta hide-value:
"""
MAX_INDEX_SIZE = 4 * 1024 * 1024
"""Largest index read, in bytes."""
MAX_ENTRIES = 5000
"""Most applications read from an index."""
REFRESH_AFTER = 3600.0
"""Seconds a kept index is used without asking the server."""

PLATFORMS = ("windows", "macos", "linux")
"""The platforms an application may name."""
SOURCE_KINDS = ("pypi", "github", "file")
"""Where an application's code comes from."""

# Line separators, and the characters that hide or reorder text.
_HIDDEN = frozenset(
    chr(code)
    for code in (0x200B, 0x200E, 0x200F, 0x2028, 0x2029, 0xFEFF)
    + tuple(range(0x202A, 0x202F))
    + tuple(range(0x2066, 0x206A))
)
_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_TAG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
_PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_REQUIREMENT = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9._,-]+\])?==[A-Za-z0-9][A-Za-z0-9.!+_-]*"
)
_REPOSITORY = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_PATH = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
_DOTTED = re.compile(r"[0-9]+(\.[0-9]+)*")


class CatalogueError(ValueError):
    """An unusable catalogue or entry; the message says why."""


@dataclass(frozen=True)
class Source:
    """Where an application's code comes from.

    ``pypi`` installs ``package`` at the entry's version. ``github`` takes the
    files of one ``commit`` of ``repo``, from ``subdir`` if given. ``file``
    downloads a single script from ``url``, checked against ``sha256``.
    """

    kind: str
    """One of ``SOURCE_KINDS``."""
    package: str = ""
    """The PyPI package (``pypi``)."""
    repo: str = ""
    """The GitHub repository, as ``owner/name`` (``github``)."""
    commit: str = ""
    """The full commit hash (``github``)."""
    subdir: str = ""
    """A folder of the repository (``github``), or ``""``."""
    url: str = ""
    """Where the script is (``file``)."""
    sha256: str = ""
    """The script's SHA-256, in hex (``file``)."""


@dataclass(frozen=True)
class Run:
    """What to run once installed."""

    module: str = ""
    """A module (with ``class_name``), or ``""``."""
    script: str = ""
    """A script, relative to the installed files, or ``""``."""
    class_name: str = ""
    """The application class (needed with ``module``)."""


@dataclass(frozen=True)
class Compatibility:
    """What an application needs to run."""

    min_dasha: str = ""
    """Oldest Dasha Framework version, or ``""``."""
    min_python: str = ""
    """Oldest Python version, or ``""``."""
    max_python: str = ""
    """Newest Python version, or ``""``."""
    platforms: tuple[str, ...] = PLATFORMS
    """The platforms it runs on."""


@dataclass(frozen=True)
class CatalogueEntry:  # pylint: disable=too-many-instance-attributes
    """An application in the catalogue."""

    id: str
    """The id that ``dasha ID`` starts it by."""
    name: str
    """The name in the Applications menu."""
    summary: str
    """One line about it."""
    version: str
    """The version this entry installs."""
    source: Source
    """Where its code comes from."""
    run: Run
    """What to run."""
    description: str = ""
    """A longer text, in Markdown."""
    author: str = ""
    """Who made it."""
    homepage: str = ""
    """Its web page, if any."""
    license: str = ""
    """Its licence, as an SPDX identifier or name."""
    tags: tuple[str, ...] = ()
    """Words to find it by."""
    preview: str = ""
    """A picture of it in text."""
    compatibility: Compatibility = Compatibility()
    """What it needs."""
    requirements: tuple[str, ...] = ()
    """Packages to install in its virtual environment, as ``name==version``."""
    group: str = ""
    """The Applications submenu to list it in."""
    single_instance: bool = False
    """Whether only one copy may run."""

    @property
    def needs_venv(self) -> bool:
        """Whether it is installed in a virtual environment of its own."""
        return (
            self.source.kind == "pypi"
            or bool(self.run.module)
            or bool(self.requirements)
            or bool(self.compatibility.max_python)
        )

    @property
    def keeps_files(self) -> bool:
        """Whether its files are kept, as it is run from a script."""
        return bool(self.run.script)

    @property
    def target(self) -> str:
        """What is run, as an application manifest names it."""
        if self.run.module:
            return f"{self.run.module}:{self.run.class_name}"
        return self.run.script + (
            f":{self.run.class_name}" if self.run.class_name else ""
        )


# Checking one entry


_KEYS = frozenset(
    {
        "id",
        "name",
        "summary",
        "version",
        "source",
        "run",
        "description",
        "author",
        "homepage",
        "license",
        "tags",
        "preview",
        "min_dasha",
        "min_python",
        "max_python",
        "platforms",
        "requirements",
        "group",
        "single_instance",
    }
)
_SOURCE_KEYS = {
    "pypi": {"kind", "package"},
    "github": {"kind", "repo", "commit", "subdir"},
    "file": {"kind", "url", "sha256"},
}
_RUN_KEYS = {"module", "script", "class"}


def _is_plain(text: str, *, multiline: bool = False) -> bool:
    """Whether text holds only characters that are safe to show.

    :param text: The text.
    :param multiline: Whether line breaks are allowed.
    """
    for char in text:
        code = ord(char)
        if char == "\n" and multiline:
            continue
        if code < 32 or 127 <= code <= 159 or char in _HIDDEN:
            return False
    return True


class _Reader:
    """Reads the fields of one entry, noting the first problem."""

    def __init__(self, data: Mapping[str, object]) -> None:
        self.data = data

    def text(
        self,
        key: str,
        *,
        longest: int,
        required: bool = False,
        multiline: bool = False,
        pattern: re.Pattern[str] | None = None,
    ) -> str:
        """A text field.

        :param key: Its name.
        :param longest: Most characters allowed.
        :param required: Whether it must be given.
        :param multiline: Whether line breaks are allowed.
        :param pattern: What all of it must match.
        """
        value = self.data.get(key)
        if value is None:
            if required:
                raise CatalogueError(f'"{key}" is missing')
            return ""
        if not isinstance(value, str):
            raise CatalogueError(f'"{key}" must be text')
        value = value.strip() if not multiline else value.strip("\n ")
        if required and not value:
            raise CatalogueError(f'"{key}" is missing')
        if len(value) > longest:
            raise CatalogueError(f'"{key}" is longer than {longest} characters')
        if not _is_plain(value, multiline=multiline):
            raise CatalogueError(f'"{key}" has control characters')
        if pattern is not None and value and not pattern.fullmatch(value):
            raise CatalogueError(f'"{key}" is not in the form expected')
        return value

    def texts(
        self,
        key: str,
        *,
        most: int,
        longest: int,
        pattern: re.Pattern[str],
    ) -> tuple[str, ...]:
        """A list of texts.

        :param key: Its name.
        :param most: Most items allowed.
        :param longest: Most characters in an item.
        :param pattern: What each must match.
        """
        value = self.data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(i, str) for i in value):
            raise CatalogueError(f'"{key}" must be a list of text')
        if len(value) > most:
            raise CatalogueError(f'"{key}" has more than {most} items')
        for item in value:
            if len(item) > longest or not pattern.fullmatch(item):
                raise CatalogueError(f'"{key}" has an item not in the form expected')
        return tuple(value)

    def table(self, key: str) -> Mapping[str, object]:
        """A table.

        :param key: Its name.
        """
        value = self.data.get(key)
        if not isinstance(value, Mapping) or not all(isinstance(k, str) for k in value):
            raise CatalogueError(f'"{key}" must be a table')
        return value


def _https_problem(key: str, url: str) -> None:
    """Raise if an address is not a plain ``https`` one.

    :param key: The field's name.
    :param url: The address.
    """
    problem = net.url_problem(url)
    if problem is not None or len(url) > 300:
        raise CatalogueError(f'"{key}" must be an https:// address')


def _read_source(reader: _Reader) -> Source:
    """The entry's source.

    :param reader: Its reader.
    """
    data = reader.table("source")
    kind = data.get("kind")
    if kind not in SOURCE_KINDS:
        raise CatalogueError(f'unknown source kind "{str(kind)[:20]}"')
    assert isinstance(kind, str)
    unknown = sorted(set(data) - _SOURCE_KEYS[kind])
    if unknown:
        raise CatalogueError(f'unknown source setting "{unknown[0][:20]}"')
    inner = _Reader(data)
    if kind == "pypi":
        package = inner.text("package", longest=100, required=True, pattern=_PACKAGE)
        return Source(kind=kind, package=package)
    if kind == "github":
        repo = inner.text("repo", longest=100, required=True, pattern=_REPOSITORY)
        commit = inner.text("commit", longest=40, required=True, pattern=_COMMIT)
        subdir = inner.text("subdir", longest=100, pattern=_PATH)
        if subdir and not _relative(subdir):
            raise CatalogueError('"subdir" must be a folder inside the repository')
        return Source(kind=kind, repo=repo, commit=commit, subdir=subdir)
    url = inner.text("url", longest=300, required=True)
    _https_problem("url", url)
    sha256 = inner.text("sha256", longest=64, required=True, pattern=_SHA256)
    return Source(kind=kind, url=url, sha256=sha256)


def _relative(path: str) -> bool:
    """Whether a path stays inside the folder it is relative to.

    :param path: The path, with forward slashes.
    """
    return all(part not in ("", ".", "..") for part in path.split("/"))


def _read_run(reader: _Reader, source: Source) -> Run:
    """What the entry runs.

    :param reader: Its reader.
    :param source: Its source.
    """
    data = reader.table("run")
    unknown = sorted(set(data) - _RUN_KEYS)
    if unknown:
        raise CatalogueError(f'unknown run setting "{unknown[0][:20]}"')
    inner = _Reader(data)
    module = inner.text("module", longest=100)
    script = inner.text("script", longest=100, pattern=_PATH)
    class_name = inner.text("class", longest=100)
    if bool(module) == bool(script):
        raise CatalogueError('"run" needs a "module" or a "script", not both')
    if class_name and not class_name.isidentifier():
        raise CatalogueError('"class" must be a class name')
    if module:
        if not class_name:
            raise CatalogueError('"module" needs a "class"')
        if not all(part.isidentifier() for part in module.split(".")):
            raise CatalogueError('"module" must be a dotted module name')
    if script:
        if not script.endswith(".py") or not _relative(script):
            raise CatalogueError('"script" must be a .py file inside the files')
        if source.kind == "file" and "/" in script:
            raise CatalogueError('"script" must be a file name for a file source')
    if source.kind == "pypi" and not module:
        raise CatalogueError('a pypi source runs a "module"')
    if source.kind == "file" and not script:
        raise CatalogueError('a file source runs a "script"')
    return Run(module=module, script=script, class_name=class_name)


def _read_compatibility(reader: _Reader) -> Compatibility:
    """What the entry needs.

    :param reader: Its reader.
    """
    min_dasha = reader.text("min_dasha", longest=20, pattern=_DOTTED)
    min_python = reader.text("min_python", longest=20, pattern=_DOTTED)
    max_python = reader.text("max_python", longest=20, pattern=_DOTTED)
    if min_python and max_python and _newer(_numbers(min_python), max_python):
        raise CatalogueError('"max_python" is older than "min_python"')
    platforms = reader.data.get("platforms", list(PLATFORMS))
    if (
        not isinstance(platforms, list)
        or not platforms
        or any(item not in PLATFORMS for item in platforms)
    ):
        raise CatalogueError(f'"platforms" must be some of {", ".join(PLATFORMS)}')
    chosen = tuple(name for name in PLATFORMS if name in platforms)
    return Compatibility(
        min_dasha=min_dasha,
        min_python=min_python,
        max_python=max_python,
        platforms=chosen,
    )


def parse_entry(data: object, *, strict: bool = False) -> CatalogueEntry:
    """Check one application's entry.

    :param data: The entry as read from JSON or TOML.
    :param strict: Whether to refuse settings that are not known (for authors).
    """
    if not isinstance(data, Mapping) or not all(isinstance(k, str) for k in data):
        raise CatalogueError("an entry must be a table")
    reader = _Reader(data)
    unknown = sorted(set(data) - _KEYS)
    if strict and unknown:
        raise CatalogueError(f'unknown setting "{unknown[0][:30]}"')
    app_id = reader.text("id", longest=40, required=True, pattern=_ID)
    single = data.get("single_instance", False)
    if not isinstance(single, bool):
        raise CatalogueError('"single_instance" must be true or false')
    source = _read_source(reader)
    homepage = reader.text("homepage", longest=300)
    if homepage:
        _https_problem("homepage", homepage)
    return CatalogueEntry(
        id=app_id,
        name=reader.text("name", longest=60, required=True),
        summary=reader.text("summary", longest=120, required=True),
        version=reader.text("version", longest=32, required=True, pattern=_VERSION),
        source=source,
        run=_read_run(reader, source),
        description=reader.text("description", longest=4000, multiline=True),
        author=reader.text("author", longest=80),
        homepage=homepage,
        license=reader.text("license", longest=60),
        tags=reader.texts("tags", most=8, longest=24, pattern=_TAG),
        preview=reader.text("preview", longest=2000, multiline=True),
        compatibility=_read_compatibility(reader),
        requirements=reader.texts(
            "requirements", most=50, longest=100, pattern=_REQUIREMENT
        ),
        group=reader.text("group", longest=40),
        single_instance=single,
    )


# Checking an index


def parse_index(data: object) -> tuple[list[CatalogueEntry], list[str]]:
    """The applications in an index, and problems with entries left out.

    :param data: The index as read from JSON.
    """
    if not isinstance(data, Mapping):
        raise CatalogueError("the index must be a JSON object")
    schema = data.get("schema")
    if isinstance(schema, bool) or not isinstance(schema, int):
        raise CatalogueError('the index has no "schema" number')
    if schema > SCHEMA:
        raise CatalogueError(
            f"the index is format {schema}, which needs a newer Dasha Framework "
            f"(this one reads up to {SCHEMA})"
        )
    apps = data.get("apps")
    if not isinstance(apps, list):
        raise CatalogueError('the index has no "apps" list')
    if len(apps) > MAX_ENTRIES:
        raise CatalogueError(f"the index has more than {MAX_ENTRIES} applications")
    entries: list[CatalogueEntry] = []
    problems: list[str] = []
    seen: set[str] = set()
    for number, item in enumerate(apps, start=1):
        label = item.get("id") if isinstance(item, Mapping) else None
        label = label[:40] if isinstance(label, str) and _is_plain(label) else None
        try:
            entry = parse_entry(item)
            if entry.id in seen:
                raise CatalogueError(f'"{entry.id}" is listed twice')
        except CatalogueError as error:
            problems.append(f"{label or f'entry {number}'}: {error}")
            continue
        seen.add(entry.id)
        entries.append(entry)
    return entries, problems


def read_index(body: bytes) -> tuple[list[CatalogueEntry], list[str]]:
    """The applications in an index file.

    :param body: The file's bytes.
    """
    if len(body) > MAX_INDEX_SIZE:
        raise CatalogueError(f"the index is larger than {MAX_INDEX_SIZE:,} bytes")
    try:
        data = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise CatalogueError(f"the index is not valid JSON: {error}") from error
    return parse_index(data)


# Using the catalogue


@dataclass(frozen=True)
class Catalogue:
    """A catalogue's applications."""

    url: str
    """Where its index is."""
    entries: tuple[CatalogueEntry, ...]
    """The applications in it."""
    problems: tuple[str, ...] = ()
    """Entries that were left out, and why."""
    notice: str | None = None
    """Why a kept copy is shown instead of the current index, if it is."""

    def get(self, app_id: str) -> CatalogueEntry | None:
        """One application.

        :param app_id: Its id.
        """
        return next((entry for entry in self.entries if entry.id == app_id), None)


def cache_path(url: str, folder: Path = CACHE_FOLDER) -> Path:
    """Where a catalogue's index is kept.

    :param url: The index's address.
    :param folder: The folder of kept indexes.
    """
    return folder / f"catalogue-{hashlib.sha256(url.encode()).hexdigest()[:12]}.json"


def _check(body: bytes) -> None:
    """Raise ``ValueError`` if an index is unusable.

    :param body: The index file's bytes.
    """
    read_index(body)


def load(
    url: str = DEFAULT_URL,
    *,
    folder: Path = CACHE_FOLDER,
    max_age: float = REFRESH_AFTER,
    timeout: float = net.TIMEOUT,
) -> Catalogue:
    """Get a catalogue, from its server or the copy kept of it.

    :param url: The index's address.
    :param folder: The folder of kept indexes.
    :param max_age: Seconds a kept copy is used without asking the server.
    :param timeout: Seconds to wait at each step.
    """
    try:
        got = net.fetch_cached(
            url,
            cache_path(url, folder),
            max_age=max_age,
            check=_check,
            limit=MAX_INDEX_SIZE,
            timeout=timeout,
        )
    except net.NetError as error:
        raise CatalogueError(f"cannot get the catalogue: {error}") from error
    entries, problems = read_index(got.body)
    notice = f"Showing a saved copy: {got.problem}" if got.problem else None
    return Catalogue(
        url=url, entries=tuple(entries), problems=tuple(problems), notice=notice
    )


# Finding and checking applications


def current_platform() -> str:
    """The platform this is, as ``PLATFORMS`` names it."""
    system = platform.system()
    if system == "Windows":
        return "windows"
    return "macos" if system == "Darwin" else "linux"


def _numbers(version: str) -> tuple[int, ...]:
    """A dotted version's numbers.

    :param version: The version, such as ``0.0.2``.
    """
    return tuple(int(part) for part in version.split("."))


def _older(have: tuple[int, ...], need: tuple[int, ...]) -> bool:
    """Whether a version is older than another, ignoring trailing zeros.

    :param have: The version held.
    :param need: The version asked for.
    """
    width = max(len(have), len(need))
    return have + (0,) * (width - len(have)) < need + (0,) * (width - len(need))


def _newer(have: tuple[int, ...], limit: str) -> bool:
    """Whether a version is newer than a limit, as precise as the limit is.

    :param have: The version held.
    :param limit: The newest allowed: ``3.12`` allows every ``3.12.x``.
    """
    newest = _numbers(limit)
    return _older(newest, have[: len(newest)])


def python_problem(needs: Compatibility, version: tuple[int, ...]) -> str | None:
    """Why a version of Python will not do, or ``None``.

    :param needs: What the application needs.
    :param version: The Python's version.
    """
    if needs.min_python and _older(version, _numbers(needs.min_python)):
        return f"it needs Python {needs.min_python} or newer"
    if needs.max_python and _newer(version, needs.max_python):
        return f"it needs Python {needs.max_python} or older"
    return None


def incompatibility(
    entry: CatalogueEntry,
    *,
    dasha_version: str = dasha.__version__,
    python_version: tuple[int, ...] = tuple(sys.version_info[:3]),
    system: str | None = None,
) -> str | None:
    """Why an application cannot be used here, or ``None``.

    :param entry: The application.
    :param dasha_version: This Dasha Framework's version.
    :param python_version: The Python that runs it.
    :param system: The platform, or ``None`` for this one.
    """
    needs = entry.compatibility
    where = system or current_platform()
    if where not in needs.platforms:
        return f"it does not run on {where}"
    if needs.min_dasha and _DOTTED.fullmatch(dasha_version):
        if _older(_numbers(dasha_version), _numbers(needs.min_dasha)):
            return f"it needs Dasha Framework {needs.min_dasha} or newer"
    return python_problem(needs, python_version)


def search(entries: Iterable[CatalogueEntry], query: str) -> list[CatalogueEntry]:
    """The applications that match every word, best first.

    :param entries: The applications.
    :param query: Words to find, in any case; blank finds all.
    """
    words = query.lower().split()
    found: list[tuple[int, str, CatalogueEntry]] = []
    for entry in entries:
        name, summary = entry.name.lower(), entry.summary.lower()
        tags = " ".join(entry.tags)
        text = f"{entry.id} {name} {summary} {tags} {entry.group.lower()}"
        if not all(word in text for word in words):
            continue
        score = 0
        for word in words:
            if word in (entry.id, name):
                score -= 4
            elif name.startswith(word):
                score -= 3
            elif word in name:
                score -= 2
            elif word in entry.tags:
                score -= 1
        found.append((score, name, entry))
    return [entry for _, _, entry in sorted(found, key=lambda item: item[:2])]
