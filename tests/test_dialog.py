"""Tests for dialog boxes: modality, results, reading their widgets, fitting what is in
them, lining up messages, waiting their turn, the popups they use, editing an
installed application in the Configuration dialog, and the file and Run dialogs."""

# pylint: disable=too-many-lines

# pylint: disable=protected-access

import ast
import json
import os
import shutil
import tempfile
import unittest
from collections.abc import Callable, Sequence
from dataclasses import replace
from multiprocessing.connection import Connection
from pathlib import Path
from typing import cast, Any
from unittest import mock

from dasha import __version__, install, receipts, registry, filedialog, rundialog
from dasha.canvas import Rect
from dasha.catalogue import Source
from dasha.dialog import (
    Dialog,
    confirm,
    information,
    ListPopup,
    MenuPopup,
    SuggestionPopup,
    _SuggestionList,
    question,
    align_lines,
)
from dasha.events import Event, MouseEvent
from dasha.filedialog import FileDialog, list_drives
from dasha.hosting import AppHost, AppServer
from dasha.manager import PresentationManager
from dasha.menu import Menu, MenuItem, separator, split_mnemonic
from dasha.protocol import Message
from dasha.receipts import Receipt
from dasha.registry import AppEntry, read_manifest, venv_python
from dasha.remote import RemoteWindow
from dasha.rundialog import RunDialog, find_classes, find_venv, likely_class
from dasha.settings import EditDialog, ConfigurationDialog
from dasha.settings.cataloguelist import AddCatalogueDialog
from dasha.shortcuts import Shortcuts
from dasha.statusbar import StatusBar
from dasha.terminal import Terminal
from dasha.widgets import Button, Label, AutoCompleteBox
from dasha.window import Window

from tests.support import assert_lines_shown, without_styles, pipe
from tests.test_appstore import Store, make_entry
from tests.test_browse import Browsing
from tests.test_catalogues import Cataloguing
from tests.test_hosting import drain
from tests.test_manager import FakeTerminal
from tests.test_settings import (
    Answer,
    Answering,
    Configuration as SettingsConfiguration,
    answered,
    file_chosen,
    press,
)


class AskingManager(PresentationManager):
    """Opens a dialog on "x" and keeps the answer.

    :param dialog: The dialog.
    :param windows: Windows to start with, if any.
    """

    def __init__(self, dialog: Dialog, windows: list[Window] | None = None) -> None:
        super().__init__(windows=windows or [])
        self.dialog = dialog
        self.answers: list[str | None] = []

    def handle_event(self, event: Event) -> None:
        if event == "x":
            self.answers.append(self.execute(self.dialog))
        else:
            super().handle_event(event)


def ask(inputs: list[str], dialog: Dialog | None = None) -> AskingManager:
    """Run a manager that opens a dialog.

    :param inputs: Input after "x".
    :param dialog: The dialog, if not the default.
    """
    manager = AskingManager(dialog or confirm("Question", "Really?"))
    manager.handle_resize(60, 20)
    terminal = FakeTerminal(["x", *inputs, "\x11", "\r"], sizes=[(60, 20)])
    manager.run(cast(Terminal, terminal))
    return manager


class ConfirmTests(unittest.TestCase):
    """The ready-made OK / Cancel dialog."""

    def test_layout_and_names(self) -> None:
        """A message, OK (default, focused) and Cancel, all named."""
        dialog = confirm("Exit", "Leave now?\nReally?")
        self.assertEqual(
            dialog.values,
            {
                "message": "Leave now?",
                "message2": "Really?",
                "ok": "ok",
                "cancel": "cancel",
            },
        )
        ok = dialog.widget("ok")
        self.assertIs(dialog.focused, ok)
        self.assertIs(dialog.default_button, ok)
        self.assertTrue(dialog.closable)
        self.assertFalse(dialog.resizable)

    def test_centre(self) -> None:
        """centre() puts the dialog in the middle of an area."""
        dialog = Dialog("D", 20, 6)
        dialog.centre(Rect(1, 0, 22, 80))
        self.assertEqual(dialog.rect, Rect(9, 30, 6, 20))


class ExecuteTests(unittest.TestCase):
    """execute() waits for the answer and returns it."""

    def test_enter_answers_ok(self) -> None:
        """Enter presses the focused OK button."""
        self.assertEqual(ask(["\r"]).answers, ["ok"])

    def test_escape_cancels(self) -> None:
        """Escape (after the escape timeout) cancels."""
        self.assertEqual(ask(["\x1b", ""]).answers, ["cancel"])

    def test_tab_then_enter_answers_cancel(self) -> None:
        """Tab moves the focus to Cancel inside the dialog."""
        self.assertEqual(ask(["\t", "\r"]).answers, ["cancel"])

    def test_plain_letter_presses_button(self) -> None:
        """In a dialog, a button's letter works without Alt."""
        self.assertEqual(ask(["c"]).answers, ["cancel"])

    def test_close_button_cancels(self) -> None:
        """The dialog's [■] button cancels it."""
        dialog = confirm("Question", "Really?")
        dialog.centre(Rect(1, 0, 18, 60))  # where execute() will put it
        close = [cells for action, cells in dialog.title_buttons if action == "close"][
            0
        ]
        click = f"\x1b[<0;{close.column + 2};{close.row + 1}M"
        self.assertEqual(ask([click], dialog).answers, ["cancel"])

    def test_dialog_is_removed_but_still_readable(self) -> None:
        """After the answer the dialog leaves the screen; its widgets remain."""
        dialog = confirm("Question", "Really?")
        name_label = dialog.add(Label("Name: Dasha", 2, 2, name="name"))
        manager = ask(["\r"], dialog)
        self.assertNotIn(dialog, manager.windows)
        self.assertEqual(dialog.result, "ok")
        self.assertEqual(dialog.values["name"], "Name: Dasha")
        self.assertIs(dialog.widget("name"), name_label)

    def test_custom_results(self) -> None:
        """A dialog can have any buttons, with any results."""
        dialog = Dialog("Save?", 40, 8)
        dialog.add(Button("&Save", 2, 1, result="save"))
        dialog.add(Button("&Discard", 2, 14, result="discard"))
        dialog.add(Button("Cancel", 2, 27, result="cancel"))
        self.assertEqual(ask(["d"], dialog).answers, ["discard"])

    def test_execute_needs_running_manager(self) -> None:
        """Outside run(), execute() cannot read input and says so."""
        with self.assertRaises(RuntimeError):
            PresentationManager().execute(confirm("Q", "?"))


class ModalTests(unittest.TestCase):
    """While a dialog waits, nothing else responds."""

    def test_other_windows_and_menus_do_not_respond(self) -> None:
        """Clicks outside, Tab between windows and F10 are all ignored."""
        back = Window("Back", Rect(1, 0, 6, 20))
        manager = AskingManager(confirm("Question", "Really?"), windows=[back])
        manager.handle_resize(60, 20)
        terminal = FakeTerminal(
            ["x", "\x1b[<0;2;3M\x1b[<0;2;3m", "\x1b[21~", "\r", "\x11", "\r"],
            sizes=[(60, 20)],
        )
        manager.run(cast(Terminal, terminal))
        self.assertEqual(manager.answers, ["ok"])  # F10 did not open a menu
        self.assertIs(manager.active_window, back)  # nothing else was raised


class ExitConfirmationTests(unittest.TestCase):
    """Leaving Dasha Framework asks first."""

    def run_manager(self, inputs: list[str], confirm_exit: bool = True) -> FakeTerminal:
        """Run a manager on scripted input.

        :param inputs: Input to read.
        :param confirm_exit: Whether exit asks first.
        """
        manager = PresentationManager()
        manager.confirm_exit = confirm_exit
        terminal = FakeTerminal(inputs, sizes=[(60, 20)])
        manager.run(cast(Terminal, terminal))
        self.assertFalse(manager.is_running)
        return terminal

    def test_ok_leaves(self) -> None:
        """OK leaves."""
        terminal = self.run_manager(["\x11", "\r", "never read"])
        self.assertEqual(terminal.inputs, ["never read"])

    def test_cancel_stays(self) -> None:
        """Cancel stays."""
        terminal = self.run_manager(["\x11", "c", "\x11", "s", "never read"])
        self.assertEqual(terminal.inputs, ["never read"])

    def test_exit_dialog_shows_on_screen(self) -> None:
        """The exit dialog is drawn."""
        terminal = self.run_manager(["\x11", "\r"])
        output = terminal.output.getvalue()
        assert_lines_shown(self, PresentationManager.exit_message, output)
        # Without colour changes (a button's letter has its own colour).
        for text in (" Exit ", "Shutdown", "Cancel"):
            self.assertIn(text, without_styles(output))

    def test_without_confirmation(self) -> None:
        """With confirm_exit off, Ctrl+Q leaves at once."""
        terminal = self.run_manager(["\x11", "never read"], confirm_exit=False)
        self.assertEqual(terminal.inputs, ["never read"])


