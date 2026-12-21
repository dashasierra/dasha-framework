"""Tests for applications in their own processes, the application side of the desktop,
and what a hosted application's windows and menus tell the desktop."""

# pylint: disable=too-many-lines
# pylint: disable=protected-access

import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from io import StringIO
from multiprocessing.connection import Connection
from pathlib import Path
from typing import cast
from unittest.mock import patch
from unittest import mock
import subprocess

from dasha.border import SINGLE, Border
from dasha.canvas import Canvas, Rect
from dasha.client import (
    ClientManager,
    encode_menus,
    look_of,
    run_hosted,
    _Waker,
    frame_of,
    menu_at,
)
from dasha.clipboard import CLIPBOARD
from dasha.dialog import Dialog, confirm, information, ListPopup, Popup
from dasha.widgets import Button, TextBox, Widget
from dasha.events import MouseEvent
from dasha.help import HelpDialog
from dasha.hosting import AppHost, AppServer, _local_path
from dasha.remote import RemoteWindow, MAX_MENU_ITEMS, decode_frame
from dasha.manager import PresentationManager
from dasha.menu import Menu, MenuItem, separator
from dasha.protocol import (
    PROTOCOL_VERSION,
    Message,
    ProtocolError,
    StyleTable,
    decode,
    decode_mouse,
    decode_rect,
    decode_row,
    decode_style,
    encode_mouse,
    encode_rect,
    encode_row,
    encode_style,
    receive,
    send,
    ADDRESS_VARIABLE,
    MINIMUM_VERSION,
    WINDOW_FRAME,
    encode_border,
)
from dasha.shortcuts import Shortcuts
from dasha.style import BLUE, CYAN, Style, RED
from dasha.terminal import Terminal
from dasha.window import Window
from dasha import hosting, protocol, client, theme
from dasha.processes import ProcessTree, DESKTOP_PID_VARIABLE
from tests.hosted_apps import Broken, Hello, Helpful
from tests.support import (
    HOSTED_HELP,
    KeyTaker,
    hosted,
    pipe,
    serving,
    tests_importable,
)
from tests.test_manager import FakeTerminal

WELCOME: Message = {
    "type": "welcome",
    "version": PROTOCOL_VERSION,
    "size": [80, 24],
    "shortcuts": {},
}


def drain(connection: Connection) -> list[Message]:
    """Every message waiting on a connection.

    :param connection: The connection.
    """
    messages = []
    try:
        while connection.poll(0.1):
            messages.append(receive(connection))
    except (EOFError, OSError):
        pass  # the other end has gone
    return messages


def of_type(messages: list[Message], kind: str) -> list[Message]:
    """The messages of one type.

    :param messages: The messages.
    :param kind: Message type.
    """
    return [message for message in messages if message["type"] == kind]


class ProtocolTests(unittest.TestCase):
    """Encoding values in messages."""

    def test_round_trips(self) -> None:
        """Styles, rects and mouse events survive the trip."""
        style = Style(foreground=BLUE, background=CYAN, bold=True, underline=True)
        self.assertEqual(decode_style(encode_style(style)), style)
        self.assertEqual(decode_rect(encode_rect(Rect(1, 2, 3, 4))), Rect(1, 2, 3, 4))
        event = MouseEvent("press", "left", 3, 4, shift=True, clicks=2)
        self.assertEqual(decode_mouse(encode_mouse(event)), event)

    def test_rows_as_runs(self) -> None:
        """A row is runs of one style; each style is sent once."""
        a, b = Style(foreground=BLUE), Style(background=CYAN)
        cells = [("h", a), ("i", a), (" ", b), ("!", a)]
        table = StyleTable()
        runs = encode_row(cells, table)
        self.assertEqual(runs, [["hi", 0], [" ", 1], ["!", 0]])
        styles = [decode_style(style) for style in table.styles]
        self.assertEqual(decode_row(runs, styles), cells)
        self.assertEqual(encode_row([], table), [])

    def test_bad_messages(self) -> None:
        """Anything but a JSON object with a type is refused."""
        for data in (b"\xff", b"[1]", b'{"no": "type"}', b"{"):
            with self.assertRaises(ProtocolError):
                decode(data)

    def test_send_and_receive(self) -> None:
        """A message arrives as it was sent."""
        here, there = pipe()
        send(here, "key", id=1, key="a")
        self.assertEqual(receive(there), {"type": "key", "id": 1, "key": "a"})


class ClientCase(unittest.TestCase):
    """The application's side, over a pipe instead of the desktop."""

    def setUp(self) -> None:
        self.desktop, app_end = pipe()
        self.manager = ClientManager(app_end, WELCOME)
        self.manager.quit_when_empty = True  # as run_hosted sets it
        self.addCleanup(self.manager.stop_listening)
        self.app = self.manager.launch(Hello)
        self.window = self.app.windows[0]

    def tell(self, kind: str, **fields: object) -> None:
        """Send a message and let it act.

        :param kind: Message type.
        :param fields: Message fields.
        """
        send(self.desktop, kind, **fields)
        self.manager.pump()


