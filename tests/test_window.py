"""Tests for Window drawing."""

# pylint: disable=protected-access

import unittest
from unittest import mock

from dasha.canvas import Canvas, Rect
from dasha.window import DOUBLE, SINGLE, Window
from dasha.widgets import Button


class WindowTests(unittest.TestCase):
    """Frames, titles and content."""

    def test_active_window_has_double_frame_and_title(self) -> None:
        """The active window uses the double border with a centred title."""
        canvas = Canvas(12, 4)
        Window("Hi", Rect(0, 0, 4, 12), ["text"]).paint(canvas, active=True)
        h = DOUBLE.horizontal
        self.assertEqual(
            canvas.text(0),
            DOUBLE.top_left + h * 3 + " Hi " + h * 3 + DOUBLE.top_right,
        )
        self.assertEqual(
            canvas.text(1), DOUBLE.vertical + " text     " + DOUBLE.vertical
        )
        self.assertEqual(
            canvas.text(3), DOUBLE.bottom_left + h * 10 + DOUBLE.bottom_right
        )

    def test_inactive_window_has_single_frame(self) -> None:
        """Windows that are not active use the single border."""
        canvas = Canvas(6, 3)
        Window("", Rect(0, 0, 3, 6)).paint(canvas, active=False)
        self.assertEqual(canvas.text(1), SINGLE.vertical + "    " + SINGLE.vertical)

    def test_content_is_clipped_to_interior(self) -> None:
        """Long lines and extra lines stay inside the frame."""
        canvas = Canvas(8, 4)
        window = Window("", Rect(0, 0, 4, 8), ["a long line", "two", "three"])
        window.paint(canvas, active=True)
        self.assertEqual(canvas.text(1)[1:-1], " a lon")
        self.assertEqual(canvas.text(2)[1:-1], " two  ")
        self.assertEqual(canvas.text(3)[0], DOUBLE.bottom_left)

    def test_window_partly_off_screen(self) -> None:
        """A window hanging off the canvas edge is clipped, not an error."""
        canvas = Canvas(5, 3)
        Window("", Rect(1, 2, 4, 6)).paint(canvas, active=True)
        self.assertEqual(canvas.text(1)[2:], DOUBLE.top_left + DOUBLE.horizontal * 2)

    def test_title_bar_and_move_to(self) -> None:
        """The title bar is the top row; moving keeps the size."""
        window = Window("x", Rect(2, 3, 5, 10))
        self.assertEqual(window.title_bar, Rect(2, 3, 1, 10))
        window.move_to(-1, 70)
        self.assertEqual(window.rect, Rect(-1, 70, 5, 10))

    def test_too_small_window_rejected(self) -> None:
        """A window must be large enough for its frame."""
        with self.assertRaises(ValueError):
            Window("x", Rect(0, 0, 1, 5))


class WindowEdgeTests(unittest.TestCase):
    """Windows on their own."""

    def setUp(self) -> None:
        self.window = Window("W", Rect(1, 2, 8, 30))

    def test_restoring_one_that_is_not_maximised(self) -> None:
        """Left as it is."""
        self.window.unmaximise()
        self.assertEqual(self.window.rect, Rect(1, 2, 8, 30))
        self.assertEqual(self.window.restored_rect, Rect(1, 2, 8, 30))

    def test_focus_with_nothing_to_focus(self) -> None:
        """Nothing happens."""
        self.window.focus_next()
        self.window.focus_next(-1)

    def test_its_shadow(self) -> None:
        """Beside and below it."""
        self.assertEqual(len(self.window.shadow_rects), 2)


class WindowFocusAndScrollTests(unittest.TestCase):
    """Windows, in the rarer cases."""

    def test_the_first_focus(self) -> None:
        """Nothing loses it."""
        window = Window("W", Rect(1, 2, 8, 30))
        button = window.add(Button("&Go", 1, 1))
        window._focus = None
        window.focus(button)
        self.assertIs(window.focused, button)

    def test_a_horizontal_scroll_bar_pressed(self) -> None:
        """Scrolls sideways."""
        window = Window("W", Rect(1, 2, 8, 30))
        scroll_bar = mock.Mock()
        scroll_bar.vertical = False
        scroll_bar.step.return_value = 2
        with mock.patch.object(window, "scroll_by") as scrolled:
            window.press_scroll_bar(scroll_bar, "arrow")
        scrolled.assert_called_once_with(0, 2)


if __name__ == "__main__":
    unittest.main()
