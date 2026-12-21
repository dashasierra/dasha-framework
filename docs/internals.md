# How it works

This page describes how Dasha Framework works underneath: the terminal on
each platform, how applications in processes of their own talk to the
desktop, and how terminal input is decoded. You do not need any of it to
write an application, which the [developer guide](guide.md) covers. It is
here for the curious, for tracking down a problem with a particular
terminal, and for anyone working on Dasha Framework itself (see
[Contributing to Dasha Framework](development.md)).

## Design constraints

- **Standard library only.** No runtime dependencies. Platform-specific
  terminal access goes through `ctypes` (Windows console API) and the POSIX
  modules (`termios`, `tty`, `fcntl`, `signal`, `select`).
- **Local and remote.** Dasha Framework must work correctly both in a local
  terminal and in a terminal connected over SSH, where only the stream of
  bytes (VT/ANSI escape sequences) is available.

## Terminal layer (`dasha.terminal`)

`Terminal` is a context manager that runs a full-screen session:

1. The platform backend prepares the console (`enable`).
2. Dasha Framework switches to the **alternate screen** (`ESC[?1049h`) and hides
   the cursor, so that the screen the user started from is preserved.
3. It hides the terminal's scroll bar where it can (see
   [Scroll bars](#scroll-bars) below).
4. It turns on bracketed paste (`ESC[?2004h`; see
   [Pasting through the terminal](#pasting-through-the-terminal) below).
5. It turns on mouse reporting (`ESC[?1000h`, `ESC[?1002h`, `ESC[?1003h`,
   `ESC[?1006h`; see [Mouse](#mouse) below). Pass `Terminal(mouse=False)` to
   leave it off.
6. On exit, even after an exception, it turns mouse reporting and bracketed
   paste off (`ESC[?2004l`), shows the cursor, leaves the alternate screen
   (`ESC[?1049l`), restores the scroll bar and restores the original console
   modes.

`Terminal.suspended()` does step 6 and then, once it is let go, steps 1 to 5
again, onto a cleared alternate screen. The desktop uses it for the command
prompt.

### The command prompt (`dasha.shell`)

Prompt in the system menu, or Alt+F12 (the `command_prompt`
shortcut), lets the user run commands without shutting Dasha Framework down.
`PresentationManager.command_prompt` does the following:

1. It gives the terminal back (`Terminal.suspended`), so the user's own
   screen returns. Dasha Framework does not need to save that screen: leaving the
   alternate screen brings it back, and on the classic Windows console
   `ScrollBarHider` already saves and restores the buffer.
2. It runs the user's shell there in the foreground (`shell.run_shell`).
   The shell is `%COMSPEC%` (or `cmd.exe`) on Windows, and `$SHELL` (or
   `/bin/sh`) elsewhere.
3. When the user types `exit`, it takes the terminal again and draws every
   cell afresh.

Applications carry on in their own processes the whole time, and their
messages wait in the inbox.

**Redrawing everything.** Dasha Framework never relies on the terminal to have kept
its screen. A program run at the prompt (vim, less or top, say) may use the
alternate screen too, and draw over it. The desktop already holds everything
it draws:
- its own windows;
- each hosted application's last painted rows, which its `RemoteWindow`
  keeps;
- the last frame drawn, `_on_screen`.

So afterwards it forgets that frame. The next frame is then written cell by
cell onto the cleared screen, at the terminal's size at that moment, in case
it was resized meanwhile. It also forgets where the mouse was, so the shown
mouse is not drawn where it used to be. Nothing is written to disk.

**Signals.** Keys such as Ctrl+C, Ctrl+\ and Ctrl+Z typed at the shell are
signals sent to the whole foreground process group, which includes the
desktop. On Windows, Ctrl+C and Ctrl+Break go to every process attached to
the console. While the shell runs, the desktop catches SIGINT, SIGQUIT,
SIGTSTP and SIGBREAK, whichever exist, and does nothing with them.

They are caught rather than ignored (`SIG_IGN`) because a child inherits an
ignored signal across `exec`. Ctrl+C would then be dead in the shell and in
everything it runs. A caught signal goes back to its default in a child.

**Job control.** A shell with job control, such as bash, makes its own
process group the terminal's foreground group. When it exits, it hands the
terminal back. If it did not, the desktop takes the terminal back itself
(`os.tcsetpgrp`, with SIGTTOU ignored meanwhile). Otherwise the desktop would
be stopped as soon as it set the terminal up again.

**Not inside itself.** The shell's environment has `DASHA_SUSPENDED` set,
and `dasha desktop` refuses to start a desktop where it is. It says that one is
already running and that typing `exit` returns to it. The key test, and
applications run on their own, still start.

`GuardedTerminal` turns a failure to give the terminal back or take it again
into `TerminalFailed`. A failure in between, such as a shell that cannot be
started, is not the terminal's, so the user is told in a dialog instead.

### Pseudo-terminals (`dasha.pseudoterminal`) and the VT emulator (`dasha.vt`)

The command prompt hands the whole screen over. To run a program inside a
window instead, it runs in a pseudo-terminal, so that it sees a terminal of
its own (with prompts, line editing, colours and Ctrl+C), and what it writes
is read back and interpreted.

- **`dasha.pseudoterminal`.** `open_pty()` gives a `PseudoTerminal` for
  the system it runs on. On Linux and macOS (`_posix.py`) it is
  `os.forkpty`, with the child execing the program at once, `TERM` set to
  `xterm-256color` and the size set with `termios.tcsetwinsize`. On
  Windows (`_windows.py`) it is a pseudoconsole (ConPTY, Windows 10
  version 1809 or later), through ctypes: `CreatePseudoConsole`, then
  `CreateProcessW` with the `PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE`
  attribute. The child is started with `STARTF_USESTDHANDLES` and no
  handles. Without that, a child of a process whose own standard handles
  are redirected, as a hosted application's are, writes to those rather
  than to the pseudoconsole. The common part (`base.py`) reads the
  program's output on one thread (`on_output`) and writes its input on
  another, so that writing never holds up the desktop. When the program
  ends, `on_exit` follows its last output. On Windows a waiting thread
  closes the pseudoconsole once the program ends, which is what ends its
  output.
- **`dasha.vt`.** A `Screen` is fed what the program writes, as text or
  as UTF-8 in any pieces, and keeps what an xterm would show: a grid of
  cells, each a character and a `Style` (16, 256 and 24-bit colours), the
  cursor, scroll regions, wrapping, the alternate screen, the scrollback,
  the title, and the DEC modes for the cursor, application cursor keys and
  bracketed paste. Anything else is read and dropped, never shown. A wide
  character takes two cells and is drawn as `?`, as everywhere else.
  `encode_key` goes the other way, from a key name to the bytes a terminal
  sends for it, and `encode_mouse` from a `MouseEvent` to a mouse report, in
  the SGR form (mode 1006) or the original one, for the modes the program
  turned on (1000, 1002, 1003).

### Scroll bars

A terminal's scroll bar belongs to the terminal program, not to Dasha Framework,
so whether Dasha Framework can hide it depends on the terminal:

- **Classic Windows console** (cmd.exe or PowerShell in conhost). Scroll
  bars appear when the screen buffer is larger than the window, and the
  normal buffer is usually much taller (often 9,001 lines). The alternate
  screen alone does not remove them: the window keeps showing the normal
  buffer's scroll bar. So the Windows backend (`_winbuffer.ScrollBarHider`)
  shrinks the screen buffer to exactly the window's size
  (`SetConsoleScreenBufferSize`), and puts the original size back on exit.
  A buffer can never be smaller than its window, so if the window has grown
  meanwhile (and is still maximised), the buffer is put back at least as
  large as the window.

  The console grows that buffer when the window grows (maximising it, or
  going full screen with Alt+Enter), but does not shrink it when the window
  is restored. The larger buffer then needs scroll bars, which take lines
  and columns from the window, and the alternate screen is left at the
  larger size, scrolled to its bottom. While the alternate screen shows,
  the console API acts on it rather than on the normal buffer, and
  shrinking it does not help: the console goes on drawing as though it
  were still scrolled, so every line lands in the wrong place. So when a
  resize leaves the screen larger than its window, `Terminal` leaves the
  alternate screen, has the backend shrink the normal buffer to the window
  again, and enters the alternate screen afresh, which the console makes
  the window's size. That clears the screen, so the desktop draws every
  cell again (`Terminal.take_cleared()`).

  Shrinking the buffer on its own would destroy the user's history. In a
  test with lines 1–80 in a 300-line buffer, shrinking it and growing it
  again kept only the 29 lines that were on screen, moved to the top, and
  lost lines 1–51 for good. So before shrinking the buffer, Dasha Framework
  copies the rows in use, with their characters and colours
  (`ReadConsoleOutputW`, in chunks), along with the cursor and scroll
  position. On exit it writes them all back (`WriteConsoleOutputW`). After
  a Dasha Framework session, the buffer size, scroll position, cursor, text and
  colours were all exactly as before.

  If the buffer already fits the window, nothing is changed. That is always
  so in Windows Terminal and in SSH sessions into Windows, which give
  programs a buffer the size of the window. Hiding the scroll bars is
  purely cosmetic, so if any step fails, Dasha Framework carries on with them
  showing.
- **xterm, rxvt and urxvt.** Dasha Framework saves the scroll bar setting
  (`ESC[?30s`), hides the bar (`ESC[?30l`) and on exit restores what was
  there (`ESC[?30r`). A terminal that had no scroll bar does not gain one.
  Terminals without this mode, including the classic Windows console,
  ignore all three sequences without printing any stray characters.
- **Windows Terminal, GNOME Terminal, Konsole, macOS Terminal, iTerm2.** The
  scroll bar is a user preference that programs cannot change. The
  alternate screen has no scrollback, though, so there is nothing to
  scroll, and macOS's overlay scroll bars hide themselves.
- **Over SSH**, the scroll bar belongs to the user's local terminal, and
  the same rules apply.

All drawing is done with ANSI/VT escape sequences
(`dasha.terminal.ansi`), which work the same way locally and over SSH.
Only the setup differs between platforms:

| Backend | Module | Setup |
| --- | --- | --- |
| Windows | `_windows.py` | `ctypes` calls to `kernel32` `GetConsoleMode`/`SetConsoleMode`: turns on `ENABLE_VIRTUAL_TERMINAL_PROCESSING` for output (the console ignores ANSI codes without it) and `DISABLE_NEWLINE_AUTO_RETURN` (so writing the bottom-right cell does not scroll the screen). For input it turns off line input, echo, Ctrl+C processing and QuickEdit (which would otherwise use the mouse to select text), and turns on `ENABLE_VIRTUAL_TERMINAL_INPUT` so keys arrive as the same escape sequences as on POSIX. It also turns on `ENABLE_WINDOW_INPUT`, so resizes arrive as input records. Input is read with `ReadConsoleInputW`, with `WaitForSingleObject` for timeouts. |
| POSIX | `_posix.py` | `termios`/`tty` raw mode. Input is read straight from the stdin file descriptor, with `select` for timeouts. A `SIGWINCH` handler writes to a pipe that `select` also watches, so a resize wakes the wait. |

The backend is chosen using `sys.platform`, and each module asserts its
platform at the top, so mypy checks each one only for its own platform. To
type-check the other platform's code, run, for example,
`python -m mypy --platform linux`.

If the terminal reports a size of 0x0, as some serial lines and SSH setups
do, `Terminal.size()` falls back to 80x24.

### Resizing

`Terminal.read` returns as soon as the terminal is resized, even if there
is no input, so the screen is redrawn at the new size straight away:

- **POSIX:** the `SIGWINCH` signal ends the wait.
- **Windows:** the console's resize record ends the wait.

### Waking the loop from another thread

`manager.call_from_thread(callback)` queues the callback and wakes the loop
(`manager.wake`). On a desktop of its own, `Terminal.wake` cuts short the
wait for input, through the self-pipe that resizes use on POSIX, and an
event waited on with the console's input on Windows. In an application
hosted by the desktop, a byte down a pipe of its own ends the wait for the
desktop's next message. The loop then calls the queued callbacks, in order,
before drawing. A wake that lands while the rest of an escape sequence is
awaited does not cut that wait short (`read_events`), so a key's sequence is
never split.

## Applications in processes of their own

On a desktop (`dasha desktop`), every application runs in **its own
process**, so an application that crashes, hangs or needs different
libraries cannot bring down the others, or the desktop. The application
code is the same either way: `Application.run()` runs on the desktop that
started the process, or on its own if nothing did.

```
desktop process (dasha)                      application process
---------------------------                 -------------------
terminal, desktop, Z-order                  Application, its windows, dialogs
frames, moving, resizing, minimising        and widgets, and their callbacks
menu bar, status bar, clipboard             draws each window's inside
AppServer, an AppHost per application  <->  ClientManager
              JSON messages over multiprocessing.connection
```

- **Starting.** When `manager.use_processes` is set, as the desktop sets
  it, `manager.start(cls)` (used by the Applications menu and by
  `dasha notepad`) runs `python -P -m dasha.host MODULE:CLASS` with
  the same interpreter. `-P` keeps the desktop's working folder off the
  application's import path, where `-m` would otherwise put it first, so a
  `json.py` planted there is not imported in place of the real one. This
  means that a module an application is started from must be installed or
  on `PYTHONPATH`, while a script is found wherever it is, with its own
  folder on the path. `manager.launch` still runs an application in the
  current process, as a standalone application and the tests do.

  The desktop listens on a named pipe (on Windows) or a Unix socket, through
  `multiprocessing.connection`. The child process learns the address from
  `DASHA_ADDRESS`, and receives the key to connect with, and a launch
  token, on its standard input. It sends `hello` with the range of protocol
  versions it speaks, and the desktop replies with the version they agree
  on, the screen size, the colours and the shortcuts. Each
  connection proves that it knows the key in a thread of its own, within
  `AppServer.handshake_timeout` (10 seconds), so a connection that stalls
  holds up no other. The `hello` also gives the application's name, but
  this is used only in place of a name the desktop guessed (Run... names an
  application after its script or class). An installed or built-in
  application's name is decided by the desktop, so no application can
  impersonate another, and none may call itself what the desktop calls itself.
- **Loading.** An application has connected well before it has anything to
  show, since its `start` runs after the `welcome`. It becomes the active
  application only when it sends its first message that shows or does
  something (`AppHost.loaded`), which is its menus: its first flush always
  sends them, even with none, ahead of any window. (A `pong`, an `answer` or a
  `bye` does not count, and a ping left waiting by a slow `start` is answered
  first.) Until then (`AppHost.is_loading`), it is not in
  `manager.applications`, so the menu bar, the status bar and the system menu
  all stay as they were, and work, and then all change together. No frame
  shows a Window menu with nothing of the application's. On a desktop with no
  system menu the bar has nothing to show until then, so `compose` paints its
  row in the desktop's pattern (`Desktop.paint_row`).

  An application that ends while loading leaves the bar as it was, and is
  reported as usual. One that connects and then shows nothing for
  `AppServer.load_timeout` (30 seconds) may only be slow, so the user is asked
  whether to end it or to wait, and asked again after each wait. The exit key
  still works throughout, and a loading application is not asked whether it may
  close: it has no work to lose, and may be too busy to answer.
  `AppServer.stop_all` ends it with the others. With `dasha a b`, the
  desktop stays while `b` is loading, even if `a` has ended.
- **Messages** (`dasha.protocol`) are JSON objects with a `type`, never
  pickles, so the two ends do not need to run the same version of Python.
  The application sends each window's frame settings (its title, position
  and buttons, any colours of its own, and whether it is a dialog, is
  waiting, or is a drop-down list), its menus as data, its status text and
  key hints, its footer, and the rows of its interior that have changed, as
  runs of text in one style.
  The desktop sends keys, mouse events, pastes, menu choices, moves and
  resizes, scrolling from the frame's scroll bars, which window is active,
  requests to close, and the screen size.
- **On the desktop**, each application window is a `RemoteWindow`
  (`dasha.remote`). To the manager it is an ordinary window, whose
  interior is drawn from what the application sent. The desktop keeps its
  own keys (`exit`, `next_window`, `close_window` and the other window keys)
  and passes every other key on. An application's menu item cannot use any
  of those keys, or `open_menu`, as its shortcut, because the desktop
  removes it, so no application can stop the user from switching away,
  closing it, or opening the menus.
- **In the application**, `ClientManager` (`dasha.client`) stands in for
  the presentation manager, with the same methods: `execute` waits for a
  dialog's answer, and `pick` drops down a list. The application's menus are
  sent to the desktop as data (including whether each item can be chosen,
  which is sent again whenever it changes), and a choice comes back as the
  item's position in them. The Window menu belongs to the desktop, which
  acts on its windows directly. Application and widget code cannot tell the
  difference.
- **Dialogs block only their own application.** While a dialog is waiting
  for an answer, input to the application's other windows brings the dialog
  forward instead, and typing sent to those windows before the desktop knew
  about the dialog goes to the dialog. Every other application carries on.
  A dialog belongs to no application as a window, but it has an `owner`:
  when the dialog is in front, it makes its owner the active application,
  so that the status bar and menu bar name it.
- **Dialogs wait their turn.** A dialog that arrives while another
  application's dialog (or one of the desktop's own, such as Shutdown) is in
  front and waiting for an answer does not take the keyboard. Instead it
  waits just behind (`manager.must_wait`, `add_waiting`), with the status
  bar saying so (`Notepad │ Worker waiting`), and comes forward once the
  other dialog has been answered. A second dialog from the same application
  (Save as, followed by "Replace it?") opens on top as usual, and clicking a
  waiting dialog brings it forward.
- **Only the active application comes to the front.** The active
  application is the one the user chose most recently. A window opened by
  any other application goes just behind the front window
  (`manager.add_behind`), so that it cannot capture what the user is
  typing. A dialog opened in this way is listed as waiting on the status
  bar, and switching to its application brings it forward. The same applies
  to an application's requests: coming to the front, moving or resizing
  from the keyboard, switching windows and quitting the desktop are allowed
  only for the active application (`AppHost.can_take_front`), or for one
  that the desktop has asked whether it may close, so that it can ask about
  unsaved work.
- **The clipboard is shared, with care.** Text cut or copied in the active
  application goes to the desktop's clipboard. An application receives the
  clipboard, ready to paste, once one of its windows is active, and never
  while it is in the background. An application in the background cannot
  change the clipboard.
- **Shutting down.** Exit sends `may_close` to every application, and each
  one calls its own `can_close()` (Notepad offers to save). Any application
  that answers no stops the shutdown. An application that does not answer
  within `AppServer.close_timeout` (10 seconds), without asking the user
  anything itself, is treated as not responding, and the user is asked
  whether to end it, wait, or stop shutting down. When the desktop ends, it
  tells every application to `quit`, waits up to two seconds, and then ends
  any that are still running.
- **Crashes.** Each application's standard error goes to its own log in
  `~/.dasha/logs/` (`dasha.logs`), never to the terminal. A log that
  an application wrote nothing to is deleted once the application has
  ended, and only the newest `logs.LOG_KEEP` (50) logs are kept. If an
  application's connection drops without a goodbye (or it ends before it
  connects), its windows are removed, and the desktop reports "Notepad
  stopped unexpectedly." together with the last line of its log, clearly
  labelled and read from the end of the log only.
- **What an application cannot do.** Everything an application sends is
  checked before the desktop keeps it, and an application that sends
  something the desktop cannot use is ended, without affecting the others.
  A message can be at most `MAX_MESSAGE` (16 MiB). Sizes and positions are
  kept within reach (`protocol.bounded`), colours must be valid
  (`protocol.decode_colour`), and titles, status lines and hints are kept
  to one line of at most 1,000 characters (`dasha.remote.one_line`).
  An application can have at most 100 windows and 2,000 menu items, with
  submenus at most 16 levels deep. Characters that would not take up exactly
  one cell on the screen (wide or zero-width characters, or characters that
  cannot be written at all) are drawn as `?` (`canvas.shown`), so nothing an
  application draws can reach outside its window. The desktop handles at
  most `AppServer.max_messages` messages at a time, so a flood of messages
  cannot stop it drawing the screen or reading the keyboard. It also never
  waits for an application to read: everything sent to an application goes
  through an outbox, which is sent from a thread of its own.
- **Memory for waiting messages.** Messages an application has sent wait
  in the desktop's inbox (`AppServer.inbox`, `dasha.inbox.Inbox`) until
  the desktop handles them, kept as the bytes that were sent and decoded
  only then, so that what is counted is what is held. At most
  `Inbox.max_bytes_per_application` (64 MiB) may wait for one application:
  beyond that, the thread reading its connection waits for the desktop to
  catch up, the connection's pipe fills, and the application's own sends
  wait, so an application sending in a tight loop is slowed to the
  desktop's pace instead of using up its memory. At most `Inbox.max_bytes`
  (256 MiB) may wait in all; beyond that, every application with something
  already waiting waits, while one with nothing waiting can still send a
  message, so one application's flood never holds up the others. A single
  message larger than the cap is still taken when nothing else of its
  application is waiting. `Inbox.waiting_bytes()` gives the count, for one
  connection or in all.
- **Waiting for messages.** While applications are running, the desktop
  checks for their messages at least every `AppServer.poll_interval`
  (20 ms), because their messages cannot interrupt its wait for terminal
  input. An application process waits on its connection, waking up for its
  widgets' timers.

In messages, a style is `[foreground, background, bold, reverse,
underline]`, with each colour a number, `"#rrggbb"` for an `Rgb`, or `null`
for the terminal's own.

### Window frames across processes

In an application in its own process, the desktop draws each window's
frame, so the window sends it any of its colours that differ from the
theme's (`protocol.WINDOW_STYLES`), and any of its other frame attributes
that do (`protocol.WINDOW_FRAME`: the three borders, the shadow, the resize
grip and title bar buttons, and `scroll_step`). A border is six single
characters, a grip or button up to `MAX_SYMBOLS` (8), and a shadow at most
`MAX_SHADOW` (8) wide and high; the desktop leaves out anything that cannot
be printed.

## Hangs, crashes and shutting down (`dasha.processes`)

The desktop never waits for an application, and an application never
outlives its desktop.

- **Never blocked.** Messages to an application are placed in its outbox,
  which a thread of its own sends, so an application that has stopped
  reading blocks only that thread. Messages from applications arrive on
  reader threads.
- **Not responding.** An application that has been silent for
  `AppServer.ping_interval` (1 second) is sent a `ping`, which its
  `ClientManager` answers with a `pong` whatever it is doing, even while it
  shows a dialog; any message counts as an answer. An application that
  leaves a ping unanswered for `hang_timeout` (5 seconds) is not
  responding. Its windows' titles then say "(Not responding)" and their
  interiors stay as they were, but they can still be moved, resized,
  minimised and stacked. The mark disappears as soon as the application
  answers again. An application that is waiting for the user (with a "Save
  changes?" dialog, for example) counts as responding.
- **End now.** Closing a window of an application that is not responding
  (with its `[■]` button, Alt+F4 or the Window menu) cannot ask the
  application, so the desktop asks the user instead: **End now** ends the
  application (and anything it started), and **Wait** gives it more time.
- **Shutting down** sends `may_close` to every application that has
  finished loading, and waits for their answers, however long the user
  takes over them. If one is not
  responding, the desktop asks whether to **End now**, **Wait** (asking
  again after another `hang_timeout`), or **Cancel** the shutdown.
- **Process trees.** Each application is started as a `ProcessTree`. On
  Windows, it starts suspended, joins a job object of its own (set to end
  everything in it when the job is closed), and only then runs, so nothing
  it starts can escape. There, a virtual environment's `python.exe` is a
  launcher that starts the real Python as its child, and ending the job
  ends both. On other platforms, each application leads a process group of
  its own. Ending an application ends its whole tree, and waits until
  nothing in it is still running.
- **When the desktop dies.** `run` ends its applications however it is
  left: normally, through an exception, or through SIGTERM or SIGHUP (when
  the terminal closes), which end it as Exit would, without asking, and
  restore the terminal. If the desktop is killed outright, Windows closes
  its jobs, which ends their applications. On other platforms, each
  application watches its desktop (`watch_parent`, given the desktop's
  process id in `DASHA_DESKTOP_PID`) and ends itself, hung or not, once
  that process has gone. It watches the desktop's own process rather than
  its parent, because in a one-file build of dasha there is a launcher
  process between them.
- **Starting.** An application that has not connected within
  `start_timeout` (30 seconds) is ended and reported. One that has connected
  but shows nothing is asked about instead (see "Loading" above).
- **Protocol version.** `PROTOCOL_VERSION` is 3. Version 1 was the first
  release. Version 3 changes how an application asks for a theme from a
  file (`set_theme`): it reads the file itself, and sends its contents
  (`{"type": "theme", "colours": {...}}`, as the file holds them), so the
  desktop never opens a file that an application names. Such a theme is
  not remembered. A theme asked for by name still sends `"name"`, which
  must be a plain name (built in, or in the themes folder: no `/`, `\`,
  `:` or `.json`); a version 3 application that sends a path is ended. An
  application of version 1 or 2 still sends the path, as `"name"`: the
  desktop reads it only if it is a whole path on this computer (not
  `\\server\share`, `\\?\` or `\\.\` on Windows) to an ordinary file of at
  most `theme.MAX_THEME_SIZE`, and remembers it, as before. A version 3
  application talking to a desktop of version 1 or 2 sends the path too.
  Version 2 sends the colour roles added since (`theme.NEWER_ROLES`,
  such as `tabs.disabled`) in a theme, which version 1 would refuse. Its
  `window` message also gives the window's `min_width` and `min_height`
  (`"min_size"`), which the desktop keeps to when resizing it; its other
  frame attributes that differ from the theme's (`"frame"`, see
  [Window frames across processes](#window-frames-across-processes)); and whether it is a dialog that
  `takes_every_key` (`"every_key"`). A menu says whether it has an
  `on_open` (`"on_open"`): as one opens, the desktop sends `menu_open` with
  its path (the menu's index, then the item indexes down to it), the
  application calls `on_open`, and the menus it sends next replace the
  desktop's in place, so an open menu stays open showing its new items. The
  desktop reads each of these only if it is there, so an application of
  version 1 still works: its windows have the default 12 by 3 minimum and
  the theme's frame, and its menus have no `on_open`. It is
  increased whenever a message changes in a way the other end
  would notice. `MINIMUM_VERSION` is the oldest version still understood,
  and is raised only when support for an old version is dropped. An
  application's `hello` gives the range it speaks (`"versions": [oldest,
  newest]`), and the desktop chooses the highest version both ends speak
  (`agree_version`), names it in `welcome`, and refuses only an application
  with which it has none in common. Each end keeps the agreed version
  (`AppHost.version`, `ClientManager.version`), so that a later release can
  speak to an older one: it adds what the older version leaves out of a
  message, and leaves out what the older version would not understand.

Window contents still travel through the connection rather than through
shared memory: only changed rows are sent, and drawing has kept up well
without it.

## Help (`dasha.help`)

Help runs in the application's own process, as its other windows do, so the
protocol hardly comes into it. F1 reaches a hosted application as any key
does (it is not in `DESKTOP_KEYS`, so a widget that uses it comes first, such
as a terminal), and the window's cyan frame crosses the connection as any
window's own colours do (`colours_of`). The application reads its own files,
and the desktop only ever sees rows of text.

The one addition is the `help` message, which the desktop sends to the active
application when it has no window to send the key to. An application that
does not know it ignores it, as it does any message it does not know, so
`PROTOCOL_VERSION` did not change.

Help pages are laid out by `dasha.markdown`. `parse` turns Markdown into
blocks, and `lay_out` wraps them to a width, as a `Document` of lines, each of them pieces of text of one kind (`BOLD`, `LINK`
and so on). `HelpView` chooses a style for each kind, so a change of theme
needs no new layout, and it lays the page out again only when the width
changes. The module draws nothing, and knows nothing of windows.

## Configuration

This is part of Dasha Desktop, not of the framework: the `dasha_desktop.settings`
package in `apps/desktop/`.

Config... in the desktop's system menu (`DesktopManager.configuration_dialog`)
changes, from within Dasha Framework, everything that the command line and the
settings files configure. It is a `ConfigurationDialog`, with a tab for each of
four pages:

- **Theme** (`ThemePage`): the theme to start from, and a list of
  every role (`theme.ROLES`), with the highlighted role's description,
  foreground, background, bold, underline and reverse, whether a shadow is
  drawn at all, and the button shadow's shape. The last colour offered,
  Custom..., asks for an RGB colour (`ColourDialog`). Load... and Save as...
  read and write theme files.
- **Shortcuts** (`ShortcutsPage`): a table of every action and its keys.
  Add key... asks for a key by having it pressed (`KeyDialog`, which takes
  every key, Escape and Enter included, as the key to add). Remove keys,
  Default and Reset all change the keys, and Load... and Save as... read and
  write shortcuts files. Every change is checked by `Shortcuts` itself, so a
  set that would leave no way out by keyboard is refused, with the reason.
- **Behaviour** (`BehaviourPage`): animations, the Display Colour Depth
  (how colours are drawn; `colour_depth` in `settings.toml`), showing the mouse (`show_mouse`),
  how long Escape waits for the rest of a key (`escape_timeout`), how long
  the mouse rests on a context menu's submenu item before it opens
  (`submenu_delay`), and the applications to start with the desktop
  (`autostart`).
- **Applications** (`ApplicationsPage`): the installed applications.
  Install... (`InstallDialog`) is Run...'s dialog with the name, group and
  single-instance choice of `dasha install-app` added, and Uninstall can
  also delete a virtual environment that install-app made (unless another
  application uses it, `install.venv_shared`). Edit... (`EditDialog`;
  also a double-click or Enter, and the context menu of `ApplicationsTable`)
  changes an installed application's name, group, single-instance choice and
  virtual environment, and writes the manifest again (`install.save_edit`):
  its id and target stay, as the receipt, files and virtual environment are
  named for the id. For an application from the catalogue it also records in
  the receipt which settings were changed (`Receipt.edited`), so that an
  update keeps them (`appstore._keeping_edits`), and it does not offer an
  environment that the catalogue made. There is no command-line equivalent: a
  manifest is a small TOML file to edit by hand. Browse...
  (`BrowseDialog`) installs from the catalogue, and Catalogues...
  (`CataloguesDialog`) chooses which catalogues are used (see
  [The catalogue](#the-catalogue-dashacatalogue)). Uninstalling an
  application that came from the catalogue deletes its files and virtual
  environment too. Making a virtual
  environment and installing packages into it are left to the command
  line, which shows pip's progress as it works.

Changes show at once. A new theme or colour is put on the screen with
`use_theme`, and new shortcuts take effect with `set_shortcuts`, which also
sends them to every application running in its own process (a `shortcuts`
message). The submenu delay goes the same way (`set_submenu_delay`, a
`submenu_delay` message, and in the `welcome`), and while an application's
context menu is waiting, the desktop passes it the mouse's movements (the
`mouse` message, with the action `move`, from `RemoteWindow.hover`) so that
it can highlight the item under the mouse. OK keeps the changes and closes the dialog, and Apply keeps them
without closing it. Each page saves only what has changed, to the files the
desktop reads when it starts:

- changed colours to the colours file (`colours_path`), and a theme chosen
  unchanged to `settings.toml` by name;
- the shortcuts to the shortcuts file (`shortcuts_path`), keeping only the
  actions that differ from the defaults (`Shortcuts.overrides`);
- animations, how colours are drawn, showing the mouse, how long Escape
  waits, the submenu delay, and the applications to start with the desktop to
  `settings.toml` (`registry.save_animations_setting`,
  `save_colour_depth_setting`, `save_show_mouse_setting`,
  `save_escape_timeout_setting`, `save_submenu_delay_setting` and
  `save_autostart_setting`).

Both paths are those the command line chose (`--colours` and
`--shortcuts`), or the default files. Every settings file (and Notepad's
files) is written with `config.write_atomically`: whole, or not at all. The
text goes to a temporary file beside the real one, flushed to the disk,
which then takes the real file's place in one step (`os.replace`), so a
full disk or a crash part-way leaves the old file as it was rather than
empty, which for the shortcuts or colours file would stop Dasha Framework
starting. The file keeps its permissions, and a symbolic link is written
through. On Windows a file held open by another program cannot be
replaced, and is then written in place, once the text has been written
safely beside it. Cancel puts back the colours, shortcuts, animations,
colour depth, showing of the mouse and Escape wait that were in use when
the dialog opened, or when Apply was last pressed. Installing and uninstalling happen at once, and
are not undone by Cancel.

## The catalogue (`dasha.catalogue`)

The format and the rules for fetching and installing are on [the catalogue](catalogue.md) page; this is how it fits the rest of Dasha Framework.

- **Nothing in these modules draws or reads the keyboard**: Dasha Desktop's Browse and Catalogues dialogs do that. `dasha.appstore` prints through `printing.say` and asks through `printing.ask_yes`, as `dasha.install` does, and `install_entry(..., quiet=True)` captures what pip and `venv` print and gives them no input, so that the desktop's screen and keys are left alone.
- **Work apart from the screen.** The Browse dialog's `dasha_desktop.browse.in_background(manager, work, done)` runs `work` in a thread and hands its result (or the exception) to `done` with `manager.call_from_thread`. The modal loop in `PresentationManager.execute` services that queue, so a fetch or an install does not freeze the desktop. A dialog that has started work does not close until it is done: a thread cannot be stopped half way, and the network functions have deadlines, so it does end. A dialog tested without threads passes `spawn=` to run the work at once.
- **Everything is built aside.** An install is made in a `.staging-*` folder beside the real one in `~/.dasha/files/`, and moved into place only when every step has worked, with the old files put back if the last step fails. The staging folder is removed afterwards, whatever happened, and so is a virtual environment that this install made, if it did not finish. (A crash of the whole program can leave a `.staging-*` folder behind, which is safe to delete.)
- **State is in files of its own.** What was installed is in `~/.dasha/receipts/<id>.json`, and the catalogues in `~/.dasha/catalogues.toml`, because the readers of manifests and `settings.toml` refuse anything they do not know, so a file written by a newer version could stop an older one from starting. An unknown receipt or catalogue file only costs a feature.
- **Which catalogue an application is from** is its receipt's `catalogue` (the index's address). `appstore.Offer` pairs an entry with the catalogue it was found in, so that the CLI and the Browse dialog install from, and update from, that address and no other.

## Input (`dasha.events`)

`InputDecoder` turns raw terminal input into events. Keys become names such
as `"a"`, `"enter"`, `"up"`, `"f6"`, `"shift+tab"`, `"ctrl+q"` and
`"alt+x"`, and mouse activity becomes a `MouseEvent`. Because Windows input
is switched to VT mode, the same decoder serves Windows, POSIX and SSH.

Input can arrive in pieces, especially over SSH, so an escape sequence may
be split between two reads. The decoder holds back an unfinished sequence
until the rest arrives. A lone ESC is ambiguous, because it is both the
Escape key and the start of every sequence. So when input stops just after
an ESC, the manager waits `escape_timeout` (100 ms, or `escape_timeout` in
`settings.toml`, in milliseconds, which Config... changes) for more, and
then treats it as the Escape key. Over a slow or jittery connection, where
an arrow key's sequence can arrive later than that and be taken as Escape
followed by typing, raise it.

A bracketed paste is held back until its end marker arrives. Its pieces are
set aside as they come, and each read is searched for the marker once, so
decoding a paste takes time in proportion to its length (16 MB in about
0.02 s). On Windows, characters outside the Basic Multilingual Plane arrive
as two UTF-16 halves; a first half at the end of one console read is kept
back and joined to the second half in the next (`records_to_text`).

Most terminals send Alt with a function key as a single sequence with a
modifier (`ESC [ 1 ; 3 R` for Alt+F3), but PuTTY, rxvt and the Linux console
send ESC followed by the key's own sequence (`ESC ESC O R`) instead. Both
decode to `"alt+f3"`. Only function keys are read in this way: Escape and an
arrow key pressed quickly can arrive together over SSH, so ESC before any
other sequence is still read as Escape followed by that key.

### Key releases

Terminals report keys being pressed, but not released, so Dasha Framework usually
cannot tell how long a key is held down. The Windows console is an
exception, because its input records include key releases. The Windows
backend turns the release of Space into `ESC [ 32 ; 1 : 3 u`
(`ansi.SPACE_RELEASED`), which is how the kitty keyboard protocol writes a
release, and the decoder reads that sequence (from any terminal that sends
it) as a `KeyReleaseEvent`, in this case `KeyReleaseEvent(key=" ")`. Other
releases are not passed on.

`Terminal.can_report_key_releases` says whether releases arrive (true on
Windows, and false elsewhere and over SSH). When `run` starts, the
presentation manager copies this to `Widget.key_releases`. It passes each
`KeyReleaseEvent` to the active window (or to the dialog being answered),
which offers it to each of its widgets through
`handle_key_release(key, focused)`. A button uses this to stay pressed in
while Space is held down. `dasha --key-test` shows releases as
`release  space`, so it reveals whether a terminal sends them.

### Pasting through the terminal

Without special support, text pasted through the terminal (with its own
Ctrl+V, right-click or middle-click) cannot be told apart from fast typing:
each character arrives as a key, so a text box would check the characters
one at a time, and a pasted Ctrl+Q or line break would act as a key press.
So Dasha Framework turns on **bracketed paste** (`ESC[?2004h`), and the terminal
wraps each paste in `ESC[200~` ... `ESC[201~`. Like mouse reports, these
markers come from the terminal on the user's own machine, so they work over
SSH and through tmux.

The decoder turns everything between the markers into a single
`PasteEvent(text)`, exactly as pasted: line breaks (usually `"\r"`) and
other control characters in it are text, never keys or shortcuts. A large
paste may arrive over many reads, and the markers themselves may be split
between reads, so the decoder holds the paste back until `ESC[201~` arrives
(`InputDecoder.is_pasting` says whether a paste is under way). While it
waits, `read_events` allows up to `paste_timeout` (`PASTE_TIMEOUT`, 0.5
seconds) for each read. If the paste stops arriving, what has arrived so far
is delivered as one paste, and the remainder, up to the end marker, as
another.

The presentation manager passes a `PasteEvent` to `handle_paste(text)`,
which offers it to the active window (`Window.handle_paste`), which in turn
offers it to the focused widget (`Widget.handle_paste`, which ignores it
unless overridden). A paste is ignored while a menu is open, and goes to
the dialog while a modal dialog is open. `TextBox` accepts all of it or
none of it (see [Clipboard](guide.md#clipboard-dashaclipboard)).
`dasha --key-test` shows a paste as its length and the start of its
text. A terminal without bracketed paste ignores the request, and pasted
text arrives as typing.

### Mouse

Mouse support works the same way locally and over SSH, because the reports
come from the terminal program on the user's own machine, not from the
remote computer. Dasha Framework asks the terminal for these modes:

| Mode | Meaning |
| --- | --- |
| `ESC[?1000h` | Report button presses and releases |
| `ESC[?1002h` | Also report movement while a button is held (for dragging) |
| `ESC[?1003h` | Also report movement with no button held (for hovering over menus) |
| `ESC[?1006h` | Use the SGR format: decimal coordinates, no 223-column limit, and presses and releases told apart |

A report looks like `ESC [ < button ; column ; row M`, where `M` means a
press and `m` a release, and positions are counted from 1. A `MouseEvent`
has these attributes:

- **`action`:** `"press"`, `"release"`, `"drag"`, `"move"` or `"scroll"`.
- **`button`:** `"left"`, `"middle"`, `"right"`, `"none"`, or the scroll
  direction.
- **`row` and `column`:** counted from 0.
- **`shift`, `alt` and `ctrl`:** whether that modifier was held.
- **`clicks`:** for a left press, 2 for the second press of a double-click,
  3 for a triple-click, and so on. Terminals do not report this, so the
  presentation manager counts it: a press counts as another click if it is
  in the same cell as the previous press, within
  `PresentationManager.double_click_time` seconds (0.4).

Some further points:

- **The mouse is optional.** A terminal that cannot report the mouse
  ignores the request, and everything still works from the keyboard.
- **Selecting text.** While reporting is on, most terminals (xterm, Windows
  Terminal, iTerm2, GNOME Terminal) still let the user select text by
  holding Shift while dragging.
- **tmux and screen** pass mouse reports through to Dasha Framework.
- **Showing the mouse.** Some terminals (a Linux console without a mouse
  pointer, or a terminal over some remote tools) report the mouse but show
  no pointer. With `PresentationManager.show_mouse` on, the cell under the
  mouse is drawn inverted, after everything else (`_paint_mouse`, at the end
  of `compose`). The position comes from the last mouse report, noted
  before any event goes anywhere (`_notice`), and the `show_mouse` key
  (`` Alt+` `` by default) is taken there too, so it works wherever the focus is,
  dialogs included, except in a dialog that `takes_every_key` (Add key...).
  A waiting dialog of an application in its own process that takes every
  key is given the desktop's keys too (the `DESKTOP_KEYS`, the menu keys
  and these), as long as the application is responding.
  It is off by default; `-m` (`--show-mouse`), `show_mouse = true` in
  `settings.toml`, the key and Config... turn it on, and each of them is
  remembered for next time, as `-d` (`--colour-depth`) is.