class ClientTests(ClientCase):
    """The application's side, over a pipe instead of the desktop."""

    def test_a_change_of_colours_alone_is_sent(self) -> None:
        """A change of colours alone is sent."""
        self.manager.flush()
        drain(self.desktop)
        dark = Style(foreground=CYAN, background=BLUE)
        self.window.body_style = dark
        self.manager.flush()
        paint = of_type(drain(self.desktop), "paint")[0]
        sent = {number for number, _ in paint["rows"]}
        self.assertEqual(sent, set(range(self.window.interior.height)))
        styles = [decode_style(style) for style in paint["styles"]]
        blank = paint["rows"][-1][1]  # the last row: blank, in the body's colours
        self.assertEqual(styles[blank[0][1]], dark)

    def test_window_state_and_contents(self) -> None:
        """The first flush describes the window, its menus and its inside."""
        self.manager.flush()
        messages = drain(self.desktop)
        (state,) = of_type(messages, "window")
        self.assertEqual(state["title"], "Hello")
        self.assertEqual(decode_rect(state["rect"]), Rect(2, 2, 6, 30))
        self.assertEqual(state["look"], "window")
        self.assertEqual(state["flags"], [False, False, False, True])
        (paint,) = of_type(messages, "paint")
        self.assertEqual(paint["size"], [28, 4])
        self.assertEqual(len(paint["rows"]), 4)  # everything, the first time
        first_row = "".join(text for text, _ in paint["rows"][0][1])
        self.assertTrue(first_row.startswith(" Hello"))
        self.manager.flush()
        self.assertEqual(drain(self.desktop), [])  # nothing changed

    def test_keys_reach_the_widgets(self) -> None:
        """Typing changes only the rows it changes, and moves the cursor."""
        self.manager.flush()
        drain(self.desktop)
        number = self.manager.window_id(self.window)
        self.tell("active", id=number)
        self.tell("key", id=number, key="x")
        self.manager.flush()
        paints = of_type(drain(self.desktop), "paint")
        self.assertEqual([row for row, _ in paints[-1]["rows"]], [2])
        self.assertEqual(paints[-1]["cursor"], [2, 3])
        self.assertEqual(self.window.widget("text").value, "x")

    def test_desktop_moves_are_not_sent_back(self) -> None:
        """A move from the desktop is not echoed."""
        self.manager.flush()
        drain(self.desktop)
        number = self.manager.window_id(self.window)
        self.tell("rect", id=number, rect=[5, 6, 8, 40], maximised=False)
        self.assertEqual(self.window.rect, Rect(5, 6, 8, 40))
        self.manager.flush()
        messages = drain(self.desktop)
        self.assertEqual(of_type(messages, "window"), [])
        self.assertEqual(of_type(messages, "paint")[0]["size"], [38, 6])

    def test_window_menu_asks_the_desktop(self) -> None:
        """Window menu items become requests."""
        self.manager.flush()
        drain(self.desktop)
        self.manager.minimise(self.window)
        (request,) = of_type(drain(self.desktop), "request")
        number = self.manager.window_id(self.window)
        self.assertEqual((request["id"], request["op"]), (number, "minimise"))

    def test_menu_choices(self) -> None:
        """Menu choices."""
        chosen: list[str] = []
        sub = Menu("Sub", [MenuItem("&Deep", lambda: chosen.append("deep"))])
        self.app.menus = [
            Menu("&File", [MenuItem("&New", lambda: chosen.append("new")), separator(),
                           MenuItem("&More", submenu=sub),
                           MenuItem("&Off", lambda: chosen.append("off"),
                                    enabled=lambda: False)])  # fmt: skip
        ]
        self.manager.flush()
        (menus,) = of_type(drain(self.desktop), "menus")
        items = menus["menus"][0]["items"]
        self.assertEqual(
            [item["enabled"] for item in items], [True, False, True, False]
        )
        self.tell("menu", path=[0, 0])
        self.tell("menu", path=[0, 2, 0])
        self.tell("menu", path=[0, 3])  # greyed out: ignored
        self.tell("menu", path=[5, 5])  # nothing there: ignored
        self.assertEqual(chosen, ["new", "deep"])

    def test_no_choices_through_a_greyed_out_submenu(self) -> None:
        """No choices through a greyed-out submenu."""
        chosen: list[str] = []
        inner = Menu("Inner", [MenuItem("&Deep", lambda: chosen.append("deep"))])
        self.app.menus = [
            Menu("&Edit", [MenuItem("&More", submenu=inner, enabled=lambda: False)])
        ]
        self.tell("menu", path=[0, 0, 0])
        self.assertEqual(chosen, [])

    def test_menus_as_data(self) -> None:
        """Menus go as labels, shortcuts and enabled flags."""
        menus = [Menu("&File", [MenuItem("&Open", print, "F3", "Opens"), separator(),
                                MenuItem("Off")])]  # fmt: skip
        (data,) = encode_menus(menus)
        self.assertEqual(data["title"], "&File")
        items = cast(list[dict[str, object]], data["items"])
        self.assertEqual(
            [(i["label"], i["enabled"], i["separator"]) for i in items],
            [("&Open", True, False), ("", False, True), ("Off", False, False)],
        )

    def test_execute_waits_for_its_answer(self) -> None:
        """A dialog's answer arrives as input; other windows wait."""
        dialog = confirm("Q", "Sure?")
        dialog_id = 2  # the next window number
        number = self.manager.window_id(self.window)
        send(self.desktop, "key", id=number, key="y")  # to the dialog: no Y there
        send(self.desktop, "key", id=dialog_id, key="enter")
        self.assertEqual(self.manager.execute(dialog), "ok")
        self.assertEqual(self.window.widget("text").value, "")
        messages = drain(self.desktop)
        (state,) = [m for m in of_type(messages, "window") if m["id"] == dialog_id]
        self.assertTrue(state["modal"])
        self.assertEqual(state["look"], "dialog")
        self.assertIn({"type": "close", "id": dialog_id}, messages)

    def test_typing_ahead_reaches_the_dialog(self) -> None:
        """Typing ahead reaches the dialog."""
        dialog = Dialog("Name", 30, 6)
        name = dialog.add(TextBox(1, 1, 20, name="name"))
        dialog.add(Button("&OK", 3, 1, result="ok", default=True))
        number = self.manager.window_id(self.window)
        for key in "hi":
            send(self.desktop, "key", id=number, key=key)
        send(
            self.desktop,
            "mouse",
            id=number,
            event=encode_mouse(MouseEvent("press", "left", 4, 4)),
        )
        send(self.desktop, "key", id=number, key="enter")
        self.assertEqual(self.manager.execute(dialog), "ok")
        self.assertEqual(name.value, "hi")
        self.assertEqual(self.window.widget("text").value, "")

    def test_a_shortcut_goes_to_the_dialog(self) -> None:
        """A shortcut goes to the dialog."""
        chosen: list[str] = []
        self.app.menus = [
            Menu(
                "&Edit",
                [MenuItem("Select &all", lambda: chosen.append("all"), "Ctrl+A")],
            )
        ]
        dialog = Dialog("Name", 30, 6)
        name = dialog.add(TextBox(1, 1, 20, text="untitled.txt", name="name"))
        dialog.add(Button("&OK", 3, 1, result="ok", default=True))
        number = self.manager.window_id(self.window)
        send(self.desktop, "menu", path=[0, 0], key="ctrl+a")
        for key in "new":
            send(self.desktop, "key", id=number, key=key)
        send(self.desktop, "key", id=number, key="enter")
        self.assertEqual(self.manager.execute(dialog), "ok")
        self.assertEqual(name.value, "new")
        self.assertEqual(chosen, [])  # the menu item itself did not run

    def test_a_menu_choice_without_a_key_is_ignored(self) -> None:
        """A menu choice without a key is ignored."""
        chosen: list[str] = []
        self.app.menus = [
            Menu("&Edit", [MenuItem("&All", lambda: chosen.append("all"))])
        ]
        dialog = Dialog("Q", 30, 6)
        dialog.add(Button("&OK", 3, 1, result="ok", default=True))
        send(self.desktop, "menu", path=[0, 0])
        send(self.desktop, "key", id=2, key="enter")
        self.assertEqual(self.manager.execute(dialog), "ok")
        self.assertEqual(chosen, [])

    def test_escape_and_outside(self) -> None:
        """Escape cancels; so does a click outside a drop-down."""
        send(self.desktop, "key", id=2, key="escape")
        self.assertEqual(self.manager.execute(confirm("Q", "?")), "cancel")
        popup = Dialog("P", 10, 4)
        popup.close_on_outside_click = True
        send(self.desktop, "outside", id=3)
        self.assertEqual(self.manager.execute(popup), "cancel")

    def test_close_request(self) -> None:
        """The window closes as it would here; the application runs on."""
        self.manager.flush()
        drain(self.desktop)
        number = self.manager.window_id(self.window)
        self.tell("close_request", id=number)
        self.assertEqual(self.app.windows, [])
        self.assertTrue(self.app.is_running)
        self.assertTrue(self.manager.is_running)
        self.assertIn({"type": "close", "id": number}, drain(self.desktop))

    def test_may_close_and_quit(self) -> None:
        """Asked whether it may close, it answers; quit ends it."""
        self.tell("may_close")
        self.assertEqual(
            drain(self.desktop),
            [{"type": "answer", "question": "may_close", "ok": True}],
        )
        self.tell("quit")
        self.assertFalse(self.app.is_running)
        self.assertFalse(self.manager.is_running)

    def test_clipboard_both_ways(self) -> None:
        """Copies go to the desktop; the desktop's arrive."""
        CLIPBOARD.copy_text("from here")
        self.assertIn({"type": "clipboard", "text": "from here"}, drain(self.desktop))
        self.tell("clipboard", text="from there")
        self.assertEqual(CLIPBOARD.text, "from there")
        self.assertEqual(drain(self.desktop), [])  # not echoed back

    def test_desktop_gone(self) -> None:
        """A closed connection ends the application."""
        self.desktop.close()
        self.manager.pump()
        self.assertFalse(self.manager.is_running)


