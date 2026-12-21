"""Finding, installing and updating applications from the catalogue."""

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dasha import archive, catalogue, catalogues, install, net, receipts, registry
from dasha.catalogue import Catalogue, CatalogueEntry
from dasha.catalogues import Location
from dasha.printing import ask_yes, printable, say
from dasha.receipts import Receipt
from dasha.registry import AppEntry

COMMANDS = ("search-apps", "get-app", "update-apps")
"""The subcommands that this module runs (``dasha get-app ...``)."""

MAX_SCRIPT_SIZE = 1024 * 1024
"""Largest script a ``file`` source may be, in bytes."""
_PROBLEMS_SHOWN = 5


class StoreError(Exception):
    """Installing stops here; the message says why."""


def github_archive_url(source: catalogue.Source) -> str:
    """Where GitHub has the files of a commit, as a zip.

    :param source: A ``github`` source.
    """
    return f"https://github.com/{source.repo}/archive/{source.commit}.zip"


def update_available(receipt: Receipt, entry: CatalogueEntry) -> bool:
    """Whether the catalogue has something other than what was installed.

    :param receipt: What was installed.
    :param entry: What the catalogue has now.
    """
    return receipt.version != entry.version or receipt.source != entry.source


# Installing


def _suits(entry: CatalogueEntry, version: tuple[int, ...] | str) -> bool:
    """Whether a Python's version will do for an application.

    :param entry: The application.
    :param version: The version, or why there is none.
    """
    if isinstance(version, str):
        return False
    return catalogue.python_problem(entry.compatibility, version) is None


class PythonCheck:
    """Which Python an application runs on, and whether it will do.

    An application that has a virtual environment runs on that environment's
    Python: the one it was made with, or, for a new one, the one that would
    make it (``--python``, or the Python that runs Dasha, or else the newest
    one installed that will do). Any other runs on the Python that runs Dasha.
    Each Python is asked its version once.

    :param python: The ``--python`` given, if any.
    """

    def __init__(self, python: str | None = None) -> None:
        self.python = python
        self._base: list[str] | str | None = None
        self._seen: dict[str, tuple[int, ...] | str] = {}
        self._others: list[tuple[tuple[int, ...], list[str]]] | None = None

    def _probe(self, key: str, command: list[str] | str) -> tuple[int, ...] | str:
        """A Python's version, or why there is none.

        :param key: What to remember it by.
        :param command: The Python command, or what was wrong with finding one.
        """
        if key not in self._seen:
            if isinstance(command, str):
                self._seen[key] = command
            elif (found := install.python_version(command)) is not None:
                self._seen[key] = found
            else:
                self._seen[key] = f"cannot tell which Python {command[0]} is"
        return self._seen[key]

    def _base_command(self) -> list[str] | str:
        """The Python that new environments are made with, or why none."""
        if self._base is None:
            self._base = install.base_python(self.python)
        return self._base

    def _installed(self) -> list[tuple[tuple[int, ...], list[str]]]:
        """The other Pythons that environments can be made with, newest first."""
        if self._others is None:
            found = [
                (version, command)
                for command in install.installed_pythons()
                if (version := install.python_version(command)) is not None
                and version >= install.MINIMUM_PYTHON
            ]
            self._others = sorted(found, key=lambda item: item[0], reverse=True)
        return self._others

    def prepare(self) -> None:
        """Ask the Pythons that environments are made with, which takes a moment."""
        self._probe("new", self._base_command())
        if self.python is None:
            self._installed()

    def choose(
        self, entry: CatalogueEntry
    ) -> tuple[list[str] | str, tuple[int, ...] | str]:
        """The Python to make a new environment with, and its version.

        :param entry: The application.
        :returns: The command and its version; each is why there is none, if so.
        """
        command = self._base_command()
        version = self._probe("new", command)
        if self.python is None and not _suits(entry, version):
            for found, other in self._installed():
                if _suits(entry, found):
                    return other, found
        return command, version

    def _existing(self, entry: CatalogueEntry) -> Path | None:
        """The Python of the environment an application already has, if any.

        :param entry: The application.
        """
        interpreter = registry.venv_python(registry.VENV_FOLDER / entry.id)
        previous = receipts.read_receipt(entry.id) if interpreter.exists() else None
        return interpreter if previous is not None and previous.venv else None

    def version(self, entry: CatalogueEntry) -> tuple[int, ...] | str | None:
        """The version of Python that an application runs on.

        :param entry: The application.
        :returns: The version; why there is none; or ``None`` if it runs on
            the Python that runs Dasha.
        """
        if not entry.needs_venv:
            return None
        if (interpreter := self._existing(entry)) is not None:
            return self._probe(f"venv:{entry.id}", [str(interpreter)])
        return self.choose(entry)[1]

    def note(self, entry: CatalogueEntry) -> list[str]:
        """What to say if a Python other than the usual one is to be used.

        :param entry: The application.
        """
        if not entry.needs_venv or self._existing(entry) is not None:
            return []
        command, version = self.choose(entry)
        if command == self._base_command() or isinstance(version, str):
            return []
        number = ".".join(map(str, version))
        return [
            f"Its environment is made with Python {number}: {printable(command[0])}"
        ]

    def problem(self, entry: CatalogueEntry) -> str | None:
        """Why an application cannot be used here, or ``None``.

        :param entry: The application.
        """
        found = self.version(entry)
        if isinstance(found, str):
            return found
        if found is None:
            return catalogue.incompatibility(entry)
        return catalogue.incompatibility(entry, python_version=found)