class InformationTests(unittest.TestCase):
    """The ready-made OK-only dialog."""

    def test_layout_and_names(self) -> None:
        """A message and one OK button, the default, focused and named."""
        dialog = information("Done", "Saved.\nAll good.")
        self.assertEqual(
            dialog.values, {"message": "Saved.", "message2": "All good.", "ok": "ok"}
        )
        ok = dialog.widget("ok")
        self.assertIs(dialog.focused, ok)
        assert isinstance(ok, Button)
        self.assertTrue(ok.default)
        self.assertEqual(sum(isinstance(w, Button) for w in dialog.widgets), 1)

    def test_answers(self) -> None:
        """Enter answers "ok"; Escape cancels, as with any dialog."""
        self.assertEqual(ask(["\r"], information("Done", "Saved.")).answers, ["ok"])
        cancelled = ask(["\x1b", ""], information("Done", "Saved."))
        self.assertEqual(cancelled.answers, ["cancel"])


class AboutTests(unittest.TestCase):
    """About, in the system menu."""

    def test_about_shows_the_message(self) -> None:
        """F10, then H and A: the About box, with the version; Enter closes it."""
        manager = PresentationManager()
        terminal = FakeTerminal(
            ["\x1b[21~", "h", "a", "\r", "\x11", "\r"], sizes=[(60, 20)]
        )
        manager.run(cast(Terminal, terminal))
        output = terminal.output.getvalue()
        assert_lines_shown(self, manager.about_title, output)
        assert_lines_shown(self, manager.about_message, output)  # every line
        self.assertIn(__version__, manager.about_message)
        self.assertEqual(terminal.inputs, [])

    def test_about_outside_a_run_does_nothing(self) -> None:
        """About outside a run does nothing."""
        PresentationManager().about_box()


SITES = ["example.com", "example.org", "sexagesimal.net", "python.org"]


def click_at(row: int, column: int, button: str = "left") -> MouseEvent:
    """A press at a screen position.

    :param row: Screen row.
    :param column: Screen column.
    :param button: The button.
    """
    return MouseEvent("press", button, row, column)


class ListPopupTests(unittest.TestCase):
    """A drop-down list."""

    def setUp(self) -> None:
        self.popup = ListPopup(["one", "two"], selected=0, width=10, rows=4)

    def test_choosing_in_the_list_answers(self) -> None:
        """Choosing the highlighted item answers OK."""
        self.popup.list.choose()
        self.assertEqual(self.popup.result, "ok")
        self.assertEqual(self.popup.chosen, 0)

    def test_a_click_below_the_items_chooses_nothing(self) -> None:
        """A click on an empty row leaves it open."""
        interior = self.popup.interior
        self.popup.handle_mouse(click_at(interior.row + 3, interior.column + 1))
        self.assertIsNone(self.popup.result)


class SuggestionListTests(unittest.TestCase):
    """The suggestions list on its own."""

    def setUp(self) -> None:
        self.list = _SuggestionList(["a", "b", "c", "d"], row=0, width=10, rows=2)

    def test_moving_scrolls(self) -> None:
        """Moving past the last row shown, or above the first, scrolls."""
        self.list.move(3)
        self.assertEqual((self.list.highlight, self.list.first), (2, 1))
        self.list.move(-2)
        self.assertEqual((self.list.highlight, self.list.first), (0, 0))

    def test_the_wheel_and_other_buttons(self) -> None:
        """The wheel moves the highlight; other buttons are not used; a
        click on no item chooses nothing."""
        down = MouseEvent("scroll", "down", 0, 0)
        up = MouseEvent("scroll", "up", 0, 0)
        self.assertTrue(self.list.handle_mouse(down, 0, 0))
        self.assertTrue(self.list.handle_mouse(down, 0, 0))
        self.assertTrue(self.list.handle_mouse(up, 0, 0))
        self.assertEqual(self.list.highlight, 0)
        self.assertFalse(self.list.handle_mouse(click_at(0, 0, "right"), 0, 0))
        self.list.items = ["a"]
        self.assertTrue(self.list.handle_mouse(click_at(0, 0), 1, 0))
        self.assertFalse(self.list.chosen)


class SuggestionPopupTests(unittest.TestCase):
    """An autocomplete box's popup, used directly."""

    def setUp(self) -> None:
        window = Window("W", Rect(3, 0, 3, 40))
        self.box = window.add(AutoCompleteBox(0, 4, 20, suggestions=SITES))
        manager = PresentationManager(windows=[window])
        manager.handle_resize(60, 20)
        manager._terminal = cast(Terminal, object())
        self.box.text = "e"
        with mock.patch.object(manager, "execute", return_value="cancel"):
            popup = manager.suggest(self.box, self.box.matches())
        assert isinstance(popup, SuggestionPopup)
        self.popup = popup

    def test_keys_that_change_no_text(self) -> None:
        """A key that leaves the text as it was keeps the suggestions."""
        before = list(self.popup.list.items)
        self.popup.handle_key("left", Shortcuts())
        self.assertEqual(self.popup.list.items, before)
        self.assertIsNone(self.popup.result)

    def test_pasting_narrows_the_suggestions(self) -> None:
        """Pasted text is typed into the box, and the suggestions follow."""
        self.assertTrue(self.popup.handle_paste("xample.o"))
        self.assertEqual(self.box.text, "example.o")
        self.assertEqual(self.popup.list.items, ["example.org"])

    def test_the_box_view_passes_on_mouse_and_timers(self) -> None:
        """The box drawn in the popup gets the mouse and timers, at its own
        place."""
        view = self.popup.view
        self.assertEqual(
            view._shift(view.rect.row, 3),
            (self.box.rect.row, self.box.rect.column + 3),
        )
        release = MouseEvent("release", "left", 0, 0)
        self.assertEqual(
            view.handle_mouse(release, view.rect.row, 0),
            self.box.handle_mouse(release, self.box.rect.row, self.box.rect.column),
        )
        view.on_timer(0.0)

    def test_a_click_on_no_suggestion(self) -> None:
        """A click away from the suggestions chooses nothing."""
        self.popup.handle_mouse(MouseEvent("release", "left", 0, 0))
        self.assertIsNone(self.popup.result)


class MenuPopupTests(unittest.TestCase):
    """A pop-up menu's edges."""

    def test_nothing_available(self) -> None:
        """With nothing to choose, nothing is highlighted, and choosing an
        unavailable item does nothing."""
        menu = Menu("M", [separator(), MenuItem("&Off")])
        popup = MenuPopup(menu)
        self.assertEqual(popup.items.highlight, -1)
        self.assertEqual(popup.status, "")
        popup.choose(1)
        self.assertIsNone(popup.result)

    def test_a_submenu_outside_a_desktop(self) -> None:
        """A submenu needs a desktop to open on."""
        sub = Menu("S", [MenuItem("&Deep", action=lambda: None)])
        popup = MenuPopup(Menu("M", [MenuItem("&More", submenu=sub)]))
        popup.choose(0)
        self.assertIsNone(popup.result)

    def test_keys_not_for_the_menu(self) -> None:
        """A letter no item has is taken; other keys are not."""
        popup = MenuPopup(Menu("M", [MenuItem("&Go", action=lambda: None)]))
        self.assertTrue(popup.handle_key("z", Shortcuts()))
        self.assertIsNone(popup.result)
        self.assertFalse(popup.handle_key("f9", Shortcuts()))


class QuestionTests(unittest.TestCase):
    """Question dialogs."""

    def test_needs_an_answer(self) -> None:
        """A question with no answers is refused."""
        with self.assertRaises(ValueError):
            question("Q", "Which?", [])


class Fits(unittest.TestCase):
    """A check that a dialog's widgets lie within its interior."""

    def assert_fits(self, dialog: Dialog) -> None:
        """Every widget, on every page, and a button's shadow too.

        :param dialog: The dialog.
        """
        interior = dialog.interior
        for widget in dialog.widgets:
            if widget.parent is not None:
                continue  # placed by its container, which is checked
            with self.subTest(dialog=dialog.title, widget=widget.name):
                self.assertLessEqual(widget.rect.bottom, interior.height)
                self.assertLessEqual(widget.rect.right, interior.width)
        self.assertEqual(dialog.max_scroll, (0, 0), dialog.title)


SMALL = Rect(1, 0, 22, 80)
"""The workspace of an 80 by 24 terminal."""

LARGE = Rect(1, 0, 58, 200)
"""The workspace of a big one."""


def texts(dialog: Dialog) -> list[str]:
    """The text of a dialog's labels.

    :param dialog: The dialog.
    """
    return [w.text for w in dialog.widgets if hasattr(w, "text")]


