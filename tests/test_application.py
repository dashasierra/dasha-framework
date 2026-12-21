"""Tests for applications."""

import os
import unittest
from collections.abc import Callable
from io import StringIO
from typing import cast
from unittest import mock

from dasha.application import Application, DesktopApplication
from dasha.canvas import Canvas, Rect
from dasha.dialog import information
from dasha.events import Event, MouseEvent
from dasha.manager import PresentationManager
from dasha.protocol import ADDRESS_VARIABLE
from dasha.menu import Menu, MenuItem
from dasha.shortcuts import Shortcuts
from dasha.style import Style
from dasha.terminal import Terminal
from dasha.theme import BASES, apply_theme, current_theme
from dasha.window import Window
from tests.support import StubDesktop, without_styles, isolated_home
from tests.test_manager import FakeTerminal

ALT_F4 = "\x1b[1;3S"


class Hello(Application):
    """One window, saying hello."""

    name = "Hello"

    def start(self) -> None:
        self.open(Window("Hello", Rect(2, 2, 6, 30), ["Hello"], closable=True))


class Lonely(Hello):
    """Only one at a time."""

    name = "Lonely"
    single_instance = True


class Daemon(Application):
    """No windows."""

    name = "Daemon"


class Stubborn(Hello):
    """Will not let the desktop shut down until allowed to."""

    name = "Stubborn"

    def __init__(self) -> None:
        super().__init__()
        self.allow = False
        self.asked = 0

    def can_close(self) -> bool:
        self.asked += 1
        return self.allow


class Notes(Application):
    """Two windows, and a File menu whose Close needs a window."""

    name = "Notes"

    def start(self) -> None:
        self.menus = [
            Menu(
                "&File",
                [
                    MenuItem(
                        "&Close",
                        lambda: self.close(cast(Window, self.active_window)),
                        enabled=self.has_window,
                    ),
                    MenuItem("E&xit", self.exit),
                ],
            )
        ]
        for title, row in (("First", 2), ("Second", 4)):
            self.open(
                Window(title, Rect(row, 2, 6, 30), minimisable=True, closable=True)
            )


class Scripted(PresentationManager):
    """Runs the next of ``actions`` each time "x" is pressed."""

    def __init__(self) -> None:
        super().__init__()
        self.actions: list[Callable[[], object]] = []

    def handle_event(self, event: Event) -> None:
        if event == "x":
            self.actions.pop(0)()
        else:
            super().handle_event(event)


def run(manager: PresentationManager, inputs: list[str]) -> FakeTerminal:
    """Run a manager on scripted input.

    :param manager: The desktop.
    :param inputs: Input to read.
    """
    terminal = FakeTerminal(inputs, sizes=[(80, 24)])
    manager.run(cast(Terminal, terminal))
    return terminal


def labels(menu: Menu) -> list[str]:
    """A menu's item labels.

    :param menu: The menu.
    """
    return [item.label for item in menu.items]


class Desktop(unittest.TestCase):
    """A desktop, 80 by 24."""

    def setUp(self) -> None:
        self.manager = PresentationManager()
        self.manager.handle_resize(80, 24)

    def menu_bar(self) -> list[str]:
        """The titles on the menu bar."""
        return [menu.title for menu in self.manager.bar_menus()]

    def window_menu(self) -> Menu:
        """The Window menu on the bar."""
        return self.manager.bar_menus()[-1]


class AfterWindowTests(Desktop):
    """A menu that goes after the Window menu."""

    def setUp(self) -> None:
        super().setUp()
        self.app = self.manager.launch(Notes)
        self.help = Menu("&Help", [MenuItem("&Index", print)], after_window=True)
        self.app.menus = [self.help, *self.app.menus]

    def test_after_the_window_menu(self) -> None:
        """It goes last, whatever its place in the application's menus."""
        self.assertEqual(
            self.menu_bar(),
            [PresentationManager.system_menu_title, "&File", "&Window", "&Help"],
        )
        self.assertIs(self.app.menus[0], self.help)

    def test_opens_by_its_letter(self) -> None:
        """Alt and its letter opens it."""
        self.manager.handle_event("alt+h")
        self.assertIs(self.manager.menu_bar.open_menu, self.help)

    def test_arrows_reach_it(self) -> None:
        """Right from the Window menu goes to it."""
        self.manager.handle_event("alt+w")
        window_menu = self.manager.menu_bar.open_menu
        assert window_menu is not None
        self.assertEqual(window_menu.title, "&Window")
        self.manager.handle_event("right")
        self.assertIs(self.manager.menu_bar.open_menu, self.help)


