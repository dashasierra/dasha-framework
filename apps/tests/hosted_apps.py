"""An application for the tests to run."""

from dasha.application import Application
from dasha.canvas import Rect
from dasha.window import Window


class Hello(Application):
    """One window."""

    name = "Hello"

    def start(self) -> None:
        self.open(Window("Hello", Rect(2, 2, 6, 30), ["Hello"], closable=True))