class MessageDialogs(Fits):
    """Message dialogs, whatever the message and the screen."""

    MESSAGES = [
        "",
        "Short",
        "word " * 60,
        "x" * 300,
        "\n".join("line" * 5 for _ in range(40)),
        "C:\\" + "folder\\" * 30 + "file.json: cannot read it",
    ]

    def makers(self) -> list[Callable[[str], Dialog]]:
        """The ways to make a message dialog."""
        return [
            lambda m: confirm("T", m),
            lambda m: question("T", m, [("&Yes", "y"), ("&No", "n"), ("&Maybe", "m")]),
            lambda m: information("T", m),
        ]

    def test_the_dialog_fits_the_screen_it_is_shown_on(self) -> None:
        """With its shadow, on a small screen and a big one."""
        for area in (SMALL, LARGE):
            for message in self.MESSAGES:
                for make in self.makers():
                    dialog = make(message)
                    dialog.centre(area)
                    self.assert_fits(dialog)
                    with self.subTest(area=area.height, message=message[:12]):
                        self.assertGreaterEqual(dialog.rect.row, area.row)
                        self.assertLessEqual(dialog.rect.bottom + 1, area.bottom)
                        self.assertLessEqual(dialog.rect.right + 2, area.right)

    def test_a_big_screen_loses_nothing(self) -> None:
        """A long message is shown whole, with its lines as they were."""
        lines = [f"{n}: " + "w" * 90 for n in range(30)]
        dialog = information("T", "\n".join(lines))
        dialog.centre(LARGE)
        self.assertEqual(texts(dialog)[:30], lines)
        self.assertNotIn("...", texts(dialog))

    def test_a_small_screen_wraps_and_cuts(self) -> None:
        """The words are kept when wrapped; too many lines end with dots."""
        dialog = information("T", "alpha " * 40)
        dialog.centre(SMALL)
        self.assertEqual(" ".join(texts(dialog)).split().count("alpha"), 40)
        dialog = information("T", "\n".join(str(n) for n in range(50)))
        dialog.centre(SMALL)
        self.assertIn("...", texts(dialog))
        self.assertNotIn("49", texts(dialog))

    def test_it_is_laid_out_again_for_the_next_screen(self) -> None:
        """Moving to a bigger area gets the whole message back."""
        message = "\n".join(str(n) for n in range(50))
        dialog = information("T", message)
        dialog.centre(SMALL)
        dialog.centre(LARGE)
        self.assertEqual(texts(dialog)[:50], [str(n) for n in range(50)])

    def test_a_message_that_fits_is_as_it_was(self) -> None:
        """Nothing is changed that fits."""
        dialog = information("T", "  indented\nsecond")
        before = (dialog.rect.height, dialog.rect.width)
        dialog.centre(SMALL)
        self.assertEqual((dialog.rect.height, dialog.rect.width), before)
        self.assertIn("  indented", texts(dialog))

    def test_what_was_added_stays(self) -> None:
        """A widget a caller put in the dialog is kept, with the buttons."""
        dialog = confirm("T", "Sure?")
        dialog.add(Label("Extra", 3, 2, name="extra"))
        dialog.centre(SMALL)
        self.assertIsNotNone(dialog.widget("extra"))
        self.assertIsNotNone(dialog.widget("ok"))
        self.assertEqual(texts(dialog)[0], "Sure?")

    def test_the_buttons_still_work(self) -> None:
        """The first button has the focus, as before."""
        dialog = confirm("T", "x" * 300)
        dialog.centre(SMALL)
        self.assertIs(dialog.focused, dialog.widget("ok"))


class Catalogues(Cataloguing, Fits):
    """The catalogue dialogs."""

    def test_the_list(self) -> None:
        """Its buttons' shadows are inside the frame."""
        self.assert_fits(self.dialog())

    def test_the_form(self) -> None:
        """Likewise."""
        self.assert_fits(AddCatalogueDialog())


class Applications(Browsing, Fits):
    """The Browse dialog."""

    def test_browse(self) -> None:
        """Fits its frame."""
        self.assert_fits(self.dialog())


class Editing(Fits):
    """The Edit dialog, with an environment to choose or not."""

    def test_edit(self) -> None:
        """Fits its frame, whichever way the environment is shown."""
        entry = AppEntry("x", "X", "x.py", venv="/some/venv")
        for own_venv in (False, True):
            with self.subTest(own_venv=own_venv):
                self.assert_fits(
                    EditDialog(entry, from_catalogue=own_venv, own_venv=own_venv)
                )


class Configuration(Cataloguing, Fits):
    """Every page of Configuration is checked, shown or not."""

    def test_settings(self) -> None:
        """Fits its frame."""
        self.desktop.settings_path = self.root / "settings.toml"
        self.desktop.colours_path = self.root / "colours.json"
        self.desktop.shortcuts_path = self.root / "shortcuts.json"
        self.desktop.themes_folder = self.root / "themes"
        self.assert_fits(ConfigurationDialog(self.desktop))

    def test_the_applications_page_needs_no_scrolling(self) -> None:
        """Its row of buttons is no wider than the page."""
        self.desktop.settings_path = self.root / "settings.toml"
        dialog = ConfigurationDialog(self.desktop)
        dialog.tabs.select(3)
        self.assert_fits(dialog)


def starts(dialog_lines: list[tuple[int, str]]) -> list[int]:
    """Where each line starts.

    :param dialog_lines: Aligned (start, text) lines.
    """
    return [offset for offset, _ in dialog_lines]


class AlignLinesTests(unittest.TestCase):
    """``align_lines`` on its own."""

    LINES = ["one two three", "four", "", "five six", "seven"]

    def test_left(self) -> None:
        """Left keeps every line as it is, at the start."""
        self.assertEqual(
            align_lines(self.LINES, 20, "left"), [(0, line) for line in self.LINES]
        )

    def test_centre_and_right(self) -> None:
        """Centre and right alignment."""
        self.assertEqual(starts(align_lines(["abcd", "ab"], 10, "centre")), [3, 4])
        self.assertEqual(starts(align_lines(["abcd", "ab"], 10, "right")), [6, 8])

    def test_justify(self) -> None:
        """Justification and its exceptions."""
        placed = align_lines(self.LINES, 20, "justify")
        self.assertEqual(placed[0], (0, "one     two    three"))
        self.assertEqual(len(placed[0][1]), 20)
        self.assertEqual(placed[1], (0, "four"))  # last before a blank line
        self.assertEqual(placed[3], (0, "five             six"))
        self.assertEqual(placed[4], (0, "seven"))  # the very last line

    def test_lines_wider_than_the_width(self) -> None:
        """Over-wide lines stay put."""
        self.assertEqual(starts(align_lines(["much too long"], 5, "right")), [0])

    def test_unknown(self) -> None:
        """Anything else is refused."""
        with self.assertRaises(ValueError):
            align_lines(["x"], 5, "middle")


class DialogAlignmentTests(unittest.TestCase):
    """``confirm`` and ``information`` with ``align``."""

    def label_columns(self, dialog_widgets: Sequence[object]) -> list[int]:
        """Where the message labels start.

        :param dialog_widgets: The dialog's widgets.
        """
        return [w.rect.column for w in dialog_widgets if isinstance(w, Label)]

    def test_default_is_left(self) -> None:
        """Without align, every line starts at the same column."""
        dialog = information("T", "A longer first line\nShort")
        self.assertEqual(self.label_columns(dialog.widgets), [2, 2])

    def test_centre_right_and_justify(self) -> None:
        """Message alignment in dialogs."""
        message = "A longer first line\nShort"
        centred = confirm("T", message, align="centre")
        self.assertEqual(self.label_columns(centred.widgets), [4, 11])  # 24 wide
        right = information("T", message, align="right")
        self.assertEqual(self.label_columns(right.widgets), [2, 16])
        justified = confirm("T", "A b\nlast line", align="justify")
        first = justified.widget("message")
        assert isinstance(first, Label)
        self.assertEqual(first.text.split(), ["A", "b"])
        self.assertGreater(len(first.text), 3)
        self.assertEqual(justified.values["message2"], "last line")


DIVIDER = StatusBar.divider


def state(**changes: object) -> Message:
    """A window message from an application.

    :param changes: Fields to change.
    """
    message: Message = {
        "type": "window", "id": 1, "title": "W", "rect": [2, 2, 8, 40],
        "maximised": False, "flags": [True, True, True, True], "look": "window",
        "modal": False, "outside": False, "status": "", "hints": [], "footer": [],
        "content": [0, 0], "scroll": [0, 0],
    }  # fmt: skip
    message.update(changes)
    return message


