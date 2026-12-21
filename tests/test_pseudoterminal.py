"""Tests for pseudo-terminals with real programs, and the Windows pseudoconsole
backend's failures."""

import ctypes
import importlib.util
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Mapping
from typing import Any
from unittest import mock
from unittest.mock import patch

import dasha
from dasha.pseudoterminal import PseudoTerminal, open_pty
from dasha.vt import Screen

PATIENCE = 20.0
"""How long a test waits for a program, at most, before failing."""

SOURCE = os.path.dirname(os.path.dirname(os.path.abspath(dasha.__file__)))
"""Folder dasha is imported from."""


class Session:
    """A program in a pseudo-terminal.

    :param code: Python code to run.
    :param size: Terminal (columns, lines).
    :param cwd: Working folder, or ``None`` for this one.
    """

    def __init__(
        self,
        code: str,
        size: tuple[int, int] = (80, 24),
        cwd: str | None = None,
    ) -> None:
        self.output = bytearray()
        self.exits = 0
        self._lock = threading.Lock()
        self.pty: PseudoTerminal = open_pty()
        self.pty.on_output = self._output
        self.pty.on_exit = self._exited
        self.pty.start([sys.executable, "-c", code], cwd=cwd, size=size)

    def _output(self, data: bytes) -> None:
        with self._lock:
            self.output += data

    def _exited(self) -> None:
        self.exits += 1

    def text(self) -> str:
        """What the screen shows, so far, as plain text."""
        with self._lock:
            data = bytes(self.output)
        screen = Screen(columns=200, lines=50)
        screen.feed_bytes(data)
        return screen.text(screen.rows)

    def screen(self) -> Screen:
        """The screen, so far."""
        with self._lock:
            data = bytes(self.output)
        screen = Screen(columns=200, lines=50)
        screen.feed_bytes(data)
        return screen

    def wait_for(self, text: str) -> None:
        """Wait until the screen shows text.

        :param text: The text.
        """
        deadline = time.monotonic() + PATIENCE
        while text not in self.text():
            if time.monotonic() > deadline:
                raise AssertionError(f"{text!r} never came; got {self.text()!r}")
            time.sleep(0.02)