def _fetch(
    entry: CatalogueEntry, staging: Path, progress: Callable[[str], None]
) -> Path:
    """Get the application's files into a staging folder.

    :param entry: The application.
    :param staging: A new, empty folder.
    :param progress: Where to say what is happening.
    """
    source = entry.source
    files = staging / "files"
    files.mkdir()
    if source.kind == "file":
        progress(f"Downloading {source.url} ...")
        net.download(
            source.url,
            files / entry.run.script,
            sha256=source.sha256,
            limit=MAX_SCRIPT_SIZE,
        )
    elif source.kind == "github":
        progress(f"Downloading {source.repo} at {source.commit[:12]} ...")
        zipped = staging / "source.zip"
        net.download(
            github_archive_url(source), zipped, sha256=None, limit=archive.MAX_BYTES
        )
        count = archive.extract(zipped, files, subdir=source.subdir)
        progress(f"Unpacked {count} files.")
        zipped.unlink()
    if entry.run.script and not (files / entry.run.script).is_file():
        raise StoreError(f"it has no {entry.run.script} to run")
    return files


def _requirements(entry: CatalogueEntry, files: Path) -> list[str]:
    """What pip is to install.

    :param entry: The application.
    :param files: Where its files are, if it has any.
    """
    wanted = list(entry.requirements)
    if entry.source.kind == "pypi":
        wanted.insert(0, f"{entry.source.package}=={entry.version}")
    elif entry.run.module:
        wanted.insert(0, str(files))
    return wanted


