# Applications

Each application runs in its own process, so one that goes wrong does not take the others with it.

## Starting an application

Click the name at the left of the status bar (**Dasha Desktop**, or the active application's name), or press **Ctrl+~**, and choose one from the menu that pops up. Applications in a group are in a submenu named after it. To run a script that is not installed, use [Run...](running.md) in the [system menu](menus.md#the-system-menu).

## Switching between applications

Right-click the name at the left of the status bar, or press **Alt+~**, to pop up the running applications, with the active one marked. Choosing another switches to it. The menu bar always shows the active application's menus.

## Installing an application

From a command prompt:

```
dasha install-app path/to/app.py
```

It then appears in the Applications menu, and can be started with `dasha` and its id or its name, in any case: on its own (`dasha notepad`, or `dasha Notepad`), or on the desktop (`dasha-desktop notepad`, or `dasha desktop notepad`). No application can have the id `desktop`. `dasha list-apps` lists what is installed. The [Applications page of Settings](settings.md#applications) manages them too.

## Browsing the catalogue

**Browse...** on the [Applications page of Settings](settings.md#applications) lists the applications in the catalogue, a public list kept on GitHub. Type in the **Search** box to narrow the list, choose an application to read about it, and press **Get** (or Enter). Before anything is installed you are shown who made it and where its code comes from, and asked: installing runs the application's code, as any program does.

The list is fetched while the desktop carries on, and kept, so it can still be shown when you are offline. **Refresh** asks for the latest. The **State** column says **Got it** for an application that is installed from the catalogue, **Update** when the catalogue has a newer one (the button then says **Update**), **In use** when an application of that name came from another catalogue (the button then says **Replace**), and **Unusable** for one that cannot run on this computer. An application is not replaced if you installed it some other way, unless you say so. Installing can take a while: the dialog cannot be closed until it ends.

From a command prompt, `dasha search-apps`, `dasha get-app` and `dasha update-apps` do the same.

## Where applications are kept

Everything is in the `.dasha` folder in your home folder (`C:\Users\your name\.dasha` on Windows). An application that needs packages has a virtual environment of its own in `venvs`, in a folder named for the application, and a script's files are in `files`. **Uninstall** removes them. The virtual environment is made with the Python that runs Dasha Framework, or with `--python PATH` on `dasha get-app`, and must be Python 3.12 or newer. An application whose own minimum Python is newer than that one is shown as **Unusable**, and is not installed: Dasha Framework does not install a Python for it. If you have a newer one, use `dasha get-app NAME --python PATH`.

## More catalogues

Besides the main catalogue, you can use others, kept by people or groups you trust: **Catalogues...** on the [Applications page of Settings](settings.md#applications) lists them, and has **Add...** and **Remove**. To add one you give it a name, and the address of its `index.json`; it is fetched first, to see that it can be used. When more than one catalogue is used, the Browse dialog has a column that says which each application is in.

An application runs its own code on your computer, and whoever runs a catalogue chooses what is in it, so add only catalogues you trust. You are still shown where an application comes from, and asked, before it is installed. Removing a catalogue does not uninstall what came from it, but updates for those applications are then not looked for. An application that two catalogues both have is one or the other: getting it from the second one replaces the first.

From a command prompt: `dasha list-catalogues`, `dasha add-catalogue NAME URL` and `dasha remove-catalogue NAME`. `--catalogue NAME` on `search-apps`, `get-app` and `update-apps` uses only that one.

## When an application stops responding

Its window's title says **(Not responding)**. Closing the window then offers to end the application.