class LaunchTests(Desktop):
    """Starting applications and their windows."""

    def test_launch_a_class(self) -> None:
        """A class is made into an application, started, and shows its window."""
        app = self.manager.launch(Hello)
        self.assertIsInstance(app, Hello)
        self.assertTrue(app.is_running)
        self.assertIs(app.manager, self.manager)
        self.assertEqual(self.manager.applications, (app,))
        (window,) = app.windows
        self.assertIn(window, self.manager.windows)
        self.assertIs(self.manager.application_of(window), app)
        self.assertIs(self.manager.active_application, app)
        self.assertIs(app.active_window, window)

    def test_launch_an_instance(self) -> None:
        """An application made already is started as it is."""
        app = Hello()
        self.assertIs(self.manager.launch(app), app)
        self.assertEqual(len(self.manager.windows), 1)

    def test_several_instances(self) -> None:
        """Launching again starts another, unless it is single_instance."""
        first, second = self.manager.launch(Hello), self.manager.launch(Hello)
        self.assertIsNot(first, second)
        self.assertEqual(len(self.manager.windows), 2)

    def test_single_instance(self) -> None:
        """A single-instance application is switched to instead."""
        lonely = self.manager.launch(Lonely)
        self.manager.launch(Hello)
        self.assertIs(self.manager.launch(Lonely), lonely)
        self.assertEqual(len(self.manager.applications), 2)
        self.assertIs(self.manager.active_window, lonely.windows[0])
        self.assertIs(self.manager.active_application, lonely)

    def test_single_instance_with_its_window_minimised(self) -> None:
        """Switched to, it stays minimised: its Window menu lists it."""
        lonely = self.manager.launch(Lonely)
        self.manager.launch(Hello)
        self.manager.minimise(lonely.windows[0])
        self.manager.launch(Lonely)
        self.assertIs(self.manager.active_application, lonely)
        self.assertIsNone(self.manager.active_window)
        self.assertIn("&1 Hello (minimised)", labels(self.window_menu()))

    def test_no_windows_keeps_running(self) -> None:
        """An application that opens nothing runs on, its menus showing."""
        app = self.manager.launch(Daemon)
        self.assertTrue(app.is_running)
        self.assertIs(self.manager.active_application, app)
        self.assertEqual(
            self.menu_bar(), [PresentationManager.system_menu_title, "&Window"]
        )

    def test_open_needs_launching(self) -> None:
        """Windows open only once it is launched."""
        with self.assertRaises(RuntimeError):
            Hello().open(Window("W", Rect(0, 0, 4, 10)))

    def test_told_when_the_shortcuts_change(self) -> None:
        """Applications hear of new shortcuts."""
        seen: list[str] = []

        class Hinted(Hello):
            """Notes the key its menu would show for exit."""

            def shortcuts_changed(self) -> None:
                assert self.manager is not None
                seen.append(self.manager.shortcuts.hint("exit"))

        self.manager.launch(Hinted)
        self.manager.launch(Hinted)
        self.manager.set_shortcuts(Shortcuts({"exit": ["ctrl+k"]}))
        self.assertEqual(seen, ["Ctrl+K", "Ctrl+K"])