def _last_lines(text: str, count: int = 3) -> str:
    """The end of a program's output, made safe to show.

    :param text: The output.
    :param count: How many lines.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return printable(" / ".join(line[:100] for line in lines[-count:]))


def _pip(
    python: Path,
    requirements: list[str],
    progress: Callable[[str], None],
    quiet: bool,
) -> None:
    """Install packages with pip.

    :param python: The environment's Python.
    :param requirements: What to install.
    :param progress: Where to say what is happening.
    :param quiet: Whether to keep pip's output off the screen.
    """
    if not requirements:
        return
    progress("Installing with pip: " + " ".join(requirements) + " ...")
    options: dict[str, Any] = (
        {"capture_output": True, "text": True, "errors": "replace"} if quiet else {}
    )
    try:
        done = subprocess.run(
            [str(python), "-m", "pip", "install", "--disable-pip-version-check"]
            + requirements,
            check=False,
            env=install.safe_environment(),
            stdin=subprocess.DEVNULL if quiet else None,
            **options,
        )
    except OSError as error:
        raise StoreError(f"cannot run pip: {error}") from error
    if done.returncode != 0:
        why = _last_lines(f"{done.stdout or ''}\n{done.stderr or ''}") if quiet else ""
        raise StoreError(
            "pip could not install everything" + (f": {why}" if why else "")
        )


def _environment(
    entry: CatalogueEntry,
    *,
    previous: Receipt | None,
    pythons: PythonCheck,
    quiet: bool,
) -> tuple[Path | None, bool]:
    """The virtual environment to install into, and whether it is new.

    :param entry: The application.
    :param previous: What an earlier install left, if anything.
    :param pythons: Which Python to make it with.
    :param quiet: Whether to keep the output off the screen.
    """
    if not entry.needs_venv:
        return None, False
    path = registry.VENV_FOLDER / entry.id
    if previous is not None and previous.venv and registry.venv_python(path).exists():
        return path, False
    if path.exists():
        raise StoreError(f"{path} is in the way: delete it first")
    maker = pythons.choose(entry)[0]
    if isinstance(maker, str):
        raise StoreError(maker)
    if problem := install.make_venv(path, with_pip=True, python=maker, quiet=quiet):
        shutil.rmtree(path, ignore_errors=True)
        raise StoreError(problem)
    return path, True


def _keeping_edits(
    app: AppEntry, previous: Receipt | None
) -> tuple[AppEntry, tuple[str, ...]]:
    """What the user changed once installed, kept over what the catalogue says.

    :param app: The entry that the catalogue gives.
    :param previous: What an earlier install left, if anything.
    :returns: The entry, and which of its settings are the user's.
    """
    if previous is None or not previous.edited:
        return app, ()
    try:
        current = registry.read_manifest(registry.MANIFEST_FOLDER / f"{app.id}.toml")
    except registry.ManifestError:
        return app, ()
    kept = {
        key: getattr(current, key)
        for key in previous.edited
        # An environment of the catalogue's own is not one the user may replace.
        if key != "venv" or app.venv is None
    }
    return replace(app, **kept), tuple(kept)


def _commit(
    entry: CatalogueEntry,
    *,
    files: Path,
    venv: Path | None,
    catalogue_url: str,
    staging: Path,
    previous: Receipt | None,
) -> Receipt:
    """Put what was built in place, and record it.

    :param entry: The application.
    :param files: The staging folder of its files.
    :param venv: Its virtual environment, if any.
    :param catalogue_url: The index it came from.
    :param staging: The staging folder, for the files that it replaces.
    :param previous: What an earlier install left, if anything.
    """
    final = receipts.files_path(entry.id)
    target = entry.target
    if entry.keeps_files:
        target = str(final / entry.run.script) + (
            f":{entry.run.class_name}" if entry.run.class_name else ""
        )
    app = AppEntry(
        id=entry.id,
        name=entry.name,
        target=target,
        venv=str(venv) if venv is not None else None,
        single_instance=entry.single_instance,
        group=entry.group,
    )
    app, edited = _keeping_edits(app, previous)
    old: Path | None = None
    try:
        if entry.keeps_files:
            if final.exists():
                old = staging / "old"
                final.rename(old)
            files.rename(final)
        registry.write_manifest(app, registry.MANIFEST_FOLDER)
        receipt = Receipt(
            id=entry.id,
            version=entry.version,
            catalogue=catalogue_url,
            source=entry.source,
            installed=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            venv=venv is not None,
            files=entry.keeps_files,
            edited=edited,
        )
        receipts.write_receipt(receipt)
    except BaseException:
        if entry.keeps_files:
            shutil.rmtree(final, ignore_errors=True)
            if old is not None:
                old.rename(final)
        raise
    if not entry.keeps_files:
        shutil.rmtree(final, ignore_errors=True)
    return receipt


def install_entry(
    entry: CatalogueEntry,
    *,
    catalogue_url: str,
    python: str | None = None,
    force: bool = False,
    progress: Callable[[str], None] = say,
    quiet: bool = False,
) -> Receipt:
    """Install, or update, an application from the catalogue.

    Nothing is left behind if it fails, except that a failed update may leave
    packages half-updated in the virtual environment it already had.

    :param entry: The application.
    :param catalogue_url: The index it came from.
    :param python: The Python to make a virtual environment with, or ``None``.
    :param force: Whether to replace an application that is not from a catalogue.
    :param progress: Where to say what is happening.
    :param quiet: Whether to keep what the programs it runs print off the
        screen, and keep them from reading the keyboard, as when the desktop
        has the screen.
    """
    pythons = PythonCheck(python)
    if problem := pythons.problem(entry):
        raise StoreError(f"{entry.name} cannot be installed: {problem}")
    previous = receipts.read_receipt(entry.id)
    manifest = registry.MANIFEST_FOLDER / f"{entry.id}.toml"
    if manifest.exists() and previous is None and not force:
        raise StoreError(
            f'"{entry.id}" is installed already, but not from a catalogue '
            "(--force replaces it)"
        )
    try:
        receipts.FILES_FOLDER.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=receipts.FILES_FOLDER))
    except OSError as error:
        raise StoreError(
            f"cannot make a folder in {receipts.FILES_FOLDER}: {error}"
        ) from error
    venv: Path | None = None
    made = False
    done = False
    try:
        files = _fetch(entry, staging, progress)
        venv, made = _environment(
            entry, previous=previous, pythons=pythons, quiet=quiet
        )
        if venv is not None:
            interpreter = registry.venv_python(venv)
            _pip(interpreter, _requirements(entry, files), progress, quiet)
            module = entry.run.module
            if module and not install.module_found(module, interpreter):
                raise StoreError(f"{module} cannot be imported once it is installed")
        receipt = _commit(
            entry,
            files=files,
            venv=venv,
            catalogue_url=catalogue_url,
            staging=staging,
            previous=previous,
        )
        done = True
        return receipt
    except (net.NetError, archive.ArchiveError, OSError) as error:
        raise StoreError(str(error)) from error
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if made and not done and venv is not None:
            shutil.rmtree(venv, ignore_errors=True)


# The commands


def _fail(message: str) -> int:
    say(f"dasha: {message}", file=sys.stderr)
    return 1


@dataclass(frozen=True)
class Offer:
    """An application, and the catalogue that offers it."""

    entry: CatalogueEntry
    """The application."""
    name: str
    """The catalogue's name."""
    url: str
    """The catalogue's index."""