class DesktopCase(unittest.TestCase):
    """RemoteWindow and AppHost, with the application at the end of a pipe."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(80, 24)
        self.server = serving(self, self.manager)
        self.host = AppHost(self.server, "tests.hosted_apps:Hello", "Hello")
        self.app_end, desktop_end = pipe()
        self.host.connected(desktop_end)
        self.server.hosts.append(self.host)
        self.manager.add_application(self.host.application)

    def state(self, **changes: object) -> Message:
        """A window message, with changes.

        :param changes: Fields to change.
        """
        state: Message = {
            "type": "window", "id": 1, "title": "Hello", "rect": [2, 2, 6, 30],
            "maximised": False, "flags": [True, True, True, True], "look": "window",
            "modal": False, "outside": False, "status": "Hi", "hints": [["F1", "Help"]],
            "footer": [], "content": [28, 4], "scroll": [0, 0],
        }  # fmt: skip
        state.update(changes)
        return state

    def open(self, **changes: object) -> RemoteWindow:
        """Show a window from the application.

        :param changes: Fields to change.
        """
        self.host.handle(self.state(**changes))
        window = self.host.windows[int(cast(int, changes.get("id", 1)))]
        return window


class DesktopSideTests(DesktopCase):
    """RemoteWindow and AppHost, with the application at the end of a pipe."""

    def test_a_window_appears(self) -> None:
        """A window message puts a window on the desktop."""
        window = self.open()
        self.assertIs(self.manager.active_window, window)
        self.assertEqual(window.rect, Rect(2, 2, 6, 30))
        self.assertIn(window, self.host.application.windows)
        self.assertEqual(self.manager.status(), "Hi")
        self.assertEqual(self.manager.key_hints(), [("F10", "Menu"), ("F1", "Help")])

    def test_contents_are_drawn_in_the_frame(self) -> None:
        """Rows sent are drawn inside the frame."""
        window = self.open()
        style = Style(foreground=BLUE)
        self.host.handle(
            {"type": "paint", "id": 1, "size": [28, 4], "styles": [encode_style(style)],
             "rows": [[1, [["Hi there", 0]]]], "cursor": [1, 2]}  # fmt: skip
        )
        canvas = Canvas(80, 24)
        window.paint(canvas, True)
        self.assertEqual(canvas.text(4)[3:11], "Hi there")
        self.assertEqual(canvas.cell(4, 3)[1], style)
        self.assertEqual(canvas.cursor, (4, 5))
        self.assertEqual(canvas.text(2)[2], "╔")

    def test_new_shortcuts_reach_it(self) -> None:
        """Every action but the desktop's own is sent to it."""
        shortcuts = Shortcuts({"exit": ["ctrl+k"]})
        drain(self.app_end)
        self.manager.set_shortcuts(shortcuts)
        self.assertEqual(
            of_type(drain(self.app_end), "shortcuts"),
            [{"type": "shortcuts", "shortcuts": shortcuts.shared}],
        )

    def test_the_help_key_goes_to_its_window(self) -> None:
        """The help key goes to its window."""
        window = self.open()
        self.manager.handle_event("f1")
        self.assertEqual(
            of_type(drain(self.app_end), "key"),
            [{"type": "key", "id": window.number, "key": "f1"}],
        )

    def test_the_help_key_reaches_it_past_the_desktops_own_help(self) -> None:
        """A Help item that shows the key must not take it from its window."""
        window = self.open()
        self.manager.help_folder = HOSTED_HELP
        self.manager.help_menu.items.append(
            MenuItem(
                "&Contents",
                self.manager.show_desktop_help,
                "F1",
                shows_key_only=True,
            )
        )
        self.manager.handle_event("f1")
        self.assertEqual(
            of_type(drain(self.app_end), "key"),
            [{"type": "key", "id": window.number, "key": "f1"}],
        )
        self.assertEqual(self.manager.windows, (window,))

    def test_the_help_key_with_no_window_is_a_message(self) -> None:
        """An application with no window has none to send the key to."""
        self.manager.handle_event("f1")
        self.assertEqual(of_type(drain(self.app_end), "help"), [{"type": "help"}])

    def test_an_application_with_no_window_is_not_given_the_desktops_help(self) -> None:
        """An application with no window is not given the desktops help."""
        self.manager.help_folder = HOSTED_HELP
        self.manager.handle_event("f1")
        self.assertEqual(self.manager.windows, ())

    def test_the_desktops_dialog_has_the_desktops_help(self) -> None:
        """The desktop's dialog has the desktop's help."""
        self.open()
        self.manager.help_folder = HOSTED_HELP
        dialog = information("About", "Dasha Framework")
        self.manager.add(dialog)
        dialog.modal = True
        seen: list[Dialog] = []
        with (
            patch.object(self.manager, "execute", seen.append),
            patch.object(PresentationManager, "can_show_dialogs", True),
        ):
            self.manager.handle_modal_event(dialog, "f1")
        self.assertEqual([type(shown) for shown in seen], [HelpDialog])
        self.assertEqual(of_type(drain(self.app_end), "help"), [])

    def test_keys_go_on_except_the_desktops(self) -> None:
        """Keys go on, except the desktop's own."""
        window = self.open()
        shortcuts = Shortcuts()
        self.assertTrue(window.handle_key("a", shortcuts))
        self.assertFalse(window.handle_key("f6", shortcuts))  # next window
        self.assertFalse(window.handle_key("ctrl+q", shortcuts))
        window.handle_mouse(MouseEvent("press", "left", 4, 5))
        window.handle_paste("pasted")
        messages = drain(self.app_end)
        self.assertEqual([m["type"] for m in messages], ["key", "mouse", "paste"])

    def test_a_message_it_cannot_act_on_ends_it_alone(self) -> None:
        """A bad message ends only that application."""
        for bad in (
            {"type": "paint", "id": 1, "size": [28, 4], "styles": [],
             "rows": [[0, [["Hi", 5]]]], "cursor": None},
            {"type": "request", "id": None},
        ):  # fmt: skip
            with self.subTest(bad=bad["type"]):
                self.setUp()
                window = self.open()
                connection = cast(Connection, self.host.connection)
                # As _greet does for a connection it welcomes.
                # pylint: disable-next=protected-access
                self.server._by_connection[id(connection)] = self.host
                # pylint: disable-next=protected-access
                self.server._dispatch(connection, bad)
                self.assertTrue(self.host.ended)
                self.assertNotIn(window, self.manager.windows)
                self.assertNotIn(self.host, self.server.hosts)
                self.assertEqual(
                    self.server.notices,
                    [
                        (
                            "Application stopped",
                            "Hello sent something that could not be "
                            "understood, so it was ended.",
                        )
                    ],
                )

    def test_close_asks_the_application(self) -> None:
        """Closing asks; the application closes it."""
        window = self.open()
        self.manager.close(window)
        self.assertIn(window, self.manager.windows)
        self.assertEqual(drain(self.app_end), [{"type": "close_request", "id": 1}])
        self.host.handle({"type": "close", "id": 1})
        self.assertNotIn(window, self.manager.windows)

    def test_menus_stay_behind_its_dialog(self) -> None:
        """Menus stay behind its dialog."""
        self.open()
        self.host.set_menus(encode_menus([Menu("&File", [MenuItem("&New", print)])]))
        self.open(id=2, title="Q", look="dialog", modal=True)
        titles = [menu.title for menu in self.manager.bar_menus()]
        self.assertEqual(titles[1:], ["&File", "&Window"])
        self.assertEqual(self.manager.inert_menus(), [1, 2])

    def test_a_shortcut_with_its_dialog_known(self) -> None:
        """A shortcut with its dialog known."""
        main = self.open()
        self.host.set_menus(
            encode_menus([Menu("&Edit", [MenuItem("&All", print, "Ctrl+A")])])
        )
        dialog = self.open(id=2, title="Q", look="dialog", modal=True)
        self.manager.bring_to_front(main)
        drain(self.app_end)
        self.manager.menu_bar.shortcut_key = "ctrl+a"  # as while a shortcut runs
        try:
            self.host.choose([0, 0])
        finally:
            self.manager.menu_bar.shortcut_key = None
        self.assertIs(self.manager.active_window, dialog)
        self.assertEqual(
            drain(self.app_end), [{"type": "key", "id": 2, "key": "ctrl+a"}]
        )

    def test_the_key_goes_with_a_shortcut(self) -> None:
        """No dialog known: a shortcut's choice carries its key."""
        self.open()
        self.host.set_menus(
            encode_menus([Menu("&Edit", [MenuItem("&All", print, "Ctrl+A")])])
        )
        drain(self.app_end)
        self.manager.handle_event("ctrl+a")
        self.assertEqual(
            drain(self.app_end), [{"type": "menu", "path": [0, 0], "key": "ctrl+a"}]
        )

    def test_a_dialog_blocks_its_own_windows(self) -> None:
        """A dialog blocks its own windows."""
        main = self.open()
        self.host.set_menus(encode_menus([Menu("&File", [MenuItem("&New", print)])]))
        dialog = self.open(id=2, title="Q", look="dialog", modal=True)
        self.assertEqual(dialog.frame_style, Dialog.frame_style)
        self.assertIsNone(dialog.application)
        self.assertEqual(self.host.application.windows, [main])
        self.manager.bring_to_front(main)
        main.handle_key("a", Shortcuts())
        self.assertIs(self.manager.active_window, dialog)
        self.manager.bring_to_front(main)
        action = self.host.application.menus[0].items[0].action
        assert action is not None
        action()
        self.assertIs(self.manager.active_window, dialog)
        self.assertEqual(drain(self.app_end), [])

    def test_greyed_out_submenus_stay_greyed(self) -> None:
        """Greyed-out submenus stay greyed."""
        self.open()
        inner = Menu("Inner", [MenuItem("&Deep", print)])
        greyed = MenuItem("&More", submenu=inner, enabled=lambda: False)
        self.host.set_menus(encode_menus([Menu("&Edit", [greyed])]))
        (item,) = self.host.application.menus[0].items
        self.assertIsNotNone(item.submenu)
        self.assertFalse(item.is_available)

    def test_a_menu_after_the_window_menu(self) -> None:
        """A menu after the Window menu."""
        self.open()
        self.host.handle(
            {"type": "menus", "menus": encode_menus(
                [Menu("&Help", [MenuItem("&Index", print)], after_window=True),
                 Menu("&File", [MenuItem("&New", print)])])}
        )  # fmt: skip
        menus = self.manager.bar_menus()[1:]
        self.assertEqual([m.title for m in menus], ["&File", "&Window", "&Help"])
        action = menus[-1].items[0].action
        assert action is not None
        action()
        self.assertEqual(drain(self.app_end), [{"type": "menu", "path": [0, 0]}])

    def test_menus_from_an_earlier_version(self) -> None:
        """Menus from an earlier version."""
        self.open()
        self.host.handle(
            {"type": "menus", "menus": [
                {"title": "&File", "items": []},
                {"title": "&Edit", "items": [], "after_window": "yes"}]}
        )  # fmt: skip
        self.assertEqual(
            [menu.title for menu in self.manager.bar_menus()][1:],
            ["&File", "&Edit", "&Window"],
        )

    def test_menu_choices_go_back(self) -> None:
        """Menu choices go back."""
        self.open()
        self.host.handle(
            {"type": "menus", "menus": encode_menus(
                [Menu("&File", [MenuItem("&New", print), MenuItem("Off")])])}
        )  # fmt: skip
        self.assertEqual(
            [menu.title for menu in self.manager.bar_menus()][1:], ["&File", "&Window"]
        )
        file_menu = self.host.application.menus[0]
        action = file_menu.items[0].action
        assert action is not None
        self.assertIsNone(file_menu.items[1].action)
        action()
        self.assertEqual(drain(self.app_end), [{"type": "menu", "path": [0, 0]}])

    def test_flush_tells_what_changed(self) -> None:
        """Active window, size and moves go to it."""
        window = self.open()
        self.server.flush()
        messages = drain(self.app_end)
        self.assertIn({"type": "active", "id": 1}, messages)
        self.assertIn({"type": "size", "columns": 80, "lines": 24}, messages)
        self.assertEqual(of_type(messages, "rect"), [])
        window.move_to(5, 5)
        self.server.flush()
        moved = drain(self.app_end)[-1]
        self.assertEqual((moved["type"], moved["rect"]), ("rect", [5, 5, 6, 30]))

    def test_outside_press_closes_a_drop_down(self) -> None:
        """A press outside closes a drop-down."""
        self.open(look="popup", modal=True, outside=True)
        self.assertTrue(self.server.outside_press(MouseEvent("press", "left", 20, 70)))
        self.assertFalse(self.server.outside_press(MouseEvent("press", "left", 3, 3)))
        self.assertEqual(drain(self.app_end), [{"type": "outside", "id": 1}])

    def test_a_waiting_popup_is_told_where_the_mouse_is(self) -> None:
        """Mouse movement goes to the application's menu, and to nothing else."""
        self.open(look="popup", modal=True)
        self.manager.handle_event(MouseEvent("move", "none", 4, 5))
        sent = of_type(drain(self.app_end), "mouse")
        self.assertEqual(len(sent), 1)
        self.assertEqual(
            decode_mouse(sent[0]["event"]), MouseEvent("move", "none", 4, 5)
        )

    def test_a_window_is_not_told_where_the_mouse_is(self) -> None:
        """A window, or a popup that is not waiting, hears nothing of it."""
        self.open()
        self.manager.handle_event(MouseEvent("move", "none", 4, 5))
        self.assertEqual(of_type(drain(self.app_end), "mouse"), [])
        self.host.handle(self.state(look="popup", modal=False))
        self.manager.handle_event(MouseEvent("move", "none", 4, 5))
        self.assertEqual(of_type(drain(self.app_end), "mouse"), [])

    def test_the_submenu_delay_goes_to_applications(self) -> None:
        """It is in the welcome, and sent again when it changes."""
        self.manager.set_submenu_delay(0.25)
        self.assertEqual(
            of_type(drain(self.app_end), "submenu_delay"),
            [{"type": "submenu_delay", "milliseconds": 250}],
        )

    def test_asking_to_close(self) -> None:
        """No stops shutting down; yes from all goes on."""
        closed: list[bool] = []
        self.server.ask_to_close(lambda: closed.append(True))
        self.assertEqual(drain(self.app_end), [{"type": "may_close"}])
        self.server.answered(self.host, False)
        self.assertEqual(closed, [])
        self.server.ask_to_close(lambda: closed.append(True))
        self.server.answered(self.host, True)
        self.assertEqual(closed, [True])

    def other_application(self) -> tuple[AppHost, Connection]:
        """A second application, in the background behind Hello."""
        other = AppHost(self.server, "x:Y", "Other")
        other_end, other_desktop_end = pipe()
        other.connected(other_desktop_end)
        self.server.hosts.append(other)
        self.manager.add_application(other.application)
        self.manager.switch_to(self.host.application)
        return other, other_end

    def test_it_cannot_put_its_window_off_screen(self) -> None:
        """It cannot put its window off screen."""
        window = self.open()
        drain(self.app_end)
        self.host.handle(self.state(rect=[2, 9000, 6, 30]))
        self.assertEqual(window.rect.column, 80 - 4)
        self.host.flush()
        self.assertIn("rect", [m["type"] for m in drain(self.app_end)])

    def test_a_click_on_its_hint_presses_the_key(self) -> None:
        """A click on its hint presses the key."""
        self.open()
        drain(self.app_end)
        places = self.manager.status_bar.hint_places(
            80, self.manager.key_hints(), self.manager.status_owner
        )
        begin = next(begin for begin, _, (key, _) in places if key == "F1")
        self.manager.handle_event(MouseEvent("press", "left", 23, begin + 1))
        self.assertIn({"type": "key", "id": 1, "key": "f1"}, drain(self.app_end))

    def test_shared_clipboard(self) -> None:
        """The shared clipboard."""
        other, other_end = self.other_application()
        self.host.handle({"type": "clipboard", "text": "shared"})
        self.assertEqual(CLIPBOARD.text, "shared")
        other.handle(self.state(title="Other"))  # opens behind Hello's work
        self.server.flush()
        self.assertNotIn("clipboard", [m["type"] for m in drain(other_end)])
        # No echo of its own copy.
        self.assertNotIn("clipboard", [m["type"] for m in drain(self.app_end)])
        self.manager.switch_to(other.application)
        self.server.flush()
        self.assertIn({"type": "clipboard", "text": "shared"}, drain(other_end))

    def test_background_application_cannot_set_the_clipboard(self) -> None:
        """A background application cannot set the clipboard."""
        other, _ = self.other_application()
        CLIPBOARD.copy_text("mine")
        other.handle({"type": "clipboard", "text": "rm -rf ~"})
        self.assertEqual(CLIPBOARD.text, "mine")

    def test_crash(self) -> None:
        """Ending without a goodbye: its windows go, and it is reported."""
        self.open()
        self.host.finish(crashed=True)
        self.assertEqual(self.manager.windows, ())
        self.assertEqual(self.manager.applications, ())
        self.assertEqual(
            self.server.notices,
            [("Application stopped", "Hello stopped unexpectedly.")],
        )

    def test_a_goodbye_is_no_crash(self) -> None:
        """An application that says goodbye did not crash."""
        self.open()
        self.host.handle({"type": "bye"})
        self.app_end.close()
        self.server.poll()  # nothing queued: the reader thread is not running
        self.host.finish(crashed=not self.host.said_bye)
        self.assertEqual(self.server.notices, [])