class EndingTests(Desktop):
    """Applications end when they quit, not when their windows close."""

    def test_closing_every_window_leaves_it_running(self) -> None:
        """Its menu bar stays, its window items greyed out."""
        app = self.manager.launch(Notes)
        for window in list(app.windows):
            self.manager.close(window)
        self.assertTrue(app.is_running)
        self.assertEqual(app.windows, [])
        self.assertIs(self.manager.active_application, app)
        self.assertEqual(
            self.menu_bar(), [PresentationManager.system_menu_title, "&File", "&Window"]
        )
        close, exit_ = app.menus[0].items
        self.assertFalse(close.is_available)
        self.assertTrue(exit_.is_available)
        self.assertFalse(any(item.is_available for item in self.window_menu().items))

    def test_exit(self) -> None:
        """File > Exit ends it, if can_close agrees."""
        app = self.manager.launch(Stubborn)
        app.exit()
        self.assertTrue(app.is_running)
        app.allow = True
        app.exit()
        self.assertFalse(app.is_running)
        self.assertEqual(self.manager.windows, ())

    def test_quit_takes_its_windows(self) -> None:
        """quit() removes every window, minimised ones too, and no others."""
        app = self.manager.launch(Hello)
        other = self.manager.launch(Hello)
        app.open(Window("More", Rect(4, 4, 6, 20)))
        self.manager.minimise(app.windows[1])
        app.quit()
        self.assertEqual(self.manager.windows, tuple(other.windows))
        self.assertEqual(self.manager.minimised, ())
        self.assertEqual(app.windows, [])
        self.assertIs(self.manager.active_application, other)
        app.quit()  # twice is harmless

    def test_the_last_one_ending(self) -> None:
        """With no application left, only the system menu."""
        self.manager.launch(Hello).quit()
        self.assertIsNone(self.manager.active_application)
        self.assertEqual(self.menu_bar(), [PresentationManager.system_menu_title])

    def test_dialogs_are_not_the_applications(self) -> None:
        """A window added straight to the manager belongs to no application."""
        window = Window("Plain", Rect(2, 2, 4, 10))
        self.manager.add(window)
        self.assertIsNone(self.manager.application_of(window))


class ActiveApplicationTests(Desktop):
    """Which application's menus show, and which window has the keyboard."""

    def setUp(self) -> None:
        super().setUp()
        self.notes = self.manager.launch(Notes)
        self.hello = self.manager.launch(Hello)

    def test_follows_the_front_window(self) -> None:
        """The front window's application is the active one."""
        self.assertIs(self.manager.active_application, self.hello)
        self.manager.bring_to_front(self.notes.windows[0])
        self.assertIs(self.manager.active_application, self.notes)
        self.manager.activate_next()
        self.assertIs(self.manager.active_application, self.hello)

    def test_switching_to_one_without_windows(self) -> None:
        """Its menus show; no other application's window has the keyboard."""
        daemon = self.manager.launch(Daemon)
        self.manager.switch_to(daemon)
        self.assertIs(self.manager.active_application, daemon)
        self.assertIsNone(self.manager.active_window)
        self.manager.bring_to_front(self.notes.windows[0])
        self.assertIs(self.manager.active_application, self.notes)

    def test_closing_brings_its_next_window(self) -> None:
        """Its own next window comes forward, past others' in between."""
        first, second = self.notes.windows
        self.manager.bring_to_front(first)
        self.manager.bring_to_front(self.hello.windows[0])
        self.manager.bring_to_front(second)
        self.manager.close(second)
        self.assertIs(self.manager.active_window, first)
        self.manager.minimise(first)
        self.assertIs(self.manager.active_application, self.notes)
        self.assertIsNone(self.manager.active_window)

    def test_a_dialog_shows_its_own_menus(self) -> None:
        """A window of no application's in front: its menus, not the app's."""
        dialog = Window("Dialog", Rect(5, 5, 5, 20), menus=[Menu("&Own")])
        self.manager.add(dialog)
        self.assertEqual(
            self.menu_bar(), [PresentationManager.system_menu_title, "&Own"]
        )
        self.assertIs(self.manager.active_window, dialog)
        self.assertIs(self.manager.active_application, self.hello)