def locations_for(selection: str | None) -> tuple[list[Location], list[str]]:
    """The catalogues to look in.

    :param selection: A catalogue's name or address (an address need not be
        one that was added), or ``None`` for all that were added.
    """
    known, problems = catalogues.all_locations()
    if selection is None:
        return known, problems
    if (chosen := catalogues.find(known, selection)) is not None:
        return [chosen], problems
    if "://" in selection and catalogues.url_problem(selection) is None:
        return [Location(name="given", url=selection)], problems
    if "://" in selection:
        raise StoreError(f"{catalogues.url_problem(selection)}")
    raise StoreError(
        f'no catalogue "{selection[:40]}" (dasha list-catalogues lists them)'
    )


def load_catalogue(location: Location, *, several: bool) -> Catalogue:
    """One catalogue, with what is wrong with it said.

    :param location: Which.
    :param several: Whether other catalogues are used too, so each is named.
    """
    prefix = f"{location.name}: " if several else ""
    try:
        found = catalogue.load(location.url, folder=catalogue.CACHE_FOLDER)
    except catalogue.CatalogueError as error:
        raise StoreError(f"{prefix}{error}") from error
    if found.notice:
        say(f"dasha: {prefix}{found.notice}", file=sys.stderr)
    for problem in found.problems[:_PROBLEMS_SHOWN]:
        say(f"dasha: catalogue: {prefix}{problem}", file=sys.stderr)
    if len(found.problems) > _PROBLEMS_SHOWN:
        more = len(found.problems) - _PROBLEMS_SHOWN
        say(f"dasha: catalogue: {prefix}and {more} more problems", file=sys.stderr)
    return found


def _load_many(selection: str | None) -> tuple[list[Offer], dict[str, Catalogue], bool]:
    """The applications on offer, the catalogues got, and whether there are several.

    One that cannot be fetched is said, and the rest are used; it is an error
    only if none can.

    :param selection: A catalogue's name or address, or ``None`` for all.
    """
    locations, problems = locations_for(selection)
    for problem in problems:
        say(f"dasha: {problem}", file=sys.stderr)
    several = len(locations) > 1
    loaded: dict[str, Catalogue] = {}
    offers: list[Offer] = []
    failures: list[str] = []
    for location in locations:
        try:
            found = load_catalogue(location, several=several)
        except StoreError as error:
            failures.append(str(error))
            continue
        loaded[location.url] = found
        offers += [Offer(entry, location.name, location.url) for entry in found.entries]
    if not loaded:
        raise StoreError("; ".join(failures))
    for failure in failures:
        say(f"dasha: {failure}", file=sys.stderr)
    return offers, loaded, several


def confirm(question: str) -> bool:
    """Ask a yes or no question.

    :param question: What to ask.
    """
    answer = ask_yes(question)
    if answer is None:
        raise StoreError("not asking, as there is no terminal: --yes goes ahead")
    return answer


