"""Records of the applications installed from a catalogue."""

import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from dasha.catalogue import Source
from dasha.config import write_atomically
from dasha.registry import SETTINGS_FOLDER, slug

RECEIPT_FOLDER = SETTINGS_FOLDER / "receipts"
"""Folder of install receipts.

:meta hide-value:
"""
FILES_FOLDER = SETTINGS_FOLDER / "files"
"""Folder of the files of applications installed from a catalogue.

:meta hide-value:
"""
SCHEMA = 1
"""The receipt format."""

EDITABLE = ("name", "group", "single_instance", "venv")
"""The manifest settings that Settings... -> Applications -> Edit can change."""

_SOURCE_FIELDS = ("kind", "package", "repo", "commit", "subdir", "url", "sha256")


@dataclass(frozen=True)
class Receipt:
    """What was installed from a catalogue, for updating and removing it."""

    id: str
    """The application's id."""
    version: str
    """The version installed."""
    catalogue: str
    """The address of the index it came from."""
    source: Source
    """Where its code came from, as it was then."""
    installed: str
    """When, as UTC in ISO 8601."""
    venv: bool = False
    """Whether its virtual environment was made for it."""
    files: bool = False
    """Whether its files are kept in ``FILES_FOLDER``."""
    edited: tuple[str, ...] = ()
    """The settings (of ``EDITABLE``) that the user changed, which an update keeps."""


def receipt_path(app_id: str) -> Path:
    """Where a receipt is kept.

    :param app_id: The application's id.
    """
    return RECEIPT_FOLDER / f"{app_id}.json"


def files_path(app_id: str) -> Path:
    """Where an application's files are kept.

    :param app_id: The application's id.
    """
    return FILES_FOLDER / app_id


def receipt_text(receipt: Receipt) -> str:
    """A receipt file's text.

    :param receipt: The receipt.
    """
    data = asdict(receipt)
    data["source"] = {key: value for key, value in data["source"].items() if value}
    if not data["edited"]:
        del data["edited"]
    return json.dumps({"schema": SCHEMA, **data}, indent=2) + "\n"


def parse_receipt(app_id: str, text: str) -> Receipt | None:
    """A receipt, or ``None`` if the text is not one.

    :param app_id: The application's id, which the file is named for.
    :param text: The file's text.
    """
    try:
        data = json.loads(text)
        source = data["source"]
        if (
            not isinstance(source, dict)
            or data["id"] != app_id
            or data.get("schema") != SCHEMA
        ):
            return None
        fields = {key: str(source.get(key, "")) for key in _SOURCE_FIELDS}
        edited = data.get("edited", [])
        return Receipt(
            id=app_id,
            version=str(data["version"]),
            catalogue=str(data["catalogue"]),
            source=Source(**fields),
            installed=str(data["installed"]),
            venv=data.get("venv") is True,
            files=data.get("files") is True,
            edited=tuple(
                key for key in EDITABLE if isinstance(edited, list) and key in edited
            ),
        )
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


def read_receipt(app_id: str) -> Receipt | None:
    """An application's receipt, or ``None`` if it has none.

    :param app_id: The application's id.
    """
    if app_id != slug(app_id):
        return None
    try:
        text = receipt_path(app_id).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return parse_receipt(app_id, text)


def read_receipts() -> dict[str, Receipt]:
    """All the receipts, by application id."""
    found: dict[str, Receipt] = {}
    if not RECEIPT_FOLDER.is_dir():
        return found
    for path in sorted(RECEIPT_FOLDER.glob("*.json")):
        receipt = read_receipt(path.stem)
        if receipt is not None:
            found[receipt.id] = receipt
    return found


def write_receipt(receipt: Receipt) -> Path:
    """Save a receipt; return its path.

    :param receipt: The receipt.
    """
    RECEIPT_FOLDER.mkdir(parents=True, exist_ok=True)
    path = receipt_path(receipt.id)
    write_atomically(path, receipt_text(receipt), newline="\n")
    return path


def forget(app_id: str) -> list[str]:
    """Delete a receipt and the files kept for it; return what was done.

    :param app_id: The application's id.
    """
    done: list[str] = []
    if app_id != slug(app_id):
        return done
    path = receipt_path(app_id)
    if path.exists():
        path.unlink()
        done.append(f"Deleted the receipt {path}")
    folder = files_path(app_id)
    if folder.is_dir() and not folder.is_symlink():
        shutil.rmtree(folder, ignore_errors=True)
        done.append(f"Deleted {folder}")
    return done