class WindowMenuTests(Desktop):
    """The Window menu Dasha Framework gives every application."""

    def setUp(self) -> None:
        super().setUp()
        self.app = self.manager.launch(Notes)
        self.first, self.second = self.app.windows

    def test_items_then_windows(self) -> None:
        """Window items, greyed where the window cannot, then its windows."""
        self.assertEqual(
            labels(self.window_menu()),
            ["Ma&ximise / restore", "Mi&nimise", "&Move", "&Size", "",
             "Send to &back", "Nex&t window", "", "&Close", "",
             "&1 First", "&2 Second"],
        )  # fmt: skip
        maximise, minimise, move, size = self.window_menu().items[:4]
        self.assertFalse(maximise.is_available)  # not maximisable
        self.assertFalse(size.is_available)  # not resizable
        self.assertTrue(minimise.is_available and move.is_available)

    def test_minimised_windows_are_listed_and_restored(self) -> None:
        """Minimised ones are marked, and come back."""
        self.manager.minimise(self.first)
        self.assertEqual(
            labels(self.window_menu())[-2:], ["&1 First (minimised)", "&2 Second"]
        )
        action = self.window_menu().items[-2].action
        assert action is not None
        action()
        self.assertIs(self.manager.active_window, self.first)

    def test_the_last_window_can_be_minimised(self) -> None:
        """The last window can be minimised."""
        self.manager.minimise(self.first)
        self.manager.minimise(self.second)
        self.assertEqual(self.manager.windows, ())
        self.assertEqual(self.menu_bar()[-1], "&Window")

    def test_same_menu_each_time(self) -> None:
        """Rebuilt in place, so an open menu stays open."""
        self.assertIs(self.manager.bar_menus()[-1], self.manager.bar_menus()[-1])

    def test_close_acts_on_the_active_window(self) -> None:
        """Close closes the application's front window."""
        close = self.window_menu().items[8]
        assert close.action is not None
        close.action()
        self.assertEqual(self.app.windows, [self.first])


class SystemMenuTests(Desktop):
    """The running applications menu, to switch between them."""

    def test_applications_listed_and_switched_to(self) -> None:
        """Running applications, the active one marked."""
        notes = self.manager.launch(Notes)
        self.manager.launch(Hello)
        self.manager.launch(Hello)
        menu = self.manager.running_menu()
        self.assertEqual(
            labels(menu),
            ["  &1 Notes", "  &2 Hello", "\N{SQUARE ROOT} &3 Hello (2)"],
        )
        action = menu.items[0].action
        assert action is not None
        action()
        self.assertIs(self.manager.active_application, notes)
        self.assertTrue(
            labels(self.manager.running_menu())[0].startswith("\N{SQUARE ROOT}")
        )

    def test_not_in_the_system_menu(self) -> None:
        """The system menu no longer lists them."""
        self.manager.launch(Notes)
        self.manager.bar_menus()
        self.assertFalse(
            any("Notes" in label for label in labels(self.manager.system_menu))
        )

    def test_none_running(self) -> None:
        """With none, one greyed-out item says so."""
        menu = PresentationManager().running_menu()
        self.assertEqual(labels(menu), ["(None running)"])
        self.assertFalse(menu.items[0].is_available)

    def test_only_loose_minimised_windows_in_the_system_menu(self) -> None:
        """An application's minimised windows are in its Window menu."""
        app = self.manager.launch(Notes)
        loose = Window("Loose", Rect(3, 3, 5, 20), minimisable=True)
        self.manager.add(loose)
        self.manager.minimise(loose)
        self.manager.minimise(app.windows[0])
        system = labels(self.manager.system_menu)
        self.assertIn("&1 Loose", system)
        self.assertFalse(any("First" in label for label in system))


class ApplicationsMenuTests(unittest.TestCase):
    """The installed applications menu, popped up from the status bar."""

    def test_only_once_registered(self) -> None:
        """The applications, in order, in a menu of their own."""
        manager = PresentationManager()
        manager.register(Hello)
        manager.register({"Lonely one": Lonely, "a daemon": Daemon})
        self.assertEqual(
            [item.label for item in manager.applications_menu.items],
            ["&a daemon", "&Hello", "&Lonely one"],
        )
        self.assertFalse(
            any(
                item.submenu is manager.applications_menu
                for item in manager.system_menu.items
            )
        )

    def test_choosing_launches(self) -> None:
        """Choosing an item starts that application."""
        manager = PresentationManager()
        manager.handle_resize(80, 24)
        manager.register(Hello)
        item = manager.applications_menu.items[0]
        assert item.action is not None
        item.action()
        self.assertIsInstance(manager.applications[0], Hello)


