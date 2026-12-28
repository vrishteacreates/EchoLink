"""Locations for EchoLink's local data (settings, history, temporary files).

Nothing here touches the network.  On Android the app's private files
directory is used; on desktop a per-user application-data folder is used so
the application never needs administrator rights and never writes next to a
read-only program folder (important for the PyInstaller build).
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

APP_DIR_NAME = "EchoLink"


def is_android() -> bool:
    """True when running inside a python-for-android / Buildozer APK."""
    return "ANDROID_ARGUMENT" in os.environ or "ANDROID_PRIVATE" in os.environ or sys.platform == "android"


def app_data_dir() -> Path:
    """Return (and create) the writable per-user data directory."""
    override = os.environ.get("ECHOLINK_DATA_DIR")
    if override:
        path = Path(override)
    elif is_android():
        path = _android_files_dir()
    elif sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(base) / APP_DIR_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _android_files_dir() -> Path:
    """Ask the running Android Activity for its private files directory."""
    try:
        from jnius import autoclass, cast  # type: ignore

        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        context = cast("android.content.Context", activity)
        files_dir = context.getFilesDir().getAbsolutePath()
        return Path(files_dir) / APP_DIR_NAME
    except Exception:
        # Fallback: still inside the app's private sandbox on python-for-android.
        return Path(os.environ.get("ANDROID_PRIVATE", str(Path.home()))) / APP_DIR_NAME


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def history_path() -> Path:
    return app_data_dir() / "history.db"


def log_dir() -> Path:
    path = app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def temp_dir() -> Path:
    """Writable folder for short-lived files (e.g. WAVs on Android)."""
    try:
        path = app_data_dir() / "tmp"
        path.mkdir(parents=True, exist_ok=True)
        return path
    except Exception:
        return Path(tempfile.gettempdir())


def asset_path(*parts: str) -> str:
    """Absolute path to a bundled asset, working in source and frozen builds."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        root = Path(base)
    else:
        root = Path(__file__).resolve().parent.parent
    return str(root.joinpath("assets", *parts))
