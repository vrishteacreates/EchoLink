"""Persistent application settings stored as a small local JSON file."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from .paths import settings_path

# Default settings.  Every value is validated/clamped when loading so a
# hand-edited or outdated settings file can never crash the application.
DEFAULT_SETTINGS: Dict[str, Any] = {
    # --- Sound -------------------------------------------------------------
    "output_device": "",            # "" = system default, otherwise device name
    "input_device": "",             # "" = system default
    "volume": 0.55,                 # 0.10 .. 0.90 (hard-capped for hearing safety)
    "audio_bit_rate": 300,          # 150 / 300 / 600 bits per second
    "squelch_sensitivity": "normal",  # low / normal / high
    "auto_try_other_bit_rates": True,
    # --- Light -------------------------------------------------------------
    "light_cell_ms": 80,            # duration of one light symbol (60..150 ms)
    "light_source": "screen",       # "screen" (all platforms) or "torch" (Android)
    "camera_index": 0,
    "light_min_contrast": 12.0,     # minimum brightness swing (0-255) to try decoding
    "light_countdown": True,        # 3-2-1 countdown before a light transmission
    # --- General -----------------------------------------------------------
    "max_history": 500,             # older entries are trimmed automatically
    "show_hints": True,
}

VALID_BIT_RATES = (150, 300, 600)
VALID_SENSITIVITIES = ("low", "normal", "high")
VALID_LIGHT_SOURCES = ("screen", "torch")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def sanitize_settings(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Return a complete, valid settings dictionary based on ``raw``."""
    s = copy.deepcopy(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return s

    for key in ("output_device", "input_device", "light_source", "squelch_sensitivity"):
        if isinstance(raw.get(key), str):
            s[key] = raw[key]
    if s["light_source"] not in VALID_LIGHT_SOURCES:
        s["light_source"] = DEFAULT_SETTINGS["light_source"]
    if s["squelch_sensitivity"] not in VALID_SENSITIVITIES:
        s["squelch_sensitivity"] = DEFAULT_SETTINGS["squelch_sensitivity"]

    try:
        s["volume"] = round(_clamp(float(raw.get("volume", s["volume"])), 0.10, 0.90), 2)
    except (TypeError, ValueError):
        pass
    try:
        rate = int(raw.get("audio_bit_rate", s["audio_bit_rate"]))
        s["audio_bit_rate"] = rate if rate in VALID_BIT_RATES else DEFAULT_SETTINGS["audio_bit_rate"]
    except (TypeError, ValueError):
        pass
    try:
        cell = int(raw.get("light_cell_ms", s["light_cell_ms"]))
        s["light_cell_ms"] = int(_clamp(cell, 60, 150))
    except (TypeError, ValueError):
        pass
    try:
        s["camera_index"] = int(_clamp(int(raw.get("camera_index", s["camera_index"])), 0, 8))
    except (TypeError, ValueError):
        pass
    try:
        s["light_min_contrast"] = round(_clamp(float(raw.get("light_min_contrast", s["light_min_contrast"])), 3.0, 60.0), 1)
    except (TypeError, ValueError):
        pass
    try:
        s["max_history"] = int(_clamp(int(raw.get("max_history", s["max_history"])), 20, 5000))
    except (TypeError, ValueError):
        pass
    for key in ("auto_try_other_bit_rates", "light_countdown", "show_hints"):
        if isinstance(raw.get(key), bool):
            s[key] = raw[key]
    return s


class SettingsStore:
    """Thread-safe JSON-backed settings store."""

    def __init__(self, path: Optional[Path | str] = None):
        self.path = Path(path) if path is not None else settings_path()
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = copy.deepcopy(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            raw: Any = {}
            try:
                if self.path.exists():
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            self._data = sanitize_settings(raw)
            return copy.deepcopy(self._data)

    def save(self) -> None:
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                # A read-only location must never crash the UI; settings simply
                # stay in memory for this session.
                pass

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, DEFAULT_SETTINGS.get(key, default))

    def set(self, key: str, value: Any, save: bool = True) -> Any:
        """Set one key (sanitized) and persist it."""
        with self._lock:
            merged = dict(self._data)
            merged[key] = value
            self._data = sanitize_settings(merged)
            if save:
                self.save()
            return self._data[key]

    def update(self, values: Dict[str, Any], save: bool = True) -> None:
        with self._lock:
            merged = dict(self._data)
            merged.update(values)
            self._data = sanitize_settings(merged)
            if save:
                self.save()

    def reset(self) -> None:
        with self._lock:
            self._data = copy.deepcopy(DEFAULT_SETTINGS)
            self.save()

    def as_dict(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)
