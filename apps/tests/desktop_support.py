"""Helpers for Dasha Desktop's tests: import this before ``dasha_desktop``."""

# pylint: disable=protected-access

import atexit
import copy
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
import zipfile
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from multiprocessing import Pipe
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, cast
from unittest import mock

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
"""Dasha Desktop's folder."""

if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

# pylint: disable=wrong-import-position
from dasha import (
    appstore,
    catalogue,
    catalogues,
    install,
    logs,
    net,
    receipts,
    registry,
)
from dasha.catalogue import Catalogue, CatalogueEntry, Source, parse_entry
from dasha.dialog import Dialog
from dasha.filedialog import FileDialog
from dasha.hosting import AppHost, AppServer
from dasha.manager import PresentationManager
from dasha.processes import DESKTOP_PID_VARIABLE
from dasha.protocol import ADDRESS_VARIABLE, PROTOCOL_VERSION, Message, receive
from dasha.registry import venv_python
from dasha.shell import SUSPENDED_VARIABLE
from dasha.style import NO_COLOUR_TERMINALS
from dasha.widgets import Button, ComboBox

from dasha_desktop.browse import BrowseDialog
from dasha_desktop.manager import DesktopManager
from dasha_desktop.settings import ConfigurationDialog
from dasha_desktop.settings.cataloguelist import CataloguesDialog

# What would change how Dasha Framework behaves in ways no test asks for, taken
# out of the environment.  A test that wants one sets it for itself.
for _name in ("NO_COLOR", ADDRESS_VARIABLE, DESKTOP_PID_VARIABLE, SUSPENDED_VARIABLE):
    os.environ.pop(_name, None)
if os.environ.get("TERM", "").lower() in NO_COLOUR_TERMINALS:
    os.environ["TERM"] = "xterm"

# While the tests run, logs go to a folder of their own, deleted afterwards.
_TEST_LOGS = Path(tempfile.mkdtemp(prefix="desktop-logs-"))
atexit.register(shutil.rmtree, _TEST_LOGS, True)
setattr(logs, "app_log_folder", lambda name: _TEST_LOGS / logs.log_name(name) / "logs")

_STYLE = re.compile(r"\x1b\[[0-9;]*m")

COMMIT = "a" * 40
URL = catalogue.DEFAULT_URL
SCRIPT = b"print('hello')\n"


HOME_SCRIPT = """from dasha.application import Application
from dasha.canvas import Rect
from dasha.window import Window
import helper


class Script(Application):
    name = "Script"

    def start(self) -> None:
        self.open(Window(helper.TITLE, Rect(2, 2, 6, 30)))


if __name__ == "__main__":
    raise SystemExit("not run as __main__")
"""


def pipe() -> tuple[Connection, Connection]:
    """Two connected ends (typed as plain connections on every system)."""
    here, there = Pipe()
    # Needed on Windows only, where Pipe may give PipeConnections.
    return (
        cast(Connection, here),  # type: ignore[redundant-cast,unused-ignore]
        cast(Connection, there),  # type: ignore[redundant-cast,unused-ignore]
    )


def hosted(server: "AppServer", name: str) -> tuple["AppHost", Connection]:
    """A connected application and its pipe end.

    :param server: The application server.
    :param name: Application name.
    """
    host = AppHost(server, "x:Y", name)
    here, there = pipe()
    host.connected(there)
    server.hosts.append(host)
    server.manager.add_application(host.application)
    return host, here


def isolated_home(case: unittest.TestCase) -> Path:
    """Use an empty settings folder for a test; return it.

    :param case: The test.
    """
    # pylint: disable=import-outside-toplevel
    import dasha.__main__
    from dasha import style, theme

    folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    case.addCleanup(folder.cleanup)
    home = Path(folder.name)
    saved = theme.current_theme()
    case.addCleanup(theme.apply_theme, saved)
    case.addCleanup(setattr, style, "DRAWN_DEPTH", style.DRAWN_DEPTH)
    for patch in (
        mock.patch.object(registry, "SETTINGS_PATH", home / "settings.toml"),
        mock.patch.object(registry, "MANIFEST_FOLDER", home / "apps"),
        mock.patch.object(receipts, "RECEIPT_FOLDER", home / "receipts"),
        mock.patch.object(receipts, "FILES_FOLDER", home / "files"),
        mock.patch.object(theme, "DEFAULT_PATH", home / "colours.json"),
        mock.patch.object(theme, "THEMES_FOLDER", home / "themes"),
        mock.patch.object(dasha.__main__, "DEFAULT_PATH", home / "shortcuts.json"),
    ):
        patch.start()
        case.addCleanup(patch.stop)
    return home