class WaitingTests(unittest.TestCase):
    """Notepad's Save as dialog is up when the Worker's Done dialog arrives."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(columns=80, lines=24)
        self.server = AppServer(manager=self.manager)
        self.addCleanup(self.server.stop_all, 0)
        self.manager.server = self.server
        self.notepad, self.notepad_end = self.host(name="Notepad")
        self.notepad.handle(message=state(title="Untitled"))
        self.worker, self.worker_end = self.host(name="Worker")
        self.worker.handle(message=state(title="Crunching", rect=[5, 30, 6, 30]))
        self.manager.bring_to_front(window=self.notepad.windows[1])
        self.save = self.dialog(host=self.notepad, title="Save as")

    def host(self, name: str) -> tuple[AppHost, Connection]:
        """A piped application.

        :param name: Application name.
        """
        host = AppHost(server=self.server, target="x:Y", name=name)
        app_end, desktop_end = pipe()
        host.connected(connection=desktop_end)
        self.server.hosts.append(host)
        self.manager.add_application(application=host.application)
        return host, app_end

    def dialog(self, host: AppHost, title: str) -> RemoteWindow:
        """A waiting dialog of an application.

        :param host: The application.
        :param title: Dialog title.
        """
        host.handle(message=state(id=2, title=title, look="dialog", modal=True))
        return host.windows[2]

    def front(self) -> str:
        """The title of the window in front."""
        return self.manager.windows[-1].title

    def test_waits_behind(self) -> None:
        """Waits behind."""
        done = self.dialog(host=self.worker, title="Done")
        self.assertEqual(self.front(), "Save as")
        self.assertIs(self.manager.windows[-2], done)
        self.worker.handle(message={"type": "request", "id": 2, "op": "front"})
        self.assertEqual(self.front(), "Save as")
        self.manager.windows[-1].handle_key(key="enter", shortcuts=Shortcuts())
        self.assertEqual(drain(self.worker_end), [])
        self.assertIn({"type": "key", "id": 2, "key": "enter"}, drain(self.notepad_end))

    def test_the_status_bar_says_so(self) -> None:
        """The status bar names the application whose dialog waits."""
        self.dialog(host=self.worker, title="Done")
        self.assertEqual(self.manager.status_owner, f"Notepad {DIVIDER} Worker waiting")

    def test_its_turn_comes(self) -> None:
        """Its turn comes."""
        self.dialog(host=self.worker, title="Done")
        self.notepad.handle(message={"type": "close", "id": 2})
        self.assertEqual(self.front(), "Done")
        self.assertIs(self.manager.active_application, self.worker.application)
        self.assertEqual(self.manager.status_owner, "Worker")
        self.assertEqual(self.manager.waiting, [])

    def test_behind_the_active_applications_work(self) -> None:
        """Behind the active application's work."""
        self.notepad.handle(message={"type": "close", "id": 2})
        self.dialog(host=self.worker, title="Done")
        self.assertEqual(self.front(), "Untitled")
        self.assertEqual(self.manager.status_owner, f"Notepad {DIVIDER} Worker waiting")
        self.manager.switch_to(application=self.worker.application)
        self.assertEqual(self.front(), "Done")
        self.assertEqual(self.manager.status_owner, "Worker")
        titles = [menu.title for menu in self.manager.bar_menus()]
        self.assertEqual(self.manager.inert_menus(), list(range(1, len(titles))))

    def test_the_same_applications_dialog_comes_forward(self) -> None:
        """Notepad's own next dialog (Replace it?) opens on top of its first."""
        self.notepad.handle(
            message=state(id=3, title="Replace?", look="dialog", modal=True)
        )
        self.assertEqual(self.front(), "Replace?")

    def test_waits_behind_the_desktops_own(self) -> None:
        """The desktop's own dialog (Shutdown, say) is not interrupted."""
        self.notepad.handle(message={"type": "close", "id": 2})
        shutdown = Dialog(title="Exit", width=30, height=6)
        shutdown.modal = True  # as execute() marks it
        self.manager.add(window=shutdown)
        self.dialog(host=self.worker, title="Done")
        self.assertIs(self.manager.windows[-1], shutdown)
        self.assertEqual(self.manager.status_owner, f"Notepad {DIVIDER} Worker waiting")

    def test_chosen_by_the_user(self) -> None:
        """Clicking the waiting dialog brings it forward: the user's choice."""
        done = self.dialog(host=self.worker, title="Done")
        self.manager.bring_to_front(window=done)
        self.assertEqual(self.front(), "Done")
        self.assertEqual(self.manager.status_owner, f"Worker {DIVIDER} Notepad waiting")


def button_names(dialog: Dialog) -> list[str]:
    """The names of a dialog's buttons.

    :param dialog: The dialog.
    """
    return [w.name or "" for w in dialog.widgets if isinstance(w, Button)]


