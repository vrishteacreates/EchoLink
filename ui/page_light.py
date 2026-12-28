"""Light Mode page: send with screen flashes or flashlight, receive with the camera."""

from __future__ import annotations

from kivy.metrics import dp, sp
from kivy.uix.widget import Widget

from core import protocol
from core.light_encoder import MAX_LIGHT_PAYLOAD, estimate_duration_s

from .page_base import BasePage, row, spacer, vcenter
from .theme import FONT_MED, FONT_SEMI, hex_rgba
from .widgets import (
    AutoLabel,
    CameraPreview,
    Card,
    CellStrip,
    FitLabel,
    GlowButton,
    IconButton,
    NeonProgress,
    NeonTextInput,
    SectionLabel,
    SegmentedControl,
)


class LightPage(BasePage):
    name = "light"
    title = "Light Mode"
    subtitle = "Send text with screen flashes or a flashlight. Receive it with the camera."

    def build(self):
        self._last_message = ""

        # ------------------------------------------------------------- send
        send_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        send_card.add_widget(SectionLabel("TRANSMIT"))
        self.message_input = NeonTextInput(
            hint="Type a message to send as light (short messages work best)...",
            height=88,
            on_text=self._update_estimate,
        )
        send_card.add_widget(self.message_input)
        self.info_label = AutoLabel(
            text=f"0 bytes · limit {MAX_LIGHT_PAYLOAD} bytes",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        )
        send_card.add_widget(self.info_label)

        send_card.add_widget(SectionLabel("LIGHT SOURCE"))
        self.source_control = SegmentedControl(
            ["Screen Flash", "Flashlight"], selected=0, accent="purple",
            on_change=self._on_source_change,
        )
        send_card.add_widget(self.source_control)

        send_row = row(height=46, spacing=dp(10))
        self.btn_send = GlowButton(
            "Send Message", icon="bolt", variant="purple", height=46, size_hint_x=1,
            on_click=self._send,
        )
        self.btn_stop = GlowButton(
            "Stop", icon="stop", variant="secondary", height=46, width=104,
            on_click=lambda *_: self.app.stop_light(),
        )
        send_row.add_widget(self.btn_send)
        send_row.add_widget(self.btn_stop)
        send_card.add_widget(send_row)

        self.progress = NeonProgress(color="purple", height=10)
        send_card.add_widget(self.progress)
        self.tx_status = AutoLabel(
            text="Ready to send.",
            font_name=FONT_MED, font_size=sp(13), color=hex_rgba("text_dim"),
        )
        send_card.add_widget(self.tx_status)
        self.cell_strip = CellStrip(color="purple", height=44)
        send_card.add_widget(self.cell_strip)
        send_card.add_widget(AutoLabel(
            text="Aim the sender's screen or flashlight at the other device's camera and hold both steady.",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))
        self.add(send_card)

        # ---------------------------------------------------------- receive
        recv_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        recv_card.add_widget(SectionLabel("RECEIVE"))
        recv_row = row(height=46, spacing=dp(10))
        self.btn_camera = GlowButton(
            "Start Camera", icon="camera", variant="purple", height=46, size_hint_x=1,
            on_click=lambda *_: self.app.toggle_light_receive(),
        )
        self.btn_stop_camera = GlowButton(
            "Stop", icon="stop", variant="secondary", height=46, width=104,
            on_click=lambda *_: self.app.stop_light_receive(),
        )
        recv_row.add_widget(self.btn_camera)
        recv_row.add_widget(self.btn_stop_camera)
        recv_card.add_widget(recv_row)

        self.rx_status = AutoLabel(
            text="Camera off.",
            font_name=FONT_MED, font_size=sp(13), color=hex_rgba("text_dim"),
        )
        recv_card.add_widget(self.rx_status)

        self.preview = CameraPreview(height=200)
        recv_card.add_widget(self.preview)

        level_head = row(height=22, spacing=dp(8))
        self.luma_label = FitLabel(text="Brightness: --", font_name=FONT_SEMI, font_size=sp(12),
                                   color=hex_rgba("text_muted"))
        self.contrast_label = FitLabel(text="Contrast: --", font_name=FONT_SEMI, font_size=sp(12),
                                       color=hex_rgba("text_muted"))
        level_head.add_widget(vcenter(self.luma_label))
        level_head.add_widget(Widget())
        level_head.add_widget(vcenter(self.contrast_label))
        recv_card.add_widget(level_head)
        recv_card.add_widget(AutoLabel(
            text="Keep the flashing light inside the cyan frame. Avoid glare and bright background light.",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))
        self.add(recv_card)

        # ----------------------------------------------------- last message
        last_card = Card(bg="surface", border="border_hi", padding=(dp(16), dp(14)), spacing=dp(8))
        head = row(height=30, spacing=dp(8))
        head.add_widget(vcenter(SectionLabel("LAST RECEIVED MESSAGE")))
        head.add_widget(Widget())
        self.copy_button = IconButton("copy", "text_dim", 30, 15,
                                      on_click=lambda *_: self.app.copy_text(self._last_message))
        self.copy_button.opacity = 0.35
        head.add_widget(vcenter(self.copy_button))
        last_card.add_widget(head)
        self.last_text = AutoLabel(
            text="No message received yet.",
            font_name=FONT_MED, font_size=sp(16), color=hex_rgba("text"),
        )
        last_card.add_widget(self.last_text)
        self.last_meta = AutoLabel(
            text="",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        )
        last_card.add_widget(self.last_meta)
        self.add(last_card)

    # ------------------------------------------------------------- helpers
    def _cell_ms(self) -> int:
        return int(self.app.settings.get("light_cell_ms"))

    def _update_estimate(self, *_args):
        text = self.message_input.text
        nbytes = len(text.encode("utf-8"))
        if not text:
            self.info_label.text = f"0 bytes · limit {MAX_LIGHT_PAYLOAD} bytes"
            self.info_label.color = hex_rgba("text_muted")
            return
        try:
            payload = protocol.text_to_payload(text)
        except ValueError:
            self.info_label.text = f"{nbytes} bytes - too long. The limit is {MAX_LIGHT_PAYLOAD} bytes."
            self.info_label.color = hex_rgba("red")
            return
        if len(payload) > MAX_LIGHT_PAYLOAD:
            self.info_label.text = (
                f"{len(payload)} bytes - too long. Light messages are limited to {MAX_LIGHT_PAYLOAD} bytes; "
                "shorten the text or use Sound mode."
            )
            self.info_label.color = hex_rgba("red")
            return
        cell_ms = self._cell_ms()
        seconds = estimate_duration_s(len(payload), self.app.light_config())
        self.info_label.text = (
            f"{len(payload)} bytes · limit {MAX_LIGHT_PAYLOAD} bytes · "
            f"about {seconds:.1f} s at {cell_ms} ms per flash"
        )
        self.info_label.color = hex_rgba("text_muted")

    def _on_source_change(self, index):
        source = "torch" if index == 1 else "screen"
        if source == "torch" and not self.app.torch_available:
            self.source_control.select(0, notify=False)
            self.app.settings.set("light_source", "screen")
            self.app.toast("Flashlight is only available on Android phones. Screen flash is used instead.", "warn")
            return
        self.app.settings.set("light_source", source)

    def _send(self, *_args):
        self.app.send_light(self.message_input.text)

    @staticmethod
    def _set_label(label, text, color="text_dim"):
        label.text = text
        label.color = hex_rgba(color)

    # ------------------------------------------------------ app notifications
    def on_enter(self):
        source = self.app.settings.get("light_source")
        if source == "torch" and not self.app.torch_available:
            source = "screen"
        self.source_control.select(1 if source == "torch" else 0, notify=False)
        self._update_estimate()

    def on_light_tx_start(self, encoded):
        self.btn_send.set_enabled(False)
        self.progress.set_progress(0.0)
        self.cell_strip.set_cells(encoded.cells, encoded.preamble_cells)
        self._set_label(
            self.tx_status,
            f"Sending {len(encoded.payload)} bytes · {encoded.total_cells} flashes · "
            f"about {encoded.duration_s:.1f} s...",
            "purple",
        )

    def on_light_tx_progress(self, fraction):
        self.progress.set_progress(fraction)
        self._set_label(self.tx_status, f"Flashing... {int(fraction * 100)}%", "purple")

    def on_light_tx_done(self, encoded, cancelled):
        self.btn_send.set_enabled(True)
        if cancelled:
            self.progress.set_progress(0.0)
            self._set_label(self.tx_status, "Transmission stopped.", "amber")
        else:
            self.progress.set_progress(1.0)
            self._set_label(self.tx_status, "Sent. The other device should show the message now.", "green")

    def on_light_tx_error(self, message):
        self.btn_send.set_enabled(True)
        self.progress.set_progress(0.0)
        self._set_label(self.tx_status, message, "red")

    def on_light_rx_state(self, state):
        if state == "idle":
            self.btn_camera.set_text("Start Camera", icon="camera")
            self.preview.clear()
            self._set_label(self.rx_status, "Camera off.", "text_dim")
        elif state == "searching":
            self.btn_camera.set_text("Stop Camera", icon="stop")
            self._set_label(self.rx_status, "Watching for flashing light...", "purple")
        elif state == "receiving":
            self._set_label(self.rx_status, "Light pattern detected - capturing.", "amber")

    def on_light_level(self, luma, contrast):
        self.luma_label.text = f"Brightness: {luma:.0f}"
        self.contrast_label.text = f"Contrast: {contrast:.0f}"

    def on_light_preview(self, frame):
        self.preview.set_frame(frame)

    def on_light_message(self, result):
        self._last_message = result.text
        self.last_text.text = result.text
        self.last_meta.text = (
            f"Received via light · {result.cell_s * 1000:.0f} ms per flash · "
            f"confidence {result.confidence:.0%}"
        )
        self.copy_button.opacity = 1.0

    def on_light_error(self, error):
        self._set_label(self.rx_status, str(error), "red")
