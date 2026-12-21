"""Tests for starting applications by name, and for the ``dasha`` command when settings
or the terminal fail."""

import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest import mock

from dasha import registry, style, theme
from dasha.__main__ import (
    _parse_arguments,
    _prepare_manager,
    _report_unsaid,
    _startup,
    main,
)
from dasha.hosting import AppServer
from dasha.manager import PresentationManager
from dasha.registry import AppEntry, write_manifest
from tests.hosted_apps import Hangs, Hello
from tests.support import (
    StubDesktop,
    isolated_home,
    run_desktop,
    started,
    started_desktop,
)


class CommandLineTests(unittest.TestCase):
    """``dasha APP ...`` and ``dasha desktop [APP ...]``."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        # Nothing the user has installed.
        patcher = mock.patch.object(registry, "MANIFEST_FOLDER", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self, *entries: AppEntry) -> None:
        """Install applications.

        :param entries: The applications.
        """
        for entry in entries:
            write_manifest(entry, registry.MANIFEST_FOLDER)

    def offered(self, manager: PresentationManager) -> list[str]:
        """What the Applications menu lists.

        :param manager: The desktop.
        """
        return [item.label for item in manager.applications_menu.items]

    def test_nothing_comes_with_dasha(self) -> None:
        """Nothing comes installed."""
        manager = _prepare_manager(None, [], processes=False, desktop=StubDesktop)
        self.assertEqual(manager.windows, ())
        self.assertEqual(self.offered(manager), ["(None installed)"])
        self.assertFalse(manager.applications_menu.items[0].is_available)

    def test_installed_apps_offered(self) -> None:
        """Every installed application is in the menu."""
        self.install(AppEntry.of(Hello), AppEntry.of(Hangs))
        manager = _prepare_manager(None, [], processes=False, desktop=StubDesktop)
        self.assertEqual(self.offered(manager), ["&Hangs", "&Hello"])

    def test_named_apps_start(self) -> None:
        """Named applications start."""
        entries = {"hello": AppEntry.of(Hello), "hangs": AppEntry.of(Hangs)}
        manager = _prepare_manager(
            None, ["hello", "hangs"], processes=False, entries=entries,
            desktop=StubDesktop,
        )  # fmt: skip
        self.assertEqual([type(app) for app in manager.applications], [Hello, Hangs])

    def test_named_apps_run_alone(self) -> None:
        """``dasha hello`` runs Hello alone."""
        entries = {"hello": AppEntry.of(Hello), "hangs": AppEntry.of(Hangs)}
        manager = _prepare_manager(None, ["hello"], processes=False, entries=entries)
        self.assertFalse(manager.show_system_menu)
        self.assertNotIn(manager.system_menu, manager.bar_menus())
        self.assertEqual(
            (manager.exit_title, manager.exit_message), ("Hello", "Close Hello?")
        )
        manager._running = True  # pylint: disable=protected-access
        manager.applications[0].quit()
        self.assertFalse(manager.is_running)
        several = _prepare_manager(
            None, ["hello", "hangs"], processes=False, entries=entries
        )
        self.assertEqual(several.exit_message, "Close Hello and Hangs?")

    def test_the_desktop_has_its_menu(self) -> None:
        """The desktop has its system menu."""
        manager = _prepare_manager(None, [], processes=False, desktop=StubDesktop)
        self.assertTrue(manager.show_system_menu)
        self.assertFalse(manager.quit_when_empty)

    def test_by_id_or_by_name(self) -> None:
        """Applications are found by id or name."""
        self.install(
            AppEntry.of(Hello),
            replace(AppEntry.of(Hangs), id="dasha-github", name="Git"),
        )
        for given, expected in (
            ("hello", "hello"),
            ("HELLO", "hello"),
            ("dasha-github", "dasha-github"),
            ("git", "dasha-github"),
            ("GIT", "dasha-github"),
        ):
            with self.subTest(given=given):
                found = _startup([given])
                assert found is not None
                self.assertEqual(found.names, [expected])
        self.install(replace(AppEntry.of(Hello), id="git", name="Other"))
        found = _startup(["git"])
        assert found is not None
        self.assertEqual(found.names, ["git"])  # the id, not dasha-github's name
        found = _startup(["Git"], desktop=True, desktop_class=StubDesktop)
        assert found is not None
        self.assertEqual(found.names, ["git"])  # the id in another case

    def test_a_name_too_many_have(self) -> None:
        """An ambiguous name is refused."""
        self.install(
            replace(AppEntry.of(Hello), id="git-one", name="Git"),
            replace(AppEntry.of(Hangs), id="git-two", name="git"),
        )
        err = StringIO()
        with redirect_stderr(err):
            self.assertIsNone(_startup(["git"]))
        self.assertIn('more than one application is called "git"', err.getvalue())
        self.assertIn("git-one, git-two", err.getvalue())
        self.assertIn("by its id", err.getvalue())
        found = _startup(["git-two"])
        assert found is not None
        self.assertEqual(found.names, ["git-two"])

    def test_named_and_autostart_once(self) -> None:
        """An application named by name, and also autostart's, starts once."""
        self.install(AppEntry.of(Hello), AppEntry.of(Hangs))
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.toml"
            settings.write_text('autostart = ["hangs"]\n', encoding="utf-8")
            with mock.patch.object(registry, "SETTINGS_PATH", settings):
                found = _startup(
                    [AppEntry.of(Hangs).name, "Hello"],
                    desktop=True,
                    desktop_class=StubDesktop,
                )
        assert found is not None
        self.assertEqual(found.names, ["hangs", "hello"])

    def test_named_apps_leave_out_autostart(self) -> None:
        """Named applications leave out autostart."""
        self.install(AppEntry.of(Hello), AppEntry.of(Hangs))
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.toml"
            settings.write_text('autostart = ["hangs"]\n', encoding="utf-8")
            with mock.patch.object(registry, "SETTINGS_PATH", settings):
                named = _startup(["hello"])
                desktop = _startup([], desktop=True, desktop_class=StubDesktop)
                both = _startup(
                    ["hello", "hangs"], desktop=True, desktop_class=StubDesktop
                )
        assert named is not None and desktop is not None and both is not None
        self.assertEqual((named.names, desktop.names), (["hello"], ["hangs"]))
        self.assertEqual(both.names, ["hangs", "hello"])

    def test_what_it_could_not_say(self) -> None:
        """Unshown messages are printed."""
        manager = _prepare_manager(None, [], processes=False, desktop=StubDesktop)
        server = AppServer(manager)
        self.addCleanup(server.stop_all, 0)
        manager.server = server
        server.notices.append(("Cannot start", "Cannot start Hello:\nno such script"))
        err = StringIO()
        with redirect_stderr(err):
            _report_unsaid(manager)
        self.assertIn(
            "Cannot start: Cannot start Hello: no such script", err.getvalue()
        )

    def test_list_apps_with_none(self) -> None:
        """list-apps says when nothing is installed."""
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["list-apps"]), 0)
        self.assertIn("No applications are installed", out.getvalue())

    def test_short_options(self) -> None:
        """Each short option is the same as its long one."""
        short = _parse_arguments(
            ["-s", "keys.json", "-c", "colours.json", "-d", "16", "-m", "-k", "demo"]
        )
        long = _parse_arguments(
            [
                "--shortcuts",
                "keys.json",
                "--colours",
                "colours.json",
                "--colour-depth",
                "16",
                "--show-mouse",
                "--key-test",
                "demo",
            ]
        )
        self.assertEqual(short, long)
        self.assertEqual(short.colour_depth, "16")
        self.assertEqual(short.apps, ["demo"])
        out = StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            _parse_arguments(["-v"])
        self.assertIn("Dasha Framework", out.getvalue())

    def test_something_to_run_is_required(self) -> None:
        """Something to run is required."""
        isolated_home(self)
        for arguments in ([], ["--monochrome"], ["-d", "16", "-m"]):
            err = StringIO()
            with (
                self.subTest(arguments=arguments),
                redirect_stderr(err),
                self.assertRaises(SystemExit) as stopped,
            ):
                main(arguments)
            self.assertEqual(stopped.exception.code, 2)
            self.assertIn("usage: dasha", err.getvalue())
            self.assertIn("arguments are required: APP (desktop", err.getvalue())

    def test_desktop_or_alone(self) -> None:
        """``desktop`` first means the desktop."""
        cases: tuple[tuple[list[str], tuple[bool, list[str]]], ...] = (
            (["notepad"], (False, ["notepad"])),
            (["notepad", "demo"], (False, ["notepad", "demo"])),
            (["notepad", "desktop"], (False, ["notepad", "desktop"])),
            (["desktop"], (True, [])),
            (["Desktop", "notepad"], (True, ["notepad"])),
            (["desktop", "-m", "notepad", "demo"], (True, ["notepad", "demo"])),
        )
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                args = _parse_arguments(arguments)
                self.assertEqual((args.desktop, args.apps), expected)

    def test_what_needs_no_application(self) -> None:
        """The key test, and writing settings files, need none."""
        for arguments in (["-k"], ["--init-shortcuts"], ["--init-colours"]):
            with self.subTest(arguments=arguments):
                self.assertFalse(_parse_arguments(arguments).apps)
        self.assertFalse(_parse_arguments(["--init-theme", "Sea"]).desktop)

    def test_desktop_or_alone_started(self) -> None:
        """``dasha desktop`` runs the desktop; ``dasha APP`` runs APP alone."""
        isolated_home(self)
        self.install(AppEntry.of(Hello))
        runs = (started_desktop("hello"), started(main, ["hello"]))
        calls = [
            (code, prepare.call_args.args[1], prepare.call_args.kwargs["desktop"])
            for code, prepare, _ in runs
        ]
        self.assertEqual(calls, [(0, ["hello"], StubDesktop), (0, ["hello"], None)])

    def test_the_desktop_is_not_installed(self) -> None:
        """``dasha desktop`` says how to install it."""
        isolated_home(self)
        code, prepare, err = started(main, ["desktop"])
        self.assertEqual(code, 1)
        prepare.assert_not_called()
        self.assertIn("Dasha Desktop is not installed", err)
        self.assertIn("dasha get-app desktop", err)

    def test_the_installed_desktop(self) -> None:
        """The application installed as ``desktop`` is the desktop."""
        isolated_home(self)
        self.install(
            AppEntry("desktop", "Stub Desktop", "tests.support:StubDesktop"),
            AppEntry.of(Hello),
        )
        code, prepare, _ = started(main, ["desktop", "hello"])
        self.assertEqual(code, 0)
        self.assertIs(prepare.call_args.kwargs["desktop"], StubDesktop)
        self.assertEqual(list(prepare.call_args.kwargs["entries"]), ["hello"])

    def test_a_desktop_that_cannot_run(self) -> None:
        """The command line says why."""
        isolated_home(self)
        good = AppEntry("desktop", "Stub Desktop", "tests.support:StubDesktop")
        for entry, words in (
            (replace(good, venv="/venv"), "virtual environment"),
            (replace(good, target="tests.hosted_apps:Hello"), "is not a desktop"),
            (replace(good, target="missing_module_xyz:App"), "ModuleNotFoundError"),
        ):
            with self.subTest(words=words):
                write_manifest(entry, registry.MANIFEST_FOLDER)
                code, prepare, err = started(main, ["desktop"])
                self.assertEqual(code, 1)
                prepare.assert_not_called()
                self.assertIn("the desktop could not be started", err)
                self.assertIn(words, err)

    def test_unknown_app(self) -> None:
        """An unknown name is reported."""
        err = StringIO()
        isolated_home(self)
        with redirect_stderr(err):
            self.assertEqual(main(["solitaire"]), 1)
        self.assertIn("no application called solitaire", err.getvalue())
        self.assertIn("none are installed", err.getvalue())


