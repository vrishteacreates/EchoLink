"""Unit tests for message history (SQLite) and settings (JSON)."""

import json
import sqlite3

import pytest

from core.message_history import MessageHistory
from core.paths import app_data_dir, asset_path, history_path, settings_path
from core.settings_store import DEFAULT_SETTINGS, SettingsStore, sanitize_settings


# --------------------------------------------------------------------------- history
def test_history_add_list_order_and_fields(tmp_path):
    h = MessageHistory(tmp_path / "history.db")
    a = h.add("sent", "sound", "Good Morning")
    b = h.add("received", "light", "Café ☕")
    c = h.add("sent", "light", "Third", status="error", detail="cancelled by user")
    assert h.count() == 3
    rows = h.list()
    assert [r.id for r in rows] == [c, b, a]           # newest first
    assert rows[0].status == "error" and rows[0].detail == "cancelled by user"
    assert rows[1].text == "Café ☕" and rows[1].nbytes == len("Café ☕".encode("utf-8"))
    assert rows[2].direction == "sent" and rows[2].mode == "sound"
    assert rows[2].status == "ok"
    rec = h.get(a)
    assert rec is not None and rec.text == "Good Morning"
    assert rec.pretty_time() and rec.short_time()
    assert h.get(9999) is None
    h.close()


def test_history_recent_and_limits(tmp_path):
    h = MessageHistory(tmp_path / "history.db")
    for i in range(6):
        h.add("received", "sound", f"msg {i}")
    assert [r.text for r in h.recent(2)] == ["msg 5", "msg 4"]
    assert [r.text for r in h.list(limit=3)] == ["msg 5", "msg 4", "msg 3"]
    h.close()


def test_history_filters_and_search(tmp_path):
    h = MessageHistory(tmp_path / "history.db")
    h.add("sent", "sound", "Hello 100% done_now")
    h.add("received", "sound", "hello there")
    h.add("sent", "light", "flash me")
    h.add("received", "light", "Answer: 42")
    assert [r.text for r in h.list(mode="light")] == ["Answer: 42", "flash me"]
    assert [r.text for r in h.list(direction="sent")] == ["flash me", "Hello 100% done_now"]
    assert [r.text for r in h.list(mode="sound", direction="received")] == ["hello there"]
    # LIKE wildcards in the search text must be treated literally.
    assert [r.text for r in h.list(search="100%")] == ["Hello 100% done_now"]
    assert [r.text for r in h.list(search="done_now")] == ["Hello 100% done_now"]
    assert h.list(search="%") == h.list(search="%") and len(h.list(search="%")) == 1
    assert h.list(search="nothing") == []
    # Search is case-insensitive for ASCII.
    assert len(h.list(search="HELLO")) == 2
    h.close()


def test_history_delete_clear_and_trim(tmp_path):
    h = MessageHistory(tmp_path / "history.db", max_entries=10)
    ids = [h.add("sent", "sound", f"m{i}") for i in range(15)]
    rows = h.list()
    assert len(rows) == 10 and h.count() == 10
    assert rows[0].text == "m14" and rows[-1].text == "m5"
    assert h.delete(ids[-1])            # oldest surviving entry
    assert h.delete(ids[-1]) is False   # already gone
    assert h.count() == 9
    h.clear()
    assert h.count() == 0 and h.list() == []
    h.close()


def test_history_persists_across_instances(tmp_path):
    path = tmp_path / "nested" / "history.db"
    h = MessageHistory(path)
    h.add("sent", "sound", "Persisted ✓", timestamp="2026-01-02T03:04:05+00:00")
    h.close()
    h2 = MessageHistory(path)
    rows = h2.list()
    assert len(rows) == 1 and rows[0].text == "Persisted ✓"
    assert rows[0].timestamp == "2026-01-02T03:04:05+00:00"
    h2.close()
    # It really is a SQLite database file.
    conn = sqlite3.connect(str(path))
    assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1
    conn.close()