def without_styles(output: str) -> str:
    """Terminal output without style changes.

    :param output: The output.
    """
    return _STYLE.sub("", output)


class Home(unittest.TestCase):
    """A test with its own ~/.dasha: apps, receipts, files, venvs and settings."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name, value in (
            ("MANIFEST_FOLDER", self.root / "apps"),
            ("VENV_FOLDER", self.root / "venvs"),
            ("SETTINGS_PATH", self.root / "settings.toml"),
        ):
            patcher = mock.patch.object(registry, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (
            ("RECEIPT_FOLDER", self.root / "receipts"),
            ("FILES_FOLDER", self.root / "files"),
        ):
            patcher = mock.patch.object(receipts, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.script = self.write("scripts/script.py", HOME_SCRIPT)
        self.write("scripts/helper.py", 'TITLE = "From a script"\n')

    def write(self, name: str, text: str) -> Path:
        """Write a file; return its path.

        :param name: Relative file name.
        :param text: Its contents.
        """
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def command(self, *args: str) -> tuple[int, str, str]:
        """Run ``dasha``; return exit code, stdout and stderr.

        :param args: Command-line arguments.
        """
        # pylint: disable-next=import-outside-toplevel
        from dasha.__main__ import main

        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def make_venv(self, name: str = "venv") -> Path:
        """A real virtual environment, without pip.

        :param name: Folder name.
        """
        path = self.root / name
        venv.create(path, with_pip=False)
        return path


WELCOME: Message = {
    "type": "welcome",
    "version": PROTOCOL_VERSION,
    "size": [80, 24],
    "shortcuts": {},
}


def drain(connection: Connection) -> list[Message]:
    """Every message waiting on a connection.

    :param connection: The connection.
    """
    messages = []
    try:
        while connection.poll(0.1):
            messages.append(receive(connection))
    except (EOFError, OSError):
        pass  # the other end has gone
    return messages


def of_type(messages: list[Message], kind: str) -> list[Message]:
    """The messages of one type.

    :param messages: The messages.
    :param kind: Message type.
    """
    return [message for message in messages if message["type"] == kind]


class FakeTerminal:
    """A terminal stand-in with scripted input.

    :param inputs: Reads; ``""`` is a timeout.
    :param sizes: Sizes to report, if any.
    """

    def __init__(
        self, inputs: list[str], sizes: list[tuple[int, int]] | None = None
    ) -> None:
        self.inputs = inputs
        self.output = StringIO()
        self.sizes = sizes if sizes is not None else [(20, 8)]

    def size(self) -> tuple[int, int]:
        """The current size; each read moves on to the next scripted size."""
        return self.sizes[0]

    def write(self, text: str) -> None:
        """Capture output.

        :param text: The output.
        """
        self.output.write(text)

    def flush(self) -> None:
        """Nothing to flush."""

    def read(self, timeout: float | None = None) -> str:
        """The next scripted input.

        :param timeout: Ignored.
        """
        del timeout
        if len(self.sizes) > 1:
            self.sizes.pop(0)
        return self.inputs.pop(0)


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


type Answer = Callable[[Dialog], str | None]


class Answering(DesktopManager):
    """A desktop answering each dialog from a list."""

    def __init__(self) -> None:
        super().__init__()
        self.answers: list[Answer] = []
        self.asked: list[str] = []

    def execute(self, dialog: Dialog) -> str | None:
        self.asked.append(dialog.title)
        return self.answers.pop(0)(dialog)


def press(dialog: Dialog, name: str) -> None:
    """Press a dialog button.

    :param dialog: The dialog.
    :param name: Button name.
    """
    button = dialog.widget(name)
    assert isinstance(button, Button)
    button.activate()


def choose(dialog: Dialog, name: str, item: str) -> None:
    """Choose a combo box item.

    :param dialog: The dialog.
    :param name: Combo box name.
    :param item: The item.
    """
    box = dialog.widget(name)
    assert isinstance(box, ComboBox)
    box.choose(box.items.index(item))


def file_chosen(path: Path) -> Answer:
    """An answer choosing a file.

    :param path: The file.
    """

    def answer(dialog: Dialog) -> str:
        assert isinstance(dialog, FileDialog)
        dialog.path = str(path)
        return "ok"

    return answer


def answered(result: str) -> Answer:
    """An answer with a result.

    :param result: The result.
    """
    return lambda dialog: result


class Configuration(unittest.TestCase):
    """A desktop whose settings files are in an empty folder."""

    def setUp(self) -> None:
        self.home = isolated_home(self)
        self.manager = Answering()
        self.manager.settings_path = self.home / "settings.toml"
        self.manager.colours_path = self.home / "colours.json"
        self.manager.shortcuts_path = self.home / "shortcuts.json"
        self.manager.themes_folder = self.home / "themes"
        self.manager.handle_resize(80, 24)

    def dialog(self) -> ConfigurationDialog:
        """Config..., as it opens."""
        return ConfigurationDialog(self.manager)

    def settings(self) -> str:
        """What ``settings.toml`` holds."""
        path = self.manager.settings_path
        return path.read_text(encoding="utf-8") if path.exists() else ""


def sync(
    manager: PresentationManager,
    work: Callable[[], object],
    done: Callable[[Any], None],
) -> None:
    """Run work at once, instead of in a thread.

    :param manager: The desktop.
    :param work: The work.
    :param done: Called with what it returned, or raised.
    """
    del manager
    try:
        result = work()
    except Exception as error:  # pylint: disable=broad-exception-caught
        result = error
    done(result)


class Browsing(Store):
    """A dialog on a fake catalogue, working at once."""

    def setUp(self) -> None:
        super().setUp()
        self.desktop = Answering()
        self.desktop.handle_resize(80, 24)
        self.entries = [
            make_entry(id="editor", name="Editor", summary="Edits text", tags=["text"]),
            make_entry("pypi", id="stats", name="Stats", summary="Counts words"),
            make_entry(
                "pypi", id="old", name="Old", summary="Too new", min_python="99"
            ),
        ]
        self.installed: list[str] = []

    def dialog(self, **options: Any) -> BrowseDialog:
        """Open the dialog.

        :param options: Options for it.
        """
        return BrowseDialog(
            self.desktop, spawn=sync, on_installed=self.installed.append, **options
        )

    def choose(self, dialog: BrowseDialog, app_id: str) -> None:
        """Choose an application in the list.

        :param dialog: The dialog.
        :param app_id: Its id.
        """
        for number, offer in enumerate(dialog.shown):
            if offer.entry.id == app_id:
                dialog.table.move_to(dialog.table.order.index(number))
                return
        self.fail(f"{app_id} is not listed")

    def rows(self, dialog: BrowseDialog) -> list[list[str]]:
        """The rows of the list, as shown.

        :param dialog: The dialog.
        """
        return [dialog.table.data[index] for index in dialog.table.order]


FRIENDS = "https://friends.example/index.json"


class Cataloguing(Store):
    """A dialog answered from a script, with work done at once."""

    def setUp(self) -> None:
        super().setUp()
        self.desktop = Answering()
        self.desktop.handle_resize(80, 24)

    def dialog(self) -> CataloguesDialog:
        """Open the dialog."""
        return CataloguesDialog(self.desktop, spawn=sync)

    def rows(self, dialog: CataloguesDialog) -> list[list[str]]:
        """The rows of the list.

        :param dialog: The dialog.
        """
        return [dialog.table.data[index] for index in dialog.table.order]

    def choose(self, dialog: CataloguesDialog, name: str) -> None:
        """Choose a catalogue in the list.

        :param dialog: The dialog.
        :param name: Its name.
        """
        number = [one.name for one in dialog.locations].index(name)
        dialog.table.move_to(dialog.table.order.index(number))


class Fits(unittest.TestCase):
    """A check that a dialog's widgets lie within its interior."""

    def assert_fits(self, dialog: Dialog) -> None:
        """Every widget, on every page, and a button's shadow too.

        :param dialog: The dialog.
        """
        interior = dialog.interior
        for widget in dialog.widgets:
            if widget.parent is not None:
                continue  # placed by its container, which is checked
            with self.subTest(dialog=dialog.title, widget=widget.name):
                self.assertLessEqual(widget.rect.bottom, interior.height)
                self.assertLessEqual(widget.rect.right, interior.width)
        self.assertEqual(dialog.max_scroll, (0, 0), dialog.title)
