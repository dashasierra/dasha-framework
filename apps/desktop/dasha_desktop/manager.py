"""The desktop's presentation manager."""

from collections.abc import Iterable, Mapping
from pathlib import Path

from dasha.application import Application
from dasha.desktop import Desktop
from dasha.manager import PresentationManager
from dasha.menu import MenuItem
from dasha.registry import DESKTOP_ID, AppEntry
from dasha.shortcuts import Shortcuts
from dasha.window import Window

from dasha_desktop import __version__
from dasha_desktop.rundialog import RunDialog
from dasha_desktop.settings import ConfigurationDialog

HELP_PAGES = Path(__file__).parent / "helppages"
"""Dasha Desktop's help pages."""


class DesktopManager(PresentationManager):
    """A presentation manager with Config..., Run... and the desktop's help.

    :param desktop: The background, or ``None`` for the default.
    :param windows: Windows to start with.
    :param shortcuts: Key bindings, or ``None`` for the defaults.
    """

    about_title = "About Dasha Desktop"
    about_message = (
        f"Dasha Desktop - {__version__}\n"
        "\n"
        "https://github.com/dashasierra/dasha-framework"
    )
    exit_message = (
        "Warning: Shutting down Dasha Desktop will\nclose all open applications."
    )
    exit_status = "Press Shutdown to close Dasha Desktop"
    program_name = "Dasha Desktop"
    no_application = "Dasha Desktop"
    help_folder = HELP_PAGES

    def __init__(
        self,
        desktop: Desktop | None = None,
        windows: Iterable[Window] = (),
        shortcuts: Shortcuts | None = None,
    ) -> None:
        super().__init__(desktop, windows, shortcuts)
        config_item = MenuItem(
            "&Config...",
            self.configuration_dialog,
            status="Changes the colours, keys, desktop and applications",
        )
        run_item = MenuItem(
            "&Run...",
            self.run_dialog,
            status="Runs a Python script or module as an application, once",
        )
        self.system_menu.items[0:0] = [config_item, run_item]
        # The help key is only shown: it is the active application's while
        # there is one, and a menu item that handled it would take it.
        self._contents_item = MenuItem(
            "&Contents",
            self.show_desktop_help,
            self.shortcuts.hint("help"),
            "How to use Dasha Desktop",
            shows_key_only=True,
        )
        self.help_menu.items.append(self._contents_item)

    def set_shortcuts(self, shortcuts: Shortcuts) -> None:
        super().set_shortcuts(shortcuts)
        self._contents_item.shortcut = shortcuts.hint("help")

    def register(
        self,
        applications: (
            "type[Application] | AppEntry | Mapping[str, type[Application]]"
            " | Iterable[AppEntry]"
        ),
    ) -> None:
        super().register(applications)
        # Installed from a catalogue, say, the desktop is offered like any
        # other application, but cannot run on itself.
        if DESKTOP_ID in self.registry:
            self.unregister(DESKTOP_ID)

    def configuration_dialog(self) -> None:
        """Show the Configuration dialog."""
        if self.can_show_dialogs:
            self.execute(ConfigurationDialog(self))

    def run_dialog(self) -> None:
        """Show the Run dialog."""
        if not self.can_show_dialogs:
            return
        dialog = RunDialog()
        if self.execute(dialog) == "ok" and dialog.entry is not None:
            self.start(dialog.entry)
