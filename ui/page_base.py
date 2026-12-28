"""Shared base class and small layout helpers for EchoLink pages."""

from __future__ import annotations

from kivy.metrics import dp
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.widget import Widget

from .theme import hex_rgba
from .widgets import PageHeader


def vcenter(widget, fill_x: bool = False):
    """Wrap a widget so a horizontal BoxLayout centres it vertically.

    Kivy's BoxLayout puts fixed-height children at the bottom of a row.
    This AnchorLayout wrapper fills the row height and centres the child.
    """
    wrap = AnchorLayout(anchor_x="center" if fill_x else "left", anchor_y="center")
    if fill_x:
        wrap.size_hint_x = 1
    else:
        wrap.size_hint_x = None
        wrap.width = widget.width
        widget.bind(width=lambda *_args, w=widget, a=wrap: setattr(a, "width", w.width))
    wrap.add_widget(widget)
    return wrap


def row(*children, height: float = 44, spacing: float = 8, **kwargs):
    """A horizontal BoxLayout row with a fixed height."""
    box = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(height), spacing=dp(spacing), **kwargs)
    for child in children:
        box.add_widget(child)
    return box


def spacer(width: float | None = None, height: float | None = None):
    """An invisible resizing spacer."""
    if width is not None and height is not None:
        return Widget(size_hint=(None, None), size=(dp(width), dp(height)))
    if width is not None:
        return Widget(size_hint=(None, 1), width=dp(width))
    if height is not None:
        return Widget(size_hint=(1, None), height=dp(height))
    return Widget()


class BasePage(BoxLayout):
    """A scrollable page with a title header. Subclasses fill ``self.body``."""

    name = ""
    title = ""
    subtitle = ""

    def __init__(self, app, **kwargs):
        super().__init__(orientation="vertical", size_hint=(1, 1), **kwargs)
        self.app = app
        self.padding = [dp(18), dp(14), dp(18), dp(16)]
        self.spacing = dp(12)
        self.header = PageHeader(self.title, self.subtitle)
        self.add_widget(self.header)
        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(3),
                                 bar_color=hex_rgba("cyan", 0.5),
                                 bar_inactive_color=hex_rgba("border_hi", 0.4))
        self.body = BoxLayout(orientation="vertical", spacing=dp(12), size_hint_y=None,
                              padding=[0, 0, dp(4), dp(4)])
        self.body.bind(minimum_height=self.body.setter("height"))
        self.scroll.add_widget(self.body)
        self.add_widget(self.scroll)
        self.build()

    def build(self):
        """Create page widgets (called once after construction)."""

    def add(self, widget):
        self.body.add_widget(widget)
        return widget

    def on_enter(self):
        """Called when the page becomes visible."""

    def on_leave(self):
        """Called when the page is hidden."""
