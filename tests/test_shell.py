"""Tests for running the user's shell."""

# pylint: disable=protected-access  # its signal handling is the point

import os
import signal
import subprocess
import sys
import threading
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

from dasha import shell
from dasha.pseudoterminal import open_pty
import tests.support  # pylint: disable=unused-import  # cleans the environment

PATIENCE = 20.0
"""How long a program may take, at most, before the test fails."""

# Not on Windows, where the tests using it are skipped.
SIGTTOU: int = getattr(signal, "SIGTTOU", 0)


def quiet_signals() -> list[int]:
    """The signals the shell's keys send that exist here."""
    numbers = (getattr(signal, name, None) for name in shell._QUIET_SIGNALS)
    return [number for number in numbers if number is not None]


class ShellCommandTests(unittest.TestCase):
    """Which shell is run."""

    def test_windows(self) -> None:
        """COMSPEC, or cmd.exe."""
        with patch("sys.platform", "win32"):
            with patch.dict(os.environ, {"COMSPEC": r"C:\Windows\cmd.exe"}):
                self.assertEqual(shell.shell_command(), [r"C:\Windows\cmd.exe"])
            with patch.dict(os.environ, {"COMSPEC": ""}):
                with patch("dasha.shell.which", return_value=None):
                    self.assertEqual(shell.shell_command(), ["cmd.exe"])
                found = r"C:\Windows\System32\cmd.exe"
                with patch("dasha.shell.which", return_value=found):
                    self.assertEqual(shell.shell_command(), [found])

    def test_elsewhere(self) -> None:
        """SHELL, or /bin/sh."""
        with patch("sys.platform", "linux"):
            with patch.dict(os.environ, {"SHELL": "/bin/zsh"}):
                self.assertEqual(shell.shell_command(), ["/bin/zsh"])
            with patch.dict(os.environ, {"SHELL": ""}):
                self.assertEqual(shell.shell_command(), ["/bin/sh"])


class RunTests(unittest.TestCase):
    """Running it."""

    def test_runs_and_says_how_to_come_back(self) -> None:
        """Runs and says how to come back."""
        stream = StringIO()
        code = shell.run_shell(
            [
                sys.executable,
                "-c",
                "import os, sys; "
                "sys.exit(7 if os.environ.get('DASHA_SUSPENDED') == '1' else 1)",
            ],
            stream,
        )
        self.assertEqual(code, 7)
        self.assertIn("Dasha Framework is still running. Type exit", stream.getvalue())
        stream = StringIO()
        shell.run_shell([sys.executable, "-c", ""], stream, name="Hello")
        self.assertIn("Hello is still running", stream.getvalue())
        self.assertNotIn("Dasha Framework", stream.getvalue())
        self.assertNotIn(shell.SUSPENDED_VARIABLE, os.environ)

    def test_signals_are_caught_meanwhile(self) -> None:
        """Signals are caught meanwhile."""

        def handler(number: int, frame: object) -> None:
            del number, frame

        for number in quiet_signals():
            self.addCleanup(signal.signal, number, signal.signal(number, handler))
        before = {number: signal.getsignal(number) for number in quiet_signals()}
        self.assertEqual(set(before.values()), {handler})
        during = {}

        def run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            del args, kwargs
            during.update({number: signal.getsignal(number) for number in before})
            return subprocess.CompletedProcess(["sh"], 0)

        with patch("subprocess.run", side_effect=run):
            shell.run_shell(["sh"], StringIO())
        self.assertTrue(before)
        self.assertEqual(set(during.values()), {shell._do_nothing})
        self.assertNotIn(signal.SIG_IGN, during.values())
        after = {number: signal.getsignal(number) for number in before}
        self.assertEqual(after, before)
        with self.assertRaises(OSError):
            shell.run_shell(["no-such-shell-for-dasha-tests"], StringIO())
        after = {number: signal.getsignal(number) for number in before}
        self.assertEqual(after, before)
        shell._do_nothing(signal.SIGINT, None)  # and it does nothing

    def test_a_signal_that_cannot_be_caught_is_left(self) -> None:
        """A number that is no signal here is skipped, and the others caught."""
        before = signal.getsignal(signal.SIGINT)
        during = []
        # SIG_DFL is 0, which is no signal on any system.
        with patch.object(shell, "_QUIET_SIGNALS", ("SIG_DFL", "SIGINT")):
            with shell._quiet_signals():
                during.append(signal.getsignal(signal.SIGINT))
        self.assertEqual(during, [shell._do_nothing])
        self.assertEqual(signal.getsignal(signal.SIGINT), before)

    def test_not_on_the_main_thread(self) -> None:
        """Not on the main thread."""
        seen: list[object] = []

        def run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            del args, kwargs
            seen.append(signal.getsignal(signal.SIGINT))
            return subprocess.CompletedProcess(["sh"], 0)

        with patch("subprocess.run", side_effect=run):
            thread = threading.Thread(target=shell.run_shell, args=(["sh"], StringIO()))
            thread.start()
            thread.join()
        self.assertEqual(seen, [signal.getsignal(signal.SIGINT)])


