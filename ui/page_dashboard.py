"""Dashboard: live status, quick send/receive, sound waveform and recent messages."""

from __future__ import annotations

from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from core.audio_encoder import downsample_for_display

from .page_base import BasePage, row, spacer, vcenter
from .page_history import make_record_row
from .theme import FONT_BOLD, FONT_MED, FONT_SEMI, STATUS_META, hex_rgba
from .widgets import (
    AutoLabel,
    Card,
    Chip,
    FitLabel,
    GlowButton,
    LevelMeter,
    NeonTextInput,
    SectionLabel,
    StatusOrb,
    WaveformScope,
)


class DashboardPage(BasePage):
    name = "home"
    title = "Dashboard"
    subtitle = "Type a message and send it over sound or light. No Internet needed."

    def build(self):
        # ------------------------------------------------------------ status
        status_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        status_row = row(height=76, spacing=dp(14))
        self.orb = StatusOrb("ready", size=72)
        status_row.add_widget(self.orb)
        col = BoxLayout(orientation="vertical", spacing=dp(2), size_hint_x=1)
        self.status_title = FitLabel(text="Ready", font_name=FONT_BOLD, font_size=sp(21),
                                     color=hex_rgba("text"))
        self.status_detail = AutoLabel(
            text="Idle. Send a message or start receiving.",
            font_name=FONT_MED, font_size=sp(13), color=hex_rgba("text_dim"),
        )
        col.add_widget(vcenter(self.status_title))
        col.add_widget(self.status_detail)
        status_row.add_widget(col)
        self.mode_chip = Chip("STANDBY", icon="power", color="cyan")
        status_row.add_widget(vcenter(self.mode_chip))
        status_card.add_widget(status_row)
        self.add(status_card)

        # --------------------------------------------------------- quick send
        send_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        send_card.add_widget(SectionLabel("SEND A MESSAGE"))
        self.message_input = NeonTextInput(
            hint="Type any message. Examples: Good Morning, 12345, Café ☕, नमस्ते ...",
            height=84,
        )
        send_card.add_widget(self.message_input)
        send_row = row(height=46, spacing=dp(10))
        self.btn_send_sound = GlowButton(
            "Send via Sound", icon="send", variant="primary", height=46, size_hint_x=1,
            on_click=lambda *_: self.app.send_audio(self.message_input.text),
        )
        self.btn_send_light = GlowButton(
            "Send via Light", icon="bolt", variant="purple", height=46, size_hint_x=1,
            on_click=lambda *_: self.app.send_light(self.message_input.text),
        )
        send_row.add_widget(self.btn_send_sound)
        send_row.add_widget(self.btn_send_light)
        send_card.add_widget(send_row)
        send_card.add_widget(AutoLabel(
            text="Sound: speaker and microphone, up to 512 bytes. Light: screen flashes and camera, "
                 "up to 160 bytes (best for short text).",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))
        self.add(send_card)

        # ------------------------------------------------------ quick receive
        recv_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        recv_card.add_widget(SectionLabel("RECEIVE A MESSAGE"))
        recv_row = row(height=46, spacing=dp(10))
        self.btn_rx_sound = GlowButton(
            "Receive via Sound", icon="mic", variant="secondary", height=46, size_hint_x=1,
            on_click=lambda *_: self.app.toggle_audio_receive(),
        )
        self.btn_rx_light = GlowButton(
            "Receive via Light", icon="camera", variant="secondary", height=46, size_hint_x=1,
            on_click=lambda *_: self.app.toggle_light_receive(),
        )
        recv_row.add_widget(self.btn_rx_sound)
        recv_row.add_widget(self.btn_rx_light)
        recv_card.add_widget(recv_row)
        recv_card.add_widget(AutoLabel(
            text="Start receiving on this device, then send the message from the other device.",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))
        self.add(recv_card)

        # ------------------------------------------------------ live waveform
        wave_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        wave_head = row(height=26, spacing=dp(8))
        wave_head.add_widget(vcenter(SectionLabel("LIVE SOUND WAVEFORM")))
        wave_head.add_widget(Widget())
        self.wave_chip = Chip("Idle", color="text_muted", icon="activity")
        wave_head.add_widget(vcenter(self.wave_chip))
        wave_card.add_widget(wave_head)
        self.scope = WaveformScope(style="bars", color="cyan", height=104)
        wave_card.add_widget(self.scope)
        self.level_meter = LevelMeter(color="cyan", height=10)
        wave_card.add_widget(self.level_meter)
        self.add(wave_card)

        # ------------------------------------------------------ recent messages
        recent_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        recent_head = row(height=34, spacing=dp(8))
        recent_head.add_widget(vcenter(SectionLabel("RECENT MESSAGES")))
        recent_head.add_widget(Widget())
        recent_head.add_widget(GlowButton(
            "View All", icon="chevron_right", variant="ghost", height=32, font_size=13, width=112,
            on_click=lambda *_: self.app.go("history"),
        ))
        recent_card.add_widget(recent_head)
        self.recent_box = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        self.recent_box.bind(minimum_height=self.recent_box.setter("height"))
        recent_card.add_widget(self.recent_box)
        self.recent_empty = AutoLabel(
            text="No messages yet. Your sent and received messages will appear here.",
            font_name=FONT_MED, font_size=sp(13), color=hex_rgba("text_muted"),
        )
        recent_card.add_widget(self.recent_empty)
        self.add(recent_card)

    # ------------------------------------------------------------- refresh
    def refresh_recent(self):
        self.recent_box.clear_widgets()
        records = self.app.history.recent(3)
        for record in records:
            self.recent_box.add_widget(make_record_row(record, on_copy=self.app.copy_text))
        self.recent_empty.opacity = 1.0 if not records else 0.0

    def on_enter(self):
        self.refresh_recent()
        self.app.refresh_status()

    def on_history_changed(self):
        self.refresh_recent()

    # ------------------------------------------------------ app notifications
    def on_status_changed(self, status, mode):
        meta = STATUS_META.get(status, STATUS_META["ready"])
        self.orb.set_status(status, mode)
        self.status_title.text = meta["title"]
        self.status_detail.text = self.app.status_detail
        if mode == "sound":
            self.mode_chip.set(text="SOUND", color="cyan", icon="sound")
        elif mode == "light":
            self.mode_chip.set(text="LIGHT", color="purple", icon="bolt")
        else:
            self.mode_chip.set(text="STANDBY", color="cyan", icon="power")

    def on_audio_waveform(self, wave, rms_db):
        self.scope.set_color("cyan")
        self.scope.set_values(wave)
        self.level_meter.set_level(rms_db)
        self.wave_chip.set(text="Microphone", color="cyan", icon="mic")

    def on_audio_level(self, rms_db):
        self.level_meter.set_level(rms_db)

    def on_audio_tx_start(self, encoded):
        self.scope.set_color("amber")
        self.scope.set_values(downsample_for_display(encoded.samples, WaveformScope.N))
        self.wave_chip.set(text="Playing FSK signal", color="amber", icon="sound")

    def on_audio_tx_done(self, encoded, cancelled):
        self.scope.set_values([0.0] * WaveformScope.N)
        self.wave_chip.set(text="Idle", color="text_muted", icon="activity")

    def on_audio_tx_error(self, message):
        self.wave_chip.set(text="Idle", color="text_muted", icon="activity")

    def on_audio_rx_state(self, state):
        if state == "idle":
            self.btn_rx_sound.set_text("Receive via Sound", icon="mic")
            self.wave_chip.set(text="Idle", color="text_muted", icon="activity")
        else:
            self.btn_rx_sound.set_text("Stop Listening", icon="stop")
            self.wave_chip.set(text="Microphone", color="cyan", icon="mic")

    def on_light_rx_state(self, state):
        if state == "idle":
            self.btn_rx_light.set_text("Receive via Light", icon="camera")
        else:
            self.btn_rx_light.set_text("Stop Camera", icon="stop")

    def on_light_tx_done(self, encoded, cancelled):
        pass