class EditTests(SettingsConfiguration):
    """Changing an installed application's settings, at once."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(receipts, "RECEIPT_FOLDER", self.home / "receipts")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.entry = AppEntry(
            id="snake", name="Snake", target=str(self.home / "snake.py:Snake")
        )
        registry.write_manifest(self.entry, registry.MANIFEST_FOLDER)

    def venv(self, name: str) -> Path:
        """A folder that looks like a virtual environment.

        :param name: Folder name.
        """
        interpreter = registry.venv_python(self.home / name)
        interpreter.parent.mkdir(parents=True)
        interpreter.write_bytes(b"")
        return self.home / name

    def receipt(self, *, venv: bool = False) -> None:
        """Say that the application came from a catalogue.

        :param venv: Whether the catalogue made its environment.
        """
        receipts.write_receipt(
            Receipt(
                id="snake",
                version="1",
                catalogue="https://example.com/index.json",
                source=Source(kind="pypi", package="snake"),
                installed="2026-12-20T10:00:00Z",
                venv=venv,
            )
        )

    def edit(
        self, fill: Callable[[EditDialog], None], *then: Answer
    ) -> ConfigurationDialog:
        """Choose the application and press Edit.

        :param fill: Changes the dialog, which is then accepted.
        :param then: Answers to later dialogs.
        """
        dialog = self.dialog()
        self.manager.register(registry.read_manifest(self.home / "apps" / "snake.toml"))

        def answer(asked: Dialog) -> str | None:
            assert isinstance(asked, EditDialog)
            fill(asked)
            asked.accept()
            return asked.result

        self.manager.answers = [answer, *then]
        press(dialog, "edit")
        return dialog

    def saved(self) -> AppEntry:
        """The manifest, as it is now."""
        return registry.read_manifest(self.home / "apps" / "snake.toml")

    def test_single_instance_is_laid_out_like_the_fields(self) -> None:
        """A label on the left, and Enabled in the column of the boxes."""
        dialog = EditDialog(self.entry)
        self.assertEqual(dialog.single.labels, ["&Enabled"])
        self.assertEqual(dialog.single.rect.column, dialog.name_box.rect.column)
        self.assertEqual(dialog.single.rect.column, dialog.group_box.rect.column)
        label = next(
            w for w in dialog.widgets if isinstance(w, Label) and "Single" in w.text
        )
        self.assertEqual(label.text, "Single Instance")
        self.assertEqual(label.rect.row, dialog.single.rect.row)
        self.assertFalse(dialog.single.checked[0])  # as the application has it
        on = EditDialog(replace(self.entry, single_instance=True))
        self.assertTrue(on.single.checked[0])

    def test_change_everything(self) -> None:
        """The manifest, the menu and the list all change; the id does not."""
        venv = self.venv("venv")

        def fill(asked: EditDialog) -> None:
            asked.name_box.text = "Snake Game"
            asked.group_box.text = "Games"
            asked.single.checked[0] = True
            assert asked.venv_box is not None
            asked.venv_box.text = str(venv)

        dialog = self.edit(fill)
        saved = self.saved()
        self.assertEqual(
            (saved.id, saved.name, saved.group, saved.single_instance, saved.venv),
            ("snake", "Snake Game", "Games", True, str(venv.resolve())),
        )
        self.assertEqual(saved.target, self.entry.target)
        self.assertEqual(self.manager.registry["snake"].name, "Snake Game")
        self.assertEqual(
            dialog.applications.table.data[0][:3], ["snake", "Snake Game", "Games"]
        )
        self.assertEqual(dialog.behaviour.autostart.items, ["Snake Game"])

    def test_choosing_an_application_edits_it(self) -> None:
        """A double-click, or Enter, does what Edit does; Configuration stays open."""
        dialog = self.dialog()
        self.manager.answers = [answered("cancel")]
        dialog.applications.table.choose()
        self.assertEqual(self.manager.asked, ["Edit"])
        self.assertIsNone(dialog.result)

    def test_the_choice_is_kept_in_the_list(self) -> None:
        """The cursor stays on the application that was edited."""
        for name in ("zebra", "yak"):
            registry.write_manifest(
                AppEntry(name, name, "x.py"), registry.MANIFEST_FOLDER
            )
        dialog = self.dialog()
        dialog.applications.table.move_to(2)
        self.manager.answers = [lambda asked: "cancel"]
        press(dialog, "edit")
        self.assertEqual(self.manager.asked, ["Edit"])
        self.assertEqual(dialog.applications.table.value, 2)

    def test_it_starts_with_what_it_has(self) -> None:
        """The dialog shows the settings now."""
        registry.write_manifest(
            replace(self.entry, group="Games", single_instance=True),
            registry.MANIFEST_FOLDER,
        )
        shown: list[object] = []

        def look(asked: Dialog) -> str:
            assert isinstance(asked, EditDialog)
            shown.extend(
                [asked.name_box.text, asked.group_box.text, asked.single.checked[0]]
            )
            return "cancel"

        dialog = self.dialog()
        self.manager.answers = [look]
        press(dialog, "edit")
        self.assertEqual(shown, ["Snake", "Games", True])

    def test_cancelled(self) -> None:
        """Nothing is written."""
        before = (self.home / "apps" / "snake.toml").read_text("utf-8")
        dialog = self.dialog()
        self.manager.answers = [answered("cancel")]
        press(dialog, "edit")
        self.assertEqual((self.home / "apps" / "snake.toml").read_text("utf-8"), before)

    def test_nothing_chosen(self) -> None:
        """With no applications, Edit asks nothing."""
        (self.home / "apps" / "snake.toml").unlink()
        dialog = self.dialog()
        press(dialog, "edit")
        self.assertEqual(self.manager.asked, [])

    def test_nothing_changed_writes_nothing(self) -> None:
        """OK with no change leaves the manifest as it was."""
        path = self.home / "apps" / "snake.toml"
        path.write_text(path.read_text("utf-8") + "# mine\n", "utf-8")
        self.edit(lambda asked: None)
        self.assertTrue(path.read_text("utf-8").endswith("# mine\n"))

    def test_a_name_is_needed(self) -> None:
        """A blank name is said, and the dialog stays."""
        results: list[tuple[str | None, str]] = []

        def fill(asked: EditDialog) -> None:
            asked.name_box.text = "  "
            asked.accept()
            results.append((asked.result, asked.info.text))

        self.edit(fill, answered("cancel"))
        self.assertEqual(results, [(None, "A name is needed")])
        self.assertEqual(self.saved().name, "Snake")

    def test_an_environment_without_a_python(self) -> None:
        """Said, and not saved."""
        (self.home / "empty").mkdir()
        results: list[tuple[str | None, str]] = []

        def fill(asked: EditDialog) -> None:
            assert asked.venv_box is not None
            asked.venv_box.text = str(self.home / "empty")
            asked.accept()
            results.append((asked.result, asked.info.text))

        self.edit(fill)
        self.assertEqual(results, [(None, "No Python in that virtual environment")])
        self.assertIsNone(self.saved().venv)

    def test_a_module_that_the_environment_cannot_import(self) -> None:
        """An application that is a module must be importable in its environment."""
        registry.write_manifest(
            AppEntry("snake", "Snake", "snake_game:Snake"), registry.MANIFEST_FOLDER
        )
        venv = self.venv("venv")
        results: list[tuple[str | None, str]] = []

        def fill(asked: EditDialog) -> None:
            assert asked.venv_box is not None
            asked.venv_box.text = str(venv)
            asked.accept()
            results.append((asked.result, asked.info.text))

        with mock.patch.object(install, "module_found", return_value=False) as found:
            self.edit(fill)
        self.assertEqual(results, [(None, "That environment cannot import it")])
        found.assert_called_with("snake_game", registry.venv_python(venv.resolve()))
        self.assertIsNone(self.saved().venv)

    def test_taking_the_environment_away(self) -> None:
        """A blank environment is the Python that runs Dasha."""
        venv = self.venv("venv")
        registry.write_manifest(
            replace(self.entry, venv=str(venv)), registry.MANIFEST_FOLDER
        )
        with mock.patch.object(install, "module_found") as found:
            self.edit(lambda asked: setattr(asked.venv_box, "text", ""))
        found.assert_not_called()  # it is a script
        self.assertIsNone(self.saved().venv)

    def test_an_environment_that_is_not_changed_is_not_checked(self) -> None:
        """One that has gone since is not a reason to refuse a new name."""
        registry.write_manifest(
            AppEntry(
                "snake", "Snake", "snake_game:Snake", venv=str(self.home / "gone")
            ),
            registry.MANIFEST_FOLDER,
        )
        self.edit(lambda asked: setattr(asked.name_box, "text", "Snake 2"))
        self.assertEqual(self.saved().name, "Snake 2")
        self.assertEqual(self.saved().venv, str(self.home / "gone"))

    def test_browse_for_an_environment(self) -> None:
        """Its pyvenv.cfg is chosen, and its folder goes in the box."""
        dialog = EditDialog(self.entry)
        dialog.manager = self.manager
        self.manager.answers = [file_chosen(self.home / "venv" / "pyvenv.cfg")]
        press(dialog, "browse")
        assert dialog.venv_box is not None
        self.assertEqual(dialog.venv_box.text, str(self.home / "venv"))
        self.manager.answers = [answered("cancel")]
        press(dialog, "browse")
        self.assertEqual(dialog.venv_box.text, str(self.home / "venv"))

    def test_browsing_off_the_desktop(self) -> None:
        """With no desktop, Browse... does nothing."""
        dialog = EditDialog(self.entry)
        press(dialog, "browse")
        assert dialog.venv_box is not None
        self.assertEqual(dialog.venv_box.text, "")

    def test_a_long_target_is_cut_at_the_front(self) -> None:
        """The end of a path is what tells it apart."""
        dialog = EditDialog(replace(self.entry, target="x" * 100 + "/snake.py:Snake"))
        runs = dialog.widget("runs")
        self.assertIsInstance(runs, Label)
        assert isinstance(runs, Label)
        self.assertTrue(runs.text.startswith("Runs: ..."))
        self.assertTrue(runs.text.endswith("snake.py:Snake"))
        self.assertLessEqual(len(runs.text), 56)

    def test_a_catalogue_application(self) -> None:
        """What you change is remembered, so that an update keeps it."""
        self.receipt()
        self.edit(lambda asked: setattr(asked.group_box, "text", "Mine"))
        found = receipts.read_receipt("snake")
        assert found is not None
        self.assertEqual(found.edited, ("group",))
        self.assertEqual(self.saved().group, "Mine")

    def test_a_catalogue_application_says_so(self) -> None:
        """You are told that updates keep your changes."""
        self.receipt()
        self.assertEqual(
            EditDialog(self.entry, from_catalogue=True).info.text,
            "Updates keep what you change here",
        )
        self.assertEqual(EditDialog(self.entry).info.text, "")

    def test_its_own_environment_is_not_yours_to_change(self) -> None:
        """An environment that the catalogue made is shown, but not editable."""
        venv = self.venv("venvs/snake")
        registry.write_manifest(
            replace(self.entry, venv=str(venv)), registry.MANIFEST_FOLDER
        )
        self.receipt(venv=True)
        shown: list[object] = []

        def fill(asked: EditDialog) -> None:
            shown.extend([asked.venv_box, asked.info.text])
            asked.name_box.text = "Snake 2"

        self.edit(fill)
        self.assertEqual(shown, [None, "The catalogue looks after its environment"])
        self.assertEqual(self.saved().venv, str(venv))
        self.assertEqual(self.saved().name, "Snake 2")
        found = receipts.read_receipt("snake")
        assert found is not None
        self.assertEqual(found.edited, ("name",))

    def test_a_change_that_cannot_be_saved(self) -> None:
        """Said, and the application stays as it was."""
        with mock.patch.object(
            install, "write_manifest", side_effect=OSError("disk full")
        ):
            self.edit(
                lambda asked: setattr(asked.name_box, "text", "Snake 2"), answered("ok")
            )
        self.assertEqual(self.manager.asked, ["Edit", "Edit"])
        self.assertEqual(self.manager.registry["snake"].name, "Snake")

    def test_an_environment_that_another_uses_is_not_offered(self) -> None:
        """Uninstall does not offer to delete what another application runs in."""
        patcher = mock.patch.object(registry, "VENV_FOLDER", self.home / "venvs")
        patcher.start()
        self.addCleanup(patcher.stop)
        venv = registry.VENV_FOLDER / "snake"
        offered: list[list[str]] = []

        def answer(asked: Dialog) -> str:
            offered.append(button_names(asked))
            return "cancel"

        registry.write_manifest(
            AppEntry("a", "A", "a.py", venv=str(venv)), registry.MANIFEST_FOLDER
        )
        registry.write_manifest(
            AppEntry("b", "B", "b.py", venv=str(venv)), registry.MANIFEST_FOLDER
        )
        dialog = self.dialog()
        dialog.applications.table.move_to(1)
        self.manager.answers = [answer]
        press(dialog, "uninstall")
        self.assertEqual(offered, [["uninstall", "cancel"]])


class ContextMenuTests(SettingsConfiguration):
    """The menu that a right-click on an application pops up."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(receipts, "RECEIPT_FOLDER", self.home / "receipts")
        patcher.start()
        self.addCleanup(patcher.stop)
        showing = mock.patch.object(Answering, "can_show_dialogs", True)
        showing.start()
        self.addCleanup(showing.stop)
        for name in ("Snake", "Tetris"):
            entry = AppEntry(name.lower(), name, f"{name.lower()}.py")
            registry.write_manifest(entry, registry.MANIFEST_FOLDER)
        self.dialog_ = self.dialog()
        self.dialog_.manager = self.manager
        self.dialog_.tabs.select(3)
        self.table = self.dialog_.applications.table

    def labels(self) -> list[str]:
        """What the menu for the highlighted application says."""
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        return [item.label for item in menu.items]

    def right_click(self, n: int) -> list[MenuPopup]:
        """Right-click an application, answering the menu with Cancel.

        :param n: Which row, from 0; one past the last is off the rows.
        :returns: The menus shown.
        """
        shown: list[MenuPopup] = []

        def look(asked: Dialog) -> str:
            assert isinstance(asked, MenuPopup)
            shown.append(asked)
            return "cancel"

        self.manager.answers = [look]
        rect = self.table.rect
        event = MouseEvent("press", "right", 0, 0)
        self.dialog_._pop_up_for_click(event, rect.row + 1 + n, rect.column + 2)
        return shown

    def test_it_names_the_application(self) -> None:
        """A heading that cannot be chosen, a line, then Edit and Uninstall."""
        self.assertEqual(self.labels(), ["Snake", "", "&Edit...", "&Uninstall"])
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        self.assertEqual(
            [item.is_available for item in menu.items], [False, False, True, True]
        )
        self.assertTrue(menu.items[1].is_separator)

    def test_a_right_click_chooses_the_application(self) -> None:
        """The menu is for the one clicked, and the highlight moves to it."""
        shown = self.right_click(1)
        self.assertEqual(self.table.value, 1)
        self.assertEqual(
            [item.label for item in shown[0].menu.items],
            ["Tetris", "", "&Edit...", "&Uninstall"],
        )

    def test_nothing_is_offered_off_the_applications(self) -> None:
        """Below the last one, there is no menu for an application."""
        self.assertEqual(self.right_click(5), [])

    def test_nothing_is_offered_with_none_installed(self) -> None:
        """An empty list has no menu."""
        for path in (self.home / "apps").glob("*.toml"):
            path.unlink()
        self.table = self.dialog().applications.table
        self.assertEqual(self.labels(), [])

    def test_nothing_is_offered_when_none_is_highlighted(self) -> None:
        """With no application highlighted, there is nothing to name."""
        for path in (self.home / "apps").glob("*.toml"):
            path.unlink()
        page = self.dialog().applications
        # pylint: disable-next=protected-access
        self.assertIsNone(page._menu_for())

    def test_a_long_name_is_cut_short(self) -> None:
        """At 20 characters at most, shown cut off."""
        registry.write_manifest(
            AppEntry("long", "A" * 21, "long.py"), registry.MANIFEST_FOLDER
        )
        registry.write_manifest(
            AppEntry("exact", "B" * 20, "exact.py"), registry.MANIFEST_FOLDER
        )
        self.table = self.dialog().applications.table
        names = {}
        for n in range(len(self.table.data)):
            self.table.move_to(n)
            names[self.table.data[self.table.order[n]][0]] = self.labels()[0]
        self.assertEqual(names["long"], "A" * 19 + "\u2026")
        self.assertEqual(names["exact"], "B" * 20)

    def test_an_ampersand_in_a_name_is_shown(self) -> None:
        """It is not taken to mark a mnemonic."""
        registry.write_manifest(
            AppEntry("tom", "Tom & Jerry", "tom.py"), registry.MANIFEST_FOLDER
        )
        self.table = self.dialog().applications.table
        self.table.move_to(2)
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        self.assertEqual(split_mnemonic(menu.items[0].label)[0], "Tom & Jerry")

    def test_edit_edits_it(self) -> None:
        """Edit opens the Edit dialog for the application."""
        self.manager.answers = [answered("cancel")]
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        action = menu.items[2].action
        assert action is not None
        action()
        self.assertEqual(self.manager.asked, ["Edit"])

    def test_uninstall_uninstalls_it(self) -> None:
        """Uninstall asks first, as the button does, then removes it."""
        self.table.move_to(1)
        menu = self.table.popup_menu(Shortcuts())
        assert menu is not None
        action = menu.items[3].action
        assert action is not None
        self.manager.answers = [answered("uninstall")]
        action()
        self.assertEqual(self.manager.asked, ["Uninstall"])
        self.assertFalse((self.home / "apps" / "tetris.toml").exists())
        self.assertTrue((self.home / "apps" / "snake.toml").exists())