class SlowTerminal(FakeTerminal):
    """A terminal that waits for real until done.

    :param manager: The desktop.
    :param done: Returns whether to stop.
    """

    def __init__(self, manager: PresentationManager, done: Callable[[], bool]) -> None:
        super().__init__([], sizes=[(80, 24)])
        self.manager = manager
        self.done = done
        self.deadline = time.monotonic() + 30  # as long as it has to connect

    def read(self, timeout: float | None = None) -> str:
        if self.done() or time.monotonic() > self.deadline:
            self.manager.quit()
        time.sleep(0.02)
        return ""


class ProcessTests(unittest.TestCase):
    """Real application processes."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        tests_importable(self)
        self.manager = PresentationManager()
        self.manager.use_processes = True
        self.server = serving(self, self.manager)
        self.server.log_folder = Path(folder.name)

    def run_until(self, done: Callable[[], bool]) -> None:
        """Run the desktop until done.

        :param done: Returns whether to stop.
        """
        self.manager.run(cast(Terminal, SlowTerminal(self.manager, done)))

    def test_an_application_in_its_own_process(self) -> None:
        """It starts, connects and shows."""
        self.manager.start(Hello)
        self.run_until(lambda: bool(self.manager.windows))
        self.assertEqual([w.title for w in self.manager.windows], ["Hello"])
        self.assertEqual(self.server.hosts, [])  # stopped with the desktop
        self.assertEqual(self.server.notices, [])

    def test_help_in_its_own_process(self) -> None:
        """Help in its own process."""
        self.manager.start(Helpful)
        seen: dict[str, object] = {}

        def helped() -> bool:
            front = self.manager.windows[-1] if self.manager.windows else None
            if not isinstance(front, RemoteWindow):
                return False
            if "pressed" not in seen:
                seen["pressed"] = True
                self.manager.handle_event("f1")
            elif front.title == "Helpful Help" and "body" not in seen:
                # pylint: disable-next=protected-access
                rows = front._runs
                cells = "".join(text for runs in rows for text, _ in runs)
                if not cells.strip():
                    return False  # its rows come in a message after its frame
                seen["body"] = front.body_style.background
                seen["hints"] = self.manager.key_hints()
                seen["cells"] = cells
                self.manager.handle_event("escape")
            elif "body" in seen:
                return front.title == "Helpful"
            return False

        self.run_until(helped)
        self.assertEqual(seen["body"], CYAN)
        self.assertIn(("Esc", "Close"), cast(list[tuple[str, str]], seen["hints"]))
        self.assertIn("The text box", cast(str, seen["cells"]))
        self.assertEqual(self.server.notices, [])

    def test_a_crash_is_reported(self) -> None:
        """The desktop says which application stopped, and its last words."""
        said: list[object] = []

        def reported() -> bool:
            for window in self.manager.windows:
                if window.title == "Application stopped":
                    said.extend(window.values.values())
            return bool(said)

        self.manager.start(Broken)
        self.run_until(reported)
        self.assertIn("Broken stopped unexpectedly.", said)
        self.assertIn("RuntimeError: broken on purpose", said)

    def test_its_log_is_private(self) -> None:
        """Its log is private."""
        self.server.log_folder = self.server.log_folder / "logs"
        self.manager.start(Hello)
        host = self.server.hosts[0]
        modes: list[int] = []

        def running() -> bool:
            """While Hello runs (its log, empty, goes once it has ended)."""
            if not self.manager.windows:
                return False
            assert host.log_path is not None
            modes.append(stat.S_IMODE(host.log_path.stat().st_mode))
            modes.append(stat.S_IMODE(self.server.log_folder.stat().st_mode))
            return True

        self.run_until(running)
        assert host.log_path is not None
        self.assertNotIn(host.token[:6], host.log_path.name)
        if os.name == "posix":
            self.assertEqual(modes, [0o600, 0o700])
        self.assertFalse(host.log_path.exists())  # Hello wrote nothing

    def test_protocol_version(self) -> None:
        """There is a version to check."""
        self.assertIsInstance(PROTOCOL_VERSION, int)


def own_threads() -> list[str]:
    """The desktop's running threads."""
    return [
        thread.name
        for thread in threading.enumerate()
        if thread.is_alive()
        and ("_send_all" in thread.name or "_accept_all" in thread.name)
    ]


