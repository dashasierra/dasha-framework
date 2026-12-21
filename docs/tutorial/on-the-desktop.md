# On the desktop

So far, Notepad has run on its own. Dasha Desktop can run any number of
applications side by side, each in its own process, and lists them in its
Applications menu. It is an application too, not part of the framework, so
install it first:

```bash
dasha get-app desktop
```

Then install Notepad, to add it to the menu:

```bash
dasha install-app notepad.py
```

Then start the desktop, click `Dasha Desktop` at the left of the status bar
(or press Ctrl+~), and choose Notepad from the Applications menu that pops
up, or name it to start it there straight away (`dasha desktop notepad`):

```bash
dasha desktop
```

The class is exactly the same: `run` detects that the desktop started it,
and joins that desktop instead of creating its own. On the desktop, Ctrl+Q
quits the whole desktop, but it calls each application's `can_close`
first, so Notepad still offers to save your work.

`dasha notepad` runs an installed Notepad on its own, just as
`python notepad.py` does: there is no system menu, and Dasha Framework ends when
Notepad does. To run Notepad once without installing it, use Run... in the
desktop's system menu: name the script, and the dialog finds its application class,
and any virtual environment next to it, by itself. See
[Applications](../guide.md#applications-dashaapplication) in the
developer guide for more.

## Where next

- **Testing.** Notepad's own tests,
  [`apps/tests/test_notepad.py`](https://github.com/dashasierra/dasha-framework/blob/HEAD/apps/tests/test_notepad.py)
  on GitHub, test it without a terminal: they run the presentation manager
  on scripted keys, and check the windows, the files and the answers to
  dialogs. Your own application can be tested in the same way.
- **More widgets.** The Demo example application,
  [`apps/demo.py`](https://github.com/dashasierra/dasha-framework/blob/HEAD/apps/demo.py),
  shows the other widgets and dialogs, including buttons, check boxes,
  lists, tables, trees and tabs. The [developer guide](../guide.md)
  describes each of them, and each has a page in the
  [API reference](../api.rst).
- **Colours and keys.** Users can change both without any change to the
  application; see [Colours](../colours.md) and
  [Keyboard shortcuts](../shortcuts.md).
