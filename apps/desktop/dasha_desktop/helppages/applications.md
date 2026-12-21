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

It then appears in the Applications menu, and can be started with `dasha` and its id or its name, in any case: on its own (`dasha notepad`, or `dasha Notepad`), or on the desktop (`dasha desktop notepad`). The id `desktop` is Dasha Desktop's own. `dasha list-apps` lists what is installed. The [Applications page of Configuration](configuration.md#applications) manages them too.

## Changing an installed application

Choose it in the list on the [Applications page of Configuration](configuration.md#applications) and press **Edit...** (or double-click it, press Enter, or right-click it and choose **Edit...**) to change its name in the menu, the group (submenu) it is listed in, whether only one copy may run at a time, and the virtual environment it runs with. It takes effect at once, and does not touch a copy that is already running. Its id, and what it runs, cannot be changed here: to run something else, uninstall it and install the other. An environment you choose must have a Python in it, and, for an application that is a module, must be able to import it. Leave it blank to run with the Python that runs Dasha Framework. The environment an application was installed with is not deleted when you stop using it.

An application that came from the catalogue keeps your changes when it is updated, or got again with **Reinstall**: what you changed stays, and what you did not follows the catalogue. The virtual environment that the catalogue made for an application is its own, so it is shown but cannot be changed, because an update installs into it. An application from the catalogue that has no environment of its own, such as a script, can be given one; if a later version needs an environment, the catalogue's is used instead.

Right-clicking an application (or pressing Shift+F10) pops up a menu with **Edit...** and **Uninstall**, headed by the application's name (cut short after 20 characters) so that it is clear which one it is for.

From a command prompt, edit the application's file in `.dasha/apps` instead (see [Where applications are kept](#where-applications-are-kept)).

## Browsing the catalogue

**Browse...** on the [Applications page of Configuration](configuration.md#applications) lists the applications in the catalogue, a public list kept on GitHub. Type in the **Search** box to narrow the list, choose an application to read about it, and press **Get** (or Enter). Before anything is installed you are shown who made it and where its code comes from, and asked: installing runs the application's code, as any program does.

The list is fetched while the desktop carries on, and kept, so it can still be shown when you are offline. **Refresh** asks for the latest. The **State** column says **Got it** for an application that is installed from the catalogue, **Update** when the catalogue has a newer one (the button then says **Update**), **In use** when an application of that name came from another catalogue (the button then says **Replace**), and **Unusable** for one that cannot run on this computer. An application is not replaced if you installed it some other way, unless you say so. Installing can take a while: the dialog cannot be closed until it ends.

From a command prompt, `dasha search-apps`, `dasha get-app` and `dasha update-apps` do the same.

## Where applications are kept

Everything is in the `.dasha` folder in your home folder (`C:\Users\your name\.dasha` on Windows). An application that needs packages has a virtual environment of its own in `venvs`, in a folder named for the application, and a script's files are in `files`. **Uninstall** removes them, unless another application runs in the same virtual environment, which is then left. The virtual environment is made with the Python that runs Dasha Framework, or with `--python PATH` on `dasha get-app`, and must be Python 3.12 or newer. An application may need an older or newer Python than that one: the newest suitable Python installed on your computer is then used, and you are told which before you agree. If there is none, the application is shown as **Unusable**, and is not installed: Dasha Framework does not install a Python for it. If yours is somewhere it was not found, use `dasha get-app NAME --python PATH`.

## More catalogues

Besides the main catalogue, you can use others, kept by people or groups you trust: **Catalogues...** on the [Applications page of Configuration](configuration.md#applications) lists them, and has **Add...** and **Remove**. To add one you give it a name, and the address of its `index.json`; it is fetched first, to see that it can be used. When more than one catalogue is used, the Browse dialog has a column that says which each application is in.

An application runs its own code on your computer, and whoever runs a catalogue chooses what is in it, so add only catalogues you trust. You are still shown where an application comes from, and asked, before it is installed. Removing a catalogue does not uninstall what came from it, but updates for those applications are then not looked for. An application that two catalogues both have is one or the other: getting it from the second one replaces the first.

From a command prompt: `dasha list-catalogues`, `dasha add-catalogue NAME URL` and `dasha remove-catalogue NAME`. `--catalogue NAME` on `search-apps`, `get-app` and `update-apps` uses only that one.

## When an application stops responding

Its window's title says **(Not responding)**. Closing the window then offers to end the application.