class ListenerTests(unittest.TestCase):
    """Accepting connections."""

    def test_stop_all_ends_its_threads(self) -> None:
        """``stop_all`` ends its threads."""
        # pylint: disable=protected-access
        before = own_threads()
        server = AppServer(PresentationManager())
        hosted(server, "One")
        hosted(server, "Two")
        server._listen()
        self.assertGreater(len(own_threads()), len(before))
        server.stop_all(0)
        deadline = time.monotonic() + 30  # a busy machine; they do end
        while own_threads() != before and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(own_threads(), before)

    def test_accept_failing_over_and_over(self) -> None:
        """A failing accept backs off."""
        # pylint: disable=protected-access
        server = AppServer(PresentationManager())
        self.addCleanup(server.stop_all, 0)
        tries = []

        class Failing:  # pylint: disable=too-few-public-methods
            """A listener whose every accept fails."""

            def accept(self) -> None:
                """Fail, noting when."""
                tries.append(time.monotonic())
                raise OSError("no handles left")

        server._listener = Failing()  # type: ignore[assignment]
        thread = threading.Thread(target=server._accept_all, daemon=True)
        thread.start()
        time.sleep(0.5)
        server._listener = None
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertGreaterEqual(len(tries), 2)
        self.assertLessEqual(len(tries), 8)


class ManagerTests(ClientCase):
    """The application's side."""

    def test_removing_a_window_that_was_never_told(self) -> None:
        """Nothing to close on the desktop."""
        window = Window("Quiet", Rect(1, 1, 5, 20))
        PresentationManager.add(self.manager, window)
        drain(self.desktop)
        self.manager.remove(window)
        self.assertEqual(drain(self.desktop), [])

    def test_a_dialog_already_shown(self) -> None:
        """Not added again."""
        dialog = Dialog("Hello", 20, 5)
        self.manager.add(dialog)
        self.manager._running = False
        self.assertIsNone(self.manager.execute(dialog))

    def test_a_dialog_removed_while_it_waits(self) -> None:
        """Not removed twice."""
        dialog = Dialog("Hello", 20, 5)

        def answer() -> None:
            self.manager.remove(dialog)
            dialog.result = "ok"

        with mock.patch.object(self.manager, "pump", side_effect=answer):
            self.assertEqual(self.manager.execute(dialog), "ok")

    def test_serving_after_the_connection_closed(self) -> None:
        """Nothing more is said."""
        self.manager.connection.close()
        with mock.patch.object(self.manager, "_now_running"):
            self.manager._running = False
            self.manager.serve()

    def test_pumping_when_not_running(self) -> None:
        """Does not wait."""
        self.manager._running = False
        self.manager.pump()

    def test_telling_of_a_window_not_known_yet(self) -> None:
        """Nothing to update."""
        self.manager._told(Window("New", Rect(0, 0, 5, 20)), title="x")

    def test_input_of_a_kind_it_does_not_know(self) -> None:
        """Ignored."""
        self.manager._input(self.window, "something", {})

    def test_a_scroll_that_a_widget_takes(self) -> None:
        """Not scrolled by the window."""
        message = {"event": encode_mouse(MouseEvent("scroll", "up", 1, 1))}
        with (
            mock.patch.object(self.window, "handle_mouse", return_value=True),
            mock.patch.object(self.window, "scroll_by") as scrolled,
        ):
            self.manager._input(self.window, "mouse", message)
        scrolled.assert_not_called()


class RemoteTests(DesktopCase):
    """Windows and applications of other processes."""

    def test_a_row_that_is_not_there(self) -> None:
        """Ignored."""
        window = self.open()
        window.apply_paint(
            {"type": "paint", "id": 1, "size": [28, 4], "styles": [],
             "rows": [[99, [["x", 0]]]], "cursor": None}
        )  # fmt: skip

    def test_a_row_wider_than_the_window(self) -> None:
        """Clipped."""
        window = self.open(rect=[2, 2, 6, 10], content=[28, 4])
        plain = [None, None, False, False, False]
        self.host.handle(
            {"type": "paint", "id": 1, "size": [28, 4], "styles": [plain],
             "rows": [[0, [["x" * 10, 0], ["y" * 18, 0]]]], "cursor": None}
        )  # fmt: skip
        window.paint(Canvas(80, 24), True)

    def test_keys_let_go(self) -> None:
        """Told to the application."""
        window = self.open()
        drain(self.app_end)
        window.handle_key_release("a")
        self.assertIn({"type": "release", "id": 1, "key": "a"}, drain(self.app_end))

    def test_the_application_itself(self) -> None:
        """Has its own help, closes as told, and goes when it quits."""
        application = self.host.application
        self.assertTrue(application.has_help())
        window = Window("Gone", Rect(0, 0, 5, 20))
        application.window_closed(window)
        with mock.patch.object(self.host, "stop") as stop:
            application.quit()
        stop.assert_called_once_with()


class LocalPathTests(unittest.TestCase):
    """Which paths are whole ones on this computer."""

    def test_a_null_character(self) -> None:
        """Never a path."""
        self.assertFalse(_local_path("a\0b"))


class RequestTests(DesktopCase):
    """What an application may ask of the desktop."""

    def test_exit_and_moving(self) -> None:
        """Passed to the desktop."""
        window = self.open()
        self.manager.switch_to(self.host.application)
        for op, method in (
            ("exit", "request_exit"),
            ("move", "start_moving"),
            ("resize", "start_resizing"),
        ):
            with self.subTest(op=op):
                with mock.patch.object(self.manager, method) as called:
                    self.host._request(window, op)
                called.assert_called_once()

    def test_a_minimised_window_is_restored_to_the_front(self) -> None:
        """Shown."""
        window = self.open()
        self.manager.minimise(window)
        self.assertIn(window, self.manager.minimised)
        self.host._show(window)
        self.assertNotIn(window, self.manager.minimised)


class MenuTests(DesktopCase):
    """Menus from an application."""

    def test_too_many_items(self) -> None:
        """Refused."""
        data = {
            "title": "Big",
            "items": [{"separator": True}] * (MAX_MENU_ITEMS + 1),
        }
        with self.assertRaises(ProtocolError):
            self.host._menu(data, [], set(), [0])


class ScrollTests(DesktopCase):
    """Scrolling by the desktop."""

    def test_scrolling_is_told(self) -> None:
        """The application is told where its window was scrolled to."""
        window = self.open()
        drain(self.app_end)
        window.scroll_row = 3
        self.host.flush()
        self.assertIn(
            {"type": "scroll", "id": 1, "row": 3, "column": 0}, drain(self.app_end)
        )


class ThemeTests(DesktopCase):
    """A theme from an application."""

    def test_the_colours_are_locked(self) -> None:
        """Ignored."""
        with (
            mock.patch.object(
                type(self.manager), "colours_locked", new=True, create=True
            ),
            mock.patch.object(self.manager, "use_theme") as use,
        ):
            self.host._use_theme_settings({})
        use.assert_not_called()

    def test_a_theme_that_does_not_work(self) -> None:
        """Said so, not used."""
        with (
            mock.patch.object(
                type(self.manager), "can_show_dialogs", new_callable=mock.PropertyMock
            ) as can_show,
            mock.patch.object(self.manager, "execute") as execute,
            mock.patch.object(self.manager, "use_theme") as use,
        ):
            can_show.return_value = True
            self.host._use_theme_settings({"base": "no such base"})
        execute.assert_called_once()
        use.assert_not_called()


class EndingTests(DesktopCase):
    """Ending an application."""

    def test_stopping_one_that_never_connected(self) -> None:
        """Finished at once."""
        host = AppHost(self.server, "x:Y", "Y")
        host.stop()
        self.assertTrue(host.stopping)
        self.assertTrue(host.ended)

    def test_a_window_that_has_gone_already(self) -> None:
        """Left alone."""
        window = self.open()
        self.manager.remove(window)
        self.host.finish(crashed=False)
        self.assertEqual(self.host.windows, {})

    def test_a_process_that_will_not_end(self) -> None:
        """Killed."""
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired("x", 1)
        self.host.process = process
        self.host.tree = mock.Mock()
        self.host.finish(crashed=False)
        self.host.tree.kill.assert_called_once_with()

    def test_stopping_all_when_one_will_not_end(self) -> None:
        """Killed, and the rest goes on."""
        process = mock.Mock()
        process.wait.side_effect = subprocess.TimeoutExpired("x", 1)
        self.host.process = process
        self.host.tree = mock.Mock()
        tree = self.host.tree
        self.server.stop_all(wait=0)
        tree.kill.assert_called_once_with()

    def test_stopping_all_with_a_listener_that_cannot_be_reached(self) -> None:
        """Closed all the same."""
        listener = mock.Mock()
        self.server._listener = listener
        with mock.patch.object(hosting, "Client", side_effect=OSError):
            self.server.stop_all(wait=0)
        listener.close.assert_called_once_with()


class StartTests(DesktopCase):
    """Starting applications."""

    def test_a_program_that_is_not_there(self) -> None:
        """Reported with the system's words, or the error's own."""
        with (
            mock.patch.object(
                AppHost, "start", side_effect=FileNotFoundError("no python")
            ),
            mock.patch.object(self.server, "_listen"),
        ):
            self.assertIsNone(self.server.start("x:Y", "Y"))
        self.assertEqual(
            self.server.notices[-1], ("Cannot start", "Cannot start Y:\nno python")
        )


class GreetingTests(DesktopCase):
    """Applications that say hello."""

    def test_an_application_this_desktop_did_not_start(self) -> None:
        """Refused."""
        here, there = pipe()
        self.server._greet(
            there, {"type": "hello", "version": PROTOCOL_VERSION, "token": "nobody"}
        )
        refused = drain(here)
        self.assertEqual([message["type"] for message in refused], ["refuse"])
        self.assertIn("not started", str(refused[0]))


