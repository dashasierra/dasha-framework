"""List behaviour in the Configuration dialog."""

from dasha.widgets import ListBox


def stay_open(box: ListBox) -> None:
    """Choose without pressing the default button.

    :param box: The list box.
    """
    del box
