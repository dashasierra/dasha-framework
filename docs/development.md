# Contributing to Dasha Framework

This guide is for working on Dasha Framework itself, rather than on an
application built with it (for that, see the [developer guide](guide.md)):
setting up a development environment, running the tests and checks,
building the documentation and following the project's conventions. The sections on
checks and releases describe the GitHub Actions workflows that check pull
requests and publish releases.

## Setup

Fork [the repository](https://github.com/dashasierra/dasha-framework) on
GitHub, clone your fork, and create a virtual environment in the clone:

```bash
python -m venv .venv
```

Activate the environment, then install the package in editable mode along
with the development tools:

```bash
python -m pip install -e ".[dev]"
```

The `dev` extra (autopep8, bandit, black, build, coverage, mypy, pylint, twine
and zizmor)
is for development only. A plain `pip install dasha-framework` installs nothing beyond
the standard library.

## Running tests

The tests use the standard library's `unittest` module, so nothing extra
needs to be installed:

```bash
python -m unittest discover -s tests -v
```

These are Dasha Framework's own tests. The applications in `apps/`, Dasha
Desktop and the examples, have their own tests in `apps/tests/`, which are run from that folder (see
`apps/README.md`), so neither set depends on the other.

`tests/support.py` holds helpers that the tests share:

- `isolated_home(self)`: a test that runs the command line calls this
  first, so that it never reads your own `~/.dasha` (such as a theme
  you chose from the menu) and passes on any machine.
- `assert_lines_shown(self, text, output)`: checks that some text reached
  the screen. A message with line breaks is drawn one line at a time, each
  in its own place, so it never appears in the terminal output as a single
  piece; this helper looks for each line in turn, skipping blank ones.
- `without_styles(output)`: removes the colour changes from terminal
  output, so that text split by a change of style can be checked.

## Test coverage

coverage.py measures how much of Dasha Framework and Dasha Desktop the tests
exercise, including branches. Its settings are in `pyproject.toml`
(`[tool.coverage.*]`). `dasha` is measured by the framework's tests alone, and
Dasha Desktop (`apps/desktop`) by its own, in a run of its own; the tests and
the example applications are not measured. Some tests start real application processes
(`python -m dasha.host`). These are measured too, each writing its own
data file, so combine the files before reporting:

```bash
python -m coverage run -m unittest discover -s tests
```

```bash
python -m coverage run --source=apps/desktop -m unittest discover -s apps/tests -t apps
```

```bash
python -m coverage combine
```

```bash
python -m coverage report
```

The report lists, for each module, the lines and branches that the tests
never reached. For a page per module with those lines highlighted, write the
HTML report and open `htmlcov/index.html`:

```bash
python -m coverage html
```

Part of the terminal code is specific to each platform:
`terminal/_posix.py` runs only on Linux and macOS, and `terminal/_windows.py`
only on Windows, so a run on one platform leaves the other's code
uncovered. The pull request checks therefore combine the data from every
platform before checking the total (see below); `[tool.coverage.paths]`
lets `coverage combine` merge files measured in different checkouts.
Code that only runs in a real terminal, such as reading from the console,
is also left uncovered and needs to be checked by hand. Git ignores the
data files (`.coverage*`) and `htmlcov/`.

## Formatting, linting and type checking

All the tools' settings are in `pyproject.toml`, and the line length is 88
throughout.

To format the code, run autopep8 first and black last, because black has
the final say on layout:

```bash
python -m autopep8 --in-place -r src tests frozen apps docs
```

```bash
python -m black src tests frozen apps docs
```

To lint, run pylint from the project's root. It finds its settings in
`.pylintrc` by itself, and those settings also say what to check (`src`,
`tests` and `frozen`), so no arguments are needed; any files you name on the command
line are checked instead. pylint exits with a non-zero status for any
message at all, even one too minor to lower the score below 10.00/10, so
check the exit status rather than the score:

```bash
python -m pylint
```

The applications in `apps/` are linted and type-checked from there (see
`apps/README.md`).

To type-check, in strict mode, with the paths taken from `pyproject.toml`:

```bash
python -m mypy
```

Code should pass black, pylint and mypy without warnings before it is
committed.

## Security checks

bandit reads the package for risky patterns (a shell built from text,
unpickling, `eval`, temporary files in the open), and zizmor reads the
workflows for the same kind of thing (an action that is not pinned to a
commit, a workflow that trusts a pull request's text). Both report only
what is medium or high severity, since the low ones are the program's own
purpose, such as starting applications as processes:

```bash
python -m bandit -c pyproject.toml -r src apps/desktop -ll
```

```bash
zizmor --min-severity medium --no-progress .github/workflows
```

To pin an action to a commit, write its full hash and the version it is in
a comment: `uses: actions/checkout@<hash> # v7`. Dependabot proposes newer
ones each month (`.github/dependabot.yml`).

## Branches

All work goes into the `development` branch, by pull request: start your
branch from `development` and choose `development` as the pull request's
base (GitHub suggests `master`, so change it). `master` holds what has been
released. Merging `development` into it makes a release, which the
[Bump and release](#bump-and-release) workflow does, so don't open pull
requests into `master`.

## Checks on pull requests

Every pull request into `development` (or `master`) runs nine GitHub Actions
workflows, found in `.github/workflows/`. Each is a separate check, so a failure shows
exactly where the problem is:

- **Format** (black), **Lint** (pylint) and **Type check** (mypy). Lint and
  Type check run on Linux, Windows and macOS, because each platform has
  code that only it runs.
- **Tests** (`tests/`) and **App tests** (`apps/tests/`), on all three
  platforms, with both the oldest and the newest Python that Dasha Framework
  supports. The tests measure coverage as they run, and each run's results
  appear on its summary page. A last job, **coverage (all platforms)**,
  combines what every run measured and fails if the total is under 99%. It
  also fails if any test run failed, so it sums up every test run in one
  check.
- **Catalogue**: installs this code, in place of the release that the
  [catalogue](catalogue.md#running-a-catalogue) pins, and runs the tests and
  the build of the catalogue repository (`dashasierra/dasha-apps`) with it, so
  that a change that breaks how the catalogue is read is found before it is
  merged. The Bump and release workflow runs the same check first, with
  `--online` too, and does not go on if it fails.
- **Docs**: builds the documentation as Read the Docs does, treating every
  warning as an error.
- **Security** (bandit and zizmor): see above.
- **Package**: builds the package as PyPI would receive it, checks it with
  twine, confirms that the wheel contains only `dasha`, then installs it in
  a clean environment and runs it.

A pull request that changes `.github/workflows/`, such as an update to one
of the actions they use, also runs **Dry run** (`dry-run.yml`). It builds
the package with `build.yml` exactly as a release does, downloads it again
as the release workflows do, and installs and runs it, but publishes
nothing. No other check runs those steps before a release does. It can also
be run by hand on any branch: Actions > Dry run > Run workflow.

Format, Lint, Type check, Tests, App tests and Docs only do their work when
the pull request changes a file that they read, or their own workflow.
Otherwise they pass at once. Each one's list of files is the `relevant`
pattern in its workflow (`changes.yml` does the comparing). If a check starts
reading another file, such as a test that opens `README.md`, add it to that
pattern, or a change to the file will pass without being tested.

A check fails when its command exits with a non-zero status. The checks run
the same commands as this guide, so running those yourself first saves a
round trip. A pull request can be merged once every check has passed.

None of these checks needs a secret, so they work in a fork too: with
Actions turned on in your fork, a pull request into your fork's
`development` or `master` runs them, which lets you try a change before offering it. GitHub may hold
the checks on a first-time contributor's pull request into this repository
until a maintainer approves them.

## Releases

Releases are made by the maintainers. A contributor's part is the line in
the "Unreleased" section of `CHANGELOG.md`: it becomes the release notes.

Dasha Framework reaches TestPyPI and PyPI through releases on GitHub, made
from `master`. Two workflows watch for one:

- **Pre-release** (`pre-release.yml`) runs when a release marked as a
  pre-release is published, and uploads the package to TestPyPI.
- **Release** (`release.yml`) runs when a full release is published, or
  when a pre-release is changed into a full release, and uploads the
  package to PyPI.

Both call `build.yml`, which checks that the tagged commit is on `master`,
that the release's tag is `v` followed by `__version__` and that
`CHANGELOG.md` has a dated section for that version, then builds the package and checks it as the Package check does.
The built files are also attached to the GitHub release. Saving a draft
release runs nothing; publishing the draft does. The uploads use PyPI's
trusted publishing, through the `testpypi` and `pypi` environments, so no
API token is kept anywhere. Each upload also carries signed attestations
(provenance) saying which workflow and tag built the files, which PyPI
shows on the project's file list.

### Bump and release

**Bump and release** (`bump-and-release.yml`) merges `development` into
`master` and makes a new release, if anything has reached `development` since
the last one and the changelog's "Unreleased" section has entries. It runs on
the 1st of every month, as a patch release, and can be run by hand for a
patch, minor or major release. It acts as dashabot, the project's GitHub App,
and, starting from `development` (every commit it makes is signed):

1. raises `__version__` (a patch release turns 0.0.1 into 0.0.2);
2. turns the "Unreleased" section of `CHANGELOG.md` into a dated section
   for the new version, with a new, empty "Unreleased" above it, and
   updates the links at the bottom;
3. commits these changes on a `release/vX.Y.Z` branch, then opens a pull
   request from it into `master` and merges it straight away, which brings
   everything on `development` with it;
4. publishes the new version as a GitHub pre-release, with the changelog's
   entries as its notes, so the Pre-release workflow uploads it to
   TestPyPI;
5. brings `development` up to `master`, so that the next changes start from
   the release. It is never forced: it is a fast-forward, or a merge of
   `master` into `development` if more was merged there while the workflow
   ran. If `development` has been deleted, it is made again from `master`.
   Should that merge conflict (a line added to "Unreleased" while the release
   was running, for example), the run fails here, after the release has been
   made: on a branch from `development`, merge `master`, keep the new lines
   under "Unreleased", and open a pull request into `development`.

Once the pre-release has been tried out, a maintainer edits the release on
GitHub, unticks "Set as a pre-release" (and ticks "Set as the latest
release") and updates it. The Release workflow then uploads that same
version to PyPI.

A run with nothing new releases nothing; it passes, and its summary says
why. Unless it is a dry run, it still does step 5. To run the workflow by hand, use Actions > Bump and release > Run
workflow. Its "Dry run" option, ticked by default, shows the commits,
changes and release notes it would release without changing anything.

A scheduled run is always a patch release. A run by hand can choose the
"Bump" (patch, the default, minor or major), and the parts after it go back
to 0:

| Bump  | From  | To    |
| ----- | ----- | ----- |
| patch | 0.1.2 | 0.1.3 |
| minor | 0.1.2 | 0.2.0 |
| major | 0.1.2 | 1.0.0 |

The bump is worked out once, and the changelog, `__version__`, the pull
request, the tag and the release all use the version it gives. The other
workflows (Pre-release, Release, Dry run) take the version from `__version__`
and the release's tag alone, so a minor or major release goes through them
exactly as a patch one does. The same rules apply as for a patch release:
nothing new since the last release, or an empty "Unreleased" section, skips
the release. Run it with "Dry run" ticked first to check the version it would
release.

#### What dashabot needs

dashabot needs the Contents, Pull requests and Workflows permissions (read
and write), and must be allowed to bypass the rulesets of both `master` and
`development`. Without Workflows, GitHub refuses to let it merge a change to
`.github/workflows/`.

### Releasing by hand

A version can also be released without waiting for the 1st, and without the
workflow (to choose the version yourself, for example):

1. In a pull request, set `__version__` in `src/dasha/__init__.py` and
   add a section for the version to `CHANGELOG.md`
   (`## [0.0.1] - 2026-11-14`), with its link at the bottom
   (`[0.0.1]: https://github.com/dashasierra/dasha-framework/releases/tag/v0.0.1`).
   The Tests check that both are there, and a release's build checks
   again, so a version cannot go out without them. Merge it into
   `development` once its checks pass, then merge `development` into `master`
   with a second pull request.
2. On GitHub, draft a new release on `master` with a new tag such as
   `v0.0.1`, using the version's changelog section as its notes. Tick
   "Set as a pre-release" and publish it. The Pre-release workflow uploads
   it to TestPyPI.
3. Install it from TestPyPI in a clean environment and try it out:

   ```bash
   python -m pip install -i https://test.pypi.org/simple/ dasha-framework==0.0.1
   ```

4. Edit the release, untick "Set as a pre-release" and save it. The
   Release workflow uploads the same version to PyPI.

A release that is not marked as a pre-release goes straight to PyPI.

The next Bump and release run that is not a dry run brings `development` up
to `master` again.

PyPI and TestPyPI never accept the same version twice, even after it has
been deleted. If a version needs fixing after it has been uploaded, release
a new version.

### In a fork

The release workflows publish the `dasha-framework` project itself, so they
only work in this repository: PyPI trusts only this repository, and a fork
does not have dashabot's credentials. GitHub leaves scheduled workflows
such as Bump and release turned off in a fork, so leave it off, and don't
publish GitHub releases in your fork: Pre-release and Release would run
and fail. Dry run needs no secrets, and works in a fork as it does here.

## Building dasha with PyInstaller

PyInstaller is not in the `dev` extra, so install it on its own to make a
build; the releases publish only the Python package. A PyInstaller build of
dasha (`pyinstaller dasha.spec`) is a single program with
no Python interpreter alongside it: its `sys.executable` is dasha itself. The
desktop starts each application as `sys.executable -P -m dasha.host
TARGET`, so the build needs an entry point that understands that command,
and the spec needs four settings in its `Analysis`:

```python
a = Analysis(
    # Runs dasha, and the applications it starts.
    ['frozen/dasha_entry.py'],
    # Where dasha is: the entry script is not beside it.
    pathex=['src'],
    # Imported by name, or only by applications installed afterwards, such as
    # Dasha Desktop, so the analysis cannot see them.
    hiddenimports=[*collect_submodules('dasha'), 'ast'],
    # Its source files too, so the desktop can lend dasha to an
    # application in a virtual environment of its own.
    module_collection_mode={'dasha': 'pyz+py'},
    ...
)
```

`frozen/dasha_entry.py` treats `-m dasha.host ...` as Python would, and
anything else as the dasha command line. It also accepts `-P`, which
the desktop gives first so that a real Python does not import modules from
the folder it runs in; a build never does that anyway, so the option is
passed over. Dasha Desktop is not built in: `dasha get-app desktop` installs
it, and it runs inside the built program.
`tests/test_frozen.py` checks the entry point against the very command the
desktop builds (`AppHost.start`), so the two cannot drift apart unnoticed.
Nothing in the package changes for the build, and the script is kept out of
`src/`, so installing Dasha Framework does not install it. In a build, an application without a virtual
environment runs on the built program itself, so a script started with
Run... can import only what the build contains: the standard library
modules that Dasha Framework uses, and Dasha Framework. For anything more, give the
application a virtual environment.

A build has no Python of its own to create virtual environments with, so
`install-app --create-venv` uses one found on `PATH` (`python3`, `python`
or the `py` launcher), or the one given with `--python`. It must be Python
3.12 or newer, which the lent copy of Dasha Framework requires. That copy is
named after the contents of its files, so a one-file build, which unpacks
itself afresh each time it starts, can still reuse it.

## Building the documentation

The documentation is built with Sphinx and published on Read the Docs
(`.readthedocs.yaml`). The guides in `docs/` are written in Markdown and read
by MyST. The API reference is generated from the docstrings and type hints,
with a page for each module (`docs/api.rst`; the pages are written into
`docs/api/` at build time). The colour and shortcut tables are generated
from `dasha.theme` and `dasha.shortcuts`
(`docs/_ext/dasha_tables.py`).

Docstrings are kept short, and the guides do the explaining. Each docstring
says in a few words what a module, class, function or method is or does,
then gives a `:param name:` line for each argument, also in a few words.
Leave out examples, keys, edge cases and the reasons behind a design: they
belong in the guides (`docs/*.md`), the tutorial, or the desktop's help
pages, where they can be as long as they need to be. A class documents its
constructor's arguments in the class docstring, since that is what the API
reference shows. A property, or a constant or attribute, says only what it
is, and a constant's or attribute's docstring is a string placed just after
it. For example:

```python
def press_with_key(self, key: str, held: bool = True) -> None:
    """Handle Enter or Space.

    :param key: The key pressed.
    :param held: Whether the button has the focus.
    """
```

Docstrings are written in reST (``` ``literal`` ```). The type of each
argument comes from its type hint, so it is not repeated in the docstring:
the API reference adds it to every argument that has a `:param:` line
(`autodoc_typehints_description_target` in `docs/conf.py`). A constant whose
value is worked out from the user's home folder keeps `:meta hide-value:`,
so that its value is not shown. The same style applies to the tests, the
example applications in `apps/` and the documentation's own scripts, though
the example applications are not part of the API reference.

Notepad's docstrings appear in the tutorial's steps, and
`docs/tutorial/make_steps.py` finds some of them by their exact text to take
them out of the earlier steps. After changing a docstring in
`apps/notepad.py`, run `make_steps.py`; if it stops, update the edit it
names.

The `docs` extra contains what the build needs (Sphinx, MyST and the Furo
theme):

```bash
python -m pip install -e ".[docs]"
```

```bash
python -m sphinx -W --keep-going -b html docs docs/_build/html
```

The tutorial's programs and pictures are generated from code too.
`docs/tutorial/make_steps.py` writes steps 4 to 9 from the finished Notepad
(`apps/notepad.py`, which is the last step). `docs/tutorial/make_screens.py`
draws the screens that the tutorial shows, as colour PNG pictures, by
running the steps. Drawing them needs Pillow (in the `docs` extra) and the
DejaVu Sans Mono font, which it looks for wherever the system keeps fonts
(`--font` and `--bold-font` name others). After changing Notepad or a step,
run both from the repository's root:

```bash
python docs/tutorial/make_steps.py
```

```bash
python docs/tutorial/make_screens.py
```

`tests/test_tutorial.py` fails while either output is out of date. Each
picture also contains what it shows as text, so the test needs neither
Pillow nor the font. If Notepad changes in a way that `make_steps.py` cannot
follow, it stops and names the step that needs updating by hand.

`-W` turns every warning into an error, as Read the Docs does, so a
docstring that is not valid reST is caught. Open
`docs/_build/html/index.html` to read the result.

## The catalogue repository

The main catalogue is a separate repository, [dasha-apps](https://github.com/dashasierra/dasha-apps), which uses `dasha.catalogue`, `dasha.net` and `dasha.archive` from the Dasha Framework that it pins in `requirements-build.txt`. So a change to the format of an entry or an index is also a change to what the catalogue's checks accept:

- A new setting that older desktops can ignore may be added to the entry's format. The desktop's `parse_entry` ignores settings it does not know, and only the authors' strict check (`strict=True`) refuses them, which is why the catalogue's build needs the newer release.
- A change that an older desktop cannot read needs a new `catalogue.SCHEMA`. An older desktop refuses a newer index with a message that says to update Dasha Framework.
- `catalogue.DEFAULT_URL` is where the main catalogue is published. Desktops that are already installed keep using the address they were released with.
- Try a catalogue on your own computer, without publishing it, as described in [the catalogue](catalogue.md#trying-a-catalogue-on-your-own-computer).

## Conventions

- **No third-party runtime dependencies.** `dependencies` in
  `pyproject.toml` stays empty. If something seems to need a library, build
  it on `ctypes` or another part of the standard library instead.
- **src layout.** The code lives under `src/dasha/`, and the tests
  import the installed package rather than the working tree.
- **Type hints** everywhere. mypy runs in strict mode, and the package
  ships a `py.typed` marker.
- **The framework's version** is defined in one place only: `__version__` in
  `src/dasha/__init__.py`. Dasha Desktop has its own, in
  `apps/desktop/dasha_desktop/__init__.py`, which is raised by hand when the
  desktop changes; releasing the framework leaves it alone.
- **The applications stay out of the package.** Dasha Desktop and the
  examples live in `apps/` at the repository root rather than under `src/`,
  so that the wheel contains only the framework. Dasha Framework's code and
  tests never import them.
- **Examples pass arguments by name.** In `apps/`, in the tutorial, and in
  every example in the documentation (the README and these pages), every
  call into Dasha Framework, and to the example's own functions and
  methods, names its arguments
  (`Label(text="Name:", row=2, column=1)`, not `Label("Name:", 2, 1)`),
  because the examples are how newcomers learn what each argument is.
  Calls to built-in and standard library functions (`len`, `os.path.join`)
  are left as they are, since many of them accept nothing else, as are
  arguments that can only be given by position (`CLIPBOARD.get(*types)`).
  Callbacks that an application calls with an argument also take it by a
  fixed name: for example, Notepad's menu actions are `WindowAction`s,
  called as `act(window=...)`, and Terminal's are `ViewAction`s, called as
  `act(view=...)`. Signatures written out in the text, such as
  `confirm(title, message)`, name the parameters and are not examples.
- **Nothing reaches the terminal unfiltered.** The screen is drawn on a
  `Canvas`, whose `render` method shows control characters as pictures. A
  message printed directly on the terminal uses `dasha.printing.say`
  rather than `print`, because it may contain text from outside, such as an
  application's name, a file name or the last line of a log.
  `tests/test_escape_injection.py` checks both.
- **Code page 437 glyphs** for anything drawn on screen (frames, arrows,
  shading), so that every terminal font can show them. The source writes
  them as escapes (`"\N{FULL BLOCK}"`), not as the characters themselves.
- **British spelling**, such as "colour", "centre" and "grey", everywhere,
  with "-ise" rather than "-ize": in text shown on screen (Maximise, "not
  recognised"), in the documentation, and in names in the code (`maximise`,
  `normalise_key`).
- Files are UTF-8 with LF line endings (see `.editorconfig` and
  `.gitattributes`).