@unittest.skipIf(sys.platform == "win32", "process groups are not Windows'")
class TakeBackTests(unittest.TestCase):
    """Taking the terminal back from a shell that kept it."""

    def take_back(self, owner: int | Exception) -> MagicMock:
        """Take the terminal back; return ``tcsetpgrp`` calls.

        :param owner: Current owner, or an error reading it.
        """
        stdin = MagicMock()
        stdin.fileno.return_value = 0
        before = signal.getsignal(SIGTTOU)
        get = MagicMock(side_effect=owner) if isinstance(owner, Exception) else None
        with (
            patch("sys.stdin", stdin),
            patch("os.getpgrp", return_value=456),
            patch("os.tcgetpgrp", get or MagicMock(return_value=owner)),
            patch("os.tcsetpgrp") as tcsetpgrp,
        ):
            shell._take_back_terminal()
        self.assertEqual(signal.getsignal(SIGTTOU), before)
        return tcsetpgrp

    def test_taken_back(self) -> None:
        """From another group, it is taken back."""
        self.take_back(123).assert_called_once_with(0, 456)

    def test_left_alone(self) -> None:
        """Already the desktop's, or not a terminal: nothing is done."""
        self.take_back(456).assert_not_called()
        self.take_back(OSError("not a terminal")).assert_not_called()

    def test_not_allowed_to_take_it_back(self) -> None:
        """If the system refuses, the terminal is left, and the signal put back."""
        stdin = MagicMock()
        stdin.fileno.return_value = 0
        before = signal.getsignal(SIGTTOU)
        with (
            patch("sys.stdin", stdin),
            patch("os.getpgrp", return_value=456),
            patch("os.tcgetpgrp", return_value=123),
            patch("os.tcsetpgrp", side_effect=PermissionError) as tcsetpgrp,
        ):
            shell._take_back_terminal()
        tcsetpgrp.assert_called_once_with(0, 456)
        self.assertEqual(signal.getsignal(SIGTTOU), before)


@unittest.skipIf(sys.platform == "win32", "process groups are not Windows'")
class TakeBackOnATerminalTests(unittest.TestCase):
    """The terminal taken back on a real one, from a real process group."""

    def run_on_a_terminal(self, then: str) -> str:
        """Hand a terminal to another group, run code there, and see the result.

        :param then: Python code that runs once another group has the terminal.
        """
        code = (
            "import os, subprocess, sys, threading\n"
            "from dasha import shell\n"
            "other = subprocess.Popen(\n"
            "    [sys.executable, '-c', 'import time; time.sleep(60)'],\n"
            "    process_group=0,\n"
            ")\n"
            "os.tcsetpgrp(0, other.pid)\n" + then + "other.kill()\n"
            "other.wait()\n"
        )
        source = os.path.dirname(os.path.dirname(os.path.abspath(shell.__file__)))
        output = bytearray()
        pty = open_pty()
        pty.on_output = output.extend
        self.addCleanup(pty.close)
        pty.start([sys.executable, "-c", code], env=dict(os.environ, PYTHONPATH=source))
        self.assertTrue(pty.wait(PATIENCE))
        return output.decode()

    def test_the_terminal_comes_back(self) -> None:
        """A shell that kept the terminal's foreground has it taken from it."""
        output = self.run_on_a_terminal(
            "shell._take_back_terminal()\n"
            "print('ours', os.tcgetpgrp(0) == os.getpgrp(), flush=True)\n"
        )
        self.assertIn("ours True", output)

    def test_not_from_another_thread(self) -> None:
        """Only the main thread may change how SIGTTOU is handled: it leaves it."""
        output = self.run_on_a_terminal(
            "thread = threading.Thread(target=shell._take_back_terminal)\n"
            "thread.start()\n"
            "thread.join()\n"
            "print('theirs', os.tcgetpgrp(0) == other.pid, flush=True)\n"
        )
        self.assertIn("theirs True", output)


if __name__ == "__main__":
    unittest.main()
