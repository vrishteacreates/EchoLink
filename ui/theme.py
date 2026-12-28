"""Central colour palette, fonts, status metadata and sizing helpers.

Everything visual in EchoLink is built in Python with Kivy's canvas
instructions (no .kv files, no bitmap buttons), so the look stays consistent
on Windows and Android and scales cleanly to any window size.
"""

from __future__ import annotations

import os

from kivy.core.text import LabelBase
from kivy.metrics import dp, sp
from kivy.utils import get_color_from_hex

from core.paths import asset_path

# ---------------------------------------------------------------------------
# Palette - deep navy / near-black surfaces with cyan and purple accents
# ---------------------------------------------------------------------------
PALETTE = {
    "bg_deep": "#03050B",
    "bg": "#070B17",
    "bg_top": "#0B1226",
    "surface": "#0C1428",
    "surface_2": "#111C35",
    "surface_3": "#172544",
    "track": "#16233F",
    "border": "#1D2F55",
    "border_hi": "#2E4B80",
    "cyan": "#22D3EE",
    "cyan_bright": "#7DF3FF",
    "cyan_dim": "#0E7490",
    "blue": "#3B82F6",
    "purple": "#A855F7",
    "purple_bright": "#CDA4FF",
    "purple_dim": "#6D28D9",
    "pink": "#F472B6",
    "green": "#34D399",
    "green_bright": "#6EE7B7",
    "amber": "#FBBF24",
    "red": "#F87171",
    "text": "#EAF2FF",
    "text_dim": "#A7B8D4",
    "text_muted": "#6C7FA0",
    "black": "#000000",
    "white": "#FFFFFF",
}

# Status metadata used by the dashboard, receive page and visualizer.
STATUS_META = {
    "ready": {"title": "Ready", "color": "cyan", "icon": "power"},
    "listening": {"title": "Listening", "color": "cyan", "icon": "mic"},
    "transmitting": {"title": "Transmitting", "color": "amber", "icon": "send"},
    "receiving": {"title": "Receiving", "color": "cyan", "icon": "arrow_down"},
    "decoding": {"title": "Decoding", "color": "purple", "icon": "activity"},
    "received": {"title": "Message Received", "color": "green", "icon": "check"},
    "error": {"title": "Transmission Error", "color": "red", "icon": "close"},
}

# Font family names registered with Kivy's text core.
FONT_UI = "Rajdhani"
FONT_MED = "RajdhaniMedium"
FONT_SEMI = "RajdhaniSemiBold"
FONT_BOLD = "RajdhaniBold"
FONT_LOGO = "Audiowide"
FONT_MONO = "ShareTechMono"
FONT_MSG = "EchoMessage"

_fonts_ready = False


def ensure_fonts() -> None:
    """Register bundled fonts (safe to call more than once)."""
    global _fonts_ready
    if _fonts_ready:
        return
    f = lambda name: asset_path("fonts", name)  # noqa: E731
    LabelBase.register(FONT_UI, f("Rajdhani-Regular.ttf"), fn_bold=f("Rajdhani-Bold.ttf"))
    LabelBase.register(FONT_MED, f("Rajdhani-Medium.ttf"))
    LabelBase.register(FONT_SEMI, f("Rajdhani-SemiBold.ttf"), fn_bold=f("Rajdhani-Bold.ttf"))
    LabelBase.register(FONT_BOLD, f("Rajdhani-Bold.ttf"))
    LabelBase.register(FONT_LOGO, f("Audiowide-Regular.ttf"))
    LabelBase.register(FONT_MONO, f("ShareTechMono-Regular.ttf"))
    # Message text uses DejaVu Sans (shipped inside Kivy) because it covers far
    # more symbols and scripts than the display fonts.  Emoji still depend on
    # the renderer (see README "Known limitations").
    msg_font = f("Rajdhani-SemiBold.ttf")
    try:
        import kivy

        candidate = os.path.join(os.path.dirname(kivy.__file__), "data", "fonts", "DejaVuSans.ttf")
        if os.path.exists(candidate):
            msg_font = candidate
    except Exception:  # pragma: no cover - defensive
        pass
    LabelBase.register(FONT_MSG, msg_font)
    _fonts_ready = True


def hex_rgba(value, alpha: float = 1.0):
    """Convert a palette name / hex string / rgb(a) tuple to a Kivy color list."""
    if isinstance(value, (list, tuple)):
        if len(value) >= 4:
            return [float(value[0]), float(value[1]), float(value[2]), float(value[3]) * alpha]
        return [float(value[0]), float(value[1]), float(value[2]), float(alpha)]
    text = PALETTE.get(value, value)
    c = get_color_from_hex(text)
    c[3] = float(alpha)
    return c


# Shared spacing (in dp) used by pages so everything lines up.
PAGE_PAD_DESKTOP = dp(30)
PAGE_PAD_MOBILE = dp(16)
CARD_RADIUS = dp(18)
CARD_PAD = dp(18)


def tag_color(tag: str) -> str:
    """Map a status/mode name to a palette colour name."""
    return {
        "ok": "green",
        "sent": "amber",
        "received": "green",
        "error": "red",
        "cancelled": "amber",
        "sound": "cyan",
        "light": "purple",
        "info": "cyan",
        "success": "green",
        "warn": "amber",
        "warning": "amber",
        "danger": "red",
    }.get(str(tag).lower(), "cyan")