def test_history_handles_quotes_and_unicode_in_text(tmp_path):
    h = MessageHistory(tmp_path / "history.db")
    texts = ["It's \"quoted\"", "emoji 🚀🔥", "日本語", "line1\nline2", "'; DROP TABLE messages; --"]
    for text in texts:
        h.add("received", "sound", text)
    assert [r.text for r in h.list()] == list(reversed(texts))
    assert h.count() == len(texts)
    h.close()


# --------------------------------------------------------------------------- settings
def test_settings_defaults_and_persistence(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    assert store.as_dict() == DEFAULT_SETTINGS
    store.set("volume", 0.7)
    store.set("audio_bit_rate", 600)
    store.update({"light_cell_ms": 100, "squelch_sensitivity": "high"})
    assert path.exists()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["volume"] == 0.7 and saved["audio_bit_rate"] == 600
    reloaded = SettingsStore(path)
    assert reloaded.get("volume") == 0.7
    assert reloaded.get("audio_bit_rate") == 600
    assert reloaded.get("light_cell_ms") == 100
    assert reloaded.get("squelch_sensitivity") == "high"


def test_settings_sanitisation_of_bad_values():
    clean = sanitize_settings({
        "volume": 5.0,                  # clamped to 0.90
        "audio_bit_rate": 123,          # invalid -> default
        "light_cell_ms": 10,            # clamped to 60
        "light_source": "laser",        # invalid -> default
        "squelch_sensitivity": "ultra", # invalid -> default
        "camera_index": 99,             # clamped to 8
        "light_min_contrast": -5,       # clamped to 3.0
        "max_history": 999999,          # clamped to 5000
        "auto_try_other_bit_rates": "yes",   # not a bool -> default
        "unknown_key": "ignored",
    })
    assert clean["volume"] == 0.90
    assert clean["audio_bit_rate"] == 300
    assert clean["light_cell_ms"] == 60
    assert clean["light_source"] == "screen"
    assert clean["squelch_sensitivity"] == "normal"
    assert clean["camera_index"] == 8
    assert clean["light_min_contrast"] == 3.0
    assert clean["max_history"] == 5000
    assert clean["auto_try_other_bit_rates"] is True
    assert "unknown_key" not in clean
    assert sanitize_settings("not a dict") == DEFAULT_SETTINGS


def test_settings_corrupt_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{ this is not valid json", encoding="utf-8")
    store = SettingsStore(path)
    assert store.as_dict() == DEFAULT_SETTINGS


def test_settings_set_returns_sanitised_value_and_reset(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    assert store.set("volume", 0.01) == 0.10          # clamped on the way in
    assert store.set("light_cell_ms", 999) == 150
    assert store.set("squelch_sensitivity", "weird") == "normal"
    store.reset()
    assert store.as_dict() == DEFAULT_SETTINGS
    assert SettingsStore(tmp_path / "s.json").as_dict() == DEFAULT_SETTINGS


def test_settings_unwritable_location_does_not_crash(tmp_path):
    # A directory where the file should be makes save() fail; it must be swallowed.
    bad_path = tmp_path / "settings.json"
    bad_path.mkdir()
    store = SettingsStore(bad_path)
    store.set("volume", 0.4)
    assert store.get("volume") == 0.4


# --------------------------------------------------------------------------- paths
def test_paths_respect_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHOLINK_DATA_DIR", str(tmp_path))
    assert app_data_dir() == tmp_path
    assert settings_path().parent == tmp_path
    assert history_path().parent == tmp_path


def test_asset_path_points_into_assets_folder():
    from pathlib import Path

    reg = Path(asset_path("fonts", "Rajdhani-Regular.ttf"))
    assert reg.name == "Rajdhani-Regular.ttf" and reg.exists()
    assert Path(asset_path("icon.png")).parent.name == "assets"