class MoreRequestTests(DesktopCase):
    """More of what an application may ask of the desktop."""

    def test_a_window_taken_from_the_desktop(self) -> None:
        """Left alone, whatever is asked of it."""
        window = self.open()
        self.manager.remove(window)
        self.host._show(window)
        self.host.handle(self.state(title="Changed"))
        self.host._request(window, "minimise")
        self.host.handle({"type": "close", "id": 1})
        self.assertNotIn(window, self.manager.windows)

    def test_a_window_behind_a_dialog_is_not_brought_forward(self) -> None:
        """Left where it is."""
        window = self.open()
        self.manager.switch_to(self.host.application)
        with (
            mock.patch.object(self.manager, "must_wait", return_value=True),
            mock.patch.object(self.host, "_show") as show,
        ):
            self.host._request(window, "front")
        show.assert_not_called()

    def test_a_request_it_does_not_know(self) -> None:
        """Ignored."""
        window = self.open()
        self.manager.switch_to(self.host.application)
        self.host._request(window, "no such request")


class MoreEndingTests(DesktopCase):
    """More of ending applications."""

    def test_stopping_asks_it_to_quit(self) -> None:
        """Told."""
        drain(self.app_end)
        self.host.stop()
        self.assertIn({"type": "quit"}, drain(self.app_end))

    def test_a_process_that_will_not_end_and_has_no_tree(self) -> None:
        """Nothing to kill."""
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired("x", 1)
        self.host.process = process
        self.host.tree = None
        self.host.finish(crashed=False)
        self.assertTrue(self.host.ended)

    def test_stopping_all_when_one_has_no_tree(self) -> None:
        """Nothing to kill."""
        process = mock.Mock()
        process.wait.side_effect = subprocess.TimeoutExpired("x", 1)
        self.host.process = process
        self.host.tree = None
        self.server.stop_all(wait=0)
        self.assertEqual(self.server.hosts, [])

    def test_a_listener_that_is_gone(self) -> None:
        """Accepting ends at once."""
        self.server._listener = None
        self.server._accept_all()


class AnswerTests(DesktopCase):
    """Asking about applications that do not answer."""

    def ask(self, answer: str | None) -> None:
        """Ask about the application, and have the user answer.

        :param answer: The answer.
        """
        self.server._closing = {self.host}
        self.server._then = print
        with mock.patch.object(self.manager, "execute", return_value=answer):
            self.server.ask_about(self.host)

    def test_waiting(self) -> None:
        """Carries on."""
        self.ask("wait")
        self.assertIsNotNone(self.server._closing)

    def test_cancelling(self) -> None:
        """Gives up closing."""
        self.ask("cancel")
        self.assertIsNone(self.server._closing)

    def test_the_last_answer_with_nothing_to_do_next(self) -> None:
        """Just done."""
        self.server._closing = {self.host}
        self.server._then = None
        self.server.answered(self.host, True)
        self.assertIsNone(self.server._closing)


class StartingTests(DesktopCase):
    """Starting the process."""

    def test_an_error_that_is_not_a_missing_file(self) -> None:
        """The system's words."""
        with (
            mock.patch.object(
                AppHost, "start", side_effect=PermissionError(13, "Permission denied")
            ),
            mock.patch.object(self.server, "_listen"),
        ):
            self.assertIsNone(self.server.start("x:Y", "Y"))
        self.assertEqual(
            self.server.notices[-1],
            ("Cannot start", "Cannot start Y:\nPermission denied"),
        )

    def test_a_process_that_has_gone_before_it_is_told_its_key(self) -> None:
        """Noticed later."""
        tree = mock.Mock()
        tree.process.stdin.write.side_effect = OSError
        host = AppHost(self.server, "x:Y", "Y")
        with tempfile.TemporaryDirectory() as folder:
            self.server.log_folder = Path(folder)
            with mock.patch.object(ProcessTree, "start", return_value=tree):
                host.start()
        self.assertIs(host.process, tree.process)


class CloseConnectionTests(unittest.TestCase):
    """Closing connections."""

    def test_closing_one_closed_already(self) -> None:
        """Nothing to say."""
        connection = mock.Mock()
        connection.close.side_effect = OSError
        protocol.close(connection)
        connection.close.assert_called_once_with()


class Client(unittest.TestCase):
    """A client manager running Hello, over a pipe instead of the desktop."""

    def setUp(self) -> None:
        self.desktop, self.app_end = pipe()
        self.manager = ClientManager(self.app_end, WELCOME)
        self.manager.quit_when_empty = True
        self.addCleanup(self.manager.stop_listening)
        self.app = self.manager.launch(Hello)
        self.window = self.app.windows[0]
        self.manager.flush()
        drain(self.desktop)

    def tell(self, kind: str, **fields: object) -> None:
        """Send a message and let it act.

        :param kind: Message type.
        :param fields: Message fields.
        """
        send(self.desktop, kind, **fields)
        self.manager.pump()

    def number(self, window: Window) -> int:
        """The desktop's id for a window.

        :param window: The window.
        """
        return self.manager.window_id(window)


class ClientRequestTests(Client):
    """What the application asks the desktop to do with its windows."""

    def test_window_requests(self) -> None:
        """Each window operation is a request for the desktop."""
        manager, window = self.manager, self.window
        manager.send_to_back(window)
        manager.maximise(window)
        manager.minimise(window)
        manager.restore(window)
        manager.toggle_maximise(window)
        manager.start_moving(window)
        manager.start_resizing(window)
        manager.start_moving()
        manager.activate_next()
        manager.activate_previous()
        manager.request_exit()
        requests = [(m["id"], m["op"]) for m in of_type(drain(self.desktop), "request")]
        number = self.number(window)
        self.assertEqual(
            requests,
            [
                (number, "send_to_back"),
                (number, "maximise"),
                (number, "minimise"),
                (number, "restore"),
                (number, "toggle_maximise"),
                (number, "move"),
                (number, "resize"),
                (None, "move"),
                (None, "next_window"),
                (None, "previous_window"),
                (None, "exit"),
            ],
        )

    def test_unsent_window_closes_quietly(self) -> None:
        """A window the desktop never heard of goes without a close message."""
        other = Window("Other", Rect(1, 1, 5, 20))
        self.manager.add(other)
        self.manager.remove(other)
        self.assertEqual(of_type(drain(self.desktop), "close"), [])

    def test_looks(self) -> None:
        """A window, a dialog, and a drop-down popup."""
        self.assertEqual(look_of(self.window), "window")
        self.assertEqual(look_of(Dialog("D", 20, 5)), "dialog")
        self.assertEqual(look_of(ListPopup(["a"], 0, 10, 1)), "popup")


class MessageTests(Client):
    """Messages from the desktop about windows."""

    def big_window(self) -> Window:
        """A window with more lines than fit, sideways and down."""
        lines = ["x" * 80 for _ in range(40)]
        window = Window("Big", Rect(1, 1, 8, 20), lines)
        self.manager.add(window)
        self.manager.flush()
        drain(self.desktop)
        return window

    def test_scroll(self) -> None:
        """The desktop's scroll bars scroll the window."""
        window = self.big_window()
        self.tell("scroll", id=self.number(window), row=5, column=3)
        self.assertEqual((window.scroll_row, window.scroll_column), (5, 3))

    def test_wheel_where_no_widget_takes_it(self) -> None:
        """The wheel scrolls the window: down, and sideways with Shift."""
        window = self.big_window()
        number = self.number(window)
        down = MouseEvent("scroll", "down", 3, 3)
        self.tell("mouse", id=number, event=encode_mouse(down))
        self.assertEqual(window.scroll_row, 3)
        sideways = MouseEvent("scroll", "down", 3, 3, shift=True)
        self.tell("mouse", id=number, event=encode_mouse(sideways))
        self.assertEqual(window.scroll_column, 3)
        left = MouseEvent("scroll", "left", 3, 3)
        self.tell("mouse", id=number, event=encode_mouse(left))
        self.assertEqual(window.scroll_column, 0)

    def test_paste_and_release(self) -> None:
        """Pasted text goes to the focused widget; a release is heard."""
        number = self.number(self.window)
        self.tell("paste", id=number, text="pasted")
        box = self.window.widget("text")
        assert isinstance(box, TextBox)
        self.assertEqual(box.text, "pasted")
        self.tell("release", id=number, key=" ")  # nothing to do, nothing breaks

    def test_outside_a_popup_cancels_it(self) -> None:
        """A click outside a drop-down list closes it; outside a window, no."""
        popup = ListPopup(["a", "b"], 0, 10, 2)
        self.manager.add(popup)
        self.tell("outside", id=self.number(self.window))
        self.tell("outside", id=self.number(popup))
        self.assertEqual(popup.result, "cancel")

    def test_empty_menu_path(self) -> None:
        """A menu choice with no path does nothing."""
        self.tell("menu", path=[])
        self.assertTrue(self.app.is_running)

    def test_unknown_window(self) -> None:
        """A message for a window that has gone is let be."""
        self.tell("key", id=999, key="a")
        self.assertTrue(self.app.is_running)


