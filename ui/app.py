"""EchoLink application shell: window layout, navigation and engine wiring.

The pages in ``ui/page_*.py`` only draw the interface and call small methods
on the app object.  This module connects those calls to the real sound and
light engines in ``core/``:

* navigation between pages (sidebar on desktop, bottom tab bar on mobile),
* sending and receiving over sound and light,
* status handling (Ready, Listening, Transmitting, Receiving, Decoding,
  Message Received, Transmission Error),
* message history (SQLite), settings (JSON), toasts and dialog boxes,
* the full-screen sender overlay for screen-flash light transmission,
* Android runtime permission requests (microphone, camera).

Every engine callback runs in a worker thread.  It is moved to the Kivy main
thread with ``Clock.schedule_once`` before any widget is touched, so the
interface never freezes and never crashes from a thread problem.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Dict, Optional

from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.graphics import Color, Line, Rectangle, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label

from core import __version__, protocol
from core.audio_encoder import AudioConfig
from core.audio_receiver import AudioReceiver
from core.audio_transmitter import AudioTransmitter
from core.errors import ReceiverError
from core.light_encoder import LightConfig, encode_message as encode_light_message
from core.light_receiver import LightReceiver
from core.light_transmitter import LightTransmitter
from core.message_history import MessageHistory
from core.paths import is_android
from core.settings_store import SettingsStore

from .page_base import vcenter
from .page_dashboard import DashboardPage
from .page_history import HistoryPage
from .page_light import LightPage
from .page_settings import SettingsPage
from .page_sound import SoundPage
from .page_visualizer import VisualizerPage
from .theme import (
    FONT_BOLD,
    FONT_LOGO,
    FONT_MED,
    FONT_SEMI,
    ensure_fonts,
    hex_rgba,
)
from .widgets import (
    AnimatedBackground,
    FitLabel,
    HLine,
    HoverMixin,
    Icon,
    LogoMark,
    ModalHost,
    SectionLabel,
    ToastHost,
)

log = logging.getLogger("echolink.app")

# Page order and navigation metadata: (key, label, icon)
NAV_ITEMS = (
    ("home", "Home", "home"),
    ("sound", "Sound", "sound"),
    ("light", "Light", "bolt"),
    ("visualizer", "Signals", "activity"),
    ("history", "History", "history"),
    ("settings", "Settings", "settings"),
)

# Desktop layout (sidebar) is used from this window width upward.
SIDEBAR_BREAKPOINT = dp(860)

STATUS_DETAILS = {
    "ready": "Idle. Send a message or start receiving.",
    "transmitting": "Sending the message now.",
    "receiving": "Signal detected - capturing.",
    "decoding": "Decoding the signal...",
    "received": "Message received.",
}

# How long a "Message Received" or "Transmission Error" status stays visible.
RECEIVED_STATUS_SECONDS = 2.6
ERROR_STATUS_SECONDS = 4.5


# ===========================================================================
# Navigation button
# ===========================================================================
class NavButton(HoverMixin, ButtonBehavior, BoxLayout):
    """Sidebar / bottom-bar navigation item with an active state."""

    def __init__(self, key: str, title: str, icon: str, on_press: Callable[[str], None],
                 compact: bool = False, **kwargs):
        if compact:
            kwargs.setdefault("orientation", "vertical")
            kwargs.setdefault("size_hint_x", 1)
            kwargs.setdefault("size_hint_y", None)
            kwargs["height"] = dp(58)
            kwargs.setdefault("padding", [0, dp(6), 0, dp(4)])
            kwargs.setdefault("spacing", dp(1))
        else:
            kwargs.setdefault("orientation", "horizontal")
            kwargs.setdefault("size_hint_x", 1)
            kwargs.setdefault("size_hint_y", None)
            kwargs["height"] = dp(46)
            kwargs.setdefault("padding", [dp(10), 0, dp(10), 0])
            kwargs.setdefault("spacing", dp(10))
        super().__init__(**kwargs)
        self.key = key
        self._callback = on_press
        self._active = False
        self._hover = False
        self._hover_bound = False
        self._radius = dp(12)
        self._compact = compact

        self._icon = Icon(icon, "text_dim", 20 if compact else 19)
        self._label = FitLabel(text=title, font_name=FONT_SEMI, font_size=sp(13 if compact else 15),
                               color=hex_rgba("text_dim"))

        if compact:
            icon_wrap = AnchorLayout(anchor_x="center", anchor_y="center", size_hint=(1, None), height=dp(24))
            icon_wrap.add_widget(self._icon)
            label_wrap = AnchorLayout(anchor_x="center", anchor_y="center", size_hint=(1, None), height=dp(18))
            label_wrap.add_widget(self._label)
            self.add_widget(icon_wrap)
            self.add_widget(label_wrap)
        else:
            icon_wrap = AnchorLayout(anchor_x="center", anchor_y="center", size_hint=(None, 1), width=dp(26))
            icon_wrap.add_widget(self._icon)
            label_wrap = AnchorLayout(anchor_x="left", anchor_y="center", size_hint=(1, 1))
            label_wrap.add_widget(self._label)
            self.add_widget(icon_wrap)
            self.add_widget(label_wrap)

        with self.canvas.before:
            self._bg_color = Color(*hex_rgba("cyan", 0.0))
            self._bg_rect = RoundedRectangle(radius=[self._radius] * 4, pos=self.pos, size=self.size)
            self._border_color = Color(*hex_rgba("cyan", 0.0))
            self._border_line = Line(width=dp(1.1), rounded_rectangle=(self.x, self.y, self.width, self.height, self._radius))
        self.bind(pos=self._sync_canvas, size=self._sync_canvas, state=self._sync_colors)
        self._init_hover()
        self._sync_canvas()
        self._sync_colors()

    def _sync_canvas(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._border_line.rounded_rectangle = (self.x, self.y, self.width, self.height, self._radius)

    def _on_hover_changed(self) -> None:
        self._sync_colors()

    def set_active(self, active: bool) -> None:
        if active != self._active:
            self._active = bool(active)
            self._sync_colors()

    def _sync_colors(self, *_):
        hovered = self._hover or self.state == "down"
        if self._active:
            bg, border, fg = hex_rgba("cyan", 0.15), hex_rgba("cyan", 0.60), "cyan"
        elif hovered:
            bg, border, fg = hex_rgba("surface_2", 0.95), hex_rgba("border", 0.75), "text"
        else:
            bg, border, fg = hex_rgba("surface", 0.0), hex_rgba("border", 0.0), "text_dim"
        self._bg_color.rgba = bg
        self._border_color.rgba = border
        self._label.color = hex_rgba(fg)
        self._icon.set_color(fg)

    def on_release(self):
        if self._callback is not None:
            self._callback(self.key)


# ===========================================================================
# Sidebar and bottom bar
# ===========================================================================
class Sidebar(BoxLayout):
    """Left navigation panel shown on wide windows."""

    def __init__(self, buttons: Dict[str, NavButton], **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("size_hint", (None, 1))
        kwargs["width"] = dp(224)
        kwargs.setdefault("padding", [dp(14), dp(20), dp(14), dp(16)])
        kwargs.setdefault("spacing", dp(6))
        super().__init__(**kwargs)
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba("surface", 0.86))
            self._bg_rect = Rectangle(pos=self.pos, size=self.size)
            self._line_color = Color(*hex_rgba("border", 0.9))
            self._line = Line(points=[self.right, self.y, self.right, self.top], width=dp(1))
        self.bind(pos=self._sync, size=self._sync)

        header = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(56), spacing=dp(10))
        logo = LogoMark(size=42)
        header.add_widget(vcenter(logo))
        col = BoxLayout(orientation="vertical", size_hint_x=1, spacing=0)
        col.add_widget(vcenter(FitLabel(text="EchoLink", font_name=FONT_LOGO, font_size=sp(20),
                                        color=hex_rgba("text"))))
        col.add_widget(FitLabel(text="OFFLINE COMMS", font_name=FONT_SEMI, font_size=sp(10),
                                color=hex_rgba("text_muted")))
        header.add_widget(col)
        self.add_widget(header)
        self.add_widget(HLine())
        self.add_widget(SectionLabel("NAVIGATION"))
        for key, label, icon in NAV_ITEMS:
            self.add_widget(buttons[key])
        self.add_widget(Label())  # flexible spacer pushes the footer down
        self.add_widget(HLine())
        self.add_widget(FitLabel(text=f"Version {__version__}", font_name=FONT_MED, font_size=sp(12),
                                 color=hex_rgba("text_muted")))
        self.add_widget(FitLabel(text="Sound + Light · No Internet", font_name=FONT_MED, font_size=sp(11),
                                 color=hex_rgba("text_muted")))

    def _sync(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._line.points = [self.right, self.y, self.right, self.top]


class BottomBar(BoxLayout):
    """Bottom tab bar shown on narrow (phone-size) windows."""

    def __init__(self, buttons: Dict[str, NavButton], **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint", (1, None))
        kwargs["height"] = dp(64)
        kwargs.setdefault("padding", [dp(6), dp(2), dp(6), dp(4)])
        kwargs.setdefault("spacing", dp(4))
        super().__init__(**kwargs)
        with self.canvas.before:
            self._bg_color = Color(*hex_rgba("surface", 0.96))
            self._bg_rect = Rectangle(pos=self.pos, size=self.size)
            self._line_color = Color(*hex_rgba("border", 0.9))
            self._line = Line(points=[self.x, self.top, self.right, self.top], width=dp(1))
        self.bind(pos=self._sync, size=self._sync)
        for key, _label, _icon in NAV_ITEMS:
            self.add_widget(buttons[key])

    def _sync(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._line.points = [self.x, self.top, self.right, self.top]


# ===========================================================================
# Full-screen overlay for screen-flash light transmission and countdown
# ===========================================================================
class LightOverlay(FloatLayout):
    """Covers the whole window during light transmission (screen flash mode).

    * Countdown mode: dark screen with a large number and a short hint.
    * Flash mode: pure white or pure black screen with no text, so the
      receiving camera sees clean light cells.
    * Hidden: fully transparent and does not accept touches.
    """

    def __init__(self, app, **kwargs):
        super().__init__(**kwargs)
        self.app = app
        self._mode = "hidden"
        with self.canvas.before:
            self._bg_color = Color(0, 0, 0, 0)
            self._bg_rect = Rectangle(pos=self.pos, size=self.size)
        self.count_label = Label(text="", font_name=FONT_BOLD, font_size=sp(150),
                                 color=hex_rgba("cyan_bright"), halign="center", valign="middle",
                                 size_hint=(1, None), height=dp(190), pos_hint={"center_y": 0.60},
                                 opacity=0.0)
        self.hint_label = Label(text="", font_name=FONT_SEMI, font_size=sp(18),
                                color=hex_rgba("text"), halign="center", valign="middle",
                                size_hint=(1, None), height=dp(80), pos_hint={"center_y": 0.36},
                                opacity=0.0)
        self.add_widget(self.count_label)
        self.add_widget(self.hint_label)
        self.bind(pos=self._sync, size=self._sync_size)
        self._sync()

    def _sync(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size

    def _sync_size(self, *_):
        self._sync()
        self.count_label.text_size = (self.width, None)
        self.hint_label.text_size = (self.width, None)

    @property
    def mode(self) -> str:
        return self._mode

    def show_countdown(self, number: int) -> None:
        self._mode = "countdown"
        self._bg_color.rgba = (0.0, 0.0, 0.0, 1.0)
        self.count_label.text = str(int(number))
        self.count_label.opacity = 1.0
        self.hint_label.text = "Get ready...\nPoint the other device's camera at this screen."
        self.hint_label.opacity = 1.0

    def start_flash(self) -> None:
        self._mode = "flash"
        self._bg_color.rgba = (0.0, 0.0, 0.0, 1.0)
        self.count_label.opacity = 0.0
        self.hint_label.opacity = 0.0

    def set_flash(self, bright: bool) -> None:
        if self._mode == "flash":
            self._bg_color.rgba = (1.0, 1.0, 1.0, 1.0) if bright else (0.0, 0.0, 0.0, 1.0)

    def hide(self) -> None:
        self._mode = "hidden"
        self._bg_color.rgba = (0.0, 0.0, 0.0, 0.0)
        self.count_label.opacity = 0.0
        self.hint_label.opacity = 0.0

    # Tap during countdown or transmission stops the light transmission.
    def on_touch_down(self, touch):
        if self._mode == "hidden":
            return False
        self.app.stop_light()
        return True

    def on_touch_move(self, touch):
        return self._mode != "hidden"

    def on_touch_up(self, touch):
        return self._mode != "hidden"


# ===========================================================================
# Root layout
# ===========================================================================
class EchoLinkRoot(FloatLayout):
    """Background, navigation, page container, toasts, dialogs and overlay."""

    def __init__(self, app, **kwargs):
        super().__init__(**kwargs)
        self.app = app
        self._desktop: Optional[bool] = None
        self._page_name: Optional[str] = None
        self.pages = {}

        self.bg = AnimatedBackground(size_hint=(1, 1))
        self.add_widget(self.bg)

        self.side_nav: Dict[str, NavButton] = {
            key: NavButton(key, label, icon, app.go, compact=False) for key, label, icon in NAV_ITEMS
        }
        self.tab_nav: Dict[str, NavButton] = {
            key: NavButton(key, label, icon, app.go, compact=True) for key, label, icon in NAV_ITEMS
        }
        self.sidebar = Sidebar(self.side_nav)
        self.bottom_bar = BottomBar(self.tab_nav)

        self.workspace = BoxLayout(orientation="horizontal", size_hint=(1, 1))
        self.content = BoxLayout(orientation="vertical", size_hint=(1, 1))
        self.add_widget(self.workspace)

        self.modal = ModalHost(size_hint=(1, 1))
        self.toasts = ToastHost(size_hint=(1, 1))
        self.overlay = LightOverlay(app, size_hint=(1, 1))
        self.add_widget(self.modal)
        self.add_widget(self.toasts)
        self.add_widget(self.overlay)

        self.bind(pos=self._sync, size=self._apply_layout)
        self._sync()

    def _sync(self, *_):
        self.bg.pos = self.pos
        self.bg.size = self.size

    def set_pages(self, pages: Dict[str, object]) -> None:
        self.pages = pages

    # -------------------------------------------------------------- layout
    def _apply_layout(self, *_):
        width = self.width or Window.width
        height = self.height or Window.height
        # Wide landscape windows get the sidebar.  Portrait windows (phones)
        # always get the bottom tab bar, even when their pixel width is large.
        desktop = width >= SIDEBAR_BREAKPOINT and width > height
        if desktop == self._desktop:
            return
        self._desktop = desktop
        self.workspace.clear_widgets()
        if desktop:
            self.workspace.orientation = "horizontal"
            self.workspace.add_widget(self.sidebar)
            self.workspace.add_widget(self.content)
        else:
            self.workspace.orientation = "vertical"
            self.workspace.add_widget(self.content)
            self.workspace.add_widget(self.bottom_bar)

    # ----------------------------------------------------------- navigation
    def show_page(self, name: str, page) -> None:
        if self._page_name == name:
            return
        self._page_name = name
        self.content.clear_widgets()
        self.content.add_widget(page)
        for buttons in (self.side_nav, self.tab_nav):
            for key, button in buttons.items():
                button.set_active(key == name)


# ===========================================================================
# Application
# ===========================================================================
class EchoLinkController:
    """Application controller: engines, state and UI wiring (no Kivy App base)."""

    # ------------------------------------------------------------------ setup
    def _init_state(self) -> None:
        ensure_fonts()
        self.settings = SettingsStore()
        self.history = MessageHistory(max_entries=int(self.settings.get("max_history")))

        self.audio_tx = AudioTransmitter()
        self.audio_rx = AudioReceiver()
        self.light_tx = LightTransmitter()
        self.light_rx = LightReceiver()

        # ---- page-facing attributes
        self.modal: Optional[ModalHost] = None
        self.toasts: Optional[ToastHost] = None
        self.root: Optional[EchoLinkRoot] = None
        self.pages: Dict[str, object] = {}
        self.current_page: Optional[str] = None
        self.status_detail = STATUS_DETAILS["ready"]

        # ---- internal state
        self._status = "ready"
        self._status_mode: Optional[str] = None
        self._audio_state = "idle"          # idle / listening / receiving / decoding
        self._light_state = "idle"          # idle / searching / receiving
        self._tx_mode: Optional[str] = None  # None / "sound" / "light"
        self._audio_send_text = ""
        self._light_send_text = ""
        self._light_source_active = "screen"
        self._counting = False
        self._countdown_event = None
        self._transient_event = None
        self._transient_until = 0.0
        self._torch = None
        if is_android():
            try:
                from core.android_bridge import AndroidTorch

                self._torch = AndroidTorch()
            except Exception:
                self._torch = None

    def start(self):
        """Create all engines, settings, history and the root layout."""
        self._init_state()
        return self._build_root()

    def _build_root(self):
        self.root = EchoLinkRoot(self)
        self.modal = self.root.modal
        self.toasts = self.root.toasts
        self.overlay = self.root.overlay
        self.pages = {
            "home": DashboardPage(self),
            "sound": SoundPage(self),
            "light": LightPage(self),
            "visualizer": VisualizerPage(self),
            "history": HistoryPage(self),
            "settings": SettingsPage(self),
        }
        self.root.set_pages(self.pages)
        return self.root

    def on_started(self) -> None:
        """Called by Kivy after the window and widgets are ready."""
        self.go("home")

    def on_pausing(self) -> None:
        """Release microphone and camera when the app goes to background."""
        self.stop_audio()
        self.stop_light()
        self.stop_audio_receive()
        self.stop_light_receive()

    def on_stopping(self) -> None:
        self.on_pausing()
        try:
            self.history.close()
        except Exception:
            pass

    # --------------------------------------------------------------- config
    def audio_config(self) -> AudioConfig:
        return AudioConfig(bit_rate=int(self.settings.get("audio_bit_rate")))

    def light_config(self) -> LightConfig:
        return LightConfig(cell_ms=int(self.settings.get("light_cell_ms")))

    @property
    def torch_available(self) -> bool:
        return bool(is_android() and self._torch is not None and getattr(self._torch, "available", False))

    # ------------------------------------------------------------- main thread
    def _post(self, fn: Callable, *args) -> None:
        """Run ``fn(*args)`` on the Kivy main thread (safe from worker threads)."""

        def run(_dt):
            try:
                fn(*args)
            except Exception:
                log.exception("UI update failed (%s)", getattr(fn, "__name__", fn))

        try:
            Clock.schedule_once(run, 0)
        except Exception:
            log.exception("Could not schedule UI update")

    def _dispatch(self, event: str, *args) -> None:
        """Call ``on_<event>`` on every page that has it.  Main thread only."""
        method = "on_" + event
        for page in self.pages.values():
            handler = getattr(page, method, None)
            if callable(handler):
                try:
                    handler(*args)
                except Exception:
                    log.exception("Page %s failed in %s", type(page).__name__, method)

    # ------------------------------------------------------------------ toast
    def toast(self, text: str, kind: str = "info") -> None:
        if self.toasts is not None:
            try:
                self.toasts.show(str(text), kind)
            except Exception:
                log.exception("Toast failed")

    def copy_text(self, text: str) -> None:
        if not text:
            return
        try:
            Clipboard.copy(str(text))
            self.toast("Message copied to clipboard.", "info")
        except Exception:
            self.toast("Could not copy the message to the clipboard.", "warn")

    def notify_history_changed(self) -> None:
        self._dispatch("history_changed")

    # ------------------------------------------------------------- navigation
    def go(self, name: str) -> None:
        if name not in self.pages:
            return
        if self.current_page == name:
            return
        if self.current_page is not None:
            old = self.pages.get(self.current_page)
            if old is not None:
                try:
                    old.on_leave()
                except Exception:
                    log.exception("on_leave failed")
        self.current_page = name
        page = self.pages[name]
        self.root.show_page(name, page)
        try:
            page.on_enter()
        except Exception:
            log.exception("on_enter failed")

    # ---------------------------------------------------------------- status
    def _set_status(self, status: str, mode: Optional[str], detail: str) -> None:
        self._status = status
        self._status_mode = mode
        self.status_detail = detail
        self._dispatch("status_changed", status, mode)

    def _cancel_transient(self) -> None:
        self._transient_until = 0.0
        if self._transient_event is not None:
            try:
                self._transient_event.cancel()
            except Exception:
                pass
            self._transient_event = None

    def _computed_status(self):
        """Return ``(status, mode, detail)`` from the current engine state."""
        if self._tx_mode == "sound":
            return "transmitting", "sound", "Sending the message as sound..."
        if self._tx_mode == "light":
            return "transmitting", "light", "Sending the message as light..."
        if self._audio_state in ("receiving", "decoding"):
            detail = "Sound signal detected - capturing." if self._audio_state == "receiving" else "Decoding the sound signal..."
            return self._audio_state, "sound", detail
        if self._light_state == "receiving":
            return "receiving", "light", "Light pattern detected - capturing."
        if self._light_state == "searching":
            return "listening", "light", "Camera on. Watching for a flashing light..."
        if self._audio_state == "listening":
            return "listening", "sound", "Listening for a sound signal..."
        return "ready", None, STATUS_DETAILS["ready"]

    def refresh_status(self) -> None:
        """Update the visible status from the current engine state."""
        if time.monotonic() < self._transient_until:
            return
        status, mode, detail = self._computed_status()
        self._set_status(status, mode, detail)

    def _transient_status(self, status: str, mode: Optional[str], detail: str, seconds: float) -> None:
        self._cancel_transient()
        self._transient_until = time.monotonic() + seconds
        self._set_status(status, mode, detail)

        def revert(_dt):
            self._transient_event = None
            self._transient_until = 0.0
            self.refresh_status()

        self._transient_event = Clock.schedule_once(revert, seconds)

    @staticmethod
    def _short(text: str, limit: int = 70) -> str:
        text = " ".join(str(text).split())
        return text if len(text) <= limit else text[: limit - 1] + "..."

    # ------------------------------------------------------- Android permission
    def _require_permission(self, kind: str, action: Callable) -> None:
        """Request an Android runtime permission, then run ``action``.

        On Windows/Linux/macOS this simply runs ``action``.  ``kind`` is
        ``"audio"`` (microphone) or ``"camera"``.
        """
        if not is_android():
            action()
            return
        try:
            from core.android_bridge import permission_strings, request_android_permissions

            permission = permission_strings()[kind]
        except Exception:
            log.exception("Android permission helper unavailable")
            action()
            return

        def on_result(granted: bool, denied) -> None:
            if granted:
                self._post(action)
            else:
                what = "microphone" if kind == "audio" else "camera"
                message = f"{what.capitalize()} permission was denied. Allow it in Android Settings > Apps > EchoLink > Permissions."
                self._post(self._permission_denied, message, kind)

        try:
            request_android_permissions([permission], on_result)
        except Exception:
            log.exception("Permission request failed")
            action()

    def _permission_denied(self, message: str, kind: str) -> None:
        self.toast(message, "error")
        if kind == "audio":
            self._dispatch("audio_error", ReceiverError(message, "permission"))
        else:
            self._dispatch("light_error", ReceiverError(message, "permission"))

    # =====================================================================
    # SOUND
    # =====================================================================
    def send_audio(self, text) -> None:
        text = "" if text is None else str(text)
        try:
            protocol.text_to_payload(text)
        except ValueError as exc:
            self.toast(str(exc), "warn")
            return
        if self.audio_tx.is_busy:
            self.toast("A sound transmission is already running.", "warn")
            return
        self._require_permission("audio", lambda: self._start_audio_tx(text))

    def _start_audio_tx(self, text: str) -> None:
        if self.audio_tx.is_busy:
            self.toast("A sound transmission is already running.", "warn")
            return
        self._audio_send_text = text
        started = self.audio_tx.transmit(
            text,
            config=self.audio_config(),
            volume=float(self.settings.get("volume")),
            output_device=self.settings.get("output_device"),
            on_start=lambda encoded: self._post(self._audio_tx_started, encoded),
            on_progress=lambda fraction: self._post(self._dispatch, "audio_tx_progress", fraction),
            on_done=lambda encoded, cancelled: self._post(self._audio_tx_done, encoded, cancelled),
            on_error=lambda message: self._post(self._audio_tx_error, message),
        )
        if not started:
            self.toast("A sound transmission is already running.", "warn")

    def _audio_tx_started(self, encoded) -> None:
        self._cancel_transient()
        self._tx_mode = "sound"
        self._set_status("transmitting", "sound",
                         f"Sending {len(encoded.payload)} bytes at {encoded.bit_rate} bit/s...")
        self._dispatch("audio_tx_start", encoded)

    def _audio_tx_done(self, encoded, cancelled: bool) -> None:
        self._tx_mode = None
        text = encoded.text if encoded is not None else self._audio_send_text
        status = "cancelled" if cancelled else "ok"
        self.history.add("sent", "sound", text, status=status,
                         detail="Stopped by user" if cancelled else f"{getattr(encoded, 'bit_rate', '')} bit/s")
        self.notify_history_changed()
        self._dispatch("audio_tx_done", encoded, cancelled)
        if cancelled:
            self.toast("Transmission stopped.", "warn")
        else:
            self.toast("Message sent via sound.", "success")
        self.refresh_status()

    def _audio_tx_error(self, message: str) -> None:
        self._tx_mode = None
        self.history.add("sent", "sound", self._audio_send_text or "(not sent)", status="error", detail=str(message))
        self.notify_history_changed()
        self._dispatch("audio_tx_error", message)
        self.toast(str(message), "error")
        self._transient_status("error", "sound", str(message), ERROR_STATUS_SECONDS)

    def stop_audio(self) -> None:
        self.audio_tx.stop()

    def toggle_audio_receive(self) -> None:
        if self.audio_rx.is_running:
            self.stop_audio_receive()
        else:
            self._require_permission("audio", self._start_audio_receive)

    def _start_audio_receive(self) -> None:
        if self.audio_rx.is_running:
            return
        started = self.audio_rx.start(
            input_device=self.settings.get("input_device"),
            config=self.audio_config(),
            sensitivity=str(self.settings.get("squelch_sensitivity")),
            try_other_rates=bool(self.settings.get("auto_try_other_bit_rates")),
            on_state=lambda state: self._post(self._audio_rx_state, state),
            on_level=lambda rms_db: self._post(self._dispatch, "audio_level", rms_db),
            on_waveform=lambda wave, rms_db: self._post(self._dispatch, "audio_waveform", wave, rms_db),
            on_message=lambda result: self._post(self._audio_message, result),
            on_error=lambda error: self._post(self._audio_error, error),
        )
        if not started:
            self.toast("The microphone listener is already running.", "info")

    def stop_audio_receive(self) -> None:
        self.audio_rx.stop()

    def _audio_rx_state(self, state: str) -> None:
        self._audio_state = state
        self._dispatch("audio_rx_state", state)
        if self._tx_mode == "sound":
            return
        self.refresh_status()

    def _audio_message(self, result) -> None:
        # Accept a message even when our own speaker is still playing.  The
        # receiver often decodes before playback ends.  This also lets one
        # device test the link with the listener on while it sends.
        self._dispatch("audio_message", result)
        detail = f"{result.bit_rate} bit/s · confidence {result.confidence:.0%}"
        repaired = int(getattr(result, "repaired_bits", 0) or 0)
        if repaired:
            detail += f" · {repaired} weak bit{'s' if repaired > 1 else ''} repaired"
        self.history.add("received", "sound", result.text, status="ok", detail=detail)
        self.notify_history_changed()
        self.toast("Message received via sound.", "success")
        self._transient_status("received", "sound", f"Received via sound: {self._short(result.text)}",
                               RECEIVED_STATUS_SECONDS)

    def _audio_error(self, error) -> None:
        message = str(error)
        self._dispatch("audio_error", error)
        self.toast(message, "error")
        self._transient_status("error", "sound", message, ERROR_STATUS_SECONDS)

    # =====================================================================
    # LIGHT
    # =====================================================================
    def send_light(self, text) -> None:
        text = "" if text is None else str(text)
        try:
            protocol.text_to_payload(text)
            encode_light_message(text, self.light_config())
        except ValueError as exc:
            self.toast(str(exc), "warn")
            return
        if self.light_tx.is_busy or self._counting:
            self.toast("A light transmission is already running.", "warn")
            return
        source = str(self.settings.get("light_source"))
        if source == "torch" and self.torch_available:
            self._require_permission("camera", lambda: self._begin_light(text))
        else:
            self._begin_light(text)

    def _begin_light(self, text: str) -> None:
        if self.light_tx.is_busy or self._counting:
            self.toast("A light transmission is already running.", "warn")
            return
        if bool(self.settings.get("light_countdown")) and self.root is not None:
            self._start_countdown(lambda: self._start_light_tx(text))
        else:
            self._start_light_tx(text)

    def _start_countdown(self, then: Callable) -> None:
        self._counting = True
        remaining = {"n": 3}
        self.overlay.show_countdown(3)

        def step(_dt):
            self._countdown_event = None
            if not self._counting:
                return
            remaining["n"] -= 1
            if remaining["n"] > 0:
                self.overlay.show_countdown(remaining["n"])
                self._countdown_event = Clock.schedule_once(step, 0.9)
            else:
                self._counting = False
                self.overlay.hide()
                then()

        self._countdown_event = Clock.schedule_once(step, 0.9)

    def _cancel_countdown(self) -> None:
        self._counting = False
        if self._countdown_event is not None:
            try:
                self._countdown_event.cancel()
            except Exception:
                pass
            self._countdown_event = None
        if self.root is not None:
            self.root.overlay.hide()

    def _start_light_tx(self, text: str) -> None:
        if self.light_tx.is_busy:
            self.toast("A light transmission is already running.", "warn")
            return
        self._light_send_text = text
        torch = self._torch if (self.torch_available and str(self.settings.get("light_source")) == "torch") else None
        mode = "torch" if torch is not None else "screen"
        self._light_source_active = mode

        def apply_light(bright: bool) -> None:
            # Called from the light worker thread at every cell boundary.
            if mode == "torch" and torch is not None:
                try:
                    torch.set(bool(bright))
                except Exception:
                    log.exception("Torch control failed")
            elif self.root is not None:
                self._post(self.root.overlay.set_flash, bool(bright))

        if mode == "screen" and self.root is not None:
            self.root.overlay.start_flash()

        started = self.light_tx.transmit(
            text,
            config=self.light_config(),
            apply_light=apply_light,
            on_start=lambda encoded: self._post(self._light_tx_started, encoded),
            on_progress=lambda fraction: self._post(self._dispatch, "light_tx_progress", fraction),
            on_done=lambda encoded, cancelled: self._post(self._light_tx_done, encoded, cancelled),
            on_error=lambda message: self._post(self._light_tx_error, message),
        )
        if not started:
            if self.root is not None:
                self.root.overlay.hide()
            self.toast("A light transmission is already running.", "warn")

    def _light_tx_started(self, encoded) -> None:
        self._cancel_transient()
        self._tx_mode = "light"
        self._set_status("transmitting", "light",
                         f"Sending {len(encoded.payload)} bytes as light ({encoded.duration_s:.1f} s)...")
        self._dispatch("light_tx_start", encoded)

    def _light_tx_done(self, encoded, cancelled: bool) -> None:
        self._tx_mode = None
        self._turn_torch_off()
        if self.root is not None:
            self.root.overlay.hide()
        text = encoded.text if encoded is not None else self._light_send_text
        status = "cancelled" if cancelled else "ok"
        self.history.add("sent", "light", text, status=status,
                         detail="Stopped by user" if cancelled else "Screen flash" if self._light_source_active == "screen" else "Flashlight")
        self.notify_history_changed()
        self._dispatch("light_tx_done", encoded, cancelled)
        if cancelled:
            self.toast("Transmission stopped.", "warn")
        else:
            self.toast("Message sent via light.", "success")
        self.refresh_status()

    def _light_tx_error(self, message: str) -> None:
        self._tx_mode = None
        self._turn_torch_off()
        if self.root is not None:
            self.root.overlay.hide()
        self.history.add("sent", "light", self._light_send_text or "(not sent)", status="error", detail=str(message))
        self.notify_history_changed()
        self._dispatch("light_tx_error", message)
        self.toast(str(message), "error")
        self._transient_status("error", "light", str(message), ERROR_STATUS_SECONDS)

    def _turn_torch_off(self) -> None:
        if self._torch is not None and getattr(self._torch, "available", False):
            try:
                self._torch.set(False)
            except Exception:
                pass

    def stop_light(self) -> None:
        if self._counting:
            self._cancel_countdown()
            self.toast("Light transmission cancelled.", "info")
            return
        self.light_tx.stop()

    # ------------------------------------------------------------ light receive
    def toggle_light_receive(self) -> None:
        if self.light_rx.is_running:
            self.stop_light_receive()
        else:
            self._require_permission("camera", self._start_light_receive)

    def _start_light_receive(self) -> None:
        if self.light_rx.is_running:
            return
        started = self.light_rx.start(
            camera_index=int(self.settings.get("camera_index")),
            config=self.light_config(),
            min_contrast=float(self.settings.get("light_min_contrast")),
            on_state=lambda state: self._post(self._light_rx_state, state),
            on_level=lambda luma, contrast: self._post(self._dispatch, "light_level", luma, contrast),
            on_preview=lambda frame: self._post(self._dispatch, "light_preview", frame),
            on_message=lambda result: self._post(self._light_message, result),
            on_error=lambda error: self._post(self._light_error, error),
        )
        if not started:
            self.toast("The camera receiver is already running.", "info")

    def stop_light_receive(self) -> None:
        self.light_rx.stop()

    def _light_rx_state(self, state: str) -> None:
        self._light_state = state
        self._dispatch("light_rx_state", state)
        if self._tx_mode == "light":
            return
        self.refresh_status()

    def _light_message(self, result) -> None:
        if self.light_tx.is_busy:
            return
        self._dispatch("light_message", result)
        self.history.add("received", "light", result.text, status="ok",
                         detail=f"{result.cell_s * 1000:.0f} ms per flash · confidence {result.confidence:.0%}")
        self.notify_history_changed()
        self.toast("Message received via light.", "success")
        self._transient_status("received", "light", f"Received via light: {self._short(result.text)}",
                               RECEIVED_STATUS_SECONDS)

    def _light_error(self, error) -> None:
        message = str(error)
        self._dispatch("light_error", error)
        if self.light_tx.is_busy:
            return
        self.toast(message, "error")
        self._transient_status("error", "light", message, ERROR_STATUS_SECONDS)


def create_app_class():
    """Build the final Kivy ``App`` subclass without importing Kivy at module load.

    Kivy's ``App`` has its own metaclass, so it cannot be mixed with the plain
    ``EchoLinkController`` class.  Instead the Kivy app owns one controller
    instance and forwards the lifecycle events to it.
    """
    from kivy.app import App

    class EchoLinkKivyApp(App):
        title = "EchoLink"

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.controller = EchoLinkController()

        def build(self):
            return self.controller.start()

        def on_start(self):
            self.controller.on_started()

        def on_pause(self):
            self.controller.on_pausing()
            return True

        def on_stop(self):
            self.controller.on_stopping()

    return EchoLinkKivyApp


def EchoLinkApp():
    """Create the Kivy application instance (kept as a function so the
    Kivy imports happen only when the app is actually launched)."""
    return create_app_class()()