def _origin(entry: CatalogueEntry) -> str:
    """Where an application's code is from, in words.

    :param entry: The application.
    """
    source = entry.source
    if source.kind == "pypi":
        return f"the PyPI package {source.package} {entry.version}"
    if source.kind == "github":
        where = f", the folder {source.subdir}" if source.subdir else ""
        return f"GitHub {source.repo}, commit {source.commit[:12]}{where}"
    return source.url


def describe(entry: CatalogueEntry, *, catalogue_name: str = "") -> list[str]:
    """What to tell someone before installing an application.

    :param entry: The application.
    :param catalogue_name: The catalogue it is in, if it is not the main one.
    """
    by = f" by {entry.author}" if entry.author else ""
    licence = f" ({entry.license})" if entry.license else ""
    lines = [f"{entry.name} {entry.version}{by}{licence}", entry.summary]
    if entry.homepage:
        lines.append(f"Home page: {entry.homepage}")
    if catalogue_name and catalogue_name != catalogues.MAIN_NAME:
        lines.append(f"In the catalogue: {catalogue_name}")
    lines.append(f"Code from: {_origin(entry)}")
    if entry.needs_venv:
        packages = f": {', '.join(entry.requirements)}" if entry.requirements else ""
        lines.append(f"It gets a virtual environment of its own{packages}")
    lines.append(
        "Installing runs this application's code, and pip may run the build "
        "code of its packages."
    )
    return lines


def _add_catalogue(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--catalogue",
        metavar="NAME",
        help="only this catalogue, by name or address (by default, all; "
        "dasha list-catalogues lists them)",
    )


def search(argv: Sequence[str]) -> int:
    """``dasha search-apps``.

    :param argv: Command-line arguments.
    """
    parser = argparse.ArgumentParser(
        prog="dasha search-apps",
        description="Find applications in the catalogues (all, if no words are given).",
    )
    parser.add_argument("words", nargs="*", metavar="WORD", help="words to find")
    _add_catalogue(parser)
    args = parser.parse_args(argv)
    try:
        offers, _, several = _load_many(args.catalogue)
    except StoreError as error:
        return _fail(str(error))
    by_entry = {id(offer.entry): offer for offer in offers}
    matches = catalogue.search([offer.entry for offer in offers], " ".join(args.words))
    if not matches:
        say("No applications found.")
        return 0
    installed = receipts.read_receipts()
    pythons = PythonCheck()
    width = max(len(entry.id) for entry in matches) + 2
    for entry in matches:
        offer = by_entry[id(entry)]
        note = ""
        if (receipt := installed.get(entry.id)) is not None:
            note = (
                f"  [installed {receipt.version}]"
                if not update_available(receipt, entry)
                else f"  [installed {receipt.version}; update available]"
            )
        if problem := pythons.problem(entry):
            note += f"  [{problem}]"
        if several:
            note += f"  [in {offer.name}]"
        say(
            f"{entry.id:<{width}}{entry.version:<10}{entry.name}: {entry.summary}{note}"
        )
    return 0


def _one_offer(offers: list[Offer], app_id: str) -> Offer:
    """The one catalogue's application with an id.

    :param offers: All that are on offer.
    :param app_id: The id.
    """
    found = [offer for offer in offers if offer.entry.id == app_id]
    if not found:
        raise StoreError(
            f'no application "{app_id[:40]}" in the catalogue '
            "(dasha search-apps finds them)"
        )
    if len(found) > 1:
        names = ", ".join(offer.name for offer in found)
        raise StoreError(
            f'"{app_id[:40]}" is in more than one catalogue ({names}): '
            "--catalogue chooses one"
        )
    return found[0]