class ExitTests(unittest.TestCase):
    """Shutting the desktop down asks each application first."""

    def test_an_application_can_object(self) -> None:
        """can_close() saying no keeps the desktop running."""
        manager = Scripted()
        stubborn = manager.launch(Stubborn)

        def allow() -> None:
            stubborn.allow = True
            manager.request_exit()

        manager.actions.append(allow)
        run(manager, ["\x11", "\r", "x", "\r"])  # refused; then allowed
        self.assertEqual(stubborn.asked, 2)
        self.assertFalse(manager.is_running)

    def test_not_asked_if_cancelled(self) -> None:
        """Cancelling the exit dialog asks no one."""
        manager = Scripted()
        stubborn = manager.launch(Stubborn)
        manager.actions.append(manager.quit)
        run(manager, ["\x11", "\x1b", "", "x"])
        self.assertEqual(stubborn.asked, 0)


class StandaloneTests(unittest.TestCase):
    """Application.run(): a desktop of its own."""

    def test_runs_on_without_windows(self) -> None:
        """Closing its window (Alt+F4) leaves it running; Ctrl+Q ends it."""
        app = Hello()
        terminal = FakeTerminal([ALT_F4, "\x11", "\r"], sizes=[(80, 24)])
        self.assertEqual(app.run(cast(Terminal, terminal)), 0)
        # Had it ended with its window, the run would have stopped before
        # reading Ctrl+Q.
        self.assertEqual(terminal.inputs, [])

    def test_exit_ends_the_run(self) -> None:
        """Its own File > Exit ends the run, with no question."""
        app = Notes()
        terminal = FakeTerminal(["\x1b[21~", "x", "never read"], sizes=[(80, 24)])
        self.assertEqual(app.run(cast(Terminal, terminal)), 0)
        self.assertEqual(terminal.inputs, ["never read"])

    def test_nothing_to_show(self) -> None:
        """Runs with no window."""
        terminal = FakeTerminal(["\x11", "\r"], sizes=[(80, 24)])
        self.assertEqual(Application().run(cast(Terminal, terminal)), 0)
        self.assertEqual(terminal.inputs, [])

    def test_sized_to_the_screen_from_the_start(self) -> None:
        """``start`` sees the real screen size."""
        seen: list[Rect] = []

        class Measuring(Application):
            """Notes the work area as it starts."""

            def start(self) -> None:
                assert self.manager is not None
                seen.append(self.manager.workspace)

        terminal = FakeTerminal(["\x11", "\r"], sizes=[(120, 40)])
        self.assertEqual(Measuring().run(cast(Terminal, terminal)), 0)
        self.assertEqual(seen, [Rect(1, 0, 38, 120)])

    def frame_style_with(self, no_colour: str, *, starts_dark: bool = False) -> Style:
        """The frame style an application starts with.

        :param no_colour: The ``NO_COLOR`` value.
        :param starts_dark: Whether it chooses the Dark theme.
        """
        self.addCleanup(apply_theme, current_theme())
        seen: list[Style] = []

        class Looking(Application):
            """Notes the theme as it starts."""

            def start(self) -> None:
                if starts_dark:
                    self.set_theme("dark")
                seen.append(Window.frame_style)

        terminal = FakeTerminal(["\x11", "\r"], sizes=[(80, 24)])
        with mock.patch.dict(os.environ, {"NO_COLOR": no_colour}):
            Looking().run(cast(Terminal, terminal))
        return seen[0]

    def test_no_colour_means_monochrome(self) -> None:
        """With ``NO_COLOR`` set, it starts in the Monochrome theme."""
        self.assertEqual(
            self.frame_style_with("1"), BASES["monochrome"]["window.frame"]
        )

    def test_empty_no_colour_does_not_count(self) -> None:
        """``NO_COLOR`` set to nothing leaves the colours as they are."""
        before = Window.frame_style
        self.assertEqual(self.frame_style_with(""), before)

    def test_an_application_can_choose_its_own_theme(self) -> None:
        """An application can choose its theme."""
        self.assertEqual(
            self.frame_style_with("", starts_dark=True), BASES["dark"]["window.frame"]
        )
        self.assertEqual(
            self.frame_style_with("1", starts_dark=True),
            BASES["monochrome"]["window.frame"],
        )

    def test_no_system_menu_and_its_own_exit(self) -> None:
        """No ≡; Ctrl+Q asks to close the application, not Dasha Framework."""
        terminal = FakeTerminal(["\x11", "\r"], sizes=[(80, 24)])
        Hello().run(cast(Terminal, terminal))
        shown = without_styles(terminal.output.getvalue())
        self.assertNotIn(PresentationManager.system_menu_title, shown)
        self.assertIn("Close Hello?", shown)
        self.assertNotIn("Shutting down", shown)

    def test_menu_bar(self) -> None:
        """Its menus and the Window menu, and no system menu."""
        manager = PresentationManager()
        manager.show_system_menu = False
        manager.handle_resize(80, 24)
        manager.launch(Notes)
        self.assertEqual(
            [menu.title for menu in manager.bar_menus()], ["&File", "&Window"]
        )
        canvas = Canvas(80, 24)
        manager.compose(canvas)
        self.assertNotIn(PresentationManager.system_menu_title, canvas.text(0))
        event = MouseEvent("press", "left", 0, 2, clicks=2)
        # pylint: disable-next=protected-access
        self.assertFalse(manager._is_system_menu_double_click(event))

    def test_f10_opens_the_window_menu(self) -> None:
        """F10 opens the Window menu."""
        terminal = FakeTerminal(
            ["\x1b[21~", "\x1b", "", "\x11", "\r"], sizes=[(80, 24)]
        )
        self.assertEqual(Hello().run(cast(Terminal, terminal)), 0)
        self.assertEqual(terminal.inputs, [])


