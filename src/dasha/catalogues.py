"""The list of catalogues that applications are found in."""

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from dasha import catalogue, net
from dasha.catalogue import CatalogueError
from dasha.config import write_atomically
from dasha.printing import ask_yes, counted, say
from dasha.registry import SETTINGS_FOLDER

COMMANDS = ("list-catalogues", "add-catalogue", "remove-catalogue")
"""The subcommands that this module runs (``dasha add-catalogue ...``)."""

CATALOGUES_PATH = SETTINGS_FOLDER / "catalogues.toml"
"""The catalogues added, apart from the main one.

:meta hide-value:
"""
MAIN_NAME = "dasha"
"""The main catalogue's name, which no other can have."""
MAX_CUSTOM = 20
"""Most catalogues that can be added."""
MAX_URL = 300
"""Longest address."""

_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_MAX_NAME = 24
TRUST = (
    "Applications in a catalogue are chosen by whoever runs it, and an "
    "application runs its own code on this computer. Add only catalogues "
    "of people you trust. Each application is still shown to you before it "
    "is installed."
)
"""What to say before a catalogue is added."""


class CataloguesError(ValueError):
    """The list cannot be used, or changed so; the message says why."""


@dataclass(frozen=True)
class Location:
    """A catalogue that can be used."""

    name: str
    """What it is called, to choose it by."""
    url: str
    """Where its index is."""

    @property
    def is_main(self) -> bool:
        """Whether it is the catalogue that comes with Dasha Framework."""
        return self.name == MAIN_NAME


MAIN = Location(name=MAIN_NAME, url=catalogue.DEFAULT_URL)
"""The main catalogue."""


def clean_name(text: str) -> str:
    """A name as it would be kept: lower case, with hyphens.

    :param text: What was typed.
    """
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:_MAX_NAME].strip("-")


def name_problem(name: str) -> str | None:
    """Why a name cannot be used, or ``None``.

    :param name: The name, as kept.
    """
    if not name or not _NAME.fullmatch(name) or len(name) > _MAX_NAME:
        return "a name is lower-case letters and digits with hyphens, up to 24"
    if name == MAIN_NAME:
        return f'"{MAIN_NAME}" is the name of the main catalogue'
    return None


def url_problem(url: str) -> str | None:
    """Why an address cannot be a catalogue's, or ``None``.

    :param url: The address.
    """
    if len(url) > MAX_URL:
        return f"an address is at most {MAX_URL} characters"
    if any(ord(char) < 33 or ord(char) == 127 for char in url):
        return "an address has no spaces or control characters"
    return net.url_problem(url, allow_loopback=True)


def _path(path: Path | None) -> Path:
    return CATALOGUES_PATH if path is None else path


def read_custom(path: Path | None = None) -> tuple[list[Location], list[str]]:
    """The catalogues added, and problems with entries left out.

    :param path: The file, or ``None`` for ``CATALOGUES_PATH``.
    """
    file = _path(path)
    if not file.exists():
        return [], []
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        return [], [f"{file.name}: {error}"]
    items = data.get("catalogue", [])
    if not isinstance(items, list):
        return [], [f'{file.name}: "catalogue" must be a list of tables']
    found: list[Location] = []
    problems: list[str] = []
    for number, item in enumerate(items[:MAX_CUSTOM], start=1):
        name, url = (
            (item.get("name"), item.get("url"))
            if isinstance(item, dict)
            else (None, None)
        )
        problem = None
        if not isinstance(name, str) or not isinstance(url, str):
            problem = 'give "name" and "url" as text'
        else:
            problem = name_problem(name) or url_problem(url)
            if any(name == one.name or url == one.url for one in found):
                problem = "it is listed twice"
            if url == catalogue.DEFAULT_URL:
                problem = "it is the main catalogue"
        if problem:
            label = (
                name[:24] if isinstance(name, str) and name.isprintable() else number
            )
            problems.append(f"{file.name}: catalogue {label}: {problem}")
        else:
            assert isinstance(name, str) and isinstance(url, str)  # no problem
            found.append(Location(name=name, url=url))
    if len(items) > MAX_CUSTOM:
        problems.append(f"{file.name}: more than {MAX_CUSTOM} catalogues")
    return found, problems


def all_locations(path: Path | None = None) -> tuple[list[Location], list[str]]:
    """Every catalogue to use, the main one first, and problems.

    :param path: The file, or ``None`` for ``CATALOGUES_PATH``.
    """
    custom, problems = read_custom(path)
    return [MAIN, *custom], problems


def _write(locations: Sequence[Location], path: Path | None) -> None:
    """Save the catalogues added.

    :param locations: Them.
    :param path: The file, or ``None`` for ``CATALOGUES_PATH``.
    """
    file = _path(path)
    blocks = [
        f"[[catalogue]]\nname = {json.dumps(one.name)}\nurl = {json.dumps(one.url)}\n"
        for one in locations
    ]
    file.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(file, "\n".join(blocks), newline="\n")