def get(argv: Sequence[str]) -> int:
    """``dasha get-app``.

    :param argv: Command-line arguments.
    """
    parser = argparse.ArgumentParser(
        prog="dasha get-app",
        description="Install an application from a catalogue.",
    )
    parser.add_argument("id", help="the application's id (dasha search-apps)")
    _add_catalogue(parser)
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask first")
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an application of the same id that is not from a catalogue",
    )
    parser.add_argument(
        "--python",
        metavar="PATH",
        help="the Python to make its virtual environment with",
    )
    args = parser.parse_args(argv)
    try:
        offers, _, _ = _load_many(args.catalogue)
        offer = _one_offer(offers, args.id)
        entry = offer.entry
        pythons = PythonCheck(args.python)
        if problem := pythons.problem(entry):
            raise StoreError(f"{entry.name} cannot be installed: {problem}")
        previous = receipts.read_receipt(entry.id)
        if (
            previous is not None
            and previous.catalogue == offer.url
            and not update_available(previous, entry)
            and not args.force
        ):
            say(f"{entry.name} {entry.version} is installed already.")
            return 0
        for line in describe(entry, catalogue_name=offer.name) + pythons.note(entry):
            say(line)
        verb = "Update" if previous is not None else "Install"
        if previous is not None and previous.catalogue != offer.url:
            say(f"It replaces {entry.id} {previous.version}, from another catalogue.")
        if not args.yes and not confirm(f"{verb} {entry.name}?"):
            say("Nothing was installed.")
            return 1
        install_entry(
            entry, catalogue_url=offer.url, python=args.python, force=args.force
        )
    except StoreError as error:
        return _fail(str(error))
    say(f"Installed {entry.name} {entry.version} as {entry.id}")
    say(install.how_to_start(entry.id))
    return 0


def _due(
    loaded: dict[str, Catalogue], ids: Sequence[str], pythons: PythonCheck
) -> tuple[list[tuple[Receipt, CatalogueEntry]], list[str]]:
    """The updates there are, and what is to be said about the rest.

    :param loaded: The catalogues that were got, by address.
    :param ids: The applications to look at, or none for all.
    :param pythons: Which Pythons they would run on.
    """
    held = receipts.read_receipts()
    notes: list[str] = []
    for app_id in ids:
        if app_id not in held:
            raise StoreError(f'"{app_id[:40]}" was not installed from a catalogue')
    due: list[tuple[Receipt, CatalogueEntry]] = []
    for app_id, receipt in held.items():
        if ids and app_id not in ids:
            continue
        found = loaded.get(receipt.catalogue)
        if found is None:
            notes.append(f"{app_id}: its catalogue was not looked in")
            continue
        entry = found.get(app_id)
        if not (registry.MANIFEST_FOLDER / f"{app_id}.toml").exists():
            notes.append(f"{app_id}: no longer installed")
        elif entry is None:
            notes.append(f"{app_id}: no longer in the catalogue")
        elif update_available(receipt, entry):
            if problem := pythons.problem(entry):
                notes.append(f"{app_id}: not updated, as {problem}")
            else:
                due.append((receipt, entry))
    return due, notes


def update(argv: Sequence[str]) -> int:
    """``dasha update-apps``.

    :param argv: Command-line arguments.
    """
    parser = argparse.ArgumentParser(
        prog="dasha update-apps",
        description="Update the applications that were installed from a catalogue.",
    )
    parser.add_argument("ids", nargs="*", metavar="ID", help="only these (default all)")
    _add_catalogue(parser)
    parser.add_argument(
        "--check", action="store_true", help="say what could be updated; change nothing"
    )
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask first")
    parser.add_argument(
        "--python", metavar="PATH", help="the Python to make virtual environments with"
    )
    args = parser.parse_args(argv)
    try:
        _, loaded, _ = _load_many(args.catalogue)
        due, notes = _due(loaded, args.ids, PythonCheck(args.python))
        for note in notes:
            say(note)
        if not due:
            say("Everything is up to date.")
            return 0
        for receipt, entry in due:
            say(f"{entry.id}: {receipt.version} -> {entry.version}  ({entry.name})")
        if args.check:
            return 0
        if not args.yes and not confirm(f"Update {len(due)} application(s)?"):
            say("Nothing was updated.")
            return 1
    except StoreError as error:
        return _fail(str(error))
    failed = 0
    for receipt, entry in due:
        try:
            install_entry(entry, catalogue_url=receipt.catalogue, python=args.python)
        except StoreError as error:
            failed += 1
            say(f"dasha: {entry.id}: {error}", file=sys.stderr)
        else:
            say(f"Updated {entry.name} to {entry.version}")
    return 1 if failed else 0


def run(argv: Sequence[str]) -> int:
    """Run a command; return an exit code.

    :param argv: The command and its arguments.
    """
    command, *rest = argv
    if command == "search-apps":
        return search(rest)
    if command == "get-app":
        return get(rest)
    return update(rest)
