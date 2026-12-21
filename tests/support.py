"""Helpers shared by the tests."""

import atexit
import os
import re
import shutil
import sys
import tempfile
import unittest
import venv
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from multiprocessing import Pipe
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING, cast
from unittest import mock

from dasha import logs, receipts, registry
from dasha.application import DesktopApplication
from dasha.canvas import Canvas
from dasha.dialog import Dialog
from dasha.manager import PresentationManager
from dasha.processes import DESKTOP_PID_VARIABLE
from dasha.protocol import ADDRESS_VARIABLE
from dasha.shell import SUSPENDED_VARIABLE
from dasha.shortcuts import Shortcuts
from dasha.style import NO_COLOUR_TERMINALS
from dasha.window import Window

if TYPE_CHECKING:
    from dasha.hosting import AppHost, AppServer

# What would change how Dasha Framework behaves in ways no test asks for: taken out
# of the environment, so that the tests pass whatever they are run from (a
# terminal with NO_COLOR set, or a desktop's command prompt). A test that wants
# one sets it for itself. Here, not in tests/__init__.py: an application the
# tests start imports that too (tests.hosted_apps), and needs its address.
for _name in ("NO_COLOR", ADDRESS_VARIABLE, DESKTOP_PID_VARIABLE, SUSPENDED_VARIABLE):
    os.environ.pop(_name, None)
if os.environ.get("TERM", "").lower() in NO_COLOUR_TERMINALS:
    os.environ["TERM"] = "xterm"

# An application running on its own logs what goes wrong where the system
# keeps programs' logs (logs.app_log_folder). While the tests run, that is a
# folder of their own instead, deleted afterwards, so that no test leaves a
# log in the developer's own folders. The real one is kept, to be tested.
real_app_log_folder = logs.app_log_folder
"""``dasha.logs.app_log_folder`` itself, which the tests replace."""
_TEST_LOGS = Path(tempfile.mkdtemp(prefix="standalone-logs-"))
atexit.register(shutil.rmtree, _TEST_LOGS, True)


def _test_log_folder(name: str) -> Path:
    """The tests' stand-in for ``logs.app_log_folder``.

    :param name: Application name.
    """
    return _TEST_LOGS / logs.log_name(name) / "logs"


setattr(logs, "app_log_folder", _test_log_folder)

_STYLE = re.compile(r"\x1b\[[0-9;]*m")

ROOT = Path(__file__).resolve().parents[1]
"""The repository's root, where ``tests`` can be imported from."""

HOSTED_APPS = ROOT / "tests" / "hosted_apps.py"
"""The applications the tests start, as a script."""

HOSTED_HELP = ROOT / "tests" / "hosted_help"
"""The help pages of an application the tests start."""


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
    # pylint: disable-next=import-outside-toplevel
    from dasha.hosting import AppHost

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


def serving(case: unittest.TestCase, manager: "PresentationManager") -> "AppServer":
    """A server for a desktop, shut down after the test.

    :param case: The test.
    :param manager: The desktop.
    """
    # pylint: disable-next=import-outside-toplevel
    from dasha.hosting import AppServer

    server = AppServer(manager)
    manager.server = server
    case.addCleanup(server.stop_all, 0)
    return server


class KeyTaker(Dialog):
    """A dialog that takes every key, as one asking for a key does."""

    takes_every_key = True

    def __init__(self) -> None:
        super().__init__("Add a key", 52, 8)
        self.key: str | None = None
        """The key pressed."""

    def handle_key(self, key: str, shortcuts: Shortcuts) -> bool:
        del shortcuts
        self.key = key
        self.result = "ok"
        return True


class StubDesktop(DesktopApplication):
    """A bare desktop for ``dasha desktop``, in place of Dasha Desktop."""

    name = "Stub Desktop"

    @classmethod
    def presentation_manager(
        cls, shortcuts: Shortcuts | None = None
    ) -> PresentationManager:
        """A new manager for the desktop to run on.

        :param shortcuts: Key bindings, or ``None`` for the defaults.
        """
        return PresentationManager(shortcuts=shortcuts)

    @classmethod
    def autostart(cls) -> Sequence[str]:
        """Ids of the applications to start with the desktop."""
        return registry.read_autostart(registry.SETTINGS_PATH)


def run_desktop(arguments: list[str]) -> int:
    """``dasha desktop`` with ``StubDesktop`` as the desktop.

    :param arguments: Command-line arguments after ``desktop``.
    """
    # pylint: disable-next=import-outside-toplevel
    from dasha.__main__ import main

    return main(["desktop", *arguments], desktop=StubDesktop)


def desktop_output(*arguments: str) -> tuple[int, str, str]:
    """Run ``dasha desktop``; return exit code, stdout and stderr.

    :param arguments: Command-line arguments after ``desktop``.
    """
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = run_desktop(list(arguments))
    return code, out.getvalue(), err.getvalue()


def started_desktop(*arguments: str) -> tuple[int, mock.MagicMock, str]:
    """Run ``dasha desktop`` (see ``started``).

    :param arguments: Command-line arguments.
    """
    return started(run_desktop, list(arguments))


def started(
    command: Callable[[list[str]], int], arguments: list[str]
) -> tuple[int, mock.MagicMock, str]:
    """Run a command line with a mock desktop.

    :param command: The entry point.
    :param arguments: Command-line arguments.
    """
    terminal = mock.MagicMock()
    terminal.isatty.return_value = True
    errors = StringIO()
    with (
        mock.patch("dasha.__main__.Terminal"),
        mock.patch("dasha.__main__._prepare_manager") as desktop,
        mock.patch.object(sys, "stdin", terminal),
        mock.patch.object(sys, "stdout", terminal),
        redirect_stderr(errors),
    ):
        desktop.return_value.recovery = None  # nothing went wrong in it
        code = command(arguments)
    return code, desktop, errors.getvalue()


def tests_importable(case: unittest.TestCase) -> None:
    """Let child processes import the tests' modules.

    :param case: The test.
    """
    paths = [str(ROOT), os.environ.get("PYTHONPATH", "")]
    patch = mock.patch.dict(
        os.environ, {"PYTHONPATH": os.pathsep.join(path for path in paths if path)}
    )
    patch.start()
    case.addCleanup(patch.stop)


def painted(window: Window) -> Canvas:
    """A window painted on a canvas of its size.

    :param window: The window.
    """
    canvas = Canvas(window.rect.right, window.rect.bottom)
    window.paint(canvas, active=True)
    return canvas


def without_styles(output: str) -> str:
    """Terminal output without style changes.

    :param output: The output.
    """
    return _STYLE.sub("", output)


def assert_lines_shown(test: unittest.TestCase, text: str, output: str) -> None:
    """Check each line of text was drawn.

    :param test: The test.
    :param text: The expected text.
    :param output: The terminal output.
    """
    shown = without_styles(output)
    gap = r"(?: |\x1b\[\d+;\d+H)+"
    for line in text.splitlines():
        if line.strip():
            pattern = gap.join(re.escape(word) for word in line.split())
            test.assertRegex(shown, pattern, f"line {line!r} not on screen")


SCRIPT = """from dasha.application import Application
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
        self.script = self.write("scripts/script.py", SCRIPT)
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