class PseudoTerminalTests(unittest.TestCase):
    """A program sees a terminal, and its output and input go through."""

    def session(
        self,
        code: str,
        size: tuple[int, int] = (80, 24),
        cwd: str | None = None,
    ) -> Session:
        """Start a Python program for the test.

        :param code: Python code to run.
        :param size: Terminal (columns, lines).
        :param cwd: Working folder, or ``None`` for this one.
        """
        session = Session(code, size, cwd)
        self.addCleanup(session.pty.wait, PATIENCE)
        self.addCleanup(session.pty.close)
        return session

    def test_output_with_colour(self) -> None:
        """Coloured output arrives, and ends with the program."""
        session = self.session(
            "import sys; print('\\x1b[32mgreen\\x1b[0m plain', sys.stdout.isatty())"
        )
        self.assertTrue(session.pty.wait(PATIENCE))
        self.assertIn("green plain True", session.text())
        rows = session.screen().rows
        found = [cell for row in rows for cell in row if cell[0] == "g"]
        self.assertEqual(found[0][1].foreground, 2)
        self.assertEqual(session.pty.exit_code, 0)
        self.assertEqual(session.exits, 1)
        self.assertFalse(session.pty.is_running)

    def test_input_reaches_the_program(self) -> None:
        """Bytes written arrive as typed input."""
        session = self.session("print('<' + input('name? ')[::-1] + '>')")
        session.wait_for("name?")
        session.pty.write(b"abc\r")
        session.wait_for("<cba>")
        self.assertTrue(session.pty.wait(PATIENCE))

    def test_size_and_resize(self) -> None:
        """Size and resize."""
        code = (
            "import os\n"
            "print('first', *os.get_terminal_size())\n"
            "input()\n"
            "print('then', *os.get_terminal_size())\n"
        )
        session = self.session(code, size=(70, 20))
        session.wait_for("first 70 20")
        session.pty.resize(columns=50, lines=10)
        time.sleep(0.2)
        session.pty.write(b"\r")
        session.wait_for("then 50 10")

    def test_exit_code(self) -> None:
        """How the program ended is kept."""
        session = self.session("import sys; sys.exit(3)")
        self.assertTrue(session.pty.wait(PATIENCE))
        self.assertEqual(session.pty.exit_code, 3)
        self.assertEqual(session.exits, 1)

    def test_close_ends_a_running_program(self) -> None:
        """Closing ends a program that would otherwise run on."""
        session = self.session("import time; print('ready'); time.sleep(60)")
        session.wait_for("ready")
        self.assertTrue(session.pty.is_running)
        session.pty.close()
        self.assertTrue(session.pty.wait(PATIENCE))
        self.assertFalse(session.pty.is_running)
        self.assertEqual(session.exits, 1)
        session.pty.write(b"dropped")  # once ended, input goes nowhere
        session.pty.close()  # and closing again does nothing

    @unittest.skipUnless(sys.platform == "win32", "Windows looks in this folder")
    def test_a_program_planted_in_this_folder_is_not_run(self) -> None:
        """The program found on PATH runs, not one in the working folder."""
        on_path = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        here = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(on_path.cleanup)
        self.addCleanup(here.cleanup)
        with open(
            os.path.join(on_path.name, "dashatest.bat"), "w", encoding="ascii"
        ) as script:
            script.write("@echo from path %1\r\n")
        system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        shutil.copy(
            os.path.join(system, "hostname.exe"),
            os.path.join(here.name, "dashatest.exe"),
        )
        environment = dict(os.environ)
        environment["PATH"] = on_path.name + os.pathsep + environment["PATH"]
        pty = open_pty()
        output = bytearray()
        pty.on_output = output.extend
        self.addCleanup(pty.close)
        working = os.getcwd()
        os.chdir(here.name)
        # Windows' default: this setting, when made, stops the looking here.
        default = {"NoDefaultCurrentDirectoryInExePath": ""}
        try:
            with mock.patch.dict(os.environ, default):
                del os.environ["NoDefaultCurrentDirectoryInExePath"]
                pty.start(["dashatest", "ok"], env=environment)
        finally:
            os.chdir(working)
        self.assertTrue(pty.wait(PATIENCE))
        screen = Screen(columns=80, lines=24)
        screen.feed_bytes(bytes(output))
        self.assertIn("from path ok", screen.text(screen.rows))

    def test_missing_program(self) -> None:
        """A program that is not there cannot be started."""
        pty = open_pty()
        with self.assertRaises(FileNotFoundError):
            pty.start(["no-such-program-dasha"])
        self.assertFalse(pty.is_running)
        with self.assertRaises(ValueError):
            pty.start([])

    def test_with_standard_output_redirected(self) -> None:
        """Works with standard output redirected."""
        script = (
            "import sys\n"
            "from dasha.pseudoterminal import open_pty\n"
            "captured = []\n"
            "pty = open_pty()\n"
            "pty.on_output = captured.append\n"
            "pty.start([sys.executable, '-c', 'print(\"via-\" + \"pty\")'])\n"
            "pty.wait(20)\n"
            "sys.stderr.write(repr(b''.join(captured)))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            env=dict(os.environ, PYTHONPATH=SOURCE),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=PATIENCE,
            check=True,
            text=True,
        )
        self.assertIn("via-pty", result.stderr)

    @unittest.skipIf(sys.platform == "win32", "process groups are POSIX")
    def test_idle_is_not_busy(self) -> None:
        """Idle is not busy."""
        session = self.session("print('idle'); input()")
        session.wait_for("idle")
        self.assertFalse(session.pty.foreground_busy())

    @unittest.skipIf(sys.platform == "win32", "process groups are POSIX")
    def test_busy_when_another_group_has_the_terminal(self) -> None:
        """A program run in the foreground by the shell makes it busy."""
        code = (
            "import os, subprocess, sys\n"
            "child = subprocess.Popen(\n"
            "    [sys.executable, '-c', 'import time; time.sleep(60)'],\n"
            "    process_group=0,\n"
            ")\n"
            "os.tcsetpgrp(0, child.pid)\n"
            "print('handed over', flush=True)\n"
            "child.wait()\n"
        )
        session = self.session(code)
        session.wait_for("handed over")
        self.assertTrue(session.pty.foreground_busy())

    def test_working_folder(self) -> None:
        """The program starts in the working folder it is given."""
        with tempfile.TemporaryDirectory() as folder:
            folder = os.path.realpath(folder)
            session = self.session("import os; print('in', os.getcwd())", cwd=folder)
            session.wait_for(f"in {folder}")
            self.assertTrue(session.pty.wait(PATIENCE))

    def test_working_folder_that_is_not_there(self) -> None:
        """A working folder that is not a folder cannot be used."""
        with tempfile.TemporaryDirectory() as folder:
            pty = open_pty()
            with self.assertRaises(NotADirectoryError):
                pty.start(
                    [sys.executable, "-c", "pass"],
                    cwd=os.path.join(folder, "missing"),
                )
            self.assertFalse(pty.is_running)

    @unittest.skipIf(sys.platform == "win32", "shebang lines are POSIX")
    def test_program_that_cannot_be_executed(self) -> None:
        """What went wrong shows on the terminal, and the exit code is 127."""
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, "broken")
            with open(script, "w", encoding="ascii") as file:
                file.write("#!/no/such/interpreter\n")
            os.chmod(script, 0o755)
            pty = open_pty()
            output = bytearray()
            pty.on_output = output.extend
            self.addCleanup(pty.close)
            pty.start([script])
            self.assertTrue(pty.wait(PATIENCE))
        self.assertEqual(pty.exit_code, 127)
        self.assertIn(b"broken: ", bytes(output))

    @unittest.skipIf(sys.platform == "win32", "signals are POSIX")
    def test_close_kills_a_program_that_ignores_hangup(self) -> None:
        """A program that ignores the hang-up is killed shortly after."""
        code = (
            "import signal, time\n"
            "signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n"
        )
        session = self.session(code)
        session.wait_for("ready")
        with mock.patch("dasha.pseudoterminal._posix.KILL_DELAY", 0.2):
            session.pty.close()
            session.pty.close()  # again: still one timer
            self.assertTrue(session.pty.wait(PATIENCE))
        self.assertEqual(session.pty.exit_code, -9)  # SIGKILL


