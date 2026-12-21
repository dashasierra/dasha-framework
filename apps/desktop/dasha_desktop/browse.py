"""The dialog for browsing the catalogue of applications."""

import textwrap
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, TypeVar

from dasha import appstore, catalogue, catalogues, receipts, registry
from dasha.appstore import Offer
from dasha.catalogue import Catalogue
from dasha.catalogues import Location
from dasha.dialog import Dialog, confirm
from dasha.printing import counted, printable
from dasha.receipts import Receipt
from dasha.widgets import (
    Button,
    Column,
    Label,
    Paragraph,
    Table,
    TextArea,
    TextBox,
    Widget,
)

if TYPE_CHECKING:
    from dasha.manager import PresentationManager

T = TypeVar("T")


def in_background(
    manager: "PresentationManager",
    work: Callable[[], T],
    done: Callable[[T | Exception], None],
) -> None:
    """Run work in a thread, and finish on the desktop's thread.

    :param manager: The desktop.
    :param work: Called with no arguments, in the thread.
    :param done: Called on the desktop's thread with what ``work`` returned, or
        the exception that it raised.
    """

    def target() -> None:
        result: T | Exception
        try:
            result = work()
        except Exception as error:  # pylint: disable=broad-exception-caught
            result = error  # shown, not lost with the thread
        manager.call_from_thread(lambda: done(result))

    threading.Thread(target=target, daemon=True, name="dasha-catalogue").start()


def wrapped(lines: list[str], width: int) -> str:
    """Lines wrapped to a width.

    :param lines: The lines.
    :param width: Width in columns.
    """
    return "\n".join(
        wrapped for line in lines for wrapped in textwrap.wrap(line, width) or [""]
    )


