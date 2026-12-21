"""Dasha Desktop: run it with ``dasha desktop``, or ``python desktop.py``."""

from collections.abc import Sequence

from dasha import registry
from dasha.application import DesktopApplication
from dasha.shortcuts import Shortcuts

from dasha_desktop.manager import DesktopManager


class DashaDesktop(DesktopApplication):
    """The desktop."""

    name = "Dasha Desktop"

    @classmethod
    def presentation_manager(cls, shortcuts: Shortcuts | None = None) -> DesktopManager:
        """A new manager for the desktop to run on.

        :param shortcuts: Key bindings, or ``None`` for the defaults.
        """
        return DesktopManager(shortcuts=shortcuts)

    @classmethod
    def autostart(cls) -> Sequence[str]:
        """Ids of the applications to start with the desktop."""
        return registry.read_autostart(registry.SETTINGS_PATH)


if __name__ == "__main__":
    raise SystemExit(DashaDesktop().run())