class FakePty(PseudoTerminal):
    """A pseudo-terminal with no system behind it: output is what is put in."""

    def __init__(self) -> None:
        super().__init__()
        self.output: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        self.written: list[bytes] = []
        self.failures = 1  # how many writes fail first
        self.released = threading.Event()

    def _spawn(
        self,
        argv: list[str],
        cwd: str | None,
        env: Mapping[str, str] | None,
        size: tuple[int, int],
    ) -> None:
        self.pid = 1

    def _read(self) -> bytes:
        return self.output.get()

    def _write(self, data: bytes) -> None:
        if self.failures:
            self.failures -= 1
            raise OSError(5, "gone")
        self.written.append(data)

    def _reap(self) -> int | None:
        return 0

    def _release(self) -> None:
        self.released.set()

    def resize(self, columns: int, lines: int) -> None:
        """Do nothing.

        :param columns: Ignored.
        :param lines: Ignored.
        """

    def close(self) -> None:
        """End the output."""
        self.output.put(b"")


class PseudoTerminalBaseTests(unittest.TestCase):
    """What every pseudo-terminal does, whatever the system."""

    def test_one_program_only(self) -> None:
        """A second program cannot be started in the same pseudo-terminal."""
        pty = FakePty()
        self.addCleanup(pty.wait, PATIENCE)
        self.addCleanup(pty.close)
        pty.start(["program"])
        with self.assertRaises(RuntimeError):
            pty.start(["another"])

    def test_failed_write_is_dropped(self) -> None:
        """Input that cannot be written is lost; the next input still goes."""
        pty = FakePty()
        pty.start(["program"])
        pty.write(b"lost")
        pty.write(b"kept")
        deadline = time.monotonic() + PATIENCE
        while not pty.written and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(pty.written, [b"kept"])
        pty.close()
        self.assertTrue(pty.wait(PATIENCE))
        self.assertTrue(pty.released.wait(PATIENCE))
        self.assertEqual(pty.exit_code, 0)

    def test_foreground_is_never_busy_by_default(self) -> None:
        """Without a way to tell, nothing else is running in the foreground."""
        self.assertFalse(FakePty().foreground_busy())


