"""The Applications page of the Configuration dialog."""

import os
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dasha import install, receipts, registry
from dasha.dialog import Dialog, confirm, question
from dasha.filedialog import FileDialog
from dasha.menu import Menu, MenuItem, separator
from dasha.shortcuts import Shortcuts
from dasha.registry import (
    DESKTOP_ID,
    AppEntry,
    ManifestError,
    is_script,
    slug,
    venv_python,
)
from dasha.widgets import Button, CheckBoxes, Column, Label, Table, TextBox, Widget
from dasha.widgets.tabs import TabPage

from dasha_desktop.browse import BrowseDialog
from dasha_desktop.rundialog import RunDialog
from dasha_desktop.settings.cataloguelist import CataloguesDialog

if TYPE_CHECKING:
    from dasha_desktop.settings import ConfigurationDialog


class InstallDialog(RunDialog):
    """Asks what to install."""

    OPTIONS_HEIGHT = 8

    def __init__(self) -> None:
        super().__init__()
        self.title = "Install"
        self.status = "Install an application, for the Applications menu"
        self.options.add(Label("Name in the menu", 5, 2))
        self.name_box = self.options.add(
            TextBox(
                5, 24, 24, name="app_name", status="Blank: from the class or script"
            )
        )
        self.options.add(Label("Group (a submenu)", 6, 2))
        self.group_box = self.options.add(
            TextBox(6, 24, 24, name="group", status="Blank: listed on its own")
        )
        self.options.add(Label("Single Instance", 7, 2))
        self.single = self.options.add(
            CheckBoxes(
                ["&Enabled"],
                7,
                24,
                checked=[0],
                name="single_instance",
                status="Only one copy of the application runs at a time",
            )
        )

    def accept(self) -> None:
        super().accept()
        if self.entry is None:
            return
        name = self.name_box.text.strip() or self.entry.name
        self.entry = replace(
            self.entry,
            id=slug(name),
            name=name,
            group=self.group_box.text.strip(),
            single_instance=self.single.checked[0],
        )


class EditDialog(Dialog):
    """Asks for new settings for an installed application.

    :param entry: The application.
    :param from_catalogue: Whether it was installed from a catalogue.
    :param own_venv: Whether the catalogue made its virtual environment.
    """

    def __init__(
        self, entry: AppEntry, *, from_catalogue: bool = False, own_venv: bool = False
    ) -> None:
        super().__init__(
            "Edit", 60, 13, status="Change how an installed application starts"
        )
        self.original = entry
        self.entry: AppEntry | None = None
        """The application as changed, once answered ``"ok"``."""
        self.own_venv = own_venv
        self.add(Label(f"Id: {entry.id}", 0, 1))
        self.add(Label(f"Runs: {self._shortened(entry.target)}", 1, 1, name="runs"))
        self.add(Label("Name in the menu", 3, 1))
        self.name_box = self.add(
            TextBox(3, 22, 24, text=entry.name, name="app_name", status="Its menu name")
        )
        self.add(Label("Group (a submenu)", 4, 1))
        self.group_box = self.add(
            TextBox(
                4,
                22,
                24,
                text=entry.group,
                name="group",
                status="Blank: listed on its own",
            )
        )
        self.add(Label("Single Instance", 5, 1))
        self.single = self.add(
            CheckBoxes(
                ["&Enabled"],
                5,
                22,
                checked=[0] if entry.single_instance else [],
                name="single_instance",
                status="Only one copy of the application runs at a time",
            )
        )
        self.add(Label("Virtual environment", 6, 1))
        if own_venv:
            self.venv_box: TextBox | None = None
            self.add(Label(Path(entry.venv or "").name[:34], 6, 23, name="venv_name"))
        else:
            self.venv_box = self.add(
                TextBox(
                    6,
                    22,
                    20,
                    text=entry.venv or "",
                    name="venv",
                    status="Blank: runs with the Python that runs Dasha",
                )
            )
            self.add(
                Button("&Browse...", 6, 43, action=self._browse_venv, name="browse")
            )
        self.info = self.add(Label("", 8, 1, name="info"))
        if own_venv:
            self.info.text = "The catalogue looks after its environment"
        elif from_catalogue:
            self.info.text = "Updates keep what you change here"
        self.add(Button("&OK", 9, 14, result="ok", default=True, name="ok"))
        self.add(Button("&Cancel", 9, 30, result="cancel", name="cancel"))

    @staticmethod
    def _shortened(text: str, width: int = 50) -> str:
        """The end of a long text, which is the part that tells it apart.

        :param text: The text.
        :param width: The most columns.
        """
        return text if len(text) <= width else "..." + text[-(width - 3) :]

    def _browse_venv(self, button: Button) -> None:
        del button
        manager, box = self.manager, self.venv_box
        if manager is None or box is None:
            return
        start = box.text.strip()
        dialog = FileDialog(
            "Choose a virtual environment's pyvenv.cfg",
            directory=start if start and os.path.isdir(start) else ".",
            filters=[("Virtual environments", "pyvenv.cfg")],
            must_exist=True,
        )
        if manager.execute(dialog) == "ok":
            box.text = os.path.dirname(dialog.path)

    def button_pressed(self, button: Widget) -> None:
        """End only once what is asked for can be used.

        :param button: The button pressed.
        """
        if button.name == "ok":
            self.accept()
        else:
            super().button_pressed(button)

    def _venv(self) -> str | None | bool:
        """The virtual environment to use, ``None`` for none, or ``False``."""
        if self.venv_box is None:
            return self.original.venv
        text = self.venv_box.text.strip()
        if not text or text == self.original.venv:
            return text or None
        venv = str(Path(text).expanduser().resolve())
        if not registry.venv_python(venv).exists():
            self.info.text = "No Python in that virtual environment"
            return False
        return venv

    def accept(self) -> None:
        """Check the changes and answer, or show a problem."""
        name = self.name_box.text.strip()
        if not name:
            self.info.text = "A name is needed"
            return
        venv = self._venv()
        if venv is False:
            return
        assert not isinstance(venv, bool)
        target = self.original.target
        if venv != self.original.venv and not is_script(target):
            python = venv_python(venv) if venv else None
            if not install.module_found(target.partition(":")[0], python):
                self.info.text = "That environment cannot import it"
                return
        self.entry = replace(
            self.original,
            name=name,
            group=self.group_box.text.strip(),
            single_instance=self.single.checked[0],
            venv=venv,
        )
        self.result = "ok"