class EditDialogGapTests(unittest.TestCase):
    """Editing an application, in the rarer cases."""

    def setUp(self) -> None:
        self.entry = AppEntry(id="snake", name="Snake", target="snake_game:Snake")

    def test_the_ok_button(self) -> None:
        """Accepts what was asked for."""
        dialog = EditDialog(self.entry)
        dialog.button_pressed(Button("&OK", 0, 0, name="ok"))
        self.assertEqual(dialog.result, "ok")

    def test_an_environment_that_can_import_it(self) -> None:
        """Used."""
        dialog = EditDialog(self.entry)
        with tempfile.TemporaryDirectory() as folder:
            python = registry.venv_python(folder)
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_bytes(b"")
            assert dialog.venv_box is not None
            dialog.venv_box.text = folder
            with mock.patch.object(install, "module_found", return_value=True):
                dialog.accept()
            self.assertEqual(dialog.result, "ok")
            assert dialog.entry is not None
            self.assertEqual(dialog.entry.venv, str(Path(folder).resolve()))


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


S = os.sep
TEXT = [("Text files", "*.txt")]


class FileDialogTests(unittest.TestCase):
    """Listing, filtering and answering, in a folder made for the test."""

    def setUp(self) -> None:
        patcher = mock.patch.object(FileDialog, "show_drives", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = os.path.realpath(folder.name)
        for name in ("b_dir", "A_dir"):
            os.mkdir(os.path.join(self.root, name))
        for name, text in (("z.txt", "hello"), ("a.py", ""), ("B.txt", "x")):
            with open(os.path.join(self.root, name), "w", encoding="utf-8") as file:
                file.write(text)
        with open(os.path.join(self.root, "A_dir", "inner.txt"), "w", encoding="utf-8"):
            pass

    def dialog(self, **options: object) -> FileDialog:
        """A file dialog on the test's folder.

        :param options: Dialog options.
        """
        return FileDialog("Open", directory=self.root, **options)  # type: ignore[arg-type]

    def enter(self, dialog: FileDialog, typed: str) -> None:
        """Type into the Name box and press OK.

        :param dialog: The dialog.
        :param typed: Text to type.
        """
        dialog.name_box.text = typed
        dialog.accept()

    def test_listing(self) -> None:
        """.., then folders marked with os.sep, then files, ignoring case."""
        dialog = self.dialog()
        self.assertEqual(
            dialog.files.items,
            [f"..{S}", f"A_dir{S}", f"b_dir{S}", "a.py", "B.txt", "z.txt"],
        )
        self.assertEqual(dialog.directory, self.root)
        shown = dialog.path_label.text
        if shown != self.root:  # too long for the label (macOS): its end
            self.assertTrue(shown.startswith("..."), shown)
            self.assertTrue(self.root.endswith(shown[3:]), shown)
        self.assertEqual(dialog.type_box.items, ["All files (*)"])

    def test_no_parent_at_the_top(self) -> None:
        """At the top of a drive there is no ``..``."""
        dialog = FileDialog("Open", directory=os.path.abspath(os.sep))
        self.assertNotIn(f"..{S}", dialog.files.items)

    def test_the_type_filters(self) -> None:
        """The first type is used; choosing another lists again."""
        dialog = self.dialog(filters=TEXT)
        self.assertEqual(dialog.type_box.items, ["Text files (*.txt)", "All files (*)"])
        self.assertEqual(dialog.files.items[3:], ["B.txt", "z.txt"])
        dialog.type_box.choose(1)
        self.assertIn("a.py", dialog.files.items)

    def test_several_patterns(self) -> None:
        """A pattern can join several with ;."""
        dialog = self.dialog(filters=[("Mine", "*.py; z.*")])
        self.assertEqual(dialog.files.items[3:], ["a.py", "z.txt"])

    def test_typed_wildcard(self) -> None:
        """A typed wildcard becomes the filter."""
        dialog = self.dialog(filters=TEXT)
        self.enter(dialog, "*.py")
        self.assertEqual(dialog.files.items[3:], ["a.py"])
        self.assertIsNone(dialog.result)
        dialog.type_box.choose(1)
        self.assertEqual(len(dialog.files.items), 6)

    def test_folders(self) -> None:
        """Opening folders."""
        dialog = self.dialog()
        self.enter(dialog, f"A_dir{S}")
        self.assertEqual(dialog.directory, os.path.join(self.root, "A_dir"))
        self.assertEqual(dialog.files.items, [f"..{S}", "inner.txt"])
        self.assertEqual(dialog.name_box.text, "")
        self.enter(dialog, f"..{S}")
        self.assertEqual(dialog.directory, self.root)
        self.assertEqual(dialog.files.value, 1)

    def test_highlighting(self) -> None:
        """Moving the highlight fills the Name box and the bottom line."""
        dialog = self.dialog(name="kept.txt")
        self.assertEqual(dialog.name_box.text, "kept.txt")  # not the list's
        dialog.files.move_to(5)
        self.assertEqual(dialog.name_box.text, "z.txt")
        self.assertTrue(dialog.info_label.text.startswith("z.txt  5 bytes  "))
        dialog.files.move_to(4)
        self.assertTrue(dialog.info_label.text.startswith("B.txt  1 byte  "))
        dialog.files.move_to(1)
        self.assertEqual(
            (dialog.name_box.text, dialog.info_label.text), (f"A_dir{S}", "Folder")
        )

    def test_choosing_a_file(self) -> None:
        """OK on a file answers, with its path, folder and name."""
        dialog = self.dialog()
        self.enter(dialog, "z.txt")
        self.assertEqual(dialog.result, "ok")
        self.assertEqual(dialog.path, os.path.join(self.root, "z.txt"))
        self.assertEqual((dialog.directory, dialog.name), (self.root, "z.txt"))

    def test_typed_paths(self) -> None:
        """Relative to the folder shown, or absolute."""
        dialog = self.dialog()
        self.enter(dialog, os.path.join("A_dir", "inner.txt"))
        self.assertEqual(dialog.path, os.path.join(self.root, "A_dir", "inner.txt"))
        absolute = os.path.join(self.root, "b_dir", "new.txt")
        dialog = self.dialog()
        self.enter(dialog, absolute)
        self.assertEqual((dialog.result, dialog.path), ("ok", absolute))

    def test_must_exist(self) -> None:
        """A new name is fine for saving, but not with must_exist."""
        dialog = self.dialog(must_exist=True)
        self.enter(dialog, "new.txt")
        self.assertIsNone(dialog.result)
        self.assertEqual(dialog.info_label.text, "No such file")
        dialog = self.dialog()
        self.enter(dialog, "new.txt")
        self.assertEqual(dialog.result, "ok")

    def test_no_such_folder(self) -> None:
        """A file in a folder that is not there cannot be chosen."""
        dialog = self.dialog()
        self.enter(dialog, os.path.join("missing", "x.txt"))
        self.assertIsNone(dialog.result)
        self.assertEqual(dialog.info_label.text, "No such folder")

    def test_empty_name_does_nothing(self) -> None:
        """OK with nothing in the Name box does nothing."""
        dialog = self.dialog()
        self.enter(dialog, "  ")
        self.assertIsNone(dialog.result)

    def test_enter_on_the_list(self) -> None:
        """Enter on the list."""
        dialog = self.dialog()
        self.enter(dialog, "A_dir")
        dialog.focus(dialog.files)
        dialog.accept()
        self.assertEqual(dialog.directory, self.root)

    def test_unreadable_folder(self) -> None:
        """A folder that cannot be read leaves the list as it was."""
        dialog = self.dialog()
        with mock.patch("os.scandir", side_effect=PermissionError):
            self.assertFalse(dialog.change_directory(os.path.join(self.root, "A_dir")))
        self.assertEqual(dialog.directory, self.root)
        self.assertEqual(len(dialog.files.items), 6)
        self.assertEqual(dialog.info_label.text, "Cannot read this folder")

    def test_double_click_chooses(self) -> None:
        """The list's on_choose (a double-click) is OK on that item."""
        dialog = self.dialog()
        dialog.files.move_to(5)
        dialog.files.choose()
        self.assertEqual(dialog.path, os.path.join(self.root, "z.txt"))

    def run_dialog(self, inputs: list[str], **options: object) -> FileDialog:
        """Run the dialog on scripted input.

        :param inputs: Input to read.
        :param options: Dialog options.
        """
        dialog = self.dialog(**options)
        manager = ask(inputs, dialog)
        self.assertEqual(manager.answers, [dialog.result])
        return dialog

    def test_run_type_a_name(self) -> None:
        """The Name box has the focus; Enter is OK."""
        dialog = self.run_dialog(["z", ".", "t", "x", "t", "\r"])
        self.assertEqual(dialog.result, "ok")
        self.assertEqual(dialog.name, "z.txt")

    def test_run_escape(self) -> None:
        """Escape cancels."""
        dialog = self.run_dialog(["\x1b", ""])
        self.assertEqual(dialog.result, "cancel")


class DriveTests(unittest.TestCase):
    """The drive list, on Windows."""

    def test_listdrives(self) -> None:
        """os.listdrives is used where Python has it."""
        with (
            mock.patch.object(os, "name", "nt"),
            mock.patch.object(
                os, "listdrives", create=True, return_value=["C:\\", "D:\\"]
            ),
        ):
            self.assertEqual(list_drives(), ["C:\\", "D:\\"])

    def test_fallback(self) -> None:
        """Without os.listdrives, each letter is tried."""
        with (
            mock.patch.object(os, "name", "nt"),
            mock.patch.object(os, "listdrives", None, create=True),
            mock.patch.object(os.path, "exists", side_effect=lambda p: p[0] in "CE"),
        ):
            self.assertEqual(list_drives(), [f"C:{S}", f"E:{S}"])

    def test_not_windows(self) -> None:
        """Elsewhere there are no drives."""
        with mock.patch.object(os, "name", "posix"):
            self.assertEqual(list_drives(), [])

    def test_drive_box(self) -> None:
        """The drive shown follows the folder; choosing one goes to its top."""
        with (
            mock.patch.object(FileDialog, "show_drives", True),
            mock.patch.object(filedialog, "list_drives", return_value=["C:\\", "Q:\\"]),
        ):
            dialog = FileDialog("Open", directory=os.path.abspath(os.sep))
            assert dialog.drive_box is not None
            self.assertEqual(dialog.drive_box.items, ["C:", "Q:"])
            with mock.patch.object(dialog, "change_directory", return_value=True) as go:
                dialog.drive_box.choose(1)
            go.assert_called_once_with("Q:" + S)


class FileDialogGapTests(unittest.TestCase):
    """A dialog on a folder that is there."""

    def setUp(self) -> None:
        patcher = mock.patch.object(FileDialog, "show_drives", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.made_folder()

    def made_folder(self) -> str:
        """A folder with a file and a folder in it, removed after the test."""
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        root = os.path.realpath(folder)
        with open(os.path.join(root, "a.txt"), "w", encoding="utf-8") as file:
            file.write("x")
        os.mkdir(os.path.join(root, "sub"))
        return root

    def test_drives_that_cannot_be_listed(self) -> None:
        """Each letter is tried instead."""
        with (
            mock.patch.object(os, "name", "nt"),
            mock.patch.object(os, "listdrives", create=True, side_effect=OSError),
            mock.patch.object(os.path, "exists", side_effect=lambda p: p[0] == "C"),
        ):
            self.assertEqual(list_drives(), [f"C:{S}"])

    def test_a_filter_for_everything_is_not_added_again(self) -> None:
        """Only the one given."""
        dialog = FileDialog("Open", directory=self.root, filters=[("Any", "*")])
        self.assertEqual(dialog.type_box.items, ["Any (*)"])

    def test_a_folder_that_cannot_be_read(self) -> None:
        """The top of the file system is shown instead."""
        with mock.patch.object(FileDialog, "refresh", side_effect=[False, True]) as r:
            dialog = FileDialog("Open", directory=self.root)
        self.assertEqual(r.call_count, 2)
        self.assertEqual(dialog.directory, os.path.abspath(os.sep))

    def test_a_drive_that_is_not_listed(self) -> None:
        """No drive is chosen."""
        with (
            mock.patch.object(FileDialog, "show_drives", True),
            mock.patch.object(filedialog, "list_drives", return_value=["?:\\"]),
        ):
            dialog = FileDialog("Open", directory=self.root)
        self.assertEqual(dialog.drive_box.items, ["?:"])  # type: ignore[union-attr]

    def test_a_drive_that_cannot_be_read(self) -> None:
        """The folder shown stays."""
        with (
            mock.patch.object(FileDialog, "show_drives", True),
            mock.patch.object(filedialog, "list_drives", return_value=["Q:\\", "R:\\"]),
        ):
            dialog = FileDialog("Open", directory=self.root)
            assert dialog.drive_box is not None
            with mock.patch.object(dialog, "change_directory", return_value=False):
                dialog.drive_box.choose(1)
        self.assertEqual(dialog.directory, self.root)

    def test_a_file_that_cannot_be_examined(self) -> None:
        """Only its name is said."""
        dialog = FileDialog("Open", directory=self.root)
        dialog.files.move_to(dialog.files.items.index("a.txt"))
        with mock.patch.object(os, "stat", side_effect=OSError):
            dialog._highlighted(dialog.files)
        self.assertEqual(dialog.info_label.text, "a.txt")

    def test_cancel(self) -> None:
        """Answers cancel."""
        dialog = FileDialog("Open", directory=self.root)
        dialog.button_pressed(Button("&Cancel", 0, 0, result="cancel", name="cancel"))
        self.assertEqual(dialog.result, "cancel")

    def test_a_folder_that_cannot_be_entered(self) -> None:
        """The name is kept."""
        dialog = FileDialog("Open", directory=self.root)
        dialog.name_box.text = "sub"
        with mock.patch.object(dialog, "change_directory", return_value=False):
            dialog.accept()
        self.assertEqual(dialog.name_box.text, "sub")


class Picking(PresentationManager):
    """Answers file dialogs from a list.

    :param answers: Paths, or ``None`` for Cancel.
    """

    def __init__(self, answers: list[str | None]) -> None:
        super().__init__()
        self.answers = answers
        self.started_in: list[str] = []
        self.titles: list[str] = []

    def execute(self, dialog: Dialog) -> str | None:
        assert isinstance(dialog, FileDialog)
        self.started_in.append(dialog.directory)
        self.titles.append(dialog.title)
        answer = self.answers.pop(0)
        if answer is None:
            return "cancel"
        dialog.path = answer
        return "ok"


class BrowseTests(unittest.TestCase):
    """Browse... beside the program and the virtual environment."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.script = self.root / "hello.py"
        self.script.write_text("", encoding="utf-8")

    def press(self, dialog: RunDialog, name: str) -> None:
        """Press a dialog button.

        :param dialog: The dialog.
        :param name: Button name.
        """
        button = dialog.widget(name)
        assert isinstance(button, Button)
        button.activate()

    def test_browse_for_a_script(self) -> None:
        """Browse for a script."""
        dialog = RunDialog(program=str(self.script))
        manager = Picking([str(self.root / "other.py")])
        dialog.manager = manager
        self.press(dialog, "browse")
        self.assertEqual(dialog.program.text, str(self.root / "other.py"))
        self.assertEqual(manager.started_in, [str(self.root)])
        self.assertEqual(manager.titles, ["Choose a script"])

    def test_browse_for_a_venv(self) -> None:
        """Its pyvenv.cfg is chosen, and its folder goes in the box."""
        dialog = RunDialog(venv=str(self.root))
        manager = Picking([str(self.root / "venv" / "pyvenv.cfg")])
        dialog.manager = manager
        self.press(dialog, "browse_venv")
        self.assertEqual(dialog.venv.text, str(self.root / "venv"))
        self.assertEqual(manager.started_in, [str(self.root)])

    def test_cancelled_browsing_changes_nothing(self) -> None:
        """Cancelled browsing changes nothing."""
        dialog = RunDialog(program="pkg.mod:App")
        manager = Picking([None, None])
        dialog.manager = manager
        self.press(dialog, "browse")
        self.press(dialog, "browse_venv")
        self.assertEqual((dialog.program.text, dialog.venv.text), ("pkg.mod:App", ""))
        self.assertEqual(manager.started_in, [os.path.abspath(".")] * 2)

    def test_browse_without_a_manager(self) -> None:
        """Not on a desktop, Browse... does nothing."""
        dialog = RunDialog()
        self.press(dialog, "browse")
        self.assertEqual(dialog.program.text, "")

    def test_cancel(self) -> None:
        """Cancel answers "cancel", with nothing to start."""
        dialog = RunDialog(program=str(self.script))
        self.press(dialog, "cancel")
        self.assertEqual((dialog.result, dialog.entry), ("cancel", None))


NOTEPAD = """
from dasha.application import Application
import dasha.application


class Helper:
    pass


class Notepad(Application):
    pass


class Big(Notepad):
    pass


class Other(dasha.application.Application):
    pass
"""


def make_venv(folder: Path) -> Path:
    """A folder that looks like a virtual environment.

    :param folder: The folder.
    """
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    python = venv_python(folder)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("", encoding="utf-8")
    return folder


class Script(unittest.TestCase):
    """A script, ``notepad.py``, in a folder of its own."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.script = self.root / "notepad.py"
        self.script.write_text(NOTEPAD, encoding="utf-8")


class FindingTests(Script):
    """What a script is found to hold, and what is beside it."""

    def test_applications_first(self) -> None:
        """Applications first."""
        self.assertEqual(
            find_classes(self.script), ["Notepad", "Big", "Other", "Helper"]
        )
        self.assertEqual(likely_class(self.script), "Notepad")

    def test_never_run(self) -> None:
        """Read, not run: a script that would do something does not."""
        self.script.write_text(
            "raise SystemExit('ran')\nclass App(Application): pass\n", encoding="utf-8"
        )
        self.assertEqual(find_classes(self.script), ["App"])

    def test_nothing_to_find(self) -> None:
        """No application, not Python, not there: nothing likely."""
        self.script.write_text("class Plain: pass\n", encoding="utf-8")
        self.assertEqual(
            (find_classes(self.script), likely_class(self.script)), (["Plain"], "")
        )
        self.script.write_text("def (:\n", encoding="utf-8")
        self.assertEqual(find_classes(self.script), [])
        self.assertEqual(find_classes(self.root / "missing.py"), [])

    def test_too_deep_to_parse(self) -> None:
        """A script nested past the parser's limits has nothing to find."""
        for text in ("x = " + "+".join(["1"] * 300_000), "-" * 200_000 + "1"):
            self.script.write_text(text, encoding="utf-8")
            self.assertEqual(find_classes(self.script), [])
            self.assertEqual(likely_class(self.script), "")

    def test_a_venv_beside_it(self) -> None:
        """A venv beside it."""
        self.assertIsNone(find_venv(self.script))
        (self.root / "venv").mkdir()
        (self.root / "venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
        self.assertIsNone(find_venv(self.script))  # no Python in it
        made = make_venv(self.root / ".venv")
        self.assertEqual(find_venv(self.script), made)
        make_venv(self.root)
        self.assertEqual(find_venv(self.script), self.root)

    def test_a_venv_one_folder_up(self) -> None:
        """A venv one folder up."""
        src = self.root / "project" / "src"
        src.mkdir(parents=True)
        script = src / "app.py"
        script.write_text("", encoding="utf-8")
        self.assertIsNone(find_venv(script))
        make_venv(self.root / ".venv")  # two folders up
        self.assertIsNone(find_venv(script))
        root_venv = make_venv(self.root / "project" / ".venv")
        self.assertEqual(find_venv(script), root_venv)
        beside = make_venv(src / "venv")
        self.assertEqual(find_venv(script), beside)


class FillingInTests(Script):
    """The dialog fills in what it finds."""

    def test_naming_the_script_is_enough(self) -> None:
        """The class and the venv filled in, and said under the program."""
        make_venv(self.root / ".venv")
        dialog = RunDialog(program=str(self.script))
        self.assertEqual(dialog.class_box.text, "Notepad")
        self.assertEqual(
            dialog.class_box.suggestions, ["Notepad", "Big", "Other", "Helper"]
        )
        self.assertEqual(dialog.venv.text, str(self.root / ".venv"))
        self.assertEqual(
            dialog.summary.text, "Runs Notepad, with the virtual environment .venv"
        )
        dialog.accept()
        assert dialog.entry is not None
        self.assertEqual(dialog.entry.target, f"{self.script.resolve()}:Notepad")
        self.assertEqual(dialog.entry.venv, str((self.root / ".venv").resolve()))

    def test_typed_in(self) -> None:
        """Typed in."""
        dialog = RunDialog()
        for char in str(self.script):
            dialog.program.handle_key(char, Shortcuts())
        self.assertEqual(dialog.class_box.text, "Notepad")
        dialog.class_box.text = "Big"  # the user's choice
        other = self.root / "other.py"
        other.write_text("class Clock(Application): pass\n", encoding="utf-8")
        dialog.program.text = str(other)
        dialog._program_changed()  # pylint: disable=protected-access
        self.assertEqual(dialog.class_box.text, "Big")
        self.assertEqual(dialog.class_box.suggestions, ["Clock"])

    def test_a_module_after_a_script(self) -> None:
        """A module after a script."""
        make_venv(self.root / ".venv")
        dialog = RunDialog(program=str(self.script))
        dialog.program.text = "pkg.mod"
        dialog._program_changed()  # pylint: disable=protected-access
        self.assertEqual((dialog.class_box.text, dialog.venv.text), ("", ""))

    def test_the_options_open_and_close(self) -> None:
        """The options open and close."""
        dialog = RunDialog(program=str(self.script))
        self.assertFalse(dialog.options.expanded)
        self.assertFalse(dialog.class_box.is_shown)
        height = dialog.rect.height
        dialog.options.expand()
        self.assertTrue(dialog.class_box.is_shown and dialog.venv.is_shown)
        self.assertEqual(dialog.rect.height, height + RunDialog.OPTIONS_HEIGHT)
        ok = dialog.widget("ok")
        assert ok is not None
        self.assertLessEqual(ok.rect.bottom, dialog.interior.height)  # shadow too
        dialog.options.collapse()
        self.assertEqual(dialog.rect.height, height)

    def test_a_module_or_nothing(self) -> None:
        """For a module, nothing to read; with nothing named, nothing said."""
        dialog = RunDialog(program="pkg.mod:App")
        self.assertEqual(dialog.summary.text, "Runs pkg.mod:App")
        self.assertEqual(RunDialog().summary.text, "")
        missing = RunDialog(program=str(self.root / "missing.py"))
        self.assertEqual(missing.summary.text, "No such script")


class RunDialogTests(unittest.TestCase):
    """Reading a script to guess its class."""

    def test_a_script_too_large_to_read(self) -> None:
        """Nothing is guessed."""
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder, "app.py")
            script.write_text("x = 1\n", encoding="utf-8")
            with mock.patch.object(rundialog, "LARGEST_SCRIPT", 1):
                self.assertEqual(rundialog._read_classes(script), ([], set()))

    def test_a_base_that_is_neither_a_name_nor_an_attribute(self) -> None:
        """No name."""
        base = ast.parse("class A(make()): pass").body[0]
        assert isinstance(base, ast.ClassDef)
        self.assertEqual(rundialog._base_name(base.bases[0]), "")


class RunDialogGapTests(unittest.TestCase):
    """The Run dialog, in the rarer cases."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.script = Path(folder.name, "app.py")
        self.script.write_text(
            "from dasha import Application\nclass App(Application): pass\n",
            encoding="utf-8",
        )

    def test_the_same_script_again(self) -> None:
        """Nothing is read again."""
        dialog = RunDialog()
        dialog.program.text = str(self.script)
        dialog._program_changed()
        read = dialog._read
        dialog._program_changed()
        self.assertEqual(dialog._read, read)

    def test_a_class_and_environment_typed_first(self) -> None:
        """Not replaced by guesses."""
        dialog = RunDialog()
        dialog.class_box.text = "Mine"
        dialog.venv.text = "my-venv"
        dialog.program.text = str(self.script)
        dialog._program_changed()
        self.assertEqual(dialog.class_box.text, "Mine")
        self.assertEqual(dialog.venv.text, "my-venv")

    def test_fitting_the_options_on_a_desktop(self) -> None:
        """Kept within reach."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        dialog = RunDialog()
        manager.add(dialog)
        options = mock.Mock()
        options.expanded = True
        with mock.patch.object(manager, "keep_reachable") as keep:
            dialog._fit(options)
        keep.assert_called_once_with(dialog)


if __name__ == "__main__":
    unittest.main()
