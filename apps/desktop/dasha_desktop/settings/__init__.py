"""The Configuration dialog."""

from pathlib import Path
from typing import TYPE_CHECKING

from dasha import registry, theme
from dasha.canvas import Rect
from dasha.config import write_atomically
from dasha.dialog import Dialog, confirm, information
from dasha.shortcuts import Shortcuts
from dasha.style import COLOUR_DEPTHS
from dasha.widgets import (
    Button,
    ComboBox,
    Label,
    ListBox,
    SpinBox,
    Switch,
    Tabs,
    Widget,
)
from dasha.widgets.tabs import TabPage

from dasha_desktop.settings.applications import (
    ApplicationsPage,
    EditDialog,
    InstallDialog,
)
from dasha_desktop.settings.appearance import ThemePage
from dasha_desktop.settings.colours import ColourDialog
from dasha_desktop.settings.keys import KeyDialog, ShortcutsPage
from dasha_desktop.settings.lists import stay_open

if TYPE_CHECKING:
    from dasha.manager import PresentationManager

__all__ = [
    "ApplicationsPage",
    "BehaviourPage",
    "ColourDialog",
    "ConfigurationDialog",
    "EditDialog",
    "InstallDialog",
    "KeyDialog",
    "ShortcutsPage",
    "ThemePage",
]

DEPTH_NAMES = ["Automatic", "16 colours (CGA)", "256 colours", "24-bit colour"]
"""Colour depth labels."""


class BehaviourPage:
    """The Behaviour page of the Configuration dialog.

    :param dialog: The Configuration dialog.
    :param page: Its tab page.
    """

    def __init__(self, dialog: "ConfigurationDialog", page: TabPage) -> None:
        self.dialog = dialog
        self.manager = manager = dialog.desktop_manager
        self._saved_animations = manager.animations
        try:
            self._saved_autostart = registry.read_autostart(manager.settings_path)
        except registry.ManifestError:
            self._saved_autostart = []
        self._saved_depth = manager.colour_depth
        self._saved_show_mouse = manager.show_mouse
        self._saved_wait = round(manager.escape_timeout * 1000)
        self._saved_delay = round(manager.submenu_delay * 1000)
        self.animations = page.add(
            Switch(
                "A&nimations: menus drop down, and windows zoom",
                0,
                1,
                on=manager.animations,
                on_change=lambda switch: manager.set_animations(
                    switch.on, remember=False
                ),
                name="animations",
            )
        )
        page.add(Label("Applications to start with the desktop", 2, 1))
        page.add(Label("(Space chooses each one)", 3, 1))
        self.ids: list[str] = []
        self.autostart = page.add(
            ListBox(
                [],
                4,
                1,
                40,
                10,
                multiple=True,
                on_choose=stay_open,
                name="autostart",
                status="Space chooses an application to start with the desktop",
            )
        )
        self.empty = page.add(Label("", 4, 43, name="no_applications"))
        page.add(Label("Display Colour Depth", 5, 43))
        self.depth = page.add(
            ComboBox(
                DEPTH_NAMES,
                6,
                43,
                26,
                on_change=lambda box: manager.set_colour_depth(self.chosen_depth),
                name="colour_depth",
                status="Automatic: in 24-bit colour, if the terminal seems able to",
            )
        )
        self.depth.set_items(DEPTH_NAMES, COLOUR_DEPTHS.index(manager.colour_depth))
        self.show_mouse = page.add(
            Switch(
                "Show the &mouse",
                8,
                43,
                on=manager.show_mouse,
                on_change=lambda switch: manager.set_show_mouse(
                    switch.on, remember=False
                ),
                name="show_mouse",
                status="Inverts the cell under the mouse, for terminals that "
                "show no pointer",
            )
        )
        page.add(Label("Escape waits for a key (ms)", 10, 43))
        self.escape_wait = page.add(
            SpinBox(
                11,
                43,
                8,
                minimum=registry.ESCAPE_TIMEOUT_RANGE.start,
                maximum=registry.ESCAPE_TIMEOUT_RANGE.stop - 1,
                value=self._saved_wait,
                step=10,
                on_change=lambda box: setattr(
                    manager, "escape_timeout", box.value / 1000
                ),
                name="escape_timeout",
                status="How long after Escape to wait for the rest of a key: "
                "raise it over a slow connection",
            )
        )
        page.add(Label("Submenu delay (ms)", 12, 43))
        self.submenu_delay = page.add(
            SpinBox(
                13,
                43,
                8,
                minimum=registry.SUBMENU_DELAY_RANGE.start,
                maximum=registry.SUBMENU_DELAY_RANGE.stop - 1,
                value=self._saved_delay,
                step=50,
                on_change=lambda box: manager.set_submenu_delay(box.value / 1000),
                name="submenu_delay",
                status="How long the mouse rests on a submenu in a context menu "
                "before it opens: 0 opens it at once",
            )
        )
        self.refresh(self._saved_autostart)

    @property
    def chosen_depth(self) -> str:
        """The colour depth chosen (one of ``style.COLOUR_DEPTHS``)."""
        return COLOUR_DEPTHS[self.depth.value]

    @property
    def chosen(self) -> list[str]:
        """The ids of the applications chosen to start with the desktop."""
        return [self.ids[index] for index in sorted(self.autostart.selected)]

    def refresh(self, chosen: list[str] | None = None) -> None:
        """Offer the known applications.

        :param chosen: Applications to choose, or ``None`` to keep.
        """
        chosen = self.chosen if chosen is None else chosen
        entries = sorted(self.manager.registry.values(), key=lambda e: e.name.lower())
        self.ids = [entry.id for entry in entries]
        self.autostart.selected = set()
        self.autostart.set_items(entry.name for entry in entries)
        self.autostart.selected = {
            index for index, app_id in enumerate(self.ids) if app_id in chosen
        }
        self.empty.text = "" if entries else "(None installed)"

    def save(self) -> bool:
        """Save the behaviour settings; return whether all went well."""
        path = self.manager.settings_path
        try:
            if self.animations.on != self._saved_animations:
                registry.save_animations_setting(self.animations.on, path)
                self._saved_animations = self.animations.on
            if self.chosen != self._saved_autostart:
                registry.save_autostart_setting(self.chosen, path)
                self._saved_autostart = self.chosen
            if self.chosen_depth != self._saved_depth:
                registry.save_colour_depth_setting(self.chosen_depth, path)
                self._saved_depth = self.chosen_depth
            if self.show_mouse.on != self._saved_show_mouse:
                registry.save_show_mouse_setting(self.show_mouse.on, path)
                self._saved_show_mouse = self.show_mouse.on
            if self.escape_wait.value != self._saved_wait:
                registry.save_escape_timeout_setting(self.escape_wait.value, path)
                self._saved_wait = self.escape_wait.value
            if self.submenu_delay.value != self._saved_delay:
                registry.save_submenu_delay_setting(self.submenu_delay.value, path)
                self._saved_delay = self.submenu_delay.value
        except OSError as error:
            self.dialog.problem(
                "Configuration", f"The settings could not be saved:\n{error}"
            )
            return False
        return True


