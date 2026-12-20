"""Tests for what an update keeps of an application the user edited."""

import json
from dataclasses import replace
from typing import Any

from dasha import install, receipts, registry
from dasha.catalogue import Source
from dasha.registry import read_manifest
from tests.test_appstore import Store, make_entry


class EditedReceiptTests(Store):
    """What the receipt keeps of the user's changes."""

    def receipt(self, **changes: Any) -> receipts.Receipt:
        """A receipt.

        :param changes: Fields to set.
        """
        data: dict[str, Any] = {
            "id": "hello",
            "version": "1.0.0",
            "catalogue": "https://example.com/index.json",
            "source": Source(kind="pypi", package="dasha-hello"),
            "installed": "2026-12-19T10:00:00Z",
        }
        return receipts.Receipt(**{**data, **changes})

    def test_edits_are_kept(self) -> None:
        """What the user changed is written, and only when there is some."""
        plain = json.loads(receipts.receipt_text(self.receipt()))
        self.assertNotIn("edited", plain)
        edited = self.receipt(edited=("name", "group"))
        receipts.write_receipt(edited)
        self.assertEqual(receipts.read_receipt("hello"), edited)

    def test_edits_that_are_not_settings_are_ignored(self) -> None:
        """A receipt from another version, or a bad one, still reads."""
        good = json.loads(receipts.receipt_text(self.receipt()))
        for edited, expected in (
            (["name", "target", 3], ("name",)),
            ("name", ()),
            ({"name": True}, ()),
        ):
            found = receipts.parse_receipt(
                "hello", json.dumps({**good, "edited": edited})
            )
            assert found is not None
            self.assertEqual(found.edited, expected)


class EditedUpdateTests(Store):
    """Updating and removing what the user edited."""

    def edit(self, **changes: Any) -> None:
        """Change the installed application, as Settings does.

        :param changes: The settings to change.
        """
        old = read_manifest(self.root / "apps" / "hello.toml")
        install.save_edit(old, replace(old, **changes))

    def test_an_update_keeps_what_you_changed(self) -> None:
        """A name, group or single instance you set is not put back."""
        self.get("hello", "--yes")
        self.edit(name="My Hello", group="Mine")
        self.entries = [
            make_entry(
                version="2.0.0", name="Hello 2", group="Theirs", single_instance=True
            )
        ]
        code, _, _ = self.command("update-apps", "--yes")
        self.assertEqual(code, 0)
        manifest = read_manifest(self.root / "apps" / "hello.toml")
        self.assertEqual((manifest.name, manifest.group), ("My Hello", "Mine"))
        # What you did not change follows the catalogue.
        self.assertTrue(manifest.single_instance)
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual((found.version, found.edited), ("2.0.0", ("name", "group")))

    def test_edits_pile_up(self) -> None:
        """A second edit adds to the first, and changing nothing records nothing."""
        self.get("hello", "--yes")
        self.edit(name="My Hello")
        self.edit(group="Mine")
        self.edit(group="Mine")
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(found.edited, ("name", "group"))

    def test_reinstalling_keeps_them_too(self) -> None:
        """Get with the same version, as Reinstall does."""
        self.get("hello", "--yes")
        self.edit(name="My Hello")
        self.assertEqual(self.get("hello", "--yes", "--force")[0], 0)
        self.assertEqual(
            read_manifest(self.root / "apps" / "hello.toml").name, "My Hello"
        )

    def test_your_environment_gives_way_to_the_catalogues(self) -> None:
        """An update that needs an environment uses its own, not yours."""
        self.get("hello", "--yes")
        mine = self.make_venv("mine")
        self.edit(venv=str(mine), name="My Hello")
        self.entries = [make_entry("pypi", version="2.0.0")]
        code, _, _ = self.command("update-apps", "--yes")
        self.assertEqual(code, 0)
        manifest = read_manifest(self.root / "apps" / "hello.toml")
        self.assertEqual(manifest.venv, str(self.root / "venvs" / "hello"))
        self.assertEqual(manifest.name, "My Hello")
        found = receipts.read_receipt("hello")
        assert found is not None
        self.assertEqual(found.edited, ("name",))

    def test_your_environment_stays_for_an_application_without_one(self) -> None:
        """A script that has none runs in the one you chose, after an update."""
        self.get("hello", "--yes")
        mine = self.make_venv("mine")
        self.edit(venv=str(mine))
        self.entries = [make_entry(version="2.0.0")]
        self.command("update-apps", "--yes")
        manifest = read_manifest(self.root / "apps" / "hello.toml")
        self.assertEqual(manifest.venv, str(mine))

    def test_a_manifest_that_has_gone_is_no_trouble(self) -> None:
        """Edits are not looked for in a manifest that cannot be read."""
        self.get("hello", "--yes")
        self.edit(name="My Hello")
        (self.root / "apps" / "hello.toml").write_text("not = [toml", "utf-8")
        self.entries = [make_entry(version="2.0.0")]
        self.assertEqual(self.command("update-apps", "--yes")[0], 0)
        self.assertEqual(read_manifest(self.root / "apps" / "hello.toml").name, "Hello")

    def test_an_environment_that_another_uses_stays(self) -> None:
        """Deleting one would break the other."""
        self.entries = [make_entry(requirements=["rich==13.7.0"])]
        self.get("hello", "--yes")
        venv = self.root / "venvs" / "hello"
        registry.write_manifest(
            registry.AppEntry("other", "Other", "other.py", venv=str(venv)),
            registry.MANIFEST_FOLDER,
        )
        code, out, _ = self.command("uninstall-app", "hello")
        self.assertEqual(code, 0)
        self.assertIn("another application uses it", out)
        self.assertTrue(venv.exists())
        # Once it is the last, it goes with it.
        self.assertFalse(install.venv_shared(venv, "other"))