class LoopTests(Client):
    """The application's loop, dialogs, and the desktop going."""

    def test_can_show_dialogs_until_quit(self) -> None:
        """While running; not once told to quit."""
        self.assertTrue(self.manager.can_show_dialogs)
        self.tell("quit")
        self.assertFalse(self.manager.can_show_dialogs)

    def test_dialog_ended_by_quitting(self) -> None:
        """Quitting answers a waiting dialog with None."""
        dialog = Dialog("Question", 20, 6)
        send(self.desktop, "quit")
        self.assertIsNone(self.manager.execute(dialog))
        self.assertNotIn(dialog, self.manager.windows)
        self.assertEqual(dialog.rect.column, (80 - 20) // 2)

    def test_serve_says_goodbye(self) -> None:
        """Serving until told to quit, then bye, and the connection closed."""
        send(self.desktop, "quit")
        self.manager.serve()
        self.assertIn("bye", [m["type"] for m in drain(self.desktop)])
        self.assertTrue(self.app_end.closed)

    def test_call_when_running(self) -> None:
        """``call_when_running`` waits for serving."""
        called: list[str] = []
        self.manager.call_when_running(lambda: called.append("held"))
        self.assertEqual(called, [])

        def serving_it() -> None:
            called.append("serving")
            self.manager.call_when_running(lambda: called.append("at once"))
            send(self.desktop, "quit")

        self.manager.call_when_running(serving_it)
        self.manager.serve()
        self.assertEqual(called, ["held", "serving", "at once"])

    def test_the_desktop_going(self) -> None:
        """The other end closing ends the loop."""
        self.desktop.close()
        self.manager.pump()
        self.assertFalse(self.manager.can_show_dialogs)

    def test_cannot_send(self) -> None:
        """A failed send ends the client."""
        with mock.patch.object(client, "send", side_effect=OSError):
            self.manager.request_exit()
        self.assertFalse(self.manager.can_show_dialogs)
        self.app_end.close()
        self.manager.request_exit()  # closed: quietly nothing


class RunHostedTests(unittest.TestCase):
    """Starting up: reaching the desktop, and being welcomed or not."""

    def setUp(self) -> None:
        saved = theme.current_theme()
        self.addCleanup(theme.apply_theme, saved)
        self.err = StringIO()
        quiet = mock.patch.object(sys, "stderr", self.err)
        quiet.start()
        self.addCleanup(quiet.stop)
        watching = mock.patch.object(client, "watch_parent")
        self.watch = watching.start()
        self.addCleanup(watching.stop)

    def run_with(self, *answers: Message, close: bool = False) -> int:
        """Run Hello hosted against a scripted desktop.

        :param answers: Messages the desktop sends.
        :param close: Whether the desktop is gone before it starts.
        """
        desktop, app_end = pipe()
        self.sent: list[Message] = []  # pylint: disable=attribute-defined-outside-init
        thread = threading.Thread(
            target=self._desktop, args=(desktop, answers), daemon=True
        )
        if close:
            desktop.close()
        else:
            thread.start()
        with mock.patch.object(client, "connect", return_value=(app_end, "token")):
            code = run_hosted(Hello())
        if not close:
            app_end.close()
            thread.join(timeout=5)
        return code

    def _desktop(self, desktop: Connection, answers: tuple[Message, ...]) -> None:
        """Send the answers and read everything sent.

        :param desktop: The desktop's connection end.
        :param answers: Messages to send.
        """
        for answer in answers:
            fields = {k: v for k, v in answer.items() if k != "type"}
            try:
                send(desktop, str(answer["type"]), **fields)
            except OSError:
                break
        try:
            while True:
                self.sent.append(receive(desktop))
        except (EOFError, OSError):
            pass

    def test_cannot_reach_the_desktop(self) -> None:
        """A bad key on standard input: said, and exit 1."""
        with (
            mock.patch.dict(os.environ, {ADDRESS_VARIABLE: "nowhere"}),
            mock.patch.object(sys, "stdin", StringIO("not-hex token\n")),
        ):
            self.assertEqual(run_hosted(Hello()), 1)
        self.assertIn("cannot reach the desktop", self.err.getvalue())

    def test_refused(self) -> None:
        """The desktop refuses it: said why, exit 1."""
        self.assertEqual(self.run_with({"type": "refuse", "reason": "too old"}), 1)
        self.assertIn("refused: too old", self.err.getvalue())
        hello = of_type(self.sent, "hello")[0]
        self.assertEqual((hello["name"], hello["token"]), ("Hello", "token"))

    def test_an_unknown_version(self) -> None:
        """Welcomed with a version it does not speak: said, exit 1."""
        welcome = dict(WELCOME, version=PROTOCOL_VERSION + 1)
        self.assertEqual(self.run_with(welcome, {"type": "quit"}), 1)
        self.assertIn("protocol version", self.err.getvalue())
        hello = of_type(self.sent, "hello")[0]
        self.assertEqual(hello["versions"], [MINIMUM_VERSION, PROTOCOL_VERSION])

    def test_desktop_went_away(self) -> None:
        """No welcome at all: said, exit 1."""
        self.assertEqual(self.run_with(close=True), 1)
        self.assertIn("went away", self.err.getvalue())

    def test_welcomed_without_a_theme(self) -> None:
        """With no theme sent, the application's own is kept."""
        before = Window.frame_style
        code = self.run_with(WELCOME, {"type": "quit"})
        self.assertEqual(code, 0)
        self.assertEqual(Window.frame_style, before)
        self.assertFalse(Widget.key_releases)

    def test_welcomed_with_a_theme(self) -> None:
        """Welcomed with a theme, it runs until told to quit."""
        colours = theme.theme_to_json(theme.MONOCHROME_THEME, base="monochrome")
        welcome = dict(WELCOME, theme=colours, key_releases=True)
        with mock.patch.dict(os.environ, {DESKTOP_PID_VARIABLE: "321"}):
            code = self.run_with(welcome, {"type": "quit"})
        self.assertEqual(code, 0)
        self.assertEqual(Window.frame_style, theme.MONOCHROME_THEME["window.frame"])
        self.watch.assert_called_once_with(321)
        self.assertIn("bye", [m["type"] for m in self.sent])
        json.loads(colours)  # what was sent was a colours file
        # Key releases were reported while it ran, and are not left on.
        self.assertFalse(Widget.key_releases)


class MenuAtTests(unittest.TestCase):
    """Finding a menu from a path."""

    def test_a_path_through_an_item_with_no_submenu(self) -> None:
        """No menu."""
        menus = [Menu("File", [MenuItem("New", print)])]
        self.assertIsNone(menu_at(menus, [0, 0, 0]))


class FrameTests(unittest.TestCase):
    """A window's frame, as sent."""

    def test_a_style_that_differs(self) -> None:
        """Sent."""
        window = Window("W", Rect(0, 0, 5, 20))
        window.shadow_style = Style(foreground=RED)
        self.assertIn("shadow_style", frame_of(window))


class WakerTests(unittest.TestCase):
    """Waking the loop."""

    def test_a_pipe_that_has_gone(self) -> None:
        """Nothing to wake."""
        waker = _Waker()
        self.addCleanup(waker.close)
        writer = mock.Mock()
        writer.closed = False
        writer.send_bytes.side_effect = OSError
        waker._writer = writer
        waker.wake()
        self.assertFalse(waker._sent)


class WelcomeTests(unittest.TestCase):
    """What the desktop says first."""

    def test_the_clipboard_it_has(self) -> None:
        """Taken."""
        _desktop, app_end = pipe()
        manager = ClientManager(app_end, {**WELCOME, "clipboard": "from the desktop"})
        self.addCleanup(manager.stop_listening)
        self.assertEqual(CLIPBOARD.text, "from the desktop")


class ClientWindowTests(ClientCase):
    """What the application sends of its windows and menus."""

    def test_the_minimum_size_is_sent(self) -> None:
        """The window's minimum size goes with its state."""
        self.manager.flush()
        (state,) = of_type(drain(self.desktop), "window")
        self.assertEqual(state["min_size"], [Window.min_width, Window.min_height])
        self.window.min_width, self.window.min_height = 40, 10
        self.manager.flush()
        (state,) = of_type(drain(self.desktop), "window")
        self.assertEqual(state["min_size"], [40, 10])

    def test_nothing_newer_for_version_1(self) -> None:
        """A desktop of version 1 is sent only what it knows."""
        desktop, app_end = pipe()
        manager = ClientManager(app_end, {**WELCOME, "version": 1})
        self.addCleanup(manager.stop_listening)
        manager.launch(Hello)
        manager.flush()
        (state,) = of_type(drain(desktop), "window")
        for name in ("min_size", "frame", "every_key"):
            self.assertNotIn(name, state)

    def test_frame_parts_that_differ_are_sent(self) -> None:
        """Frame parts that differ from the theme go with the state."""
        self.manager.flush()
        (state,) = of_type(drain(self.desktop), "window")
        self.assertEqual(state["frame"], {})
        self.window.border = SINGLE
        self.window.shadow_style = None
        self.window.close_button = "[x]"
        self.window.scroll_step = 3
        self.manager.flush()
        (state,) = of_type(drain(self.desktop), "window")
        self.assertEqual(
            state["frame"],
            {"border": encode_border(SINGLE), "shadow_style": None,
             "close_button": "[x]", "scroll_step": 3},
        )  # fmt: skip
        self.assertEqual(frame_of(Popup("", 10, 4)), {})  # single, as popups are

    def test_a_dialog_that_takes_every_key_says_so(self) -> None:
        """A dialog that takes every key says so."""
        dialog = KeyTaker()
        send(self.desktop, "key", id=2, key="f6")  # a key the desktop keeps
        self.assertEqual(self.manager.execute(dialog), "ok")
        self.assertEqual(dialog.key, "f6")
        states = {m["id"]: m for m in of_type(drain(self.desktop), "window")}
        self.assertIs(states[2]["every_key"], True)
        self.assertIs(states[1]["every_key"], False)

    def test_a_menu_is_brought_up_to_date_as_it_opens(self) -> None:
        """The desktop asks for a menu's on_open as it opens."""

        def fill(menu: Menu) -> None:
            menu.items = [MenuItem("&New", print)]

        more = Menu("More", [], on_open=fill)
        self.app.menus = [Menu("&File", [MenuItem("&More", submenu=more)])]
        self.manager.flush()
        (menus,) = of_type(drain(self.desktop), "menus")
        (file_menu,) = menus["menus"]
        self.assertIs(file_menu["on_open"], False)
        self.assertIs(file_menu["items"][0]["submenu"]["on_open"], True)
        for path in ([5], [0, 0, 0], ["x"], [], [0, 9]):
            self.tell("menu_open", path=path)  # nothing there: ignored
        self.assertEqual(more.items, [])
        self.tell("menu_open", path=[0, 0])
        self.manager.flush()
        (menus,) = of_type(drain(self.desktop), "menus")
        (new,) = menus["menus"][0]["items"][0]["submenu"]["items"]
        self.assertEqual(new["label"], "&New")


class DesktopWindowTests(DesktopCase):
    """What the desktop does with it."""

    def drag_grip(self, window: RemoteWindow, row: int, column: int) -> None:
        """Drag a window's resize grip.

        :param window: The window.
        :param row: Screen row to drag to.
        :param column: Screen column to drag to.
        """
        grip = window.resize_grip_rect
        assert grip is not None
        self.manager.handle_event(MouseEvent("press", "left", grip.row, grip.column))
        self.manager.handle_event(MouseEvent("drag", "left", row, column))
        self.manager.handle_event(MouseEvent("release", "left", row, column))

    def test_resizing_keeps_to_its_minimum_size(self) -> None:
        """The desktop keeps to the application's minimum size."""
        window = self.open(min_size=[20, 5])
        self.drag_grip(window, 3, 3)
        self.assertEqual(window.rect, Rect(2, 2, 5, 20))
        self.host.handle(self.state(min_size=[25, 6]))  # changed later
        self.drag_grip(window, 3, 3)
        self.assertEqual(window.rect, Rect(2, 2, 6, 25))

    def test_minimum_size_from_an_earlier_version(self) -> None:
        """Without a minimum size, a window keeps the default one."""
        window = self.open()
        self.drag_grip(window, 3, 3)
        self.assertEqual(window.rect, Rect(2, 2, Window.min_height, Window.min_width))

    def test_the_minimum_size_from_the_application(self) -> None:
        """A minimum size set in the application holds on the desktop."""
        desktop_end, app_end = pipe()
        app_client = ClientManager(app_end, WELCOME)
        self.addCleanup(app_client.stop_listening)
        hello = app_client.launch(Hello).windows[0]
        hello.resizable, hello.min_width = True, 24
        app_client.flush()
        (state,) = of_type(drain(desktop_end), "window")
        self.host.handle(state)
        window = self.host.windows[state["id"]]
        self.drag_grip(window, 3, 3)
        self.assertEqual(window.rect.width, 24)

    def test_frame_parts_from_the_application(self) -> None:
        """The desktop draws the application's frame parts."""
        border = Border("+", "+", "+", "+", "-", "|")
        frame = {
            "border": encode_border(border), "shadow_style": None,
            "close_button": "[x]", "scroll_step": 3,
        }  # fmt: skip
        window = self.open(frame=frame)
        window.theme_changed()  # a new theme keeps them
        self.assertEqual(window.border, border)
        self.assertIsNone(window.shadow_style)
        self.assertEqual(window.scroll_step, 3)
        self.assertEqual(window.inactive_border, Window.inactive_border)
        canvas = Canvas(80, 24)
        window.paint(canvas, active=True)
        self.assertTrue(canvas.text(2)[2:].startswith("+-[x]"))
        self.host.handle(self.state())  # and without them, the theme's
        self.assertEqual(window.border, Window.border)
        self.assertEqual(window.shadow_style, Window.shadow_style)
        self.assertEqual(window.scroll_step, Window.scroll_step)
        self.host.handle(self.state(look="popup"))
        self.assertEqual(window.border, Popup.border)

    def test_frame_parts_are_checked(self) -> None:
        """Frame parts are kept to what can be drawn."""
        every = {
            "border": encode_border(SINGLE), "inactive_border": encode_border(SINGLE),
            "adjusting_border": encode_border(SINGLE), "shadow_style": None,
            "shadow_width": 99, "shadow_height": -1, "resize_grip": "/\x1b/",
            "close_button": "[" + "x" * 20, "minimise_button": "[v]",
            "maximise_button": "[^]", "restore_button": "[=]", "scroll_step": 0,
        }  # fmt: skip
        frame = decode_frame(every)
        self.assertEqual(tuple(frame), WINDOW_FRAME)
        self.assertEqual((frame["shadow_width"], frame["shadow_height"]), (8, 0))
        self.assertEqual(frame["resize_grip"], "//")
        self.assertEqual(frame["close_button"], "[xxxxxxx")
        self.assertEqual(frame["scroll_step"], 1)
        for bad in (
            "frame", {"border": ["+"] * 5}, {"border": ["++"] * 6},
            {"border": ["\x1b"] * 6}, {"close_button": ""}, {"close_button": 5},
        ):  # fmt: skip
            with self.subTest(frame=bad), self.assertRaises(ProtocolError):
                decode_frame(bad)

    def test_a_dialog_that_takes_every_key(self) -> None:
        """A waiting dialog that takes every key gets the desktop's keys too."""
        self.open(look="dialog", modal=True, every_key=True)
        drain(self.app_end)
        for key in ("f6", "f10", "alt+`"):
            self.manager.handle_event(key)
        keys = [m["key"] for m in of_type(drain(self.app_end), "key")]
        self.assertEqual(keys, ["f6", "f10", "alt+`"])
        self.assertFalse(self.manager.menu_bar.is_open)
        self.assertFalse(self.manager.show_mouse)
        self.host.responding = False  # hung: the desktop keeps its keys
        self.manager.handle_event("f10")
        self.assertTrue(self.manager.menu_bar.is_open)

    def test_other_windows_leave_the_desktop_its_keys(self) -> None:
        """Without every_key, or not waiting, the desktop keeps its keys."""
        for changes in ({"modal": True}, {"every_key": True}):
            with self.subTest(changes=changes):
                self.host.handle(self.state(look="dialog", **changes))
                drain(self.app_end)
                self.manager.handle_event("f6")
                self.assertEqual(of_type(drain(self.app_end), "key"), [])

    def menus(self, more: dict[str, object] | None, on_open: bool = True) -> None:
        """Send a File menu.

        :param more: Its More item's submenu, if any.
        :param on_open: Whether the File menu has an on_open.
        """
        item = {"label": "&New", "enabled": True, "shortcut": "", "status": "",
                "separator": False, "submenu": None}  # fmt: skip
        items = [item, {**item, "label": "&More", "submenu": more}]
        self.host.handle({"type": "menus", "menus": [
            {"title": "&File", "on_open": on_open, "items": items}]})  # fmt: skip

    def test_an_open_menu_asks_and_follows(self) -> None:
        """Opening a menu with on_open asks; its new items show at once."""
        self.open()
        self.host.handle({"type": "menus", "menus": [
            {"title": "&File", "on_open": True, "items": []}]})  # fmt: skip
        drain(self.app_end)
        self.manager.handle_event("alt+f")
        menu_bar = self.manager.menu_bar
        self.assertTrue(menu_bar.is_open)
        self.assertEqual(of_type(drain(self.app_end), "menu_open")[0]["path"], [0])
        self.assertIsNone(menu_bar.highlighted)  # nothing in it yet
        self.menus({"title": "More", "on_open": True, "items": []})
        self.assertTrue(menu_bar.is_open)
        assert menu_bar.open_menu is not None
        self.assertEqual([i.label for i in menu_bar.open_menu.items], ["&New", "&More"])
        assert menu_bar.highlighted is not None
        self.assertEqual(menu_bar.highlighted.label, "&New")

    def test_an_open_submenu_follows(self) -> None:
        """An open submenu stays open while it is there, and shuts once not."""
        self.open()
        more: dict[str, object] = {"title": "More", "on_open": True, "items": []}
        self.menus(more, on_open=False)
        self.manager.handle_event("alt+f")
        menu_bar = self.manager.menu_bar
        self.manager.handle_event("down")
        drain(self.app_end)
        self.assertTrue(menu_bar.open_submenu())
        self.assertEqual(
            of_type(drain(self.app_end), "menu_open"),
            [{"type": "menu_open", "path": [0, 1]}],
        )
        self.menus(more, on_open=False)
        self.assertEqual(len(menu_bar.open_menus), 2)
        self.menus(None, on_open=False)  # More is an item of its own now
        self.assertEqual(len(menu_bar.open_menus), 1)
        self.assertTrue(menu_bar.is_open)


if __name__ == "__main__":
    unittest.main()