MENU_NAME_WIDTH = 20
"""The most characters of an application's name in its context menu."""


class ApplicationsTable(Table):
    """The installed applications, with a context menu for the one pointed at."""

    def __init__(self, *args: Any, **options: Any) -> None:
        super().__init__(*args, **options)
        self.menu_for: Callable[[], tuple[str, list[MenuItem]] | None] | None = None
        """The name and choices of the highlighted application, or ``None``."""
        self._menu = Menu("Application")
        self.context_menu = self._menu

    def point_at(self, row: int, column: int) -> None:
        """Highlight the application that a right-click is on, and make its menu.

        :param row: Row clicked.
        :param column: Column clicked.
        """
        super().point_at(row, column)
        on_a_row = self.index_at(row - self.rect.row, column - self.rect.column)
        self._fill(on_a_row is not None)

    def popup_menu(self, shortcuts: Shortcuts) -> Menu | None:
        """The menu for the highlighted application.

        :param shortcuts: Key bindings shown in the menu.
        """
        del shortcuts
        self._fill(bool(self.order))
        return self.context_menu

    def _fill(self, on_a_row: bool) -> None:
        """Put the menu's items in place.

        :param on_a_row: Whether the menu is for an application: there is no
            menu for a click that is not on one.
        """
        make = self.menu_for
        # pylint: disable-next=not-callable
        found = make() if on_a_row and make is not None else None
        if found is None:
            self._menu.items = []
            return
        name, choices = found
        if len(name) > MENU_NAME_WIDTH:
            name = name[: MENU_NAME_WIDTH - 1] + "\N{HORIZONTAL ELLIPSIS}"
        # The name is only a heading, so it has no action, and is greyed out.
        heading = MenuItem(name.replace("&", "&&"))
        self._menu.items = [heading, separator(), *choices]


