"""Tests for dialog boxes: modality, results, reading their widgets, fitting what is in
them, lining up messages, waiting their turn, the popups they use, editing an
installed application in the Configuration dialog, and the file and Run dialogs."""

# pylint: disable=too-many-lines

# pylint: disable=protected-access

import json
import os
import shutil
import tempfile
import unittest
from collections.abc import Callable, Sequence
from dataclasses import replace
from multiprocessing.connection import Connection
from typing import cast, Any
from unittest import mock

from dasha import __version__, install, receipts, registry, filedialog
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
from dasha.menu import Menu, MenuItem, separator
from dasha.protocol import Message
from dasha.registry import read_manifest
from dasha.remote import RemoteWindow
from dasha.shortcuts import Shortcuts
from dasha.statusbar import StatusBar
from dasha.terminal import Terminal
from dasha.widgets import Button, Label, AutoCompleteBox
from dasha.window import Window

from tests.support import assert_lines_shown, without_styles, pipe
from tests.test_appstore import Store, make_entry
from tests.test_hosting import drain
from tests.test_manager import FakeTerminal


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

    def test_only_a_button_with_an_answer_answers(self) -> None:
        """A button without a result leaves the dialog waiting."""
        dialog = confirm("Q", "?")
        dialog.button_pressed(Button("Help", 0, 0))
        self.assertIsNone(dialog.result)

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


if __name__ == "__main__":
    unittest.main()