class Greeter(Hello):
    """Says hello in a dialog as it starts."""

    name = "Greeter"

    def start(self) -> None:
        super().start()
        manager = cast(PresentationManager, self.manager)
        manager.call_when_running(
            lambda: manager.execute(information("Greeter", "Good morning"))
        )


class WhenRunningTests(unittest.TestCase):
    """call_when_running: what waits for the desktop to be running."""

    def test_a_dialog_as_it_starts(self) -> None:
        """Standalone, a dialog asked for in start shows once running."""
        terminal = FakeTerminal(["\r", "\x11", "\r"], sizes=[(80, 24)])
        self.assertEqual(Greeter().run(cast(Terminal, terminal)), 0)
        self.assertIn("Good morning", without_styles(terminal.output.getvalue()))
        self.assertEqual(terminal.inputs, [])

    def test_held_until_run(self) -> None:
        """Held until run starts, then called in order, before any input."""
        manager = Scripted()
        called: list[str] = []
        manager.call_when_running(lambda: called.append("first"))
        manager.call_when_running(lambda: called.append("second"))
        self.assertEqual(called, [])
        manager.actions.append(manager.quit)
        run(manager, ["x"])
        self.assertEqual(called, ["first", "second"])

    def test_straight_away_while_running(self) -> None:
        """While run is going, called straight away."""
        manager = Scripted()
        called: list[bool] = []

        def action() -> None:
            manager.call_when_running(lambda: called.append(manager.is_running))
            self.assertEqual(called, [True])
            manager.quit()

        manager.actions.append(action)
        run(manager, ["x"])
        self.assertEqual(called, [True])

    def test_held_again_once_run_ends(self) -> None:
        """After run ends, held for the next run."""
        manager = Scripted()
        manager.actions.append(manager.quit)
        run(manager, ["x"])
        called: list[str] = []
        manager.call_when_running(lambda: called.append("later"))
        self.assertEqual(called, [])
        manager.actions.append(manager.quit)
        run(manager, ["x"])
        self.assertEqual(called, ["later"])

    def test_not_called_once_stopped(self) -> None:
        """One that stops the desktop: the rest are not called."""
        manager = Scripted()
        called: list[str] = []
        manager.call_when_running(manager.quit)
        manager.call_when_running(lambda: called.append("too late"))
        run(manager, [])
        self.assertEqual(called, [])