def add(name: str, url: str, path: Path | None = None) -> Location:
    """Add a catalogue.

    :param name: What to call it (as kept: see ``clean_name``).
    :param url: Where its index is.
    :param path: The file, or ``None`` for ``CATALOGUES_PATH``.
    """
    if problem := name_problem(name) or url_problem(url):
        raise CataloguesError(problem)
    custom, _ = read_custom(path)
    if len(custom) >= MAX_CUSTOM:
        raise CataloguesError(f"there are {MAX_CUSTOM} catalogues already")
    for one in [MAIN, *custom]:
        if one.name == name:
            raise CataloguesError(f'a catalogue is called "{name}" already')
        if one.url == url:
            raise CataloguesError(f'that address is the catalogue "{one.name}"')
    location = Location(name=name, url=url)
    _write([*custom, location], path)
    return location


def find(locations: Sequence[Location], key: str) -> Location | None:
    """A catalogue by its name or its address.

    :param locations: Those to look in.
    :param key: The name or the address.
    """
    return next((one for one in locations if key in (one.name, one.url)), None)


def remove(key: str, path: Path | None = None) -> Location:
    """Stop using a catalogue that was added.

    :param key: Its name or address.
    :param path: The file, or ``None`` for ``CATALOGUES_PATH``.
    """
    custom, _ = read_custom(path)
    if key in (MAIN.name, MAIN.url):
        raise CataloguesError("the main catalogue cannot be removed")
    gone = find(custom, key)
    if gone is None:
        raise CataloguesError(f'no catalogue "{key[:40]}"')
    _write([one for one in custom if one is not gone], path)
    return gone


# The commands


def _fail(message: str) -> int:
    say(f"dasha: {message}", file=sys.stderr)
    return 1


def list_catalogues(argv: Sequence[str]) -> int:
    """``dasha list-catalogues``.

    :param argv: Command-line arguments.
    """
    parser = argparse.ArgumentParser(
        prog="dasha list-catalogues",
        description="List the catalogues that applications are found in.",
    )
    parser.parse_args(argv)
    locations, problems = all_locations()
    width = max(len(one.name) for one in locations) + 2
    for one in locations:
        say(f"{one.name:<{width}}{one.url}")
    for problem in problems:
        say(f"dasha: {problem}", file=sys.stderr)
    return 0


def _confirm(question: str) -> bool:
    """Ask a yes or no question.

    :param question: What to ask.
    """
    answer = ask_yes(question)
    if answer is None:
        raise CataloguesError("not asking, as there is no terminal: --yes goes ahead")
    return answer


def check(url: str) -> int:
    """Fetch a catalogue, to see that it can be used; return its size.

    :param url: Where its index is.
    """
    try:
        found = catalogue.load(url, folder=catalogue.CACHE_FOLDER, max_age=0.0)
    except CatalogueError as error:
        raise CataloguesError(str(error)) from error
    return len(found.entries)


def add_catalogue(argv: Sequence[str]) -> int:
    """``dasha add-catalogue``.

    :param argv: Command-line arguments.
    """
    parser = argparse.ArgumentParser(
        prog="dasha add-catalogue",
        description="Add a catalogue of applications, to find them in as well.",
    )
    parser.add_argument("name", help="what to call it (lower-case letters, digits, -)")
    parser.add_argument("url", help="the address of its index.json")
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask first")
    parser.add_argument(
        "--no-check",
        action="store_true",
        help="add it without fetching it first (to see that it can be used)",
    )
    args = parser.parse_args(argv)
    try:
        name = clean_name(args.name)
        if name != args.name:
            raise CataloguesError(f'the name would be "{name}": give it so')
        if problem := name_problem(name) or url_problem(args.url):
            raise CataloguesError(problem)
        say(TRUST)
        if not args.yes and not _confirm(f"Add the catalogue {name}?"):
            say("Nothing was added.")
            return 1
        if not args.no_check:
            say(f"The catalogue has {counted(check(args.url), 'application')}.")
        add(name, args.url)
    except CataloguesError as error:
        return _fail(str(error))
    say(f"Added the catalogue {name}. dasha search-apps looks in it too.")
    return 0


def remove_catalogue(argv: Sequence[str]) -> int:
    """``dasha remove-catalogue``.

    :param argv: Command-line arguments.
    """
    parser = argparse.ArgumentParser(
        prog="dasha remove-catalogue",
        description="Stop using a catalogue. What was installed from it stays.",
    )
    parser.add_argument("name", help="its name or address (dasha list-catalogues)")
    args = parser.parse_args(argv)
    try:
        gone = remove(args.name)
    except CataloguesError as error:
        return _fail(str(error))
    say(f"Removed the catalogue {gone.name}.")
    return 0


def run(argv: Sequence[str]) -> int:
    """Run a command; return an exit code.

    :param argv: The command and its arguments.
    """
    command, *rest = argv
    if command == "list-catalogues":
        return list_catalogues(rest)
    if command == "add-catalogue":
        return add_catalogue(rest)
    return remove_catalogue(rest)