class ApplicationsPage:  # pylint: disable=too-few-public-methods
    """Installed applications, with Install, Edit and Uninstall.

    :param dialog: The Configuration dialog.
    :param page: Its tab page.
    """

    def __init__(self, dialog: "ConfigurationDialog", page: TabPage) -> None:
        self.dialog = dialog
        self.manager = dialog.desktop_manager
        self.entries: list[AppEntry] = []
        self.table = page.add(
            ApplicationsTable(
                [
                    Column("Id", 14),
                    Column("Name", 18),
                    Column("Group", 12),
                    Column("Runs", 24),
                ],
                0,
                0,
                72,
                10,
                on_choose=self._edit,
                name="applications",
                status="The installed applications (Enter edits one)",
            )
        )
        self.table.menu_for = self._menu_for
        page.add(Button("I&nstall...", 11, 0, action=self._install, name="install"))
        page.add(
            Button(
                "&Edit...",
                11,
                15,
                action=self._edit,
                name="edit",
                status="Change an application's name, group or virtual environment",
            )
        )
        page.add(Button("&Uninstall", 11, 27, action=self._uninstall, name="uninstall"))
        page.add(
            Button(
                "&Browse...",
                11,
                41,
                action=self._browse,
                name="browse",
                status="Find applications to install, in the catalogue",
            )
        )
        page.add(
            Button(
                "Cata&logues...",
                11,
                55,
                action=self._catalogues,
                name="catalogues",
                status="Choose where applications are found",
            )
        )
        page.add(Label("Installing, editing and uninstalling happen at once.", 13, 1))
        self.refresh()

    def refresh(self) -> None:
        """Show the applications installed now."""
        entries, _ = registry.load_manifests(registry.MANIFEST_FOLDER)
        self.entries = sorted(
            (entry for entry in entries if entry.id != DESKTOP_ID),
            key=lambda entry: entry.id,
        )
        self.table.set_rows(
            [entry.id, entry.name, entry.group, entry.target] for entry in self.entries
        )

    def _install(self, button: Widget) -> None:
        del button
        dialog = InstallDialog()
        if self.dialog.ask(dialog) != "ok" or dialog.entry is None:
            return
        entry = dialog.entry
        if entry.id == DESKTOP_ID:
            self.dialog.problem(
                "Install",
                f'Its id would be "{entry.id}", which is\n'
                "Dasha Desktop's own. Give it another name.",
            )
            return
        path = registry.MANIFEST_FOLDER / f"{entry.id}.toml"
        if path.exists():
            replacing = confirm(
                "Install", f'"{entry.id}" is installed already.\nReplace it?'
            )
            if self.dialog.ask(replacing) != "ok":
                return
        module = entry.target.partition(":")[0]
        python = venv_python(entry.venv) if entry.venv else None
        if not is_script(entry.target) and not install.module_found(module, python):
            where = "its virtual environment" if entry.venv else "Dasha Framework"
            self.dialog.problem("Install", f"{module} cannot be imported by {where}.")
            return
        try:
            installed = registry.read_manifest(
                registry.write_manifest(entry, registry.MANIFEST_FOLDER)
            )
        except (OSError, ManifestError) as error:
            self.dialog.problem("Install", f"It could not be installed:\n{error}")
            return
        self.manager.register(installed)
        self._changed()

    def _menu_for(self) -> tuple[str, list[MenuItem]] | None:
        """The name and choices of the highlighted application's menu."""
        index = self.table.value
        if not isinstance(index, int):
            return None
        return self.entries[index].name, [
            MenuItem("&Edit...", partial(self._edit, self.table), status="Change it"),
            MenuItem(
                "&Uninstall", partial(self._uninstall, self.table), status="Remove it"
            ),
        ]

    def _edit(self, button: Widget) -> None:
        del button
        index = self.table.value
        if not isinstance(index, int):
            return
        entry = self.entries[index]
        receipt = receipts.read_receipt(entry.id)
        dialog = EditDialog(
            entry,
            from_catalogue=receipt is not None,
            own_venv=receipt is not None and receipt.venv,
        )
        if self.dialog.ask(dialog) != "ok" or dialog.entry is None:
            return
        try:
            saved = install.save_edit(entry, dialog.entry)
        except (OSError, ManifestError) as error:
            self.dialog.problem("Edit", f"It could not be changed:\n{error}")
            return
        self.manager.register(saved)
        self._changed()
        self.table.move_to(self.table.order.index(self._row_of(entry.id)))

    def _row_of(self, app_id: str) -> int:
        """Where an application is in the list.

        :param app_id: Its id.
        """
        return next(n for n, entry in enumerate(self.entries) if entry.id == app_id)

    def _uninstall(self, button: Widget) -> None:
        del button
        index = self.table.value
        if not isinstance(index, int):
            return
        entry = self.entries[index]
        answers = [("&Uninstall", "uninstall")]
        own = install.made_venv(entry)
        if own is not None and not install.venv_shared(own, entry.id):
            answers.append(("Also &delete its environment", "venv"))
        answers.append(("&Cancel", "cancel"))
        answer = self.dialog.ask(
            question("Uninstall", f"Uninstall {entry.name} ({entry.id})?", answers)
        )
        if answer not in ("uninstall", "venv"):
            return
        try:
            install.remove_application(entry.id, remove_venv=answer == "venv")
        except (OSError, ManifestError) as error:
            self.dialog.problem("Uninstall", f"It could not be uninstalled:\n{error}")
            return
        self.manager.unregister(entry.id)
        self._changed()

    def _browse(self, button: Widget) -> None:
        del button
        self.dialog.ask(BrowseDialog(self.manager, on_installed=self._installed))
        self._changed()

    def _catalogues(self, button: Widget) -> None:
        del button
        self.dialog.ask(CataloguesDialog(self.manager))

    def _installed(self, app_id: str) -> None:
        """Offer an application that the catalogue installed.

        :param app_id: Its id.
        """
        try:
            entry = registry.read_manifest(registry.MANIFEST_FOLDER / f"{app_id}.toml")
        except ManifestError:
            return
        self.manager.register(entry)
        self.refresh()

    def _changed(self) -> None:
        self.refresh()
        self.dialog.behaviour.refresh()