class ConfigurationDialog(Dialog):
    """Tabs of configuration with OK, Cancel and Apply.

    :param manager: The presentation manager.
    """

    WIDTH = 76
    HEIGHT = 22
    """The dialog's size, which fits a screen of 80 by 24."""

    def __init__(self, manager: "PresentationManager") -> None:
        super().__init__(
            "Configuration",
            self.WIDTH,
            self.HEIGHT,
            status="Changes show at once: OK keeps them, and Cancel puts them back",
        )
        self.desktop_manager = manager
        """The desktop whose settings these are."""
        self._snapshot = self._now()
        self.tabs = self.add(Tabs(0, 1, 72, 17, name="tabs"))
        self.theme = ThemePage(self, self.tabs.add_page("&Theme"))
        self.shortcuts = ShortcutsPage(self, self.tabs.add_page("&Shortcuts"))
        self.behaviour = BehaviourPage(self, self.tabs.add_page("&Behaviour"))
        self.applications = ApplicationsPage(self, self.tabs.add_page("Appl&ications"))
        self.help = "configuration"
        for page, slug in zip(
            self.tabs.pages, ("theme", "shortcuts", "behaviour", "applications")
        ):
            page.help = f"configuration#{slug}"
        if manager.colours_locked:
            # NO_COLOR: no colours to change. Shortcuts shows instead.
            self.tabs.disable(0)
        buttons = [
            Button("&OK", 18, 0, result="ok", default=True, name="ok"),
            Button("&Cancel", 18, 0, result="cancel", name="cancel"),
            Button("A&pply", 18, 0, result="apply", name="apply"),
        ]
        # Centred in the interior, two columns between each.
        column = (self.WIDTH - sum(button.rect.width + 2 for button in buttons)) // 2
        for button in buttons:
            button.rect = Rect(18, column, button.rect.height, button.rect.width)
            column += button.rect.width + 2
            self.add(button)

    def _now(
        self,
    ) -> tuple[theme.Theme, str | None, Shortcuts, bool, str, bool, float, float]:
        """The state Cancel restores."""
        manager = self.desktop_manager
        return (
            theme.current_theme(),
            manager.theme_name,
            manager.shortcuts,
            manager.animations,
            manager.colour_depth,
            manager.show_mouse,
            manager.escape_timeout,
            manager.submenu_delay,
        )

    # Asking and telling

    def ask(self, dialog: Dialog) -> str | None:
        """Show a dialog over this one; return its answer.

        :param dialog: The dialog.
        """
        return self.desktop_manager.execute(dialog)

    def problem(self, title: str, message: str) -> None:
        """Report a problem.

        :param title: Title text.
        :param message: The message.
        """
        self.ask(information(title, message))

    def write(self, path: Path, text: str, title: str, *, ask: bool = True) -> bool:
        """Write a settings file; return whether written.

        :param path: The file.
        :param text: Its contents.
        :param title: Title for problems.
        :param ask: Whether to ask before replacing.
        """
        if ask and path.exists():
            replacing = confirm(title, f"{path.name} is there already.\nReplace it?")
            if self.ask(replacing) != "ok":
                return False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_atomically(path, text if text.endswith("\n") else text + "\n")
        except OSError as error:
            self.problem(title, f"{path} could not be written:\n{error.strerror}")
            return False
        return True

    # Answering

    def save(self) -> bool:
        """Save every page; return whether all went well."""
        kept = all([self.theme.save(), self.shortcuts.save(), self.behaviour.save()])
        self._snapshot = self._now()
        return kept

    def button_pressed(self, button: Widget) -> None:
        """Handle OK, Apply and Cancel.

        :param button: The button pressed.
        """
        if button.name == "ok":
            if self.save():
                self.result = "ok"
        elif button.name == "apply":
            self.save()
        elif button.name == "cancel":
            self.cancel()
        else:
            super().button_pressed(button)

    def cancel(self) -> None:
        """Put everything back as it was, and close."""
        colours, name, shortcuts, animations, depth, show_mouse, wait, delay = (
            self._snapshot
        )
        manager = self.desktop_manager
        manager.use_theme(colours, name)
        manager.set_shortcuts(shortcuts)
        manager.set_animations(animations, remember=False)
        manager.set_colour_depth(depth)
        manager.set_show_mouse(show_mouse, remember=False)
        manager.escape_timeout = wait
        manager.set_submenu_delay(delay)
        super().cancel()
