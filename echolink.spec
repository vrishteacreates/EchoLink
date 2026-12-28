# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build file for the Windows version of EchoLink.

Build with::

    python -m PyInstaller --noconfirm echolink.spec

Result: ``dist/EchoLink/EchoLink.exe`` (a folder with the EXE and its files).
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH)

# Bundled fonts (ui/theme.py loads them through core.paths.asset_path).
datas = [(str(p), "assets/fonts") for p in (ROOT / "assets" / "fonts").iterdir() if p.is_file()]

# sounddevice ships the PortAudio DLL in its own data folder and loads it at
# run time, so PyInstaller must be told to copy the whole package.
for package in ("sounddevice",):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries = pkg_binaries
    hiddenimports = pkg_hidden
else:
    binaries = []
    hiddenimports = []

hiddenimports += ["scipy.signal", "scipy.ndimage", "cv2"]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "tkinter", "matplotlib", "IPython", "PyQt5", "PySide2", "PySide6"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EchoLink",
    icon=str(ROOT / "assets" / "icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="EchoLink",
)