class Bare(Application):
    """An application that does nothing."""


class ApplicationTests(unittest.TestCase):
    """Applications that are not on a desktop."""

    def setUp(self) -> None:
        self.window = Window("W", Rect(0, 0, 5, 20))

    def test_no_desktop(self) -> None:
        """Nothing is frontmost, and nothing is closed."""
        application = Bare()
        self.assertIsNone(application.active_window)
        application.close(self.window)
        application.window_closed(self.window)
        application.windows.append(self.window)
        application.is_running = True
        application.quit()
        self.assertEqual(application.windows, [])

    def test_a_window_that_is_on_another_desktop(self) -> None:
        """Left where it is."""
        manager = PresentationManager()
        application = manager.launch(Bare)
        application.windows.append(self.window)
        application.quit()
        self.assertEqual(application.windows, [])


class QuitsAtOnce(Application):
    """An application that ends as it starts."""

    def start(self) -> None:
        self.quit()


class RunTests(unittest.TestCase):
    """Running an application on its own."""

    def setUp(self) -> None:
        isolated_home(self)

    def test_one_that_ends_as_it_starts(self) -> None:
        """Nothing to show, and nothing wrong."""
        terminal = FakeTerminal([""], sizes=[(80, 24)])
        self.assertEqual(QuitsAtOnce().run(cast(Terminal, terminal)), 0)

    def test_on_the_real_terminal_with_nothing_going_wrong(self) -> None:
        """Nothing is said afterwards."""
        terminal = mock.MagicMock()
        terminal.__enter__.return_value = terminal
        terminal.size.return_value = (80, 24)
        with (
            mock.patch("dasha.terminal.Terminal", return_value=terminal),
            mock.patch.object(PresentationManager, "run") as ran,
            mock.patch("dasha.application.say") as say,
        ):
            self.assertEqual(Bare().run(), 0)
        ran.assert_called_once()
        say.assert_not_called()


class ColourOptionTests(unittest.TestCase):
    """``--no-color`` for an application run directly."""

    def setUp(self) -> None:
        home = isolated_home(self)
        remembered = mock.patch.object(
            PresentationManager, "settings_path", home / "settings.toml"
        )
        remembered.start()
        self.addCleanup(remembered.stop)

    def started_with(
        self, *arguments: str, application: type[Application] = Application
    ) -> tuple[bool, list[str]]:
        """Whether it starts in Monochrome, and the arguments it is left.

        :param arguments: The command line, after the script.
        :param application: What is run.
        """
        seen: list[Style] = []

        class Looking(application):  # type: ignore[valid-type, misc]
            """Notes the theme as it starts."""

            def start(self) -> None:
                seen.append(Window.frame_style)

        apply_theme(BASES["default"])
        with (
            mock.patch("sys.argv", ["app.py", *arguments]),
            mock.patch("dasha.terminal.Terminal") as real,
            mock.patch.object(PresentationManager, "run"),
        ):
            real.return_value.size.return_value = (80, 24)
            self.assertEqual(Looking().run(), 0)
            left = Looking.arguments()
        return seen[0] == BASES["monochrome"]["window.frame"], left

    def test_without_it(self) -> None:
        """In colour, with every argument."""
        self.assertEqual(self.started_with("a.txt"), (False, ["a.txt"]))

    def test_either_name_anywhere(self) -> None:
        """Monochrome, and the application does not see it."""
        for option in ("--no-color", "--monochrome"):
            with self.subTest(option=option):
                self.assertEqual(
                    self.started_with("a.txt", option, "b.txt"),
                    (True, ["a.txt", "b.txt"]),
                )

    def test_not_after_two_hyphens(self) -> None:
        """What follows ``--`` is the application's."""
        self.assertEqual(
            self.started_with("--", "--no-color"), (False, ["--", "--no-color"])
        )

    def test_leading_options_only(self) -> None:
        """For arguments that are another program's command line."""

        class Runner(Application):
            """Takes a command to run."""

            leading_options_only = True

        self.assertEqual(
            self.started_with("git", "--no-color", application=Runner),
            (False, ["git", "--no-color"]),
        )
        self.assertEqual(
            self.started_with("--no-color", "git", "--no-color", application=Runner),
            (True, ["git", "--no-color"]),
        )
        self.assertEqual(
            self.started_with("--no-color", application=Runner), (True, [])
        )

    def test_not_on_a_given_terminal(self) -> None:
        """The command line is the caller's own then."""
        seen: list[Style] = []

        class Looking(Application):
            """Notes the theme as it starts."""

            def start(self) -> None:
                seen.append(Window.frame_style)

        apply_theme(BASES["default"])
        terminal = FakeTerminal(["\x11", "\r"], sizes=[(80, 24)])
        with mock.patch("sys.argv", ["app.py", "--no-color"]):
            Looking().run(cast(Terminal, terminal))
        self.assertEqual(seen, [BASES["default"]["window.frame"]])


