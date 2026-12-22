# The application catalogue

The catalogue is a list of applications that can be installed on the desktop, kept in a public GitHub repository ([dasha-apps](https://github.com/dashasierra/dasha-apps)), so no server has to be run for it. This page describes the format of that list, what is checked in it, and how the desktop fetches it. It is for people who write catalogue entries, run a catalogue of their own, or work on Dasha Framework.

Four modules do the work. `dasha.net` fetches files over HTTPS with the standard library alone (Dasha Framework has no dependencies, so there is no `requests` or `urllib3`). `dasha.catalogue` reads and checks the list. `dasha.archive` unpacks a downloaded zip file, and `dasha.appstore` installs, updates and removes applications (`dasha search-apps`, `get-app` and `update-apps`). `dasha.receipts` records what was installed.

## The index

A catalogue is one JSON file, `index.json`, which a workflow in the catalogue's repository builds from one TOML file for each application (`apps/ID.toml`), and publishes with GitHub Pages (see [Running a catalogue](#running-a-catalogue)):

```json
{
  "schema": 1,
  "apps": [ { "id": "notepad", "...": "..." } ]
}
```

`schema` is the format's number. A Dasha Framework that reads only up to format 1 refuses format 2 and says it needs a newer Dasha Framework. Within a format, settings that a version does not know are ignored, so a catalogue can add them without breaking older desktops. An entry that cannot be read is left out, and reported, and the rest of the catalogue is still used.

## An entry

An entry is a table, written as TOML by its author and as a JSON object in the index. They have the same shape. Texts are trimmed, and may hold no control characters (a text that could send commands to the terminal is refused, not cleaned), except that `description` and `preview` may have line breaks.

| Setting | | Meaning |
|---|---|---|
| `id` | required | What `dasha ID` starts it by: lower-case letters, digits and single hyphens, at most 40. `desktop` is for a desktop: what is installed with it is what `dasha desktop` runs. |
| `name` | required | The name in the Applications menu, at most 60 characters. |
| `summary` | required | One line, at most 120 characters. |
| `version` | required | The version this entry installs, such as `1.2.0`. |
| `source` | required | Where the code comes from (below). |
| `run` | required | What to run (below). |
| `description` | | Markdown, at most 4,000 characters. |
| `author`, `license` | | Who made it, and under what licence. |
| `homepage` | | An `https://` address. |
| `tags` | | Up to 8 words to find it by, such as `editor` or `text-tools`. |
| `preview` | | Up to 2,000 characters: a picture of it in text. |
| `min_dasha`, `min_python` | | Oldest versions, such as `0.0.2` and `3.12`. `min_python` is the Python the application runs on, which is the one its virtual environment is made with (see [Which Python](#which-python)). |
| `max_python` | | Newest Python the application runs on, as precise as it is written: `3.12` allows every 3.12 release, `3.12.4` nothing after that one. Not older than `min_python`. It gives the application a virtual environment of its own. Versions of Dasha Framework without this setting ignore it. |
| `platforms` | | Some of `windows`, `macos` and `linux`. By default all. |
| `requirements` | | Packages for its virtual environment, each exactly `name==version`. |
| `group` | | An Applications submenu to list it in. |
| `single_instance` | | `true` if only one copy may run. |

### Sources

Every source is pinned to one exact version, so that what is installed is what was reviewed, even if the author's repository changes or is taken over later.

- **`pypi`**: `package`. The entry's `version` is installed with pip, into a virtual environment made for it.
- **`github`**: `repo` (as `owner/name`), `commit` (the full 40-character hash, never a branch or tag) and optionally `subdir`. A commit hash is a fingerprint of everything in it. A hash of the archive that GitHub generates would not do instead, as GitHub does not promise that its archives stay byte for byte the same.
- **`file`**: `url` (`https://`) and `sha256` (the file's digest, in lower-case hex). For one script.

`requirements` may not hold anything but `name==version` or `name[extra]==version`: no ranges, options such as `--index-url`, or addresses.

### What to run

`run` has either `module` and `class` (a dotted module name, and its Application class), or `script` (a `.py` path inside the installed files, with optional `class`). A `pypi` source runs a `module`, and a `file` source a `script` that is just a file name. A `github` source runs either: a `script` is run from the files, and a `module` is installed with pip, so the repository must be something pip can install (it has a `pyproject.toml`).

## Installing

`dasha get-app ID` does this, and builds everything aside first, so that a failure at any step leaves nothing behind:

1. The entry is checked against this computer (`platforms`, `min_dasha`, and `min_python` and `max_python` against [the Python it will run on](#which-python)), and the person is told where the code comes from, and asked.
2. The files are fetched. A `file` source is downloaded, and refused unless its SHA-256 is the pinned one. A `github` source is the zip that GitHub makes of the pinned commit (`https://github.com/OWNER/NAME/archive/COMMIT.zip`), up to 50 MiB.
3. A zip file is unpacked only if every member is safe, and is otherwise refused whole: no path that leaves the folder, no absolute paths, no links or other special files, no encrypted members, no names that Windows reserves or that differ only in case, and no more than 2,000 files or 50 MiB. Only the one folder that GitHub puts everything in, and the `subdir` if there is one, are taken.
4. If it needs a virtual environment (a `pypi` source, a `module`, any `requirements`, or a `max_python`), one is made in `~/.dasha/venvs/<id>/` (see [Where things are kept](#where-things-are-kept)), and `pip install` is given the exact `name==version` that the entry names, and for a `module` from GitHub, the unpacked folder.
5. The files are moved to `~/.dasha/files/<id>/`, the manifest is written, and the receipt is recorded in `~/.dasha/receipts/<id>.json`.

An update does the same, replacing the files and reusing the virtual environment, so a failed update keeps the old files, manifest and receipt. What the user changed in Config... → Applications → **Edit...** (the `name`, `group`, `single_instance` and `venv` of the manifest) is not undone: the receipt lists the settings that were changed (`"edited"`, left out when there are none), and an update or a reinstall writes those from the manifest as it is, and the rest from the entry. The one exception is `venv`: an entry that needs a virtual environment gets its own, whatever was chosen before, and the setting is then no longer the user's. The Edit dialog does not offer to change an environment that the catalogue made (the receipt says `"venv": true`), as an update installs into it. The manifest itself has no place for this, as older versions of Dasha Framework refuse a manifest with a setting they do not know. (Packages that pip had already changed in the environment stay changed.) A new version is found by comparing the receipt with the entry: a different `version`, or a different `source` (such as a new `commit`), is an update.

## Where things are kept

Everything Dasha Framework keeps is in one folder, `.dasha` in the user's home folder: `C:\Users\NAME\.dasha` on Windows, and `/home/NAME/.dasha` or `/Users/NAME/.dasha` elsewhere. It is not configurable, so a computer that must keep it elsewhere sets its home folder (`USERPROFILE` on Windows, `HOME` elsewhere) for the programs that use it.

| What | Where |
|---|---|
| The virtual environment of an application that needs one, with its packages | `~/.dasha/venvs/<id>/` (its Python is `Scripts\python.exe` on Windows, `bin/python` elsewhere) |
| The files of an application that is run from a script | `~/.dasha/files/<id>/` |
| What an install is built in, and removed afterwards | `~/.dasha/files/.staging-*/` |
| The manifest that puts it in the Applications menu | `~/.dasha/apps/<id>.toml` |
| What was installed, from where, and when | `~/.dasha/receipts/<id>.json` |
| The catalogues that were added | `~/.dasha/catalogues.toml` |
| The last good copy of each catalogue's index | `~/.dasha/cache/` |

An application that runs a module (a `pypi` source, or a `github` source with `module`) has its code in the virtual environment's own `site-packages`, and no `files/<id>/`. A virtual environment may take tens of megabytes or more, depending on its packages. `dasha uninstall-app ID` removes the files, receipt and virtual environment of an application from a catalogue, and the manifest; it leaves the environment if another application's manifest names it (as one can, once it is chosen in **Edit...**). A `.staging-*` folder is left only if the whole program was ended part way through an install, and is safe to delete.

A virtual environment points at the Python that made it (its `pyvenv.cfg`), so removing or upgrading that Python, such as by moving to a new minor version, leaves environments that do not start. Uninstall the application and get it again, which makes a new one.

## Which Python

A new virtual environment is made with the Python that `--python PATH` names (`get-app` and `update-apps`), and no other. Without it, the usual Python is:

- the Python that is running Dasha, if Dasha was installed with `pip`;
- for a build of Dasha made with PyInstaller, which has no Python to make one with, the first of `python3`, `python` and `py -3` on `PATH`.

If the usual one is outside the entry's `min_python` and `max_python`, the newest installed Python inside them is used instead, and `get-app` and Browse say which before asking. Installed Pythons are looked for as `python3.12`, `python3.13` and so on, `python3` and `python` on `PATH`, and in what the Windows `py` launcher lists (`py -0p`). Free-threaded builds from that list are left out. So an application with `max_python = "3.12"` installs on a computer whose Dasha runs on 3.14, if Python 3.12 is there too. A Python in some other place is given with `--python`.

It must be Python 3.12 or newer, as Dasha Framework is. Dasha Framework never downloads or installs a Python. An update reuses the application's own environment, and so its Python: if a new version of the entry no longer allows that one, the application is not updated. To move an application to another Python, uninstall it and get it again.

An entry's `min_python` and `max_python` are checked against the Python that the application will run on: its virtual environment's, or the one a new environment would be made with, for an application that has one, and the Python that runs Dasha for one that does not (a script with no `requirements` and no `max_python`). An application for which there is no suitable Python is shown as Unusable in Browse (with the reason), listed with the reason by `search-apps`, refused by `get-app`, and not updated by `update-apps`, with nothing created.

## Writing an entry

An entry's author can check it with the same code that the desktop uses, which, unlike the desktop, refuses settings that are not known (they are usually typing mistakes):

```python
import tomllib
from pathlib import Path

from dasha.catalogue import CatalogueError, parse_entry

data = tomllib.loads(Path("apps/notepad.toml").read_text(encoding="utf-8"))
try:
    parse_entry(data=data, strict=True)
except CatalogueError as error:
    print(error)
```

For example:

```toml
id = "notepad"
name = "Notepad"
summary = "A small text editor"
version = "0.0.2"
tags = ["editor", "text"]
min_dasha = "0.0.2"

[source]
kind = "github"
repo = "dashasierra/dasha-framework"
commit = "0123456789abcdef0123456789abcdef01234567"
subdir = "apps"

[run]
script = "notepad.py"
class = "Notepad"
```

## How it is fetched

`dasha.net.fetch` and the functions built on it keep to these rules:

- Only `https://` addresses are fetched. The one exception is plain `http://` to this computer (`localhost`, `127.0.0.1`, `::1`), for testing a catalogue while writing it. Addresses with a user name or password are refused.
- A redirect is followed only to an address that passes the same checks. The opener is built by hand so that it cannot open `file:`, `ftp:` or `data:` addresses at all.
- Certificates are checked with the operating system's, or the ones that `SSL_CERT_FILE` names. A proxy in the environment (`HTTPS_PROXY`) is used, except for this computer.
- Every transfer has a size limit (4 MiB for an index), a timeout for each step, and a deadline for the whole. A body that stops short of its declared length is an error.
- `download` saves a file only if its SHA-256 is the one expected, and only whole: nothing is left behind when it fails.
- `fetch_cached` keeps a copy of the last good index in `~/.dasha/cache/`, asks the server only whether it has changed (`ETag`), and uses the copy, saying so, when the server cannot be reached. A copy is kept only after it has been read successfully, so a bad index cannot replace a good one.

Nothing here uses threads of its own, so the desktop can call these functions from a worker thread to keep its windows responsive, which Dasha Desktop's Browse dialog does.

## What this does not protect against

There is no signature on the index: the Python standard library cannot check one. What is trusted is HTTPS to GitHub, and the review of changes to the catalogue's repository. Installing an application runs that application's code (and pip may run a package's build code), as running any program does, so the desktop is to say where an application comes from before installing it. Pinning limits what a later change to an author's repository can do, but cannot say whether the code that was reviewed is good.

## More catalogues

The main catalogue (called `dasha`) is always used. Others are added with `dasha add-catalogue NAME URL`, or **Config... → Applications → Catalogues...**, and are kept in `~/.dasha/catalogues.toml`:

```toml
[[catalogue]]
name = "friends"
url = "https://example.com/friends/index.json"
```

A name is lower-case letters, digits and hyphens (up to 24); `dasha` is taken. An address passes the same checks as any fetch: `https://` (or `http://` to this computer, for writing a catalogue), and no user name or password. Up to 20 can be added. An entry that cannot be read is left out and reported, and the rest are used.

- **Trust.** Adding one is asked about, with a warning that an application runs its own code and that whoever runs the catalogue chooses what is in it. The catalogue is fetched first, and is not added if it cannot be read (`--no-check` skips that). Each application is still described, with its catalogue's name, and asked about before it is installed. The main catalogue is the one that Dasha Framework vouches for: others are named wherever an application is shown.
- **One at a time.** If a catalogue cannot be fetched, the others are used and the failure is said. Entries are not merged: an application is its catalogue's, and `get-app` of an id that two catalogues have asks which (`--catalogue`).
- **Updates.** Each receipt records the address of the index it came from, and `update-apps` looks there, so an application is only ever updated from where it came from. An address in a receipt that is not in the list is not fetched: its applications are reported as not looked in. An application replaced from another catalogue says so first.
- **Why not `settings.toml`.** That file refuses a setting that it does not know, so a new one would stop an older Dasha Framework from starting.

## Running a catalogue

[dasha-apps](https://github.com/dashasierra/dasha-apps) is the main catalogue, and is made to be copied for a catalogue of your own. It holds one `apps/ID.toml` for each application (the file is named for the id), and these programs, which use Dasha Framework's own code (`dasha.catalogue`, `dasha.net` and `dasha.archive`) so that what passes there is what the desktop reads:

- **`build_index.py`** checks every entry, strictly, and writes `index.json` and a page that lists the applications. Nothing is written if any entry is wrong. With `--online` it also fetches what each entry points at: a GitHub commit is downloaded and unpacked as the desktop would, and the script or module is looked for in it; a file's hash is compared; a PyPI release and each requirement must exist, not be yanked, and allow the entry's `min_python` by their own `requires_python` (3.12 if the entry gives none); and a script must be Python (it is parsed, never run).
- **`check.yml`** runs the tests and the online check on every pull request, and weekly, so an entry whose repository was deleted or whose release was yanked shows as a failing check.
- **`publish.yml`** builds `index.json` when something is merged, and publishes it with GitHub Pages. The address, `https://OWNER.github.io/REPOSITORY/index.json`, is what people give to `dasha add-catalogue`. The main catalogue's is `dasha.catalogue.DEFAULT_URL`.
- **`update-pins.yml`** opens a pull request when an application has a newer release (`update_pins.py` finds it: the newest stable PyPI release, or the newest release of the GitHub repository, pinned to the commit its tag names; `propose.py` opens it). It only ever changes an entry's `version` and its pin, and checks the result as `--online` does. Nobody has read what it proposes, so each pull request is reviewed like any other, and it merges nothing. A release whose tag has moved to a different commit than the one pinned is reported, not proposed.

The catalogue's checks and its publishing install a pinned release of Dasha Framework (`requirements-build.txt`), so they do not change unless the pin is moved. Two checks look ahead of it, so that a change here that breaks the catalogue is found before it is released, not after:

- This repository's **Catalogue** check (`.github/workflows/catalogue.yml`) runs the catalogue's tests and build with the code of every pull request installed, and the Bump and release workflow runs it first, with `--online`, and stops if it fails.
- The catalogue's **Framework master** workflow (`canary.yml`) runs the same tests and build with the latest `master` of Dasha Framework every day. It is not a required check: a failure there means the catalogue and the framework need to be brought together, not that an entry is wrong.

Every change to a catalogue is a pull request that its owner reviews: that review is what makes an application safe to offer, as no program can say whether code is good. The pins make sure that what is installed is what was reviewed.

## Trying a catalogue on your own computer

A catalogue can be served from this computer, to try it before it is published (plain `http` is allowed to `localhost` and `127.0.0.1` for this, and nowhere else). Use a separate home folder, so that your own `~/.dasha` is not touched (on Windows `USERPROFILE` sets it; elsewhere `HOME`). In a clone of the catalogue's repository, with Dasha Framework installed:

```bash
python build_index.py --online
python -m http.server 8765 --bind 127.0.0.1 --directory site
```

and in another window:

```bash
export HOME=/tmp/dasha-try
dasha add-catalogue local http://127.0.0.1:8765/index.json --yes
dasha search-apps --catalogue local
dasha get-app ID --catalogue local
dasha get-app desktop
dasha desktop
```

In the desktop, Config... → Applications → Catalogues... lists the catalogues, and Browse... lists their applications. `dasha remove-catalogue local` takes it out again.

## Browsing from the desktop

**Config... → Applications → Browse...** on Dasha Desktop opens its `BrowseDialog`. It lists the catalogues (each fetched in turn, so one that fails does not hide the rest) with a search box, and describes the application chosen. The State column says **Got it** for an application installed from the catalogue it is in, **Update** when there is a newer version, **In use** when the id was installed from another catalogue (the button then says **Replace**), and **Unusable** for one that cannot run on this computer. The same rules apply as at the command prompt, with these differences, because the desktop owns the screen and keyboard:

- The catalogue is fetched, and an application installed, in a worker thread (`browse.in_background`), which hands its result back with `manager.call_from_thread`. The desktop keeps drawing, and the dialog cannot be closed while an install runs, as a thread cannot be stopped half way. The network functions have their own deadlines, so it ends.
- Everything that an install runs (`python -m venv`, and pip) has its output captured and its input closed (`quiet=True` in `appstore.install_entry`), so that nothing is printed over the screen or reads keys meant for the desktop. If pip fails, the last lines of its output are shown in the dialog, made safe to show.
- Nothing is installed without a question that says where the code comes from. An application that was not installed from a catalogue is replaced only if that is agreed to, as `--force` does.
- The new application is offered in the Applications menu as soon as it is installed.
