"""Reusable, fully custom Kivy widgets for the EchoLink interface.

All visuals are drawn with Kivy's canvas instructions (rounded rectangles,
lines, ellipses, textures) so the app needs no .kv files or bitmap skins and
scales cleanly from a phone screen to a desktop window.

Widgets in this module never touch the network or the audio hardware; they
only display state and call small callbacks supplied by the pages.
"""

from __future__ import annotations

import math
import time
from typing import Callable, List, Optional, Sequence

import numpy as np
from kivy.animation import Animation
from kivy.clock import Clock
from kivy.core.text import Label as CoreLabel
from kivy.core.window import Window
from kivy.graphics import (
    Color,
    Ellipse,
    Line,
    Rectangle,
    RoundedRectangle,
    Triangle,
)
from kivy.graphics.texture import Texture
from kivy.metrics import dp, sp
from kivy.properties import NumericProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from .theme import (
    CARD_RADIUS,
    FONT_BOLD,
    FONT_LOGO,
    FONT_MED,
    FONT_MONO,
    FONT_MSG,
    FONT_SEMI,
    FONT_UI,
    STATUS_META,
    hex_rgba,
    tag_color,
)


# ===========================================================================
# Labels
# ===========================================================================
class FitLabel(Label):
    """Single-line label that always shrinks/grows to the size of its text."""

    def __init__(self, text: str = "", **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("font_name", FONT_MED)
        kwargs.setdefault("font_size", sp(14))
        kwargs.setdefault("color", hex_rgba("text"))
        kwargs.setdefault("text_size", (None, None))
        super().__init__(text=text, **kwargs)
        self.bind(texture_size=self._fit)
        self._fit(self, self.texture_size)

    def _fit(self, _widget, size):
        w, h = size
        if w > 0 or h > 0:
            self.size = (max(w, 1), max(h, 1))


class AutoLabel(Label):
    """Wrapping label that reports its own height for vertical box layouts."""

    def __init__(self, text: str = "", **kwargs):
        kwargs.setdefault("font_name", FONT_UI)
        kwargs.setdefault("font_size", sp(14))
        kwargs.setdefault("color", hex_rgba("text_dim"))
        kwargs.setdefault("halign", "left")
        kwargs.setdefault("valign", "top")
        kwargs.setdefault("markup", False)
        super().__init__(text=text, **kwargs)
        self.size_hint_y = None
        self.bind(width=self._sync_text_size, texture_size=self._sync_height)
        self._sync_text_size()
        self._sync_height()

    def _sync_text_size(self, *_):
        self.text_size = (max(1.0, self.width), None)

    def _sync_height(self, *_):
        self.height = max(1.0, self.texture_size[1])

    def set_text(self, text: str) -> None:
        self.text = text or ""


def measure_text(text: str, font_name: str = FONT_MED, font_size: float = 14.0) -> tuple:
    """Return ``(width, height)`` in pixels of a single line of text."""
    core = CoreLabel(text=text, font_name=font_name, font_size=sp(font_size))
    core.refresh()
    return core.texture.size


# ===========================================================================
# Vector icons (drawn on the canvas, no image files)
# ===========================================================================
class Icon(Widget):
    """A crisp vector icon from a small built-in icon set (24x24 view box)."""

    def __init__(self, name: str = "info", color="text_dim", size: float = 20, alpha: float = 1.0,
                 stroke: float = 2.0, **kwargs):
        super().__init__(**kwargs)
        self._name = name
        self._rgba = hex_rgba(color, alpha)
        self._stroke = stroke
        self.size_hint = (None, None)
        px = dp(size)
        self.size = (px, px)
        self._colors: List[Color] = []
        self.bind(pos=self._redraw, size=self._redraw)
        self._redraw()

    # ------------------------------------------------------------------ API
    def set_icon(self, name: str) -> None:
        if name != self._name:
            self._name = name
            self._redraw()

    def set_color(self, color, alpha: Optional[float] = None) -> None:
        new_alpha = self._rgba[3] if alpha is None else float(alpha)
        self._rgba = hex_rgba(color, new_alpha)
        for c in self._colors:
            c.rgba = self._rgba

    @property
    def icon_name(self) -> str:
        return self._name

    # --------------------------------------------------------------- drawing
    def _redraw(self, *_) -> None:
        self.canvas.clear()
        self._colors = []
        w, h = self.size
        if w <= 1 or h <= 1:
            return
        s = min(w, h) / 24.0
        ox = (w - 24.0 * s) / 2.0
        oy = (h - 24.0 * s) / 2.0
        base_x, base_y = self.x, self.y
        sw = max(self._stroke * s, 1.1)

        def X(x):
            return base_x + ox + x * s

        def Y(y):
            return base_y + oy + (24.0 - y) * s

        def line(points, close=False):
            flat = []
            for px, py in points:
                flat.extend((X(px), Y(py)))
            Line(points=flat, width=sw, cap="round", joint="round", close=close)

        def circle(cx, cy, r):
            Line(circle=(X(cx), Y(cy), r * s), width=sw)

        def dot(cx, cy, r=1.2):
            Ellipse(pos=(X(cx - r), Y(cy + r)), size=(2 * r * s, 2 * r * s))

        def arc(cx, cy, r, a0, a1, n=20):
            pts = []
            for i in range(n + 1):
                a = math.radians(a0 + (a1 - a0) * i / n)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
            line(pts)

        def rect(x, y, w_, h_):
            line([(x, y), (x + w_, y), (x + w_, y + h_), (x, y + h_)], close=True)

        with self.canvas:
            color = Color(*self._rgba)
            self._colors.append(color)
            self._draw_icon(self._name, line, circle, dot, arc, rect)

    def _draw_icon(self, name, line, circle, dot, arc, rect) -> None:  # noqa: C901 - long but flat
        if name in ("sound", "volume"):
            line([(3, 9), (6.5, 9), (11, 4.5), (11, 19.5), (6.5, 15), (3, 15)], close=True)
            arc(12.2, 12, 5.0, -48, 48)
            arc(12.2, 12, 9.8, -48, 48)
        elif name == "mic":
            line([(9.2, 6.0), (9.2, 11.6)])
            line([(14.8, 6.0), (14.8, 11.6)])
            arc(12, 6.0, 2.8, 180, 360)
            arc(12, 11.6, 2.8, 0, 180)
            arc(12, 10.6, 6.8, 0, 180)
            line([(12, 17.4), (12, 21)])
            line([(8.3, 21), (15.7, 21)])
        elif name == "camera":
            rect(4, 7.5, 16, 12)
            line([(8.2, 7.5), (9.6, 4.8), (14.4, 4.8), (15.8, 7.5)])
            circle(12, 13.2, 3.7)
            dot(17.2, 10.6, 0.6)
        elif name == "light":
            arc(12, 10, 5.4, 125, 415)
            line([(8.9, 14.4), (9.6, 17.6), (14.4, 17.6), (15.1, 14.4)])
            line([(10, 20.8), (14, 20.8)])
            line([(12, 17.6), (12, 20.8)])
        elif name in ("bolt", "flash", "zap"):
            line([(13, 2.2), (4.5, 13.6), (11, 13.6), (10.4, 21.8), (19.5, 10.2), (12.6, 10.2)], close=True)
        elif name == "sun":
            circle(12, 12, 4.0)
            for ang in range(0, 360, 45):
                a = math.radians(ang)
                line([(12 + 6.6 * math.cos(a), 12 + 6.6 * math.sin(a)),
                      (12 + 9.1 * math.cos(a), 12 + 9.1 * math.sin(a))])
        elif name in ("activity", "waveform", "pulse"):
            line([(2, 12), (6, 12), (9, 4.5), (13, 19.5), (16, 9), (18.5, 12), (22, 12)])
        elif name == "bars":
            line([(4.5, 9.5), (4.5, 14.5)])
            line([(8.2, 5.2), (8.2, 18.8)])
            line([(12, 3), (12, 21)])
            line([(15.8, 6.8), (15.8, 17.2)])
            line([(19.5, 10), (19.5, 14)])
        elif name == "play":
            line([(7, 3.8), (19.5, 12), (7, 20.2)], close=True)
        elif name == "stop":
            line([(6, 6), (18, 6), (18, 18), (6, 18)], close=True)
        elif name == "send":
            line([(21.5, 2.5), (10.8, 13.2)])
            line([(21.5, 2.5), (14.8, 21.5), (10.8, 13.2), (2.5, 9.2)], close=True)
        elif name == "home":
            line([(3, 10.6), (12, 3), (21, 10.6)])
            line([(5.6, 9), (5.6, 21), (18.4, 21), (18.4, 9)])
            line([(10, 21), (10, 14.8), (14, 14.8), (14, 21)])
        elif name in ("history", "clock"):
            circle(12, 12, 9)
            line([(12, 7), (12, 12), (15.6, 14)])
        elif name == "settings":
            for y, kx in ((6, 9.0), (12, 15.5), (18, 7.5)):
                line([(3, y), (21, y)])
                dot(kx, y, 2.1)
        elif name == "info":
            circle(12, 12, 9)
            dot(12, 7.8, 1.25)
            line([(12, 11), (12, 16.6)])
        elif name == "check":
            line([(4.5, 12.5), (9.5, 17.5), (19.5, 6.5)])
        elif name == "check_circle":
            circle(12, 12, 9)
            line([(8, 12.3), (11, 15.2), (16.2, 9.2)])
        elif name in ("close", "x"):
            line([(6, 6), (18, 18)])
            line([(18, 6), (6, 18)])
        elif name == "lock":
            line([(5.5, 11), (18.5, 11), (18.5, 20), (5.5, 20)], close=True)
            arc(12, 11, 4.2, 180, 360)
            line([(7.8, 11), (7.8, 9.8)])
            line([(16.2, 11), (16.2, 9.8)])
            dot(12, 15.5, 1.1)
        elif name == "copy":
            line([(9, 9), (19.5, 9), (19.5, 19.5), (9, 19.5)], close=True)
            line([(5.5, 15), (4.5, 15), (4.5, 4.5), (15, 4.5), (15, 5.5)])
        elif name == "trash":
            line([(4, 7), (20, 7)])
            line([(9, 7), (9, 4), (15, 4), (15, 7)])
            line([(6, 7), (7.2, 20.5), (16.8, 20.5), (18, 7)])
            line([(10, 11), (10.5, 17)])
            line([(14, 11), (13.5, 17)])
        elif name == "search":
            circle(11, 11, 6.5)
            line([(15.9, 15.9), (20.5, 20.5)])
        elif name == "arrow_up":
            line([(12, 19.5), (12, 5)])
            line([(6, 11), (12, 5), (18, 11)])
        elif name == "arrow_down":
            line([(12, 4.5), (12, 19)])
            line([(6, 13), (12, 19), (18, 13)])
        elif name == "chevron_right":
            line([(9, 5), (16, 12), (9, 19)])
        elif name == "chevron_left":
            line([(15, 5), (8, 12), (15, 19)])
        elif name == "chevron_down":
            line([(5, 9), (12, 16), (19, 9)])
        elif name == "refresh":
            arc(12, 12, 8.2, -50, 250)
            line([(11.8, 5.6), (17.3, 5.72), (17.4, 11.3)])
        elif name == "shield":
            line([(12, 2.6), (20, 5.6), (20, 11.4), (17.4, 16.6), (12, 21.4), (6.6, 16.6), (4, 11.4), (4, 5.6)],
                 close=True)
            line([(8.4, 12), (11.1, 14.7), (15.6, 9.8)])
        elif name == "more":
            dot(5.5, 12, 1.6)
            dot(12, 12, 1.6)
            dot(18.5, 12, 1.6)
        elif name == "grid":
            rect(4, 4, 6, 6)
            rect(14, 4, 6, 6)
            rect(4, 14, 6, 6)
            rect(14, 14, 6, 6)
        elif name == "power":
            arc(12, 13, 8.2, -55, 235)
            line([(12, 2.5), (12, 11.5)])
        elif name == "sparkle":
            line([(12, 2.5), (14.2, 9.8), (21.5, 12), (14.2, 14.2), (12, 21.5), (9.8, 14.2), (2.5, 12),
                  (9.8, 9.8)], close=True)
        elif name == "menu":
            line([(4, 7), (20, 7)])
            line([(4, 12), (20, 12)])
            line([(4, 17), (20, 17)])
        else:
            circle(12, 12, 9)
            dot(12, 7.8, 1.25)
            line([(12, 11), (12, 16.6)])


class LogoMark(Widget):
    """EchoLink app mark: a rounded tile with radiating 'echo' arcs."""

    def __init__(self, size: float = 56, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        px = dp(size)
        self.size = (px, px)
        self.bind(pos=self._redraw, size=self._redraw)
        self._redraw()

    def _redraw(self, *_):
        self.canvas.clear()
        w, h = self.size
        if w <= 2 or h <= 2:
            return
        x, y = self.x, self.y
        r = w * 0.26
        with self.canvas:
            Color(*hex_rgba("#0E1B36"))
            RoundedRectangle(pos=(x, y), size=(w, h), radius=[r] * 4)
            Color(*hex_rgba("cyan", 0.55))
            Line(width=max(dp(1.3), 1.0), rounded_rectangle=(x, y, w, h, r))
            # inner glow accent
            Color(*hex_rgba("purple", 0.14))
            RoundedRectangle(pos=(x + w * 0.52, y + h * 0.52), size=(w * 0.40, h * 0.40), radius=[r * 0.6] * 4)
            cx, cy = x + w * 0.30, y + h * 0.5
            Color(*hex_rgba("cyan_bright"))
            Ellipse(pos=(cx - w * 0.065, cy - w * 0.065), size=(w * 0.13, w * 0.13))
            cw = max(dp(1.8), w * 0.045)
            for i, (rad, col) in enumerate(((0.20, "cyan"), (0.31, "cyan"), (0.42, "purple_bright"))):
                Color(*hex_rgba(col, 0.95 - i * 0.12))
                Line(circle=(cx, cy, w * rad, -52, 52), width=cw, cap="round")


class IconBadge(Widget):
    """Rounded tinted square with a centred icon (used on cards & list rows)."""

    def __init__(self, icon: str = "sound", color="cyan", size: float = 42, icon_size: Optional[float] = None,
                 radius: Optional[float] = None, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        px = dp(size)
        self.size = (px, px)
        self._color = color
        self._radius = dp(radius) if radius is not None else px * 0.30
        self._icon = Icon(icon, color, icon_size or size * 0.48)
        self.add_widget(self._icon)
        self.bind(pos=self._sync, size=self._sync)
        self._sync()

    def _sync(self, *_):
        self._icon.pos = (self.x + (self.width - self._icon.width) / 2.0,
                          self.y + (self.height - self._icon.height) / 2.0)
        self._redraw()

    def _redraw(self):
        self.canvas.before.clear()
        with self.canvas.before:
            Color(*hex_rgba(self._color, 0.14))
            RoundedRectangle(pos=self.pos, size=self.size, radius=[self._radius] * 4)
            Color(*hex_rgba(self._color, 0.45))
            Line(width=dp(1.1), rounded_rectangle=(self.x, self.y, self.width, self.height, self._radius))

    def configure(self, icon: Optional[str] = None, color: Optional[str] = None) -> None:
        if icon is not None:
            self._icon.set_icon(icon)
        if color is not None:
            self._color = color
            self._icon.set_color(color)
        self._redraw()


# ===========================================================================
# Layout helpers
# ===========================================================================
class Card(BoxLayout):
    """Rounded surface card that sizes itself to its children's height."""

    def __init__(self, bg="surface", border="border", radius: float = CARD_RADIUS,
                 padding: tuple = (dp(18), dp(16)), orientation: str = "vertical", spacing: float = dp(10),
                 accent: Optional[str] = None, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        super().__init__(orientation=orientation, spacing=spacing, **kwargs)
        self._bg = bg
        self._border = border
        self._radius = dp(radius)
        self._accent = accent
        self.padding = [padding[0], padding[1], padding[0], padding[1]]
        self.bind(pos=self._sync, size=self._sync, minimum_height=self.setter("height"))
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba(bg))
            self._bg_rect = RoundedRectangle(radius=[self._radius] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba(border if border is not None else bg, 1.0 if border else 0.0))
            self._border_line = Line(width=dp(1.1), rounded_rectangle=(self.x, self.y, self.width, self.height, self._radius))
            self._accent_color = Color(*hex_rgba(accent if accent else "cyan", 1.0 if accent else 0.0))
            self._accent_line = Line(width=dp(3.2), rounded_rectangle=(self.x + dp(1), self.y + self._radius,
                                                                       dp(3.2), max(dp(2), self.height - 2 * self._radius),
                                                                       dp(1.6)))
        self._sync()

    def _sync(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._border_line.rounded_rectangle = (self.x, self.y, self.width, self.height, self._radius)
        self._accent_line.rounded_rectangle = (self.x + dp(1), self.y + self._radius * 0.7,
                                               dp(3.2), max(dp(2), self.height - 1.4 * self._radius), dp(1.6))

    def set_accent(self, color: Optional[str]) -> None:
        self._accent = color
        self._accent_color.rgba = hex_rgba(color if color else "cyan", 1.0 if color else 0.0)

    def set_colors(self, bg=None, border=None) -> None:
        if bg is not None:
            self._bg = bg
            self._bg_color.rgba = hex_rgba(bg)
        if border is not None:
            self._border = border
            self._border_color.rgba = hex_rgba(border)


class HLine(Widget):
    """One pixel separator line."""

    def __init__(self, color="border", alpha: float = 0.7, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs["height"] = dp(1)
        super().__init__(**kwargs)
        self._rgba = hex_rgba(color, alpha)
        with self.canvas:
            self._color = Color(*self._rgba)
            self._rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size

    def set_color(self, color, alpha: float = 0.7) -> None:
        self._color.rgba = hex_rgba(color, alpha)


class SectionLabel(FitLabel):
    """Small uppercase section heading with a coloured marker bar."""

    def __init__(self, text: str = "", color="text_muted", **kwargs):
        kwargs.setdefault("font_name", FONT_SEMI)
        kwargs.setdefault("font_size", sp(12))
        kwargs.setdefault("color", hex_rgba(color))
        super().__init__(text=text.upper(), **kwargs)


class PageHeader(BoxLayout):
    """Title + subtitle row shown at the top of every page."""

    def __init__(self, title: str, subtitle: str = "", right_widgets: Optional[Sequence[Widget]] = None, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("spacing", dp(12))
        super().__init__(**kwargs)
        self.padding = [0, 0, 0, 0]
        col = BoxLayout(orientation="vertical", spacing=dp(1), size_hint=(1, None))
        col.bind(minimum_height=col.setter("height"))
        self.title_label = FitLabel(text=title, font_name=FONT_BOLD, font_size=sp(26), color=hex_rgba("text"))
        self.subtitle_label = AutoLabel(text=subtitle, font_name=FONT_MED, font_size=sp(13.5), color=hex_rgba("text_dim"),
                                        size_hint=(1, None))
        col.add_widget(self.title_label)
        if subtitle:
            col.add_widget(self.subtitle_label)
        self.add_widget(col)
        for w in (right_widgets or []):
            self.add_widget(w)
        col.height = self.title_label.height + (self.subtitle_label.height + dp(1) if subtitle else 0)
        # keep height in sync when the subtitle wraps
        self.title_label.bind(height=lambda *_: self._sync_height())
        self.subtitle_label.bind(height=lambda *_: self._sync_height())
        self._sync_height()

    def _sync_height(self):
        self.height = self.title_label.height + (self.subtitle_label.height + dp(1) if self.subtitle_label.text else 0) + dp(4)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.text = text


# ===========================================================================
# Hover support (desktop mouse)
# ===========================================================================
class HoverMixin:
    """Tracks mouse hover while the widget is attached to the window."""

    def _init_hover(self) -> None:
        self._hover = False
        self._hover_bound = False
        self.bind(parent=self._hover_parent_changed)
        if self.parent is not None:
            self._hover_bind(True)

    def _hover_parent_changed(self, _w, parent) -> None:
        self._hover_bind(parent is not None)

    def _hover_bind(self, on: bool) -> None:
        if on and not self._hover_bound:
            Window.bind(mouse_pos=self._on_window_mouse)
            self._hover_bound = True
        elif not on and self._hover_bound:
            Window.unbind(mouse_pos=self._on_window_mouse)
            self._hover_bound = False
            self._hover = False

    def _on_window_mouse(self, _window, pos) -> None:
        if getattr(self, "disabled", False) or not self.get_root_window():
            inside = False
        else:
            lx, ly = self.to_widget(*pos)
            inside = 0 <= lx <= self.width and 0 <= ly <= self.height
        if inside != self._hover:
            self._hover = inside
            self._on_hover_changed()

    def _on_hover_changed(self) -> None:  # pragma: no cover - overridden
        pass


# ===========================================================================
# Buttons
# ===========================================================================
BUTTON_VARIANTS = {
    "primary": dict(bg="cyan", hover="cyan_bright", down="#12B5D0", fg="#04121C", border=None,
                    border_hover=None, glow=True),
    "purple": dict(bg="purple", hover="#C084FC", down="#8B3AE0", fg="#140722", border=None,
                   border_hover=None, glow=True),
    "secondary": dict(bg="surface_2", hover="surface_3", down="surface", fg="text", border="border_hi",
                      border_hover="cyan", glow=False),
    "ghost": dict(bg="surface", hover="surface_2", down="surface", fg="text_dim", border="border",
                  border_hover="border_hi", glow=False),
    "danger": dict(bg="#3A1622", hover="#54212F", down="#2B1019", fg="#FCA5A5", border="#8A3348",
                   border_hover="red", glow=False),
    "success": dict(bg="#0F3B2E", hover="#165540", down="#0B2A21", fg="#6EE7B7", border="#2A7A5F",
                    border_hover="green", glow=False),
}


class GlowButton(HoverMixin, ButtonBehavior, FloatLayout):
    """Rounded button with optional icon, hover/press states and glow."""

    def __init__(self, text: str = "", icon: Optional[str] = None, variant: str = "secondary",
                 height: float = 46, width: Optional[float] = None, font_size: float = 15,
                 font_name: str = FONT_SEMI, radius: float = 14, icon_size: float = 18,
                 on_click: Optional[Callable] = None, size_hint_x=None, **kwargs):
        super().__init__(**kwargs)
        self._variant = variant if variant in BUTTON_VARIANTS else "secondary"
        self._text = text
        self._icon_name = icon
        self._radius = dp(radius)
        self._font_size = font_size
        self._font_name = font_name
        self._icon_size = icon_size
        self._callback = on_click
        self._enabled = True
        self._hover = False
        self._hover_bound = False

        self.size_hint = (size_hint_x, None)
        px_h = dp(height)
        self._auto_width = False
        if width is not None:
            self.size_hint_x = None
            self.width = dp(width)
        self.height = px_h
        if width is None and size_hint_x is None:
            # auto width from content
            self._auto_width = True
            tw = measure_text(text, font_name, font_size)[0]
            self.width = tw + dp(34) + (dp(icon_size) + dp(8) if icon else 0)

        self._label = FitLabel(text=text, font_name=font_name, font_size=sp(font_size),
                               color=hex_rgba("text"), halign="center", valign="middle")
        self.add_widget(self._label)
        self._icon: Optional[Icon] = None
        if icon:
            self._icon = Icon(icon, "text", icon_size)
            self.add_widget(self._icon)

        with self.canvas.before:
            self._glow_color = Color(0, 0, 0, 0)
            self._glow_line = Line(width=dp(6), rounded_rectangle=(0, 0, 1, 1, dp(radius)))
            self._bg_color = Color(*hex_rgba("surface_2"))
            self._bg_rect = RoundedRectangle(radius=[self._radius] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(0, 0, 0, 0)
            self._border_line = Line(width=dp(1.2), rounded_rectangle=(0, 0, 1, 1, self._radius))

        self.bind(pos=self._sync_canvas, size=self._sync_canvas, state=self._sync_colors,
                  disabled=self._sync_colors, width=self._layout_content)
        self._label.bind(size=self._layout_content)
        self._init_hover()
        self._sync_canvas()
        self._layout_content()
        self._sync_colors()

    # ------------------------------------------------------------------ API
    def set_text(self, text: str, icon: Optional[str] = None, keep_icon: bool = True) -> None:
        self._text = text
        self._label.text = text
        if icon is not None:
            self.set_icon(icon)
        elif not keep_icon:
            self.set_icon(None)
        if self._auto_width:
            tw = measure_text(text, self._font_name, self._font_size)[0]
            self.width = tw + dp(34) + (self._icon.width + dp(8) if self._icon is not None else 0)
        self._layout_content()

    def set_icon(self, icon: Optional[str]) -> None:
        if icon == self._icon_name:
            return
        self._icon_name = icon
        if icon is None:
            if self._icon is not None:
                self.remove_widget(self._icon)
                self._icon = None
        elif self._icon is None:
            self._icon = Icon(icon, self._label.color[:3], self._icon_size)
            self.add_widget(self._icon)
        else:
            self._icon.set_icon(icon)
        self._layout_content()

    def set_variant(self, variant: str) -> None:
        if variant in BUTTON_VARIANTS:
            self._variant = variant
            self._sync_colors()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.disabled = not self._enabled
        self.opacity = 1.0 if self._enabled else 0.45

    # ------------------------------------------------------------- callbacks
    def _on_hover_changed(self) -> None:
        self._sync_colors()

    def _sync_colors(self, *_):
        v = BUTTON_VARIANTS[self._variant]
        if not self._enabled:
            bg, fg, border = v["bg"], v["fg"], v["border"]
        elif self.state == "down":
            bg, fg, border = v["down"], v["fg"], v.get("border_hover") or v["border"]
        elif self._hover:
            bg, fg, border = v["hover"], v["fg"], v.get("border_hover") or v["border"]
        else:
            bg, fg, border = v["bg"], v["fg"], v["border"]
        # "secondary"/"ghost" use light text for every state
        if self._variant in ("secondary", "ghost") and self.state == "down":
            fg = "text"
        self._bg_color.rgba = hex_rgba(bg)
        self._label.color = hex_rgba(fg)
        if self._icon is not None:
            self._icon.set_color(fg)
        if border:
            self._border_color.rgba = hex_rgba(border, 0.9)
        else:
            self._border_color.rgba = (0, 0, 0, 0)
        if v.get("glow") and self._enabled:
            glow_col = v["bg"]
            self._glow_color.rgba = hex_rgba(glow_col, 0.16 if not self._hover else 0.26)
        else:
            self._glow_color.rgba = (0, 0, 0, 0)

    def _sync_canvas(self, *_):
        r = self._radius
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._border_line.rounded_rectangle = (self.x, self.y, self.width, self.height, r)
        self._glow_line.rounded_rectangle = (self.x + dp(3), self.y + dp(3), max(1.0, self.width - dp(6)),
                                             max(1.0, self.height - dp(6)), r)

    def _layout_content(self, *_):
        if not hasattr(self, "_label"):
            return
        lw, lh = self._label.size
        iw = self._icon.width if self._icon is not None else 0
        gap = dp(8) if self._icon is not None else 0
        total = lw + iw + gap
        start = self.x + (self.width - total) / 2.0
        cy = self.y + self.height / 2.0
        if self._icon is not None:
            self._icon.pos = (start, cy - self._icon.height / 2.0)
            start += iw + gap
        self._label.pos = (start, cy - lh / 2.0)

    def on_release(self):
        # ButtonBehavior dispatches on_release only for touches that started on
        # the button and ended on it too (state returned to normal inside).
        if self._enabled and self._callback is not None:
            try:
                self._callback(self)
            except Exception:
                import logging

                logging.getLogger("echolink.ui").exception("Button callback failed")


class IconButton(HoverMixin, ButtonBehavior, FloatLayout):
    """Small square icon-only button (copy, delete, close, ...)."""

    def __init__(self, icon: str = "close", color="text_dim", size: float = 34, icon_size: float = 18,
                 on_click: Optional[Callable] = None, hover_color=None, hover_bg="surface_3",
                 danger: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        px = dp(size)
        self.size = (px, px)
        self._callback = on_click
        self._color = color
        self._hover_color = hover_color or ("red" if danger else "text")
        self._hover_bg = hover_bg
        self._radius = px * 0.32
        self._hover = False
        self._hover_bound = False
        self._icon = Icon(icon, color, icon_size)
        self.add_widget(self._icon)
        self._bg_color = Color(*hex_rgba(hover_bg, 0.0))
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba(hover_bg, 0.0))
            self._bg_rect = RoundedRectangle(radius=[self._radius] * 4, pos=self.pos, size=self.size)
        self.bind(pos=self._sync, size=self._sync, state=self._sync_colors)
        self._init_hover()
        self._sync()

    def _sync(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._icon.pos = (self.x + (self.width - self._icon.width) / 2.0,
                          self.y + (self.height - self._icon.height) / 2.0)

    def _on_hover_changed(self):
        self._sync_colors()

    def _sync_colors(self, *_):
        active = self._hover or self.state == "down"
        self._bg_color.rgba = hex_rgba(self._hover_bg, 1.0 if active else 0.0)
        self._icon.set_color(self._hover_color if active else self._color)

    def on_release(self):
        if self._callback is not None:
            try:
                self._callback(self)
            except Exception:
                import logging

                logging.getLogger("echolink.ui").exception("IconButton callback failed")


class Chip(BoxLayout):
    """Small rounded badge with optional icon, sized to its content."""

    def __init__(self, text: str = "", icon: Optional[str] = None, color="cyan", bg: Optional[str] = None,
                 border: Optional[str] = None, font_size: float = 11.5, height: float = 26, pad_x: float = 10,
                 icon_size: float = 13, font_name: str = FONT_SEMI, fill_alpha: float = 0.14, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("orientation", "horizontal")
        super().__init__(spacing=dp(5), **kwargs)
        self._pad_x = dp(pad_x)
        self._bg = bg
        self._color = color
        self._border = border
        self._fill_alpha = fill_alpha
        self.height = dp(height)
        self.padding = [self._pad_x, 0, self._pad_x, 0]
        self._icon: Optional[Icon] = None
        if icon:
            self._icon = Icon(icon, color, icon_size, alpha=0.95)
            self.add_widget(self._icon)
        self._label = FitLabel(text=text, font_name=font_name, font_size=sp(font_size), color=hex_rgba(color))
        self.add_widget(self._label)
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba(bg if bg else color, 0.9 if bg else fill_alpha))
            self._bg_rect = RoundedRectangle(radius=[self.height / 2.0] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba(border if border else color, 0.55 if not border else 0.9))
            self._border_line = Line(width=dp(1), rounded_rectangle=(self.x, self.y, self.width, self.height, self.height / 2.0))
        self._label.bind(size=self._fit)
        self.bind(pos=self._sync_size, size=self._sync_size)
        self._fit()

    def _fit(self, *_):
        w = self._label.width + 2 * self._pad_x
        if self._icon is not None:
            w += self._icon.width + dp(5)
        self.width = max(dp(20), w + dp(2))

    def _sync_size(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._border_line.rounded_rectangle = (self.x, self.y, self.width, self.height, self.height / 2.0)

    def set(self, text: Optional[str] = None, color: Optional[str] = None, icon: Optional[str] = None) -> None:
        if text is not None:
            self._label.text = text
        if color is not None:
            self._color = color
            self._label.color = hex_rgba(color)
            if self._icon is not None:
                self._icon.set_color(color)
        if icon is not None:
            if self._icon is None:
                self._icon = Icon(icon, self._color, 13, alpha=0.95)
                self.add_widget(self._icon)
            else:
                self._icon.set_icon(icon)
        col = self._color
        self._bg_color.rgba = hex_rgba(self._bg if self._bg else col, 0.9 if self._bg else self._fill_alpha)
        self._border_color.rgba = hex_rgba(self._border if self._border else col, 0.55 if not self._border else 0.9)
        self._fit()


# ===========================================================================
# Segmented control (tabs)
# ===========================================================================
class _Segment(HoverMixin, ButtonBehavior, FloatLayout):
    def __init__(self, text: str, icon: Optional[str] = None, font_size: float = 13.5, on_press_cb=None, **kwargs):
        super().__init__(**kwargs)
        self._callback = on_press_cb
        self._selected = False
        self._hover = False
        self._hover_bound = False
        self._accent = "cyan"
        self._label = FitLabel(text=text, font_name=FONT_SEMI, font_size=sp(font_size), color=hex_rgba("text_dim"))
        self.add_widget(self._label)
        self._icon: Optional[Icon] = None
        if icon:
            self._icon = Icon(icon, "text_dim", 15)
            self.add_widget(self._icon)
        self._radius = dp(10)
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba("cyan", 0.0))
            self._bg_rect = RoundedRectangle(radius=[self._radius] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba("cyan", 0.0))
            self._border_line = Line(width=dp(1), rounded_rectangle=(self.x, self.y, self.width, self.height, self._radius))
        self.bind(pos=self._sync, size=self._sync, state=self._sync_colors)
        self._label.bind(size=self._layout_content)
        if self._icon is not None:
            self._icon.bind(size=self._layout_content)
        self._init_hover()
        self._sync()

    def _sync(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._border_line.rounded_rectangle = (self.x, self.y, self.width, self.height, self._radius)
        self._layout_content()

    def _layout_content(self, *_):
        lw, lh = self._label.size
        iw = self._icon.width if self._icon is not None else 0
        gap = dp(6) if self._icon is not None else 0
        total = lw + iw + gap
        start = self.x + (self.width - total) / 2.0
        cy = self.y + self.height / 2.0
        if self._icon is not None:
            self._icon.pos = (start, cy - self._icon.height / 2.0)
            start += iw + gap
        self._label.pos = (start, cy - lh / 2.0)

    def set_selected(self, selected: bool, accent: str = "cyan") -> None:
        self._selected = bool(selected)
        self._accent = accent
        self._sync_colors()

    def _on_hover_changed(self):
        self._sync_colors()

    def _sync_colors(self, *_):
        accent = self._accent
        if self._selected:
            self._bg_color.rgba = hex_rgba(accent, 0.16)
            self._border_color.rgba = hex_rgba(accent, 0.55)
            color = accent
        elif self.state == "down" or self._hover:
            self._bg_color.rgba = hex_rgba("surface_3", 0.55)
            self._border_color.rgba = hex_rgba("border_hi", 0.5)
            color = "text"
        else:
            self._bg_color.rgba = hex_rgba(accent, 0.0)
            self._border_color.rgba = hex_rgba(accent, 0.0)
            color = "text_dim"
        self._label.color = hex_rgba(color)
        if self._icon is not None:
            self._icon.set_color(color)

    def on_release(self):
        if self._callback is not None:
            self._callback(self)


class SegmentedControl(BoxLayout):
    """A row of pill-like tabs with a highlighted selection."""

    def __init__(self, options: Sequence, selected: int = 0, on_change: Optional[Callable[[int], None]] = None,
                 accent: str = "cyan", height: float = 42, font_size: float = 13.5, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        super().__init__(orientation="horizontal", spacing=dp(4), **kwargs)
        self.height = dp(height)
        self._options = list(options)
        self._selected = int(selected)
        self._on_change = on_change
        self._accent = accent
        self.padding = [dp(4), dp(4), dp(4), dp(4)]
        self._segments: List[_Segment] = []
        for i, opt in enumerate(self._options):
            if isinstance(opt, dict):
                text, icon = opt.get("text", ""), opt.get("icon")
            elif isinstance(opt, (tuple, list)):
                text, icon = opt[0], (opt[1] if len(opt) > 1 else None)
            else:
                text, icon = str(opt), None
            seg = _Segment(text, icon, font_size=font_size, on_press_cb=lambda s, idx=i: self.select(idx, notify=True))
            seg.size_hint = (1, 1)
            self._segments.append(seg)
            self.add_widget(seg)
        with self.canvas.before:
            self._track_color = Color(*hex_rgba("surface", 0.92))
            self._track_rect = RoundedRectangle(radius=[dp(13)] * 4, pos=self.pos, size=self.size)
            self._track_border = Color(*hex_rgba("border", 0.9))
            self._track_line = Line(width=dp(1), rounded_rectangle=(self.x, self.y, self.width, self.height, dp(13)))
        self.bind(pos=self._sync_track, size=self._sync_track)
        self._sync_track()
        self._apply()

    def _sync_track(self, *_):
        self._track_rect.pos = self.pos
        self._track_rect.size = self.size
        self._track_line.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(13))

    def _apply(self):
        for i, seg in enumerate(self._segments):
            seg.set_selected(i == self._selected, self._accent)

    def select(self, index: int, notify: bool = True) -> None:
        index = max(0, min(len(self._segments) - 1, int(index)))
        if index == self._selected:
            return
        self._selected = index
        self._apply()
        if notify and self._on_change is not None:
            self._on_change(index)

    @property
    def selected(self) -> int:
        return self._selected

    def set_accent(self, accent: str) -> None:
        self._accent = accent
        self._apply()


# ===========================================================================
# Toggle switch & slider
# ===========================================================================
class ToggleSwitch(Widget):
    """Animated on/off switch."""

    _frac = NumericProperty(0.0)

    def __init__(self, active: bool = False, on_change: Optional[Callable[[bool], None]] = None,
                 accent: str = "cyan", width: float = 48, height: float = 26, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        self.size = (dp(width), dp(height))
        self._active = bool(active)
        self._accent = accent
        self._on_change = on_change
        self._enabled = True
        self._frac = 1.0 if active else 0.0
        with self.canvas:
            self._track_color = Color(*hex_rgba("track"))
            self._track = RoundedRectangle(radius=[self.height / 2.0] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba("border_hi"))
            self._border = Line(width=dp(1.1), rounded_rectangle=(self.x, self.y, self.width, self.height, self.height / 2.0))
            self._knob_color = Color(*hex_rgba("text_dim"))
            self._knob = Ellipse(pos=(0, 0), size=(10, 10))
            self._glow_color = Color(*hex_rgba(accent, 0.0))
            self._glow = Ellipse(pos=(0, 0), size=(10, 10))
        self.bind(pos=self._redraw, size=self._redraw, _frac=self._redraw)
        self._redraw()

    def _redraw(self, *_):
        w, h = self.width, self.height
        self._track.pos = self.pos
        self._track.size = (w, h)
        self._track.radius = [h / 2.0] * 4
        self._border.rounded_rectangle = (self.x, self.y, w, h, h / 2.0)
        f = max(0.0, min(1.0, float(self._frac)))
        r = h * 0.36
        cx = self.x + h / 2.0 + f * (w - h)
        cy = self.y + h / 2.0
        self._glow.pos = (cx - r * 1.6, cy - r * 1.6)
        self._glow.size = (r * 3.2, r * 3.2)
        self._knob.pos = (cx - r, cy - r)
        self._knob.size = (2 * r, 2 * r)
        self._track_color.rgba = hex_rgba(self._accent if f > 0.5 else "track", 0.28 + 0.52 * f if self._enabled else 0.2)
        self._border_color.rgba = hex_rgba(self._accent if f > 0.5 else "border_hi", 0.85 if self._enabled else 0.4)
        self._knob_color.rgba = hex_rgba("white" if f > 0.5 else "text_dim", 0.98 if self._enabled else 0.5)
        self._glow_color.rgba = hex_rgba(self._accent, 0.22 * f if self._enabled else 0.0)

    def set_active(self, active: bool, animate: bool = True, notify: bool = False) -> None:
        active = bool(active)
        changed = active != self._active
        self._active = active
        target = 1.0 if active else 0.0
        if animate:
            Animation.cancel_all(self, "_frac")
            Animation(_frac=target, d=0.14, t="out_quad").start(self)
        else:
            self._frac = target
        if notify and changed and self._on_change is not None:
            self._on_change(active)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.opacity = 1.0 if enabled else 0.45
        self._redraw()

    def on_touch_down(self, touch):
        if not self._enabled:
            return False
        if self.collide_point(*touch.pos):
            self.set_active(not self._active, animate=True, notify=True)
            return True
        return False


class NeonSlider(Widget):
    """Custom horizontal slider with a glowing thumb."""

    value = NumericProperty(0.0)

    def __init__(self, value: float = 0.0, on_change: Optional[Callable[[float], None]] = None,
                 on_release: Optional[Callable[[float], None]] = None, accent: str = "cyan",
                 height: float = 34, **kwargs):
        super().__init__(**kwargs)
        self.size_hint_y = None
        self.height = dp(height)
        self._accent = accent
        self._on_change = on_change
        self._on_release = on_release
        self._dragging = False
        self._silent = False
        self._pad = dp(14)
        self._value = max(0.0, min(1.0, float(value)))
        with self.canvas:
            self._track_color = Color(*hex_rgba("track"))
            self._track = RoundedRectangle(radius=[dp(3)] * 4, pos=self.pos, size=(1, dp(6)))
            self._fill_color = Color(*hex_rgba(accent))
            self._fill = RoundedRectangle(radius=[dp(3)] * 4, pos=self.pos, size=(1, dp(6)))
            self._glow_color = Color(*hex_rgba(accent, 0.22))
            self._glow = Ellipse(pos=(0, 0), size=(dp(30), dp(30)))
            self._thumb_color = Color(*hex_rgba("white"))
            self._thumb = Ellipse(pos=(0, 0), size=(dp(16), dp(16)))
        self.bind(pos=self._redraw, size=self._redraw, value=self._on_value_prop)
        self._silent = True
        self.value = self._value
        self._silent = False
        self._redraw()

    @property
    def track_length(self) -> float:
        return max(1.0, self.width - 2 * self._pad)

    def _on_value_prop(self, *_):
        v = max(0.0, min(1.0, float(self.value)))
        if abs(v - self._value) > 1e-6:
            self._value = v
            self._redraw()
            if not self._silent and self._on_change is not None:
                self._on_change(self._value)

    def set_value(self, value: float, notify: bool = False) -> None:
        self._silent = not notify
        self.value = max(0.0, min(1.0, float(value)))
        self._silent = False

    def _x_to_value(self, x: float) -> float:
        return max(0.0, min(1.0, (x - self.x - self._pad) / self.track_length))

    def _redraw(self, *_):
        w, h = self.width, self.height
        cy = self.y + h / 2.0
        ty = cy - dp(3)
        x0 = self.x + self._pad
        length = w - 2 * self._pad
        self._track.pos = (x0, ty)
        self._track.size = (max(length, 1), dp(6))
        fw = max(0.0, length * self._value)
        self._fill.pos = (x0, ty)
        self._fill.size = (max(fw, dp(2)), dp(6))
        tx = x0 + fw
        tr = dp(8)
        self._thumb.pos = (tx - tr, cy - tr)
        self._thumb.size = (2 * tr, 2 * tr)
        gr = dp(15)
        self._glow.pos = (tx - gr, cy - gr)
        self._glow.size = (2 * gr, 2 * gr)

    def _update_from_touch(self, touch):
        self._silent = False
        self.value = self._x_to_value(touch.x)

    def on_touch_down(self, touch):
        if self.disabled or not self.collide_point(*touch.pos):
            return False
        self._dragging = True
        touch.grab(self)
        self._update_from_touch(touch)
        return True

    def on_touch_move(self, touch):
        if self._dragging and touch.grab_current is self:
            self._update_from_touch(touch)
            return True
        return False

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            self._dragging = False
            if self._on_release is not None:
                self._on_release(self._value)
            return True
        return False


# ===========================================================================
# Progress, level meter, status orb
# ===========================================================================
class NeonProgress(Widget):
    """Rounded progress bar with a glowing tip."""

    def __init__(self, color="cyan", height: float = 10, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs["height"] = dp(height)
        super().__init__(**kwargs)
        self._color_name = color
        self._progress = 0.0
        self._shown = 0.0
        self._last_tick = time.monotonic()
        self._pad = dp(3)
        with self.canvas:
            self._track_color = Color(*hex_rgba("track"))
            self._track = RoundedRectangle(radius=[dp(5)] * 4, pos=self.pos, size=self.size)
            self._fill_color = Color(*hex_rgba(color))
            self._fill = RoundedRectangle(radius=[dp(5)] * 4, pos=self.pos, size=(dp(2), max(dp(2), self.height - 2 * self._pad)))
            self._tip_color = Color(*hex_rgba("white", 0.85))
            self._tip = Ellipse(pos=(0, 0), size=(dp(2), dp(2)))
        self.bind(pos=self._draw, size=self._draw)
        self._clock = Clock.schedule_interval(self._tick, 1 / 30.0)
        self._draw()

    def set_progress(self, value: float) -> None:
        self._progress = max(0.0, min(1.0, float(value)))

    def set_color(self, color: str) -> None:
        self._color_name = color
        self._fill_color.rgba = hex_rgba(color)

    def _tick(self, dt):
        if abs(self._shown - self._progress) < 0.001:
            return
        self._shown += (self._progress - self._shown) * min(1.0, dt * 14.0)
        if abs(self._shown - self._progress) < 0.003:
            self._shown = self._progress
        self._draw()

    def _draw(self, *_):
        w, h = self.width, self.height
        self._track.pos = self.pos
        self._track.size = (w, h)
        r = h / 2.0
        self._track.radius = [r] * 4
        pad = self._pad
        fw = max(0.0, (w - 2 * pad) * self._shown)
        fill_h = max(dp(2), h - 2 * pad)
        y = self.y + pad
        self._fill.pos = (self.x + pad, y)
        self._fill.size = (max(dp(2), fw), fill_h)
        self._fill.radius = [fill_h / 2.0] * 4
        self._fill_color.rgba = hex_rgba(self._color_name, 1.0 if fw > 0.5 else 0.0)
        tr = dp(3)
        # glow dot at the tip
        self._tip.pos = (self.x + pad + fw - tr, self.y + h / 2.0 - tr)
        self._tip.size = (2 * tr, 2 * tr)
        self._tip_color.rgba = (1, 1, 1, 0.75 if fw > 4 else 0.0)


class LevelMeter(Widget):
    """Live input level meter (dBFS)."""

    MIN_DB = -70.0
    MAX_DB = -6.0

    def __init__(self, color="cyan", height: float = 12, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs["height"] = dp(height)
        super().__init__(**kwargs)
        self._color_name = color
        self._target = 0.0
        self._shown = 0.0
        with self.canvas:
            self._track_color = Color(*hex_rgba("track"))
            self._track = RoundedRectangle(radius=[dp(6)] * 4, pos=self.pos, size=self.size)
            self._fill_color = Color(*hex_rgba(color))
            self._fill = RoundedRectangle(radius=[dp(6)] * 4, pos=self.pos, size=(dp(2), self.height))
        self.bind(pos=self._draw, size=self._draw)
        self._clock = Clock.schedule_interval(self._tick, 1 / 25.0)
        self._draw()

    def set_level(self, rms_db: float) -> None:
        self._target = max(0.0, min(1.0, (float(rms_db) - self.MIN_DB) / (self.MAX_DB - self.MIN_DB)))

    def _tick(self, dt):
        if abs(self._shown - self._target) < 0.002:
            return
        k = 0.65 if self._target > self._shown else 0.14
        self._shown += (self._target - self._shown) * min(1.0, dt * 25.0 * k + 0.05)
        self._draw()

    def _draw(self, *_):
        w, h = self.width, self.height
        self._track.pos = self.pos
        self._track.size = (w, h)
        self._track.radius = [h / 2.0] * 4
        fw = max(0.0, w * self._shown)
        self._fill.pos = self.pos
        self._fill.size = (max(dp(1), fw), h)
        self._fill.radius = [h / 2.0] * 4
        col = self._color_name
        if self._shown > 0.92:
            col = "red"
        elif self._shown > 0.80:
            col = "amber"
        self._fill_color.rgba = hex_rgba(col, 1.0 if fw > 0.5 else 0.0)


class StatusOrb(Widget):
    """Pulsing status indicator used on the dashboard."""

    def __init__(self, status: str = "ready", mode: Optional[str] = None, size: float = 72, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        px = dp(size)
        self.size = (px, px)
        self._status = status
        self._mode = mode
        self._phase = 0.0
        self._active = False
        self._color_name = "cyan"
        self._icon = Icon("power", "#04121C", size * 0.34)
        self.add_widget(self._icon)
        with self.canvas:
            self._halo_color = Color(*hex_rgba("cyan", 0.10))
            self._halo = Ellipse(pos=self.pos, size=self.size)
            self._ring2_color = Color(*hex_rgba("cyan", 0.0))
            self._ring2 = Line(width=dp(1.6))
            self._ring1_color = Color(*hex_rgba("cyan", 0.0))
            self._ring1 = Line(width=dp(2.0))
            self._ring_color = Color(*hex_rgba("cyan", 0.55))
            self._ring = Line(width=dp(2.4))
            self._core_color = Color(*hex_rgba("cyan"))
            self._core = Ellipse(pos=self.pos, size=self.size)
        self.bind(pos=self._redraw, size=self._redraw)
        self._clock = Clock.schedule_interval(self._tick, 1 / 30.0)
        self._apply_status()

    def set_status(self, status: str, mode: Optional[str] = None) -> None:
        if status == self._status and mode == self._mode:
            return
        changed = status != self._status
        self._status = status
        self._mode = mode
        if changed:
            self._phase = 0.0
        self._apply_status()

    def _apply_status(self) -> None:
        meta = STATUS_META.get(self._status, STATUS_META["ready"])
        self._color_name = meta["color"]
        icon = meta["icon"]
        if self._status == "listening" and self._mode == "light":
            icon = "camera"
        if self._status == "listening" and self._mode == "both":
            icon = "activity"
        if self._status == "transmitting" and self._mode == "light":
            icon = "bolt"
        self._icon.set_icon(icon)
        self._active = self._status in ("listening", "receiving", "decoding")
        self._burst = self._status in ("transmitting", "received", "error")
        if not self._active and not self._burst:
            self._ring1_color.rgba = (0, 0, 0, 0)
            self._ring2_color.rgba = (0, 0, 0, 0)
        self._redraw()

    def _redraw(self, *_):
        w, h = self.width, self.height
        cx, cy = self.x + w / 2.0, self.y + h / 2.0
        col = self._color_name
        core_r = w * 0.31
        ring_r = w * 0.415
        halo_r = w * 0.5
        self._core.pos = (cx - core_r, cy - core_r)
        self._core.size = (2 * core_r, 2 * core_r)
        self._core_color.rgba = hex_rgba(col, 0.96)
        self._ring.circle = (cx, cy, ring_r)
        self._ring_color.rgba = hex_rgba(col, 0.70)
        self._halo.pos = (cx - halo_r, cy - halo_r)
        self._halo.size = (2 * halo_r, 2 * halo_r)
        self._halo_color.rgba = hex_rgba(col, 0.10)
        self._icon.pos = (cx - self._icon.width / 2.0, cy - self._icon.height / 2.0)

    def _tick(self, dt):
        if not self._active and not self._burst:
            return
        speed = 0.75 if self._active else 1.7
        self._phase = (self._phase + dt * speed) % 1.0
        w, h = self.width, self.height
        cx, cy = self.x + w / 2.0, self.y + h / 2.0
        col = self._color_name
        if self._active:
            for k, ring, color in ((0.0, self._ring1, self._ring1_color), (0.5, self._ring2, self._ring2_color)):
                p = (self._phase + k) % 1.0
                r = w * (0.42 + 0.28 * p)
                ring.circle = (cx, cy, r)
                color.rgba = hex_rgba(col, 0.55 * (1.0 - p) ** 1.6)
        else:
            p = self._phase
            r = w * (0.42 + 0.26 * p)
            self._ring1.circle = (cx, cy, r)
            self._ring1_color.rgba = hex_rgba(col, 0.50 * (1.0 - p) ** 1.4)
            self._ring2_color.rgba = hex_rgba(col, 0.0)
        # gentle breathing halo
        breathe = 0.10 + 0.05 * math.sin(time.monotonic() * 2.2)
        self._halo_color.rgba = hex_rgba(col, breathe)


# ===========================================================================
# Data visualisation widgets
# ===========================================================================
class WaveformScope(Widget):
    """Smooth 64-sample waveform display (line or mirrored bars)."""

    N = 64

    def __init__(self, style: str = "line", color="cyan", height: float = 96, dim: bool = False, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs["height"] = dp(height)
        super().__init__(**kwargs)
        self._style = style
        self._color_name = color
        self._dim = dim
        self._target = np.zeros(self.N, dtype=np.float32)
        self._current = np.zeros(self.N, dtype=np.float32)
        self._last = np.zeros(self.N, dtype=np.float32)
        self._dirty = False
        with self.canvas:
            self._bg_color = Color(*hex_rgba("#060C1A", 0.92))
            self._bg = RoundedRectangle(radius=[dp(12)] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba("border", 0.9))
            self._border = Line(width=dp(1), rounded_rectangle=(self.x, self.y, self.width, self.height, dp(12)))
            self._grid_color = Color(*hex_rgba("border_hi", 0.35))
            self._grid_mid = Line(width=dp(1), dash=[dp(3), dp(5)])
            self._grid_top = Line(width=dp(1), dash=[dp(2), dp(7)])
            self._grid_bot = Line(width=dp(1), dash=[dp(2), dp(7)])
            self._glow_color = Color(*hex_rgba(color, 0.20 if not dim else 0.08))
            if style == "bars":
                self._glow_line = None
                self._glow_bars = Line(width=dp(8), cap="round", joint="round")
            else:
                self._glow_line = Line(width=dp(6), cap="round", joint="round")
                self._glow_bars = None
            self._main_color = Color(*hex_rgba(color, 0.95 if not dim else 0.55))
            if style == "bars":
                self._main = Line(width=dp(3.2), cap="round", joint="round")
            else:
                self._main = Line(width=dp(2.2), cap="round", joint="round")
        self.bind(pos=self._layout, size=self._layout)
        self._clock = Clock.schedule_interval(self._tick, 1 / 30.0)
        self._layout()

    def set_values(self, values: Sequence[float]) -> None:
        arr = np.asarray(values, dtype=np.float32).ravel()
        if arr.size == 0:
            arr = np.zeros(self.N, dtype=np.float32)
        if arr.size != self.N:
            x_old = np.linspace(0.0, 1.0, arr.size)
            x_new = np.linspace(0.0, 1.0, self.N)
            arr = np.interp(x_new, x_old, arr).astype(np.float32)
        arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)
        self._target = np.clip(arr, -1.0, 1.0)
        self._dirty = True

    def set_color(self, color: str) -> None:
        self._color_name = color
        self._glow_color.rgba = hex_rgba(color, 0.20 if not self._dim else 0.08)
        self._main_color.rgba = hex_rgba(color, 0.95 if not self._dim else 0.55)

    def _tick(self, dt):
        if not self._dirty:
            return
        delta = self._target - self._current
        self._current += delta * min(1.0, dt * 16.0)
        if float(np.max(np.abs(delta))) < 0.004:
            self._current = self._target.copy()
            self._dirty = False
        self._update_points()

    def _layout(self, *_):
        w, h = self.width, self.height
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._border.rounded_rectangle = (self.x, self.y, w, h, dp(12))
        cy = self.y + h / 2.0
        px0, px1 = self.x + dp(8), self.x + w - dp(8)
        if w <= 0:
            return
        self._grid_mid.points = [px0, cy, px1, cy]
        amp = (h / 2.0 - dp(14))
        self._grid_top.points = [px0, cy + amp, px1, cy + amp]
        self._grid_bot.points = [px0, cy - amp, px1, cy - amp]
        self._update_points()

    def _update_points(self):
        w, h = self.width, self.height
        if w <= 4 or h <= 4:
            return
        n = self.N
        cy = self.y + h / 2.0
        px0, px1 = self.x + dp(10), self.x + w - dp(10)
        usable_w = px1 - px0
        amp = (h / 2.0 - dp(14))
        vals = self._current
        if self._style == "bars":
            pts_glow: List[float] = []
            pts_main: List[float] = []
            for i in range(n):
                x = px0 + usable_w * (i + 0.5) / n
                half = max(dp(1.6), abs(float(vals[i])) * amp)
                pts_glow.extend((x, cy - half, x, cy + half))
                pts_main.extend((x, cy - half, x, cy + half))
            if self._glow_bars is not None:
                self._glow_bars.points = pts_glow
            self._main.points = pts_main
        else:
            pts = []
            for i in range(n):
                x = px0 + usable_w * i / (n - 1)
                y = cy + max(-1.0, min(1.0, float(vals[i]))) * amp
                pts.extend((x, y))
            if self._glow_line is not None:
                self._glow_line.points = pts
            self._main.points = pts


class CellStrip(Widget):
    """Preview of a light transmission: bright cells as cyan ticks on dark."""

    def __init__(self, color="purple", height: float = 44, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs["height"] = dp(height)
        super().__init__(**kwargs)
        self._color_name = color
        self._cells: List[bool] = []
        self._preamble = 0
        with self.canvas:
            self._bg_color = Color(*hex_rgba("#060C1A", 0.92))
            self._bg = RoundedRectangle(radius=[dp(10)] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba("border", 0.9))
            self._border = Line(width=dp(1), rounded_rectangle=(self.x, self.y, self.width, self.height, dp(10)))
            self._col = Color(*hex_rgba(color, 0.95))
        self.bind(pos=self._redraw, size=self._redraw)
        self._redraw()

    def set_cells(self, cells, preamble: int = 0) -> None:
        arr = np.asarray(cells, dtype=bool).ravel() if cells is not None and len(cells) else np.zeros(0, dtype=bool)
        self._cells = arr.tolist()
        self._preamble = int(preamble)
        self._redraw()

    def _redraw(self, *_):
        self.canvas.clear()
        self._bg_color = None
        with self.canvas:
            Color(*hex_rgba("#060C1A", 0.92))
            RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(10)] * 4)
            Color(*hex_rgba("border", 0.9))
            Line(width=dp(1), rounded_rectangle=(self.x, self.y, self.width, self.height, dp(10)))
            cells = self._cells
            if not cells or self.width <= dp(24):
                return
            pad_x = dp(10)
            x0 = self.x + pad_x
            usable = self.width - 2 * pad_x
            top = self.y + self.height - dp(9)
            bottom = self.y + dp(9)
            n = len(cells)
            # Subsample into columns of ~dp(2.6) so even 2-minute messages fit.
            cols = max(1, int(usable / dp(2.8)))
            if n <= cols:
                w = usable / n
                Color(*hex_rgba("track", 0.9))
                for i in range(n):
                    if not cells[i]:
                        Rectangle(pos=(x0 + i * w, bottom), size=(max(1.0, w - max(dp(0.6), 0.6)), top - bottom))
                Color(*hex_rgba(self._color_name, 0.95))
                for i in range(n):
                    if cells[i]:
                        col = "cyan" if i < self._preamble else self._color_name
                        Color(*hex_rgba(col, 0.9 if i < self._preamble else 0.95))
                        Rectangle(pos=(x0 + i * w, bottom), size=(max(1.0, w - max(dp(0.6), 0.6)), top - bottom))
            else:
                w = usable / cols
                Color(*hex_rgba("track", 0.9))
                for c in range(cols):
                    Rectangle(pos=(x0 + c * w, bottom), size=(max(1.0, w - 0.8), top - bottom))
                Color(*hex_rgba(self._color_name, 0.95))
                per = n / cols
                for c in range(cols):
                    a = int(c * per)
                    b = max(a + 1, int((c + 1) * per))
                    chunk = cells[a:b]
                    bright = sum(chunk) / len(chunk)
                    if bright > 0.02:
                        Color(*hex_rgba(self._color_name, 0.25 + 0.7 * bright))
                        Rectangle(pos=(x0 + c * w, bottom), size=(max(1.0, w - 0.8), (top - bottom) * (0.35 + 0.65 * bright)))


# ===========================================================================
# Background
# ===========================================================================
def _radial_texture(rgb: tuple, size: int = 128) -> Texture:
    """Soft radial glow sprite generated with NumPy (alpha fades to 0)."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    cx = (size - 1) / 2.0
    dist = np.sqrt((xx - cx) ** 2 + (yy - cx) ** 2) / cx
    alpha = np.clip(1.0 - dist, 0.0, 1.0) ** 2.4
    data = np.empty((size, size, 4), dtype=np.uint8)
    data[..., 0] = int(rgb[0] * 255)
    data[..., 1] = int(rgb[1] * 255)
    data[..., 2] = int(rgb[2] * 255)
    data[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    tex = Texture.create(size=(size, size), colorfmt="rgba")
    tex.blit_buffer(data.tobytes(), colorfmt="rgba", bufferfmt="ubyte")
    tex.mag_filter = "linear"
    tex.min_filter = "linear"
    return tex


def _vertical_gradient(top: tuple, bottom: tuple, steps: int = 64) -> Texture:
    rows = np.zeros((steps, 1, 4), dtype=np.uint8)
    for i in range(steps):
        f = i / float(steps - 1)
        for c in range(3):
            rows[i, 0, c] = int((bottom[c] * (1 - f) + top[c] * f) * 255)
        rows[i, 0, 3] = 255
    tex = Texture.create(size=(1, steps), colorfmt="rgba")
    tex.blit_buffer(rows.tobytes(), colorfmt="rgba", bufferfmt="ubyte")
    tex.mag_filter = "linear"
    tex.min_filter = "linear"
    return tex


class AnimatedBackground(Widget):
    """Deep navy gradient with a faint grid and slowly drifting glow orbs."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._t = 0.0
        self._grad = _vertical_gradient((0.047, 0.078, 0.165), (0.012, 0.018, 0.040))
        self._glow_cyan = _radial_texture((0.13, 0.83, 0.93))
        self._glow_purple = _radial_texture((0.66, 0.33, 0.97))
        self._glow_blue = _radial_texture((0.23, 0.51, 0.96))
        self._size = (0, 0)
        self._clock = Clock.schedule_interval(self._tick, 1 / 24.0)

    def _build(self):
        w, h = self.width, self.height
        if w <= 2 or h <= 2 or (w, h) == self._size:
            return
        self._size = (w, h)
        self.canvas.clear()
        with self.canvas:
            Color(1, 1, 1, 1)
            Rectangle(texture=self._grad, pos=self.pos, size=self.size)
            # grid
            grid = dp(56)
            Color(0.35, 0.55, 0.92, 0.045)
            x = self.x
            while x <= self.x + w:
                Line(points=[x, self.y, x, self.y + h], width=1)
                x += grid
            y = self.y
            while y <= self.y + h:
                Line(points=[self.x, y, self.x + w, y], width=1)
                y += grid
            # glow orbs (positions updated every tick)
            gw = max(w, h) * 0.78
            self._orb_size = (gw, gw)
            self._orb1_color = Color(1, 1, 1, 0.20)
            self._orb1 = Rectangle(texture=self._glow_cyan, pos=(0, 0), size=self._orb_size)
            self._orb2_color = Color(1, 1, 1, 0.20)
            self._orb2 = Rectangle(texture=self._glow_purple, pos=(0, 0), size=self._orb_size)
            self._orb3_color = Color(1, 1, 1, 0.14)
            self._orb3 = Rectangle(texture=self._glow_blue, pos=(0, 0), size=self._orb_size)
        self._update_orbs()

    def _update_orbs(self):
        if not hasattr(self, "_orb1"):
            return
        w, h = self.size
        gw, gh = self._orb_size
        t = self._t
        self._orb1.pos = (w * 0.55 + math.sin(t * 0.22) * w * 0.10 - gw / 2.0,
                          h * 0.42 + math.cos(t * 0.17) * h * 0.08 - gh / 2.0)
        self._orb2.pos = (-gw * 0.28 + math.cos(t * 0.19) * w * 0.08,
                          -gh * 0.20 + math.sin(t * 0.23) * h * 0.10)
        self._orb3.pos = (w * 0.18 + math.sin(t * 0.14 + 1.6) * w * 0.10,
                          h * 0.70 + math.cos(t * 0.20 + 0.7) * h * 0.08)
        self._orb1_color.rgba = (1, 1, 1, 0.20 + 0.03 * math.sin(t * 0.6))
        self._orb2_color.rgba = (1, 1, 1, 0.19 + 0.03 * math.sin(t * 0.5 + 1.2))

    def _tick(self, dt):
        self._t += dt
        if self.width > 2 and self.height > 2 and (self.width, self.height) != self._size:
            self._build()
        self._update_orbs()


# ===========================================================================
# Camera preview
# ===========================================================================
class CameraPreview(Widget):
    """Shows the receiver camera image with a centre-zone reticle."""

    def __init__(self, height: float = 210, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs["height"] = dp(height)
        super().__init__(**kwargs)
        self._texture: Optional[Texture] = None
        self._frame_shape = None
        self._placeholder = "Camera preview\nPress Start Camera"
        self._has_image = False
        with self.canvas:
            self._bg_color = Color(*hex_rgba("#050A16", 0.96))
            self._bg = RoundedRectangle(radius=[dp(14)] * 4, pos=self.pos, size=self.size)
            self._img_color = Color(1, 1, 1, 0.0)
            self._img = Rectangle(pos=self.pos, size=(1, 1), texture=None)
            self._roi_color = Color(*hex_rgba("cyan", 0.85))
            self._roi = Line(width=dp(2.2), cap="round")
            self._border_color = Color(*hex_rgba("border", 0.9))
            self._border = Line(width=dp(1), rounded_rectangle=(self.x, self.y, self.width, self.height, dp(14)))
        self._placeholder_label = AutoLabel(text=self._placeholder, font_name=FONT_MED, font_size=sp(13),
                                           color=hex_rgba("text_muted"), halign="center", valign="middle")
        self.add_widget(self._placeholder_label)
        self._placeholder_label.bind(width=self._place_label, texture_size=self._place_label)
        self.bind(pos=self._layout, size=self._layout)
        self._layout()

    def set_frame(self, frame: np.ndarray) -> None:
        """Display an RGB uint8 frame from the camera worker."""
        if frame is None:
            return
        h, w = frame.shape[:2]
        data = np.ascontiguousarray(frame[::-1]).tobytes()  # flip: texture row 0 is the bottom
        if self._texture is None or self._frame_shape != (h, w):
            self._texture = Texture.create(size=(w, h), colorfmt="rgb")
            self._texture.mag_filter = "linear"
            self._texture.min_filter = "linear"
            self._frame_shape = (h, w)
            self._img.texture = self._texture
        try:
            self._texture.blit_buffer(data, colorfmt="rgb", bufferfmt="ubyte")
        except Exception:
            return
        self._has_image = True
        self._img_color.rgba = (1, 1, 1, 1)
        self._placeholder_label.opacity = 0
        self._layout()

    def clear(self) -> None:
        self._has_image = False
        self._img_color.rgba = (1, 1, 1, 0)
        self._placeholder_label.opacity = 1
        self._layout()

    def _place_label(self, *_):
        lbl = self._placeholder_label
        lbl.pos = (self.x + (self.width - lbl.width) / 2.0, self.y + (self.height - lbl.height) / 2.0)

    def _layout(self, *_):
        w, h = self.width, self.height
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._border.rounded_rectangle = (self.x, self.y, w, h, dp(14))
        # image fitted inside the widget (keep aspect ratio)
        if self._has_image and self._frame_shape is not None:
            fh, fw = self._frame_shape
            scale = min(w / float(fw), h / float(fh))
            dw, dh = fw * scale, fh * scale
            ix, iy = self.x + (w - dw) / 2.0, self.y + (h - dh) / 2.0
            self._img.pos = (ix, iy)
            self._img.size = (dw, dh)
            # reticle around the centre 50% x 50% zone the receiver analyses
            rx0, rx1 = ix + dw * 0.25, ix + dw * 0.75
            ry0, ry1 = iy + dh * 0.25, iy + dh * 0.75
            arm = min(dw, dh) * 0.12
            pts: List[float] = []
            for (cx, cy, sx, sy) in ((rx0, ry0, 1, 1), (rx1, ry0, -1, 1), (rx0, ry1, 1, -1), (rx1, ry1, -1, -1)):
                pts.extend((cx + sx * arm, cy, cx, cy, cx, cy + sy * arm))
            self._roi.points = pts
            self._roi_color.rgba = hex_rgba("cyan", 0.85)
        else:
            self._roi.points = []
            self._roi_color.rgba = (0, 0, 0, 0)
        self._place_label()


# ===========================================================================
# Toasts & modal host
# ===========================================================================
class _ToastCard(BoxLayout):
    def __init__(self, text: str, kind: str = "info", max_width: float = 520, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("orientation", "horizontal")
        super().__init__(spacing=dp(10), **kwargs)
        color = tag_color(kind)
        self.padding = [dp(14), dp(10), dp(16), dp(10)]
        self._max_width = max_width
        self._settled = False
        self._target_y = 0.0
        self._icon = Icon({"info": "info", "success": "check_circle", "error": "close", "warn": "bolt"}.get(kind, "info"),
                          color, 18)
        self.add_widget(self._icon)
        self._label = AutoLabel(text=text, font_name=FONT_SEMI, font_size=sp(13.5), color=hex_rgba("text"),
                                halign="left", valign="middle", size_hint=(None, None))
        self.add_widget(self._label)
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba("surface_2", 0.98))
            self._bg = RoundedRectangle(radius=[dp(14)] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba(color, 0.75))
            self._border = Line(width=dp(1.2), rounded_rectangle=(self.x, self.y, self.width, self.height, dp(14)))
        self.bind(pos=self._sync, size=self._sync)
        self._label.bind(texture_size=self._on_label_texture)
        self._apply_width()

    def _apply_width(self) -> None:
        tw = measure_text(self._label.text, FONT_SEMI, 13.5)[0]
        inner_max = max(dp(140), self._max_width - dp(30) - dp(28))
        if tw <= inner_max:
            self._label.text_size = (None, None)
            self._label.width = tw + dp(2)
        else:
            self._label.text_size = (inner_max, None)
            self._label.width = inner_max
        self._on_label_texture()

    def _on_label_texture(self, *_):
        lh = self._label.texture_size[1] or dp(18)
        content_h = max(dp(18), lh)
        new_h = content_h + dp(20)
        new_w = self._label.width + dp(28) + dp(30)
        if abs(new_h - self.height) > 0.5 or abs(new_w - self.width) > 0.5:
            self.height = new_h
            self.width = new_w
            parent = self.parent
            if parent is not None and hasattr(parent, "_relayout_after_resize"):
                parent._relayout_after_resize()

    def _sync(self, *_):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._border.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(14))


class ToastHost(FloatLayout):
    """Stack of transient notifications at the top of the window."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._toasts: List[Widget] = []
        self._dismiss_events: dict = {}

    def on_touch_down(self, touch):
        return False

    def show(self, text: str, kind: str = "info", duration: float = 3.0) -> None:
        text = str(text).strip()
        if not text:
            return
        # Keep at most two toasts on screen.
        while len(self._toasts) >= 2:
            self._remove(self._toasts[0])
        width = self.width if self.width > 50 else Window.width
        card = _ToastCard(text, kind, max_width=min(dp(560), max(dp(200), width - dp(24))))
        self.add_widget(card)
        self._toasts.append(card)
        card.opacity = 0.0
        self._layout_toasts()
        start_y = card._target_y
        card.y = start_y + dp(18)
        anim_in = Animation(opacity=1.0, y=start_y, d=0.2, t="out_quad")
        anim_in.bind(on_complete=lambda *_: setattr(card, "_settled", True))
        anim_in.start(card)
        ev = Clock.schedule_once(lambda dt: self._dismiss(card), duration)
        self._dismiss_events[card] = ev

    def _layout_toasts(self):
        y = (self.height if self.height > 50 else Window.height) - dp(14)
        width = self.width if self.width > 50 else Window.width
        for card in reversed(self._toasts):
            y -= card.height
            card._target_y = y
            card.x = (width - card.width) / 2.0
            if card._settled:
                card.y = y
            y -= dp(8)

    def _relayout_after_resize(self):
        # Called when a toast's measured size changes: settle positions again.
        y = (self.height if self.height > 50 else Window.height) - dp(14)
        width = self.width if self.width > 50 else Window.width
        for card in reversed(self._toasts):
            y -= card.height
            card._target_y = y
            card.x = (width - card.width) / 2.0
            card.y = y
            y -= dp(8)

    def _dismiss(self, card) -> None:
        if card not in self._toasts:
            return
        ev = self._dismiss_events.pop(card, None)
        if ev is not None:
            ev.cancel()
        card.opacity = 1.0
        anim = Animation(opacity=0.0, d=0.2, t="in_quad")
        anim.bind(on_complete=lambda *_: self._remove(card))
        anim.start(card)

    def _remove(self, card) -> None:
        ev = self._dismiss_events.pop(card, None)
        if ev is not None:
            ev.cancel()
        if card in self._toasts:
            self._toasts.remove(card)
        if card.parent is self:
            self.remove_widget(card)
        self._layout_toasts()


class ModalHost(FloatLayout):
    """In-window modal overlay: select lists and confirm dialogs.

    Using our own overlay (instead of Kivy's Popup) keeps the dark theme and
    avoids platform-specific Popup styling issues.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._visible = False
        self._card: Optional[Widget] = None
        self._on_close: Optional[Callable] = None
        self._anchor: Optional[Widget] = None
        with self.canvas.before:
            self._dim_color = Color(0.0, 0.02, 0.06, 0.0)
            self._dim = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        self._dim.pos = self.pos
        self._dim.size = self.size

    @property
    def is_open(self) -> bool:
        return self._visible

    # -------------------------------------------------------------- plumbing
    def _open(self, card: Widget, on_close: Optional[Callable] = None) -> None:
        self._close_internal()
        self._visible = True
        self._on_close = on_close
        self._card = card
        anchor = FloatLayout(size_hint=(1, 1))
        anchor.add_widget(card)
        self._anchor = anchor
        self.add_widget(anchor)
        self._dim_color.rgba = (0.0, 0.02, 0.06, 0.64)
        card.opacity = 0.0
        Animation(opacity=1.0, d=0.16, t="out_quad").start(card)

    def _close_internal(self) -> None:
        if self._anchor is not None:
            self.remove_widget(self._anchor)
        self._anchor = None
        self._card = None
        self._visible = False
        self._dim_color.rgba = (0.0, 0.02, 0.06, 0.0)
        self._on_close = None

    def close(self, notify: bool = True) -> None:
        was = self._visible
        cb = self._on_close
        self._close_internal()
        if was and notify and cb is not None:
            cb()

    # ------------------------------------------------------------------ API
    def show_select(self, title: str, options: Sequence[tuple], selected=None,
                    on_select: Optional[Callable] = None, subtitle: str = "") -> None:
        """Show a list of ``(value, label)`` options."""
        width = min(dp(460), max(dp(260), (self.width or Window.width) - dp(40)))
        card = Card(bg="surface_2", border="border_hi", radius=18, padding=(dp(18), dp(16)), spacing=dp(10), width=width)
        card.size_hint = (None, None)
        header = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(34), spacing=dp(8))
        header.add_widget(FitLabel(text=title, font_name=FONT_BOLD, font_size=sp(19), color=hex_rgba("text")))
        close_btn = IconButton("close", "text_dim", 32, 16, on_click=lambda *_: self.close())
        header.add_widget(close_btn)
        card.add_widget(header)
        if subtitle:
            card.add_widget(AutoLabel(text=subtitle, font_name=FONT_MED, font_size=sp(13), color=hex_rgba("text_dim")))
        card.add_widget(HLine())

        box = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None)
        box.bind(minimum_height=box.setter("height"))
        max_h = max(dp(140), (self.height or Window.height) * 0.56)
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3), bar_color=hex_rgba("cyan", 0.5),
                            bar_inactive_color=hex_rgba("border_hi", 0.4), size_hint_y=None, height=dp(44))
        scroll.add_widget(box)
        for value, label in options:
            row = _OptionRow(str(label), selected=(value == selected))
            row._callback = lambda *_args, v=value: self._select_value(v, on_select)
            box.add_widget(row)

        def _sync_scroll(*_):
            scroll.height = min(max_h, max(dp(44), box.minimum_height + dp(2)))

        box.bind(minimum_height=_sync_scroll)
        _sync_scroll()
        card.add_widget(scroll)
        card.pos_hint = {"center_x": 0.5, "center_y": 0.5}
        self._open(card)

    def _select_value(self, value, on_select) -> None:
        self._close_internal()
        if on_select is not None:
            on_select(value)

    def show_confirm(self, title: str, message: str, confirm_text: str = "Confirm", cancel_text: str = "Cancel",
                     on_confirm: Optional[Callable] = None, danger: bool = False, on_cancel: Optional[Callable] = None) -> None:
        width = min(dp(440), max(dp(260), self.width - dp(40)))
        card = Card(bg="surface_2", border="border_hi", radius=18, padding=(dp(20), dp(18)), spacing=dp(12), width=width)
        card.size_hint = (None, None)
        card.add_widget(FitLabel(text=title, font_name=FONT_BOLD, font_size=sp(20), color=hex_rgba("text")))
        card.add_widget(AutoLabel(text=message, font_name=FONT_MED, font_size=sp(14), color=hex_rgba("text_dim")))

        def _go(*_):
            self._close_internal()
            if on_confirm is not None:
                on_confirm()

        def _cancel(*_):
            self._close_internal()
            if on_cancel is not None:
                on_cancel()

        row = BoxLayout(orientation="horizontal", spacing=dp(10), size_hint_y=None, height=dp(46))
        row.add_widget(GlowButton(cancel_text, variant="ghost", height=44, size_hint_x=1, on_click=_cancel))
        row.add_widget(GlowButton(confirm_text, variant="danger" if danger else "primary", height=44, size_hint_x=1,
                                  on_click=_go))
        card.add_widget(row)
        card.pos_hint = {"center_x": 0.5, "center_y": 0.5}
        self._open(card, on_close=on_cancel)

    def show_message(self, title: str, message: str, button_text: str = "Got it", on_close: Optional[Callable] = None,
                     icon: str = "info", color: str = "cyan") -> None:
        width = min(dp(440), max(dp(260), self.width - dp(40)))
        card = Card(bg="surface_2", border="border_hi", radius=18, padding=(dp(20), dp(18)), spacing=dp(12), width=width)
        card.size_hint = (None, None)
        row = BoxLayout(orientation="horizontal", spacing=dp(12), size_hint_y=None)
        row.bind(minimum_height=row.setter("height"))
        row.add_widget(IconBadge(icon, color, 40, radius=12))
        row.add_widget(AutoLabel(text=title, font_name=FONT_BOLD, font_size=sp(19), color=hex_rgba("text")))
        card.add_widget(row)
        card.add_widget(AutoLabel(text=message, font_name=FONT_MED, font_size=sp(14), color=hex_rgba("text_dim")))
        btn = GlowButton(button_text, variant="primary", height=44, size_hint_x=1,
                         on_click=lambda *_: (self._close_internal(), on_close() if on_close else None))
        card.add_widget(btn)
        card.pos_hint = {"center_x": 0.5, "center_y": 0.5}
        self._open(card, on_close=on_close)

    # ---------------------------------------------------------------- touches
    def on_touch_down(self, touch):
        if not self._visible:
            return False
        # A tap on the dimmed area outside the card closes the modal (cancel).
        if self._card is not None and not self._card.collide_point(*touch.pos):
            self.close()
            return True
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        return self._visible

    def on_touch_up(self, touch):
        return self._visible


class _OptionRow(HoverMixin, ButtonBehavior, BoxLayout):
    """One selectable row inside the select modal."""

    def __init__(self, text: str, selected: bool = False, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("orientation", "horizontal")
        super().__init__(spacing=dp(8), **kwargs)
        self.padding = [dp(12), dp(10), dp(12), dp(10)]
        self._selected = selected
        self._hover = False
        self._hover_bound = False
        self._callback = None
        self._label = AutoLabel(text=text, font_name=FONT_MED, font_size=sp(14.5),
                                color=hex_rgba("cyan" if selected else "text"), halign="left", valign="middle",
                                size_hint=(1, None))
        self.add_widget(self._label)
        self._check = Icon("check", "cyan", 17)
        self._check.opacity = 1.0 if selected else 0.0
        self.add_widget(self._check)
        self.bind(minimum_height=self.setter("height"))
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba("cyan", 0.10 if selected else 0.0))
            self._bg = RoundedRectangle(radius=[dp(10)] * 4, pos=self.pos, size=self.size)
        self.bind(pos=self._sync, size=self._sync, state=self._sync_colors)
        self._init_hover()
        self._sync()

    def _sync(self, *_):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._check.pos = (self.x + self.width - dp(28), self.y + (self.height - self._check.height) / 2.0)

    def _on_hover_changed(self):
        self._sync_colors()

    def _sync_colors(self, *_):
        active = self._hover or self.state == "down"
        self._bg_color.rgba = hex_rgba("cyan" if self._selected else "surface_3", 0.10 if self._selected else (0.8 if active else 0.0))

    def on_release(self):
        if self._callback is not None:
            self._callback(self)


# ===========================================================================
# Text input
# ===========================================================================
class NeonTextInput(TextInput):
    """Dark rounded text box that fits the EchoLink theme."""

    def __init__(self, hint: str = "", height: float = 96, **kwargs):
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_active", "")
        kwargs.setdefault("foreground_color", hex_rgba("text"))
        kwargs.setdefault("hint_text_color", hex_rgba("text_muted"))
        kwargs.setdefault("cursor_color", hex_rgba("cyan"))
        kwargs.setdefault("selection_color", hex_rgba("cyan", 0.30))
        kwargs.setdefault("font_name", FONT_MED)
        kwargs.setdefault("font_size", sp(15))
        kwargs.setdefault("multiline", True)
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(height))
        kwargs.setdefault("padding", [dp(12), dp(10), dp(12), dp(10)])
        super().__init__(hint_text=hint, **kwargs)
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba("surface", 0.95))
            self._bg_rect = RoundedRectangle(radius=[dp(12)] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba("border", 0.9))
            self._border_line = Line(width=dp(1.1), rounded_rectangle=(self.x, self.y, self.width, self.height, dp(12)))
        self.bind(pos=self._sync_input, size=self._sync_input, focus=self._sync_focus)
        self._sync_input()

    def _sync_input(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._border_line.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(12))

    def _sync_focus(self, *_):
        focused = bool(self.focus)
        self._border_color.rgba = hex_rgba("cyan" if focused else "border", 0.95 if focused else 0.9)
        self._bg_color.rgba = hex_rgba("surface_2" if focused else "surface", 0.95)
