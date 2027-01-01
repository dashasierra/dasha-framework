# Dasha Framework

**Dasha Framework** is a text-mode application framework for terminals, both local and
over SSH.

Dasha Framework has **no third-party dependencies**. It is built entirely on the
Python standard library, using `ctypes` and similar modules to interact with the
terminal directly.

<p align="center"><img alt="Dasha Desktop Screenshot Sample" src="https://raw.githubusercontent.com/dashasierra/dasha-framework/master/docs/desktop-sample.png" /></p>

[Dasha Desktop](#dasha-desktop), a desktop written with
Dasha Framework, installable as a dependency-free application:

```bash
dasha get-app desktop
````

## Features

**Windows and menus**

- Overlapping windows that can be moved, resized, maximised, minimised and
  closed with the mouse or the keyboard, each with a drop shadow and with
  scroll bars on its frame when needed.
- A menu bar with drop-down menus, submenus, mnemonics and shortcut keys;
  context menus; and a status bar showing help and clickable key hints.
- Several applications side by side, each in its own process, so one that
  crashes or hangs affects only its own windows.
- Themes (Default, Dark, Monochrome, Vision, or your own) and animations,
  which are stored between sessions.
- A command prompt (Alt+F12) for running commands without shutting down:
  your own shell, until you type `exit`.
- A catalogue of applications to install, kept in a public GitHub
  repository ([dasha-apps](https://github.com/dashasierra/dasha-apps)) so that
  nobody has to run a server: search it with `dasha search-apps`, and install
  and update with one command. Each entry is pinned to exactly what was
  reviewed, and you can add catalogues of your own.

**Applications**

- An `Application` class that runs unchanged either as a desktop application
  (such as dasha desktop) or on its own within a terminal.
- Widgets: labels, buttons, text boxes and text areas (with undo, the
  clipboard, word wrap and line numbers), check boxes, radio buttons,
  switches, list boxes, combo boxes, autocomplete boxes, spin boxes,
  sliders, progress bars, tables, tree views (picking one or many items),
  with items loaded as they are expanded), tabs, splitters, group boxes and
  collapsible areas.
- Dialog boxes, ready-made questions and a file selection dialog.
- Help windows, opened with F1: an application's own pages of Markdown, with
  links between them, history and search, going straight to the topic for
  the widget with the focus.
- Installed applications can have their own virtual environments, for
  libraries that the environment that Dasha Framework is running within does
  not include.

**Standards and Safety**

- **Pure Python 3.12 or newer, using only the standard library**, with no
  third-party runtime dependencies. The package is fully typed (PEP 561,
  `py.typed`).
- **Windows, Linux and macOS**, locally or over SSH, using ANSI/VT (ECMA-48)
  escape sequences. Dasha Framework uses the alternate screen, xterm SGR mouse
  reporting (mode 1006) and bracketed paste, as well as the kitty keyboard
  protocol and xterm's "modifyOtherKeys" where a terminal supports them.
- **Code page 437** for everything it draws, so that any terminal font can
  display it, in the 16 standard colours, the 256-colour palette, or 24-bit
  RGB colour (drawn as the nearest of the 256, or of the 16, where a
  terminal cannot appropriately display it).
- Dasha Framework honours [`NO_COLOR`](https://no-color.org).
- **Every key can be remapped, and every colour is a theme role**, set in
  a JSON file of your own, or via the additional Dasha Desktop application.
- **Nothing reaches the terminal unchecked.** Control characters in a file,
  a title or any other text are displayed as their code page 437 glyphs,
  and are never sent to the terminal to act on. Applications talk to the
  desktop through a versioned JSON protocol, and every message is checked
  when it arrives, so no application can harm the desktop or impersonate
  another application or the desktop itself.
- Releases follow [Semantic Versioning](https://semver.org), and changes
  are recorded in the [changelog](https://github.com/dashasierra/dasha-framework/blob/HEAD/CHANGELOG.md)
  in the [Keep a Changelog](https://keepachangelog.com) format. Dasha Framework is
  licensed under the Apache License 2.0.

## Requirements

- Python 3.12 or newer
- Windows, Linux or macOS

## Quick start

```bash
python -m venv .venv
```

Activate the environment (`.venv\Scripts\activate` on Windows,
`source .venv/bin/activate` elsewhere), then install Dasha Framework:

```bash
python -m pip install dasha-framework
```

Or, from a copy of this repository, install it in editable mode:

```bash
python -m pip install -e .
```

Run on its own, `dasha` only shows its usage; it needs an application to
run. No applications come with the package, but Notepad, Terminal, and
Desktop are in the catalogue, so a terminal that has only the package from
PyPI can install Notepad via:

```bash
dasha get-app notepad
```

Then run the application:

```bash
dasha notepad
```

In addition to installing via the catalogue, you can install applications
that are installed locally. The repository's `apps/` folder has several to
try, otherwise you should install them via the catalogue.

You can install local applications via the `install-app` command. For
example to install Notepad from a cloned copy of the repository, run:

```bash
dasha install-app apps/notepad.py
```

In addition, if you have multiple applications installed, you can run
them all at once by specifying one after another. This example would
launch Notepad and Terminal assuming both have been installed via
`get-app` or `install-app`:

```bash
dasha notepad terminal
```

This runs them exactly as running their scripts would, without a desktop.

It is suggested however you run multiple applications on a desktop such
as the official `dasha-desktop`, as this allows easy management of many
open applications. To run a desktop, continue onto the next section:
[Dasha Desktop](#dasha-desktop).

## Dasha Desktop

Dasha Desktop is a desktop for your applications, written with Dasha
Framework. It is not part of the `dasha-framework` package, so requires
installation from the catalogue:

```bash
dasha get-app desktop
```

Alternatively, if you have cloned the `dasha-framework` repository rather
than installing via PyPI, you can install it from your local source:

```bash
dasha install-app apps/desktop/desktop.py --id desktop
```


Then start it:

```bash
dasha desktop
```

Clicking `Dasha Desktop` on the left of the status bar (or pressing Ctrl+~)
pops up the Applications menu, which lists the installed applications. In
addition, you can start an application on the desktop by specifying the
application after specifying `desktop` from the command line. For example:

```bash
dasha desktop notepad
```

On top of the framework's windows and menus, the desktop system menu has:

- **Config...**, which changes everything that the command line and the
  settings files do: the theme and every colour, the keyboard shortcuts,
  animations, the applications to start with the desktop, and the installed
  applications. It saves to the same configuration files.
- **Run...**, which runs a Python script or module as an application, once.
- Help of its own, which can also be opened by pressing F1.

Config... > Applications > **Browse...** shows the catalogue, which
enables you to install and update your applications from. Its source is in
[apps/desktop/](https://github.com/dashasierra/dasha-framework/blob/HEAD/apps/desktop/), and from a copy of this repository.

### Finding more applications

The catalogue lists applications that can be installed with their own virtual
environments if they contain dependencies. From a command prompt:

```bash
dasha search-apps
```

```bash
dasha get-app notepad
```

You can also check if installed applications have new releases ready for install:

```bash
dasha update-apps --check
```

`get-app` says where an application's code comes from and asks before it
installs anything, as installing runs the application's code. Catalogues of other
people can be added with `dasha add-catalogue NAME URL` (or, on Dasha
Desktop, Config... → Applications → **Catalogues...**); add only ones you
trust. See
[the catalogue](https://github.com/dashasierra/dasha-framework/blob/HEAD/docs/catalogue.md)
for how it works and how to run your own.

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

The same class can also be run on Dasha Desktop, within its own process. To
list it in the Applications menu, install it. If it needs libraries that
Dasha Framework does not include, it will need a virtual environment of its own
which can be created as a part of the installation process:

```bash
dasha install-app hello.py
```

```bash
dasha install-app hello.py --create-venv --pip "nltk==3.8.1"
```

`dasha list-apps` lists the installed applications, and `dasha
hello` runs this one on its own, just as `python hello.py` does. For more,
see [Applications](https://github.com/dashasierra/dasha-framework/blob/HEAD/docs/guide.md#applications-dashaapplication)
and [Installing applications](https://github.com/dashasierra/dasha-framework/blob/HEAD/docs/guide.md#installing-applications-dasharegistry-dashainstall)
in the developer guide, and the example applications in `apps/`.

### Command-line options

`dasha --help` lists these too.

| Option | What it does |
| --- | --- |
| `-h`, `--help` | List the options, and the application commands |
| `-v`, `--version` | Show Dasha Framework's version |
| `-s FILE`, `--shortcuts FILE` | Use this keyboard shortcuts file (default `~/.dasha/shortcuts.json`) |
| `--init-shortcuts` | Write the default shortcuts to the shortcuts file, ready to edit |
| `-c FILE`, `--colours FILE` | Use this colours file (default `~/.dasha/colours.json`) |
| `--init-colours` | Write the default colours to the colours file, ready to edit |
| `--init-theme NAME` | Write a new theme, `NAME`, to edit, in `~/.dasha/themes/` |
| `--monochrome`, `--no-color` | Use the Monochrome theme: no colours, only bold, underline and reverse video |
| `-d DEPTH`, `--colour-depth DEPTH` | Draw colours at `24bit`, `256` or `16` colours, or `auto` (the default); remembered for next time |
| `-m`, `--show-mouse` | Invert the cell under the mouse, for terminals that show no pointer; remembered for next time |
| `-k`, `--key-test` | Show the name of each key as you press it (Ctrl+C to finish) |
| `desktop [APP ...]` | Start [Dasha Desktop](#dasha-desktop), once installed, with these applications on it |
| `APP ...` | Run just these applications, by id or name, without the desktop |

An application can be named by its id (`dasha notepad`) or by its name, in
any case (`dasha Notepad`): an application with the id `dasha-github`, called
Git, starts with `dasha git` too. An id comes first, and a name that more
than one application has is refused, with their ids to choose from.
`dasha list-apps` shows each one's id and name.

One of the last two is needed, except with `--init-shortcuts`,
`--init-colours`, `--init-theme` or `--key-test`: `dasha` with nothing to
run shows its usage and an error.

`-d` and `-m` are kept in `~/.dasha/settings.toml`, so you need give them
only once: `dasha notepad -d 16` starts in 16 colours from then on. `-d auto`
goes back to letting Dasha Framework decide, and `` Alt+` `` stops showing
the mouse.

If something goes wrong inside Dasha Framework itself, it writes the details to a
log in `~/.dasha/logs/`, and carries on, so that your applications and their work
are not lost. If it says so, save your work and restart Dasha Framework.

If arrow keys or function keys sometimes act as Escape over a slow SSH
connection, raise how long Escape waits for the rest of a key
(`escape_timeout` in `settings.toml`, in milliseconds, or the Behaviour page
of Dasha Desktop's Config...; 100 by default). If a shortcut does not work in your
terminal or over SSH (Alt keys often do not), you can remap it: see [docs/shortcuts.md](https://github.com/dashasierra/dasha-framework/blob/HEAD/docs/shortcuts.md).
To see exactly what your terminal sends for each key, run:

```bash
dasha --key-test
```

For a terminal without colour, add `--monochrome` (or `--no-color`), to
`dasha` or to an application's own script, or set
`NO_COLOR` to keep colour out altogether (the themes cannot be changed until
it is removed). There are four themes, Default, Dark, Monochrome and Vision,
and you can add your own in `~/.dasha/themes/` (see
[docs/colours.md](https://github.com/dashasierra/dasha-framework/blob/HEAD/docs/colours.md)).
Menus drop down, and windows zoom as they are minimised, maximised and
restored; `animations = false` in `settings.toml` turns that off.

If your terminal shows no mouse pointer, press `` Alt+` `` (or start with
`-m`) to show where the mouse is: the cell under it is inverted. Press
`` Alt+` `` again to stop. Dasha Framework remembers the choice.

To run commands without shutting down, press Alt+F12, or on Dasha Desktop
choose Prompt from the system menu. Your own screen and shell come back:
`cmd.exe` on Windows (`COMSPEC`), or `$SHELL` elsewhere. Type `exit` to
return exactly as you left it. Your applications keep running meanwhile.

On Dasha Desktop, everything above can also be changed with Config... in the
system menu. Its pages cover the theme and each part of the screen's colours
(RGB colours included), the keyboard shortcuts, animations, how colours are
drawn, showing the mouse and the applications to start with the desktop, and
installing and uninstalling applications. Changes show at once; OK or Apply
saves them to the usual files (the colours file, the shortcuts file and
`settings.toml`), and Cancel puts them back.

## Development

See [docs/development.md](https://github.com/dashasierra/dasha-framework/blob/HEAD/docs/development.md).

## Documentation

Documentation for each release is published at [https://dasha-framework.readthedocs.io/en/latest/index.html]
(https://dasha-framework.readthedocs.io/en/latest/index.html).

To build the documentation, run this from the repository root with your
virtual environment activated:

```bash
python -m sphinx -W --keep-going -E -b html docs docs/_build/html
```

The built pages are written to `docs/_build/html`.

## Project layout

```
src/dasha/     the package (src layout, so tests run against the installed code)
frozen/        the entry point of a PyInstaller build of dasha (dasha.spec)
tests/         unittest test suite
apps/          Dasha Desktop, example applications and their tests (not in the package)
docs/          project documentation
```

## Licence

Copyright 2026, 2027 - Dasha Sierra

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this software except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

Apache License 2.0 - see [LICENSE](https://github.com/dashasierra/dasha-framework/blob/HEAD/LICENSE).