class BrowseDialog(Dialog):  # pylint: disable=too-many-instance-attributes
    """Lists the catalogue's applications, to install.

    The catalogue is fetched, and an application installed, in a thread, so
    the desktop stays alive. Nothing is installed without asking first.

    :param manager: The desktop.
    :param locations: The catalogues to list, or ``None`` for all that are used.
    :param on_installed: Called with an application's id once it is installed.
    :param spawn: How to run work apart from the desktop.
    """

    WIDTH = 76
    HEIGHT = 22
    help = "applications#browsing-the-catalogue"

    def __init__(
        self,
        manager: "PresentationManager",
        *,
        locations: list[Location] | None = None,
        on_installed: Callable[[str], object] | None = None,
        spawn: Callable[..., None] | None = None,
    ) -> None:
        super().__init__(
            "Browse applications",
            self.WIDTH,
            self.HEIGHT,
            status="Applications to install from the catalogue",
        )
        self.desktop = manager
        self.locations = (
            catalogues.all_locations()[0] if locations is None else locations
        )
        several = len(self.locations) > 1
        self.on_installed = on_installed
        self._spawn = spawn or in_background
        self.loaded = False
        """Whether any catalogue has been fetched."""
        self.offers: list[Offer] = []
        """Every application in the catalogues fetched."""
        self.shown: list[Offer] = []
        """The applications in the table, in the order of its rows."""
        self.trouble = ""
        """Why a catalogue could not be fetched, if one could not."""
        self.pythons = appstore.PythonCheck()
        """Which Python each application runs on."""
        self.held: dict[str, Receipt] = {}
        """What is installed from a catalogue, by id."""
        self.busy = ""
        """``"loading"`` or ``"installing"``, or ``""``."""
        self.add(Label("Search", 0, 1))
        self.search = self.add(
            TextBox(
                0,
                9,
                40,
                name="search",
                status="Words to find: in a name, summary or tag",
                on_change=lambda box: self._filter(),
            )
        )
        self.refresh_button = self.add(
            Button("&Refresh", 0, 52, action=self._refresh, name="refresh")
        )
        self.table = self.add(
            Table(
                [
                    Column("Name", 16 if several else 18),
                    Column("Version", 7 if several else 8),
                    Column("State", 8 if several else 9),
                    *([Column("In", 9)] if several else []),
                    Column("Summary", 21 if several else 31),
                ],
                2,
                1,
                72,
                8,
                on_change=lambda table: self._selected(),
                on_choose=lambda table: self._act(),
                name="applications",
                status="The applications in the catalogues (Enter installs)",
            )
        )
        self.details = self.add(
            Paragraph(
                "",
                10,
                1,
                72,
                6,
                style=TextArea.style,  # as a text area is, apart from the dialog
                name="details",
                status="About the application",
            )
        )
        self.state = self.add(Label("", 16, 1, name="state"))
        self.act_button = self.add(
            Button("&Get", 18, 24, width=12, action=self._act_button, name="get")
        )
        self.add(Button("&Close", 18, 40, result="cancel", name="close"))
        self._load(refresh=False)

    # Saying what is happening

    def say(self, text: str) -> None:
        """Show what is happening, above the buttons.

        :param text: The text.
        """
        self.state.text = printable(text)[:72]

    # Fetching the catalogue

    def _load(self, *, refresh: bool) -> None:
        """Fetch the catalogues, in the background.

        :param refresh: Whether to ask the servers even if a copy is fresh.
        """
        self.busy = "loading"
        self.say("Getting the catalogue ...")
        locations = list(self.locations)
        max_age = 0.0 if refresh else catalogue.REFRESH_AFTER

        def work() -> list[tuple[Location, Catalogue | Exception]]:
            self.pythons.prepare()
            got: list[tuple[Location, Catalogue | Exception]] = []
            for location in locations:
                try:
                    found = catalogue.load(
                        location.url, folder=catalogue.CACHE_FOLDER, max_age=max_age
                    )
                except catalogue.CatalogueError as error:
                    got.append((location, error))
                else:
                    got.append((location, found))
            return got

        self._spawn(self.desktop, work, self._loaded)

    def _loaded(
        self, result: list[tuple[Location, Catalogue | Exception]] | Exception
    ) -> None:
        """Show the catalogues, or why there are none.

        :param result: What the fetch gave.
        """
        if self.result is not None:
            return  # closed while it was fetched
        self.busy = ""
        self.held = receipts.read_receipts()
        if isinstance(result, Exception):
            result = [(location, result) for location in self.locations]
        several = len(result) > 1
        self.offers = []
        notes: list[str] = []
        failures: list[str] = []
        for location, found in result:
            prefix = f"{location.name}: " if several else ""
            if isinstance(found, Exception):
                failures.append(f"{prefix}{found}")
                continue
            self.offers += [
                Offer(entry, location.name, location.url) for entry in found.entries
            ]
            if found.notice:
                notes.append(f"{prefix}{found.notice}")
            if found.problems:
                notes.append(f"{prefix}{len(found.problems)} entries left out")
        self.loaded = len(failures) < len(result)
        self.trouble = printable(wrapped(failures, 70))
        if failures and not several:
            notes.append("The catalogue could not be fetched")
        elif failures:
            notes.append(f"{len(failures)} of {len(result)} catalogues failed")
        self.say("; ".join(notes) or counted(len(self.offers), "application"))
        self._fill()

    def _refresh(self, button: Widget) -> None:
        del button
        if not self.busy:
            self._load(refresh=True)

    # The list

    def _state(self, offer: Offer) -> str:
        """What to say of an application in the list.

        :param offer: The application.
        """
        entry = offer.entry
        if (receipt := self.held.get(entry.id)) is not None:
            if receipt.catalogue != offer.url:
                return "In use"
            return "Update" if appstore.update_available(receipt, entry) else "Got it"
        return "" if self.pythons.problem(entry) is None else "Unusable"

    def _fill(self) -> None:
        """Show the applications that match the search."""
        chosen = self.selected
        by_entry = {id(offer.entry): offer for offer in self.offers}
        found = catalogue.search(
            [offer.entry for offer in self.offers], self.search.text
        )
        self.shown = [by_entry[id(entry)] for entry in found]
        several = len(self.locations) > 1
        self.table.set_rows(
            [
                offer.entry.name,
                offer.entry.version,
                self._state(offer),
                *([offer.name] if several else []),
                offer.entry.summary,
            ]
            for offer in self.shown
        )
        for number, offer in enumerate(self.shown):
            if chosen is not None and (offer.entry.id, offer.url) == (
                chosen.entry.id,
                chosen.url,
            ):
                self.table.move_to(self.table.order.index(number))
        self._selected()

    def _filter(self) -> None:
        if self.loaded:
            self._fill()

    @property
    def selected(self) -> Offer | None:
        """The application chosen in the list."""
        index = self.table.value
        if isinstance(index, int) and index < len(self.shown):
            return self.shown[index]
        return None

    def _selected(self) -> None:
        """Describe the application chosen, and say what the button does."""
        offer = self.selected
        if offer is None:
            self.act_button.label = "&Get"
            if self.trouble:
                self.details.text = self.trouble
            elif self.loaded:
                self.details.text = (
                    "No application matches." if self.search.text else ""
                )
            return
        entry = offer.entry
        lines = appstore.describe(entry, catalogue_name=offer.name)
        lines += self.pythons.note(entry)
        if entry.description:
            lines += ["", *entry.description.splitlines()]
        if entry.tags:
            lines.append("Tags: " + ", ".join(entry.tags))
        if problem := self.pythons.problem(entry):
            lines += ["", f"It cannot be installed here: {problem}."]
        self.details.text = wrapped(lines, 70)
        receipt = self.held.get(entry.id)
        if receipt is None:
            self.act_button.label = "&Get"
        elif receipt.catalogue != offer.url:
            self.act_button.label = "Re&place"
        elif appstore.update_available(receipt, entry):
            self.act_button.label = "&Update"
        else:
            self.act_button.label = "Re&install"

    # Installing

    def _act_button(self, button: Widget) -> None:
        del button
        self._act()

    def _act(self) -> None:
        """Install, update or reinstall the application chosen, if agreed."""
        offer = self.selected
        manager = self.desktop
        if offer is None or self.busy:
            return
        entry = offer.entry
        if problem := self.pythons.problem(entry):
            self.say(f"It cannot be installed here: {problem}")
            return
        force = False
        if (
            registry.MANIFEST_FOLDER / f"{entry.id}.toml"
        ).exists() and entry.id not in self.held:
            replace = confirm(
                "Get",
                f'"{entry.id}" is installed already, not from the catalogue.\n'
                "Replace it?",
            )
            if manager.execute(replace) != "ok":
                return
            force = True
        verb = self.act_button.label.replace("&", "")
        lines = appstore.describe(entry, catalogue_name=offer.name)
        lines += self.pythons.note(entry)
        if verb == "Replace":
            lines.append(f"It replaces {entry.id}, installed from another catalogue.")
        asking = confirm(
            verb,
            wrapped([*lines, "", f"{verb} {entry.name}?"], 64),
            ok_label=f"&{verb}",
        )
        if manager.execute(asking) != "ok":
            return
        self._install(offer, force)

    def _install(self, offer: Offer, force: bool) -> None:
        """Install in the background.

        :param offer: The application.
        :param force: Whether to replace one that is not from a catalogue.
        """
        entry = offer.entry
        self.busy = "installing"
        self.say(f"Installing {entry.name} ...")
        manager = self.desktop
        url = offer.url

        def progress(text: str) -> None:
            manager.call_from_thread(lambda: self._progress(text))

        def work() -> object:
            return appstore.install_entry(
                entry,
                catalogue_url=url,
                force=force,
                progress=progress,
                quiet=True,
            )

        self._spawn(manager, work, lambda result: self._installed(entry, result))

    def _progress(self, text: str) -> None:
        """Show how the installing is going.

        :param text: What is being done.
        """
        if self.busy == "installing":
            self.say(text)

    def _installed(self, entry: catalogue.CatalogueEntry, result: object) -> None:
        """Say how the installing went.

        :param entry: The application.
        :param result: Its receipt, or the exception that stopped it.
        """
        self.busy = ""
        self.held = receipts.read_receipts()
        if isinstance(result, Exception):
            self.say(f"{entry.name} could not be installed")
            self._fill()
            self.details.text = printable(
                wrapped([f"{entry.name} could not be installed:", str(result)], 70)
            )
            return
        self.say(f"Installed {entry.name} {entry.version}")
        self._fill()
        if self.on_installed is not None:
            self.on_installed(entry.id)

    # Closing

    def cancel(self) -> None:
        """Close, unless something is being installed."""
        if self.busy == "installing":
            self.say("Wait: it is being installed")
            return
        super().cancel()