class DesktopApplicationTests(unittest.TestCase):
    """An application that is the desktop."""

    def setUp(self) -> None:
        home = isolated_home(self)
        remembered = mock.patch.object(
            PresentationManager, "settings_path", home / "settings.toml"
        )
        remembered.start()
        self.addCleanup(remembered.stop)

    def test_it_must_say_what_it_runs_on(self) -> None:
        """A manager of its own; nothing starts with it unless it says."""
        with self.assertRaises(NotImplementedError):
            DesktopApplication.presentation_manager()
        self.assertEqual(list(DesktopApplication.autostart()), [])

    def test_not_inside_a_desktop(self) -> None:
        """Refused where it would be hosted."""
        with (
            mock.patch.dict(os.environ, {ADDRESS_VARIABLE: "somewhere"}),
            mock.patch("sys.stderr", new_callable=StringIO) as err,
        ):
            self.assertEqual(StubDesktop().run(), 1)
        self.assertIn("cannot run inside a desktop", err.getvalue())

    def test_run_is_the_command_line(self) -> None:
        """With its options, and itself as the desktop."""
        with (
            mock.patch("sys.argv", ["desk.py", "-m"]),
            mock.patch("dasha.__main__.main", return_value=3) as main,
        ):
            self.assertEqual(StubDesktop().run(), 3)
        main.assert_called_once_with(["desktop", "-m"], desktop=StubDesktop)

    def test_on_a_given_terminal(self) -> None:
        """Its manager runs there."""
        terminal = FakeTerminal(["\x11", "\r"])
        self.assertEqual(StubDesktop().run(cast(Terminal, terminal)), 0)
        self.assertEqual(terminal.inputs, [])

    def test_with_given_keys(self) -> None:
        """On the real terminal, with those."""
        terminal = FakeTerminal(["\x11", "\r"])
        with mock.patch("dasha.terminal.Terminal") as real:
            real.return_value.__enter__.return_value = terminal
            self.assertEqual(StubDesktop().run(shortcuts=Shortcuts()), 0)
        self.assertEqual(terminal.inputs, [])

    def test_no_colour_with_given_keys(self) -> None:
        """``NO_COLOR`` and ``--no-color`` count there too."""
        for argv, environment in (
            (["desk.py", "--no-color"], {}),
            (["desk.py"], {"NO_COLOR": "1"}),
        ):
            with self.subTest(argv=argv, environment=environment):
                apply_theme(BASES["default"])
                with (
                    mock.patch("sys.argv", argv),
                    mock.patch.dict(os.environ, environment),
                    mock.patch("dasha.terminal.Terminal"),
                    mock.patch.object(PresentationManager, "run"),
                ):
                    StubDesktop().run(shortcuts=Shortcuts())
                self.assertEqual(
                    Window.frame_style, BASES["monochrome"]["window.frame"]
                )


if __name__ == "__main__":
    unittest.main()
