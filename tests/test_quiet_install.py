"""Tests for installing while the desktop has the screen."""

import subprocess
from unittest import mock

from dasha import appstore, install
from tests.test_appstore import URL, Store, make_entry


class QuietTests(Store):
    """Installing while the desktop has the screen."""

    def install(self, *, quiet: bool) -> None:
        """Install a package.

        :param quiet: Whether to keep the output off the screen.
        """
        entry = make_entry("pypi")
        appstore.install_entry(
            entry, catalogue_url=URL, progress=lambda text: None, quiet=quiet
        )

    def test_nothing_is_printed_or_read(self) -> None:
        """pip's output is kept, and pip is given no keyboard."""
        make = self.patch_call(install, "make_venv", side_effect=Store.make_venv_here)
        self.install(quiet=True)
        self.assertTrue(make.call_args.kwargs["quiet"])
        options = self.pip.call_args.kwargs
        self.assertTrue(options["capture_output"])
        self.assertEqual(options["stdin"], subprocess.DEVNULL)

    def test_not_quiet_by_default(self) -> None:
        """At a command prompt pip talks to the person."""
        make = self.patch_call(install, "make_venv", side_effect=Store.make_venv_here)
        self.install(quiet=False)
        self.assertFalse(make.call_args.kwargs["quiet"])
        options = self.pip.call_args.kwargs
        self.assertNotIn("capture_output", options)
        self.assertIsNone(options["stdin"])

    def test_why_pip_failed(self) -> None:
        """The end of its output goes in the message, made safe to show."""
        self.pip.side_effect = lambda *a, **k: mock.Mock(
            returncode=1,
            stdout="Collecting x\n",
            stderr="\x1b[31mERROR: no matching\x1b[0m\nERROR: distribution\n",
        )
        with self.assertRaises(appstore.StoreError) as caught:
            self.install(quiet=True)
        message = str(caught.exception)
        self.assertIn("pip could not install everything: ", message)
        self.assertIn("ERROR: no matching", message)
        self.assertIn("ERROR: distribution", message)
        self.assertNotIn("\x1b", message)

    def test_only_the_end_of_it(self) -> None:
        """Three lines, each cut short."""
        noise = "".join(f"line {n}\n" for n in range(10)) + "x" * 300 + "\n"
        self.pip.side_effect = lambda *a, **k: mock.Mock(
            returncode=1, stdout=noise, stderr=""
        )
        with self.assertRaises(appstore.StoreError) as caught:
            self.install(quiet=True)
        message = str(caught.exception)
        self.assertIn("line 9", message)
        self.assertNotIn("line 6", message)
        self.assertLess(len(message), 250)