class ProblemTests(unittest.TestCase):
    """Each problem is said, and most stop the desktop starting."""

    def setUp(self) -> None:
        self.home = isolated_home(self)
        for patcher in (
            mock.patch.object(style, "terminal_has_colours", return_value=True),
            mock.patch.object(theme, "no_colour_set", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_file_that_cannot_be_written(self) -> None:
        """A default file that cannot be written is said."""
        blocker = self.home / "blocker"
        blocker.write_text("", "utf-8")
        errors = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(errors):
            code = main(["--init-shortcuts", "--shortcuts", str(blocker / "keys.json")])
        self.assertEqual(code, 1)
        self.assertIn("cannot write", errors.getvalue())

    def test_a_colours_file_that_is_not_there(self) -> None:
        """A colours file named but missing stops it."""
        missing = self.home / "missing.json"
        code, desktop, err = started_desktop("--colours", str(missing))
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err)
        desktop.assert_not_called()

    def test_a_theme_setting_that_cannot_be_read(self) -> None:
        """A broken theme setting stops it."""
        with mock.patch.object(
            registry,
            "read_theme_setting",
            side_effect=registry.ManifestError("theme is not a string"),
        ):
            code, desktop, err = started_desktop()
        self.assertEqual(code, 1)
        self.assertIn("theme is not a string", err)
        desktop.assert_not_called()

    def test_options_that_cannot_be_remembered(self) -> None:
        """Options that cannot be saved are said; the desktop still starts."""
        with mock.patch.object(
            registry, "save_show_mouse_setting", side_effect=OSError("read-only")
        ):
            code, desktop, err = started_desktop("--show-mouse")
        self.assertEqual(code, 0)
        self.assertIn("the settings could not be saved", err)
        desktop.assert_called_once()

    def test_a_terminal_that_cannot_be_used(self) -> None:
        """A terminal that cannot be taken over is said."""
        terminal = mock.MagicMock()
        terminal.isatty.return_value = True
        errors = StringIO()
        with (
            mock.patch("dasha.__main__.Terminal", side_effect=OSError("no console")),
            mock.patch.object(sys, "stdin", terminal),
            mock.patch.object(sys, "stdout", terminal),
            redirect_stderr(errors),
        ):
            code = run_desktop([])
        self.assertEqual(code, 1)
        self.assertIn("no console", errors.getvalue())

    def test_errors_in_the_desktop_fail_the_command(self) -> None:
        """Errors the desktop survived make the exit code 1."""
        with mock.patch("dasha.__main__._report_errors", return_value=True):
            code, _, _ = started_desktop()
        self.assertEqual(code, 1)

    def test_files_given_are_the_desktops(self) -> None:
        """The shortcuts and colours files given are the ones Settings uses."""
        paths = (Path("keys.json"), Path("colours.json"))
        manager = _prepare_manager(
            None, [], processes=False, entries={}, paths=paths, desktop=StubDesktop
        )
        self.assertEqual((manager.shortcuts_path, manager.colours_path), paths)


if __name__ == "__main__":
    unittest.main()
