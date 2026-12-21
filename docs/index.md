# Dasha Framework

Dasha Framework is a text-mode application framework for local and
SSH terminals. It provides overlapping windows, menus, dialog boxes and a
full set of widgets, all drawn with code page 437 characters. It is written
in pure Python with **no third-party dependencies**: everything is built on
the standard library, using `termios` (on Linux and macOS) and `ctypes` (on
Windows) to talk to the terminal directly.

Applications run on their own in a terminal, or side by side on Dasha
Desktop, an application installed separately, each in its own process.

This documentation is for developers building applications with Dasha
Framework. Start with the [tutorial](tutorial.md), which builds a text
editor step by step, then turn to the [developer guide](guide.md) and the
[API reference](api.rst) as you build your own.

## Installing

Dasha Framework needs Python 3.12 or newer, on Windows, Linux or macOS.
Install it into your project's environment:

```bash
python -m pip install dasha-framework
```

`dasha notepad` runs an installed application on its own. For a desktop to
run several on, install Dasha Desktop from the catalogue, then start it:

```bash
dasha get-app desktop
```

```bash
dasha desktop
```

`dasha desktop notepad` starts the desktop with Notepad on it.

Applications that other people have written can be found and installed from
[the catalogue](catalogue.md), with `dasha search-apps` and `dasha get-app`, or
Config... → Applications → Browse... on Dasha Desktop.

## Writing an application

An application is a class with a `start` method, which sets up its menus
and opens its windows. It keeps running until it exits (File > Exit, here),
not merely until its windows are closed. It can run on its own, with no
desktop to set up:

```python
from dasha.application import Application
from dasha.canvas import Rect
from dasha.menu import Menu, MenuItem
from dasha.window import Window


class Hello(Application):
    name = "Hello"

    def start(self) -> None:
        self.menus = [
            Menu(title="&File", items=[MenuItem(label="E&xit", action=self.exit)])
        ]
        self.open(
            window=Window(
                title="Hello",
                rect=Rect(row=2, column=2, height=6, width=30),
                lines=["Hello, world"],
                closable=True,
            )
        )


if __name__ == "__main__":
    raise SystemExit(Hello().run())
```

Once installed, the same class also runs on Dasha Desktop:

```bash
dasha install-app hello.py
```

The [tutorial](tutorial.md) builds a complete application, a text editor,
step by step. The [developer guide](guide.md) then covers each part of an
application in turn, starting with
[Applications](guide.md#applications-dashaapplication), and
{py:mod}`dasha.application` and {py:mod}`dasha.widgets` are the places to
start in the API reference.

## Stability

The
[changelog](https://github.com/dashasierra/dasha-framework/blob/HEAD/CHANGELOG.md)
records what changes in each release. Everything in the API reference is available for you
to use. Names that start with an underscore (`_like_this`) are internal to
Dasha Framework, and may change in any release.

## Contents

```{toctree}
:maxdepth: 2
:caption: Using Dasha Framework

tutorial
guide
colours
shortcuts
api
```

```{toctree}
:maxdepth: 1
:caption: Contributing

development
internals
catalogue
```