if sys.platform != "win32":
    from dasha.pseudoterminal._posix import PosixPty

    class PosixPtyEdgeTests(unittest.TestCase):
        """What the POSIX pseudo-terminal does when the system gets in the way."""

        # pylint: disable=no-member  # signals absent on Windows

        BAD_FD = 1 << 20
        """A file descriptor that is not open."""

        def new(self) -> PosixPty:
            """A pseudo-terminal that has not started."""
            return PosixPty()

        def test_unstarted_does_nothing(self) -> None:
            """Before it starts, there is nothing to resize, signal or release."""
            pty = self.new()
            pty.resize(columns=80, lines=24)
            pty._signal(signal.SIGHUP)  # pylint: disable=protected-access
            pty._release()  # pylint: disable=protected-access
            pty.close()
            self.assertFalse(pty.foreground_busy())

        def test_read_error_other_than_a_closed_terminal_is_raised(self) -> None:
            """Only EIO means the program has gone; anything else is a failure."""
            pty = self.new()
            pty._fd = self.BAD_FD  # pylint: disable=protected-access
            with self.assertRaises(OSError):
                pty._read()  # pylint: disable=protected-access

        def test_reaping_a_program_that_is_already_reaped(self) -> None:
            """If something else collected the exit status, there is no exit code."""
            with subprocess.Popen([sys.executable, "-c", "pass"]) as done:
                done.wait()
            pty = self.new()
            pty.pid = done.pid
            self.assertIsNone(pty._reap())  # pylint: disable=protected-access

        def test_signalling_a_group_that_is_gone_or_not_ours(self) -> None:
            """A group that has gone, or that may not be signalled, is left alone."""
            pty = self.new()
            pty.pid = 12345
            for error in (ProcessLookupError, PermissionError):
                with mock.patch("os.killpg", side_effect=error) as killpg:
                    pty._signal(signal.SIGHUP)  # pylint: disable=protected-access
                killpg.assert_called_once_with(12345, signal.SIGHUP)

        def test_resize_while_ending(self) -> None:
            """A resize that fails because the terminal is going is ignored."""
            pty = self.new()
            reader, writer = os.pipe()
            self.addCleanup(os.close, reader)
            self.addCleanup(os.close, writer)
            pty._fd = reader  # pylint: disable=protected-access
            pty.resize(columns=80, lines=24)  # not a terminal: termios.error
            with mock.patch("termios.tcsetwinsize", side_effect=OSError(5, "gone")):
                pty.resize(columns=80, lines=24)

        def test_busy_when_the_terminal_cannot_be_asked(self) -> None:
            """If the foreground group cannot be read, it is not busy."""
            pty = self.new()
            pty.pid = 12345
            pty._fd = self.BAD_FD  # pylint: disable=protected-access
            self.assertFalse(pty.foreground_busy())

        def spawn_as_the_child(
            self,
            exec_error: OSError | None = None,
            cwd: str | None = None,
        ) -> tuple[mock.Mock, mock.Mock, mock.Mock, mock.Mock]:
            """Run the forked child's side in this process, with the system replaced.

            :param exec_error: What starting the program raises, if anything.
            :param cwd: Working folder.
            """
            pty = self.new()
            with (
                mock.patch("os.forkpty", return_value=(0, 7)),
                mock.patch("termios.tcsetwinsize") as size,
                mock.patch("os.chdir") as chdir,
                mock.patch("os.execvpe", side_effect=exec_error) as execvpe,
                mock.patch("os.write") as write,
                mock.patch("os._exit") as leave,
            ):
                pty._spawn(  # pylint: disable=protected-access
                    [sys.executable, "-c", "pass"], cwd, None, (100, 30)
                )
            size.assert_called_once_with(0, (30, 100))
            leave.assert_called_once_with(127)
            if cwd is None:
                chdir.assert_not_called()
            else:
                chdir.assert_called_once_with(cwd)
            return execvpe, write, size, chdir

        def test_child_starts_the_program(self) -> None:
            """The child sizes the terminal, changes folder and starts the program."""
            with tempfile.TemporaryDirectory() as folder:
                execvpe, write, _, _ = self.spawn_as_the_child(cwd=folder)
            execvpe.assert_called_once()
            name, argv, environment = execvpe.call_args.args
            self.assertEqual(name, sys.executable)
            self.assertEqual(argv, [sys.executable, "-c", "pass"])
            self.assertEqual(environment["TERM"], "xterm-256color")
            write.assert_not_called()

        def test_child_that_cannot_start_the_program_says_why(self) -> None:
            """The child writes what went wrong to the terminal, and leaves."""
            _, write, _, _ = self.spawn_as_the_child(
                exec_error=PermissionError(13, "Permission denied")
            )
            write.assert_called_once_with(
                2,
                f"{sys.executable}: [Errno 13] Permission denied\r\n".encode(),
            )


