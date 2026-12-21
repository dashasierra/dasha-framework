"""Tests for the Windows pseudoconsole backend's failures and edges."""

import ctypes
import importlib.util
import sys
import unittest
from typing import Any
from unittest.mock import patch

if sys.platform == "win32":
    from dasha.pseudoterminal import _windows
    from dasha.pseudoterminal._windows import WindowsConPty

    PATIENCE = 20.0
    """How long a test waits for a program, at most, before failing."""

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
