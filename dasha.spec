# -*- mode: python ; coding: utf-8 -*-
"""Build dasha, Dasha Framework as one program, with PyInstaller:
``pyinstaller dasha.spec``."""

from PyInstaller.building.api import PYZ, EXE
from PyInstaller.building.build_main import Analysis
from PyInstaller.utils.hooks import collect_submodules

a = Analysis(
    # Runs dasha, and the applications it starts (see the script).
    ["frozen/dasha_entry.py"],
    # Where dasha is: the entry script is not beside it.
    pathex=["src"],
    binaries=[],
    datas=[],
    # Imported by name, or only by applications installed afterwards, such as
    # Dasha Desktop, so the analysis cannot see them.
    hiddenimports=[*collect_submodules("dasha"), "ast"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
    # Its source files too, so the desktop can lend dasha to an
    # application in a virtual environment of its own.
    module_collection_mode={"dasha": "pyz+py"},
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="dasha",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
