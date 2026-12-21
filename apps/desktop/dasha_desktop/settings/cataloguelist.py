"""The Catalogues dialog: the catalogues that applications are found in."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from dasha import catalogues
from dasha.catalogues import CataloguesError, Location
from dasha.dialog import Dialog, confirm, question
from dasha.printing import counted, printable
from dasha.widgets import Button, Column, Label, Paragraph, Table, TextBox, Widget

from dasha_desktop.browse import in_background, wrapped
from dasha_desktop.settings.lists import stay_open

if TYPE_CHECKING:
    from dasha.manager import PresentationManager


class AddCatalogueDialog(Dialog):
    """Asks for a catalogue's name and address."""

    help = "applications#more-catalogues"

    def __init__(self) -> None:
        super().__init__(
            "Add a catalogue", 66, 9, status="A catalogue of applications to add"
        )
        self.location: Location | None = None
        """What was given, once answered ``"ok"``."""
        self.add(Label("Name", 0, 1))
        self.name_box = self.add(
            TextBox(
                0,
                10,
                26,
                name="name",
                status="What to call it: lower-case letters, digits and hyphens",
            )
        )
        self.add(Label("Address", 1, 1))
        self.url_box = self.add(
            TextBox(
                1,
                10,
                50,
                name="url",
                status="The https:// address of its index.json",
            )
        )
        self.info = self.add(Label("", 3, 1, name="info"))
        self.add(Button("&OK", 5, 18, result="ok", default=True, name="ok"))
        self.add(Button("&Cancel", 5, 34, result="cancel", name="cancel"))

    def button_pressed(self, button: Widget) -> None:
        """End only once there is a usable name and address.

        :param button: The button pressed.
        """
        if button.name != "ok":
            super().button_pressed(button)
            return
        name = catalogues.clean_name(self.name_box.text)
        url = self.url_box.text.strip()
        if problem := catalogues.name_problem(name) or catalogues.url_problem(url):
            self.info.text = printable(f"{problem[0].upper()}{problem[1:]}")[:62]
            return
        self.location = Location(name=name, url=url)
        self.result = "ok"


class CataloguesDialog(Dialog):  # pylint: disable=too-many-instance-attributes
    """Lists the catalogues, to add to and remove from.

    :param manager: The desktop.
    :param spawn: How to run work apart from the desktop.
    """

    help = "applications#more-catalogues"

    def __init__(
        self,
        manager: "PresentationManager",
        *,
        spawn: Callable[..., None] | None = None,
    ) -> None:
        super().__init__(
            "Catalogues",
            70,
            16,
            status="Where applications are found: the main catalogue, and others",
        )
        self.desktop = manager
        self._spawn = spawn or in_background
        self.locations: list[Location] = []
        """The catalogues in the table, in the order of its rows."""
        self.busy = False
        """Whether a catalogue that is to be added is being checked."""
        self.table = self.add(
            Table(
                [Column("Name", 16), Column("Address", 46)],
                0,
                1,
                66,
                8,
                on_choose=stay_open,
                name="catalogues",
                status="The catalogues in use",
            )
        )
        self.state = self.add(Paragraph("", 9, 1, 66, 2, name="state"))
        self.add(Button("&Add...", 12, 8, action=self._add, name="add"))
        self.add(Button("Re&move", 12, 24, action=self._remove, name="remove"))
        self.add(Button("&Close", 12, 40, result="cancel", name="close"))
        self.refresh()

    def say(self, text: str) -> None:
        """Say something, below the list.

        :param text: The text.
        """
        self.state.text = printable(text)

    def refresh(self) -> None:
        """Show the catalogues in use."""
        self.locations, problems = catalogues.all_locations()
        self.table.set_rows([one.name, one.url] for one in self.locations)
        if problems:
            self.say(f"{len(problems)} catalogues in catalogues.toml are not usable")

    @property
    def selected(self) -> Location | None:
        """The catalogue chosen in the list."""
        index = self.table.value
        if isinstance(index, int) and index < len(self.locations):
            return self.locations[index]
        return None

    # Adding

    def _add(self, button: Widget) -> None:
        del button
        if self.busy:
            return
        manager = self.desktop
        form = AddCatalogueDialog()
        if manager.execute(form) != "ok" or form.location is None:
            return
        location = form.location
        sure = confirm(
            "Add a catalogue",
            wrapped([catalogues.TRUST, "", f"Add {location.name}?"], 60),
            ok_label="&Add",
        )
        if manager.execute(sure) != "ok":
            return
        self.busy = True
        self.say(f"Checking {location.name} ...")
        self._spawn(
            manager,
            lambda: catalogues.check(location.url),
            lambda result: self._checked(location, result),
        )

    def _checked(self, location: Location, result: int | Exception) -> None:
        """Add the catalogue, if it could be used.

        :param location: The catalogue.
        :param result: How many applications it has, or what went wrong.
        """
        self.busy = False
        if self.result is not None:
            return  # closed while it was checked
        if isinstance(result, Exception):
            self.say(f"{location.name} was not added: {result}")
            return
        try:
            catalogues.add(location.name, location.url)
        except CataloguesError as error:
            self.say(f"{location.name} was not added: {error}")
            return
        self.refresh()
        self.say(f"Added {location.name}, with {counted(result, 'application')}.")

    # Removing

    def _remove(self, button: Widget) -> None:
        del button
        location = self.selected
        if location is None or self.busy:
            return
        if location.is_main:
            self.say("The main catalogue cannot be removed.")
            return
        asking = question(
            "Remove a catalogue",
            f"Stop using {location.name}?\nWhat was installed from it stays.",
            [("&Remove", "ok"), ("&Cancel", "cancel")],
        )
        if self.desktop.execute(asking) != "ok":
            return
        try:
            catalogues.remove(location.name)
        except CataloguesError as error:
            self.say(str(error))
            return
        self.refresh()
        self.say(f"Removed {location.name}.")