if sys.platform == "win32":
    from dasha.pseudoterminal import _windows
    from dasha.pseudoterminal._windows import WindowsConPty

    # pylint: disable=protected-access  # the handles are what is being tested

    class WindowsConPtyFailureTests(unittest.TestCase):
        """What the pseudoconsole does when Windows refuses."""

        def test_check_raises_on_failure(self) -> None:
            """A failed call raises ``OSError``; a successful one does not."""
            _windows._check(1)
            with self.assertRaises(OSError):
                _windows._check(0)

        def test_windows_without_pseudoconsoles(self) -> None:
            """Before Windows 10 1809 there are none, and starting says so."""
            real = ctypes.WinDLL

            class Older:  # pylint: disable=too-few-public-methods
                """kernel32 as an older Windows has it."""

                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    self._real = real(*args, **kwargs)

                def __getattr__(self, name: str) -> Any:
                    if "PseudoConsole" in name:
                        raise AttributeError(name)
                    return getattr(self._real, name)

            path = _windows.__file__
            assert path is not None
            spec = importlib.util.spec_from_file_location("older_pseudoconsole", path)
            assert spec is not None and spec.loader is not None
            older: Any = importlib.util.module_from_spec(spec)
            with patch.object(ctypes, "WinDLL", Older):
                spec.loader.exec_module(older)  # the module as it loads there
            self.assertFalse(older.HAS_CONPTY)
            with self.assertRaisesRegex(OSError, "1809"):
                older.WindowsConPty().start([sys.executable])

        def test_pseudoconsole_that_cannot_be_made(self) -> None:
            """The pipes made for it are closed again."""
            pty = WindowsConPty()
            failure = -2147024809  # E_INVALIDARG
            with patch.object(_windows, "_CreatePseudoConsole", return_value=failure):
                with self.assertRaisesRegex(OSError, "pseudoconsole"):
                    pty.start([sys.executable, "-c", "pass"])
            self.assertFalse(pty.is_running)
            self.assertIsNone(pty._input)
            self.assertIsNone(pty._output)

        def test_program_that_cannot_be_started(self) -> None:
            """The pseudoconsole and the pipes are closed again."""
            pty = WindowsConPty()
            with patch.object(
                WindowsConPty, "_create_process", side_effect=OSError("boom")
            ):
                with self.assertRaisesRegex(OSError, "boom"):
                    pty.start([sys.executable, "-c", "pass"])
            self.assertFalse(pty.is_running)
            self.assertIsNone(pty._console)
            self.assertIsNone(pty._input)
            self.assertIsNone(pty._output)

        def test_exit_code_that_cannot_be_read(self) -> None:
            """If Windows will not say how it ended, there is no exit code."""
            pty = WindowsConPty()
            self.addCleanup(pty.close)
            with patch.object(_windows, "_GetExitCodeProcess", return_value=0):
                pty.start([sys.executable, "-c", "pass"])
                self.assertTrue(pty.wait(PATIENCE))
            self.assertIsNone(pty.exit_code)

        def test_read_failure(self) -> None:
            """Only a broken pipe means the output has ended."""
            pty = WindowsConPty()
            pty._output = 1
            access_denied = 5
            with (
                patch.object(_windows, "_ReadFile", return_value=0),
                patch.object(ctypes, "get_last_error", return_value=access_denied),
            ):
                with self.assertRaises(OSError):
                    pty._read()
            pty._output = None

    class WindowsConPtyEdgeTests(unittest.TestCase):
        """The ends of the program's life, and the calls out of order."""

        def wait_for_end(self, console: int | None) -> tuple[WindowsConPty, Any]:
            """Run the thread that waits for the program, on a fake one.

            :param console: The pseudoconsole handle, if still open.
            """

            def exit_code(_process: int, pointer: Any) -> int:
                pointer._obj.value = 7  # the code, passed by reference
                return 1

            pty = WindowsConPty()
            pty._process = 1234
            pty._console = console
            with (
                patch.object(_windows, "_WaitForSingleObject", return_value=0),
                patch.object(_windows, "_GetExitCodeProcess", exit_code),
                patch.object(_windows, "_ClosePseudoConsole") as close,
            ):
                pty._wait_for_end()
            pty._process = None
            return pty, close

        def test_pseudoconsole_closed_when_the_program_ends(self) -> None:
            """The pseudoconsole is closed, and the exit code kept."""
            pty, close = self.wait_for_end(99)
            close.assert_called_once_with(99)
            self.assertIsNone(pty._console)
            self.assertEqual(pty.exit_code, 7)

        def test_pseudoconsole_already_closed_when_the_program_ends(self) -> None:
            """Closed already (by the release): nothing is closed twice."""
            pty, close = self.wait_for_end(None)
            close.assert_not_called()
            self.assertEqual(pty.exit_code, 7)

        def test_unstarted_does_nothing(self) -> None:
            """Before it starts, there is nothing to reap, resize or close."""
            pty = WindowsConPty()
            self.assertIsNone(pty._reap())
            pty.resize(columns=80, lines=24)
            pty.close()


if __name__ == "__main__":
    unittest.main()
