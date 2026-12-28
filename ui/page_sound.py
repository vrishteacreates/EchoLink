"""Sound Mode page: send text as FSK audio and receive it through the microphone."""

from __future__ import annotations

from kivy.metrics import dp, sp
from kivy.uix.widget import Widget

from core import protocol
from core.audio_encoder import downsample_for_display, estimate_duration_s

from .page_base import BasePage, row, vcenter
from .theme import FONT_MED, FONT_SEMI, hex_rgba
from .widgets import (
    AutoLabel,
    Card,
    FitLabel,
    GlowButton,
    IconButton,
    LevelMeter,
    NeonProgress,
    NeonTextInput,
    SectionLabel,
    WaveformScope,
)


class SoundPage(BasePage):
    name = "sound"
    title = "Sound Mode"
    subtitle = "Send and receive text with sound signals (FSK, 1200 / 2200 Hz)."

    def build(self):
        self._last_message = ""

        # ------------------------------------------------------------- send
        send_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        send_card.add_widget(SectionLabel("TRANSMIT"))
        self.message_input = NeonTextInput(
            hint="Type a message to send as sound...",
            height=92,
            on_text=self._update_estimate,
        )
        send_card.add_widget(self.message_input)
        self.info_label = AutoLabel(
            text="0 bytes · limit 512 bytes",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        )
        send_card.add_widget(self.info_label)

        send_row = row(height=46, spacing=dp(10))
        self.btn_send = GlowButton(
            "Send Message", icon="send", variant="primary", height=46, size_hint_x=1,
            on_click=self._send,
        )
        self.btn_stop = GlowButton(
            "Stop", icon="stop", variant="secondary", height=46, width=104,
            on_click=lambda *_: self.app.stop_audio(),
        )
        send_row.add_widget(self.btn_send)
        send_row.add_widget(self.btn_stop)
        send_card.add_widget(send_row)

        self.progress = NeonProgress(color="cyan", height=10)
        send_card.add_widget(self.progress)
        self.tx_status = AutoLabel(
            text="Ready to send.",
            font_name=FONT_MED, font_size=sp(13), color=hex_rgba("text_dim"),
        )
        send_card.add_widget(self.tx_status)
        self.tx_scope = WaveformScope(style="bars", color="amber", height=92)
        send_card.add_widget(self.tx_scope)
        send_card.add_widget(AutoLabel(
            text="Hold the two devices close together. Keep the room quiet and the speaker volume moderate.",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))
        self.add(send_card)

        # ---------------------------------------------------------- receive
        recv_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        recv_card.add_widget(SectionLabel("RECEIVE"))
        recv_row = row(height=46, spacing=dp(10))
        self.btn_receive = GlowButton(
            "Receive Message", icon="mic", variant="primary", height=46, size_hint_x=1,
            on_click=lambda *_: self.app.toggle_audio_receive(),
        )
        self.btn_stop_receive = GlowButton(
            "Stop", icon="stop", variant="secondary", height=46, width=104,
            on_click=lambda *_: self.app.stop_audio_receive(),
        )
        recv_row.add_widget(self.btn_receive)
        recv_row.add_widget(self.btn_stop_receive)
        recv_card.add_widget(recv_row)

        self.rx_status = AutoLabel(
            text="Not listening.",
            font_name=FONT_MED, font_size=sp(13), color=hex_rgba("text_dim"),
        )
        recv_card.add_widget(self.rx_status)

        level_head = row(height=22, spacing=dp(8))
        level_head.add_widget(vcenter(FitLabel(text="Input level", font_name=FONT_SEMI, font_size=sp(12),
                                               color=hex_rgba("text_muted"))))
        level_head.add_widget(Widget())
        self.level_label = FitLabel(text="-- dB", font_name=FONT_SEMI, font_size=sp(12),
                                    color=hex_rgba("text_dim"))
        level_head.add_widget(vcenter(self.level_label))
        recv_card.add_widget(level_head)

        self.level_meter = LevelMeter(color="cyan", height=10)
        recv_card.add_widget(self.level_meter)
        self.rx_scope = WaveformScope(style="bars", color="purple", height=92)
        recv_card.add_widget(self.rx_scope)
        recv_card.add_widget(AutoLabel(
            text="The receiver listens for the signal automatically. Start it first, then send from the other device.",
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
    def _rate(self) -> int:
        return int(self.app.settings.get("audio_bit_rate"))

    def _update_estimate(self, *_args):
        text = self.message_input.text
        nbytes = len(text.encode("utf-8"))
        if not text:
            self.info_label.text = f"0 bytes · limit {protocol.MAX_PAYLOAD} bytes"
            self.info_label.color = hex_rgba("text_muted")
            return
        try:
            payload = protocol.text_to_payload(text)
        except ValueError:
            self.info_label.text = f"{nbytes} bytes - too long. The sound limit is {protocol.MAX_PAYLOAD} bytes."
            self.info_label.color = hex_rgba("red")
            return
        rate = self._rate()
        seconds = estimate_duration_s(len(payload), self.app.audio_config())
        self.info_label.text = (
            f"{len(payload)} bytes · limit {protocol.MAX_PAYLOAD} bytes · "
            f"about {seconds:.1f} s at {rate} bit/s"
        )
        self.info_label.color = hex_rgba("text_muted")

    def _send(self, *_args):
        self.app.send_audio(self.message_input.text)

    @staticmethod
    def _set_label(label, text, color="text_dim"):
        label.text = text
        label.color = hex_rgba(color)

    # ------------------------------------------------------ app notifications
    def on_enter(self):
        self._update_estimate()

    def on_audio_tx_start(self, encoded):
        self.btn_send.set_enabled(False)
        self.progress.set_progress(0.0)
        self.tx_scope.set_values(downsample_for_display(encoded.samples, WaveformScope.N))
        self._set_label(
            self.tx_status,
            f"Sending {len(encoded.payload)} bytes at {encoded.bit_rate} bit/s ({encoded.duration_s:.1f} s)...",
            "amber",
        )

    def on_audio_tx_progress(self, fraction):
        self.progress.set_progress(fraction)
        self._set_label(self.tx_status, f"Transmitting... {int(fraction * 100)}%", "amber")

    def on_audio_tx_done(self, encoded, cancelled):
        self.btn_send.set_enabled(True)
        self.tx_scope.set_values([0.0] * WaveformScope.N)
        if cancelled:
            self.progress.set_progress(0.0)
            self._set_label(self.tx_status, "Transmission stopped.", "amber")
        else:
            self.progress.set_progress(1.0)
            self._set_label(self.tx_status, "Sent. The other device should show the message now.", "green")

    def on_audio_tx_error(self, message):
        self.btn_send.set_enabled(True)
        self.progress.set_progress(0.0)
        self._set_label(self.tx_status, message, "red")

    def on_audio_rx_state(self, state):
        if state == "idle":
            self.btn_receive.set_text("Receive Message", icon="mic")
            self._set_label(self.rx_status, "Not listening.", "text_dim")
        elif state == "listening":
            self.btn_receive.set_text("Stop Listening", icon="stop")
            self._set_label(self.rx_status, "Listening... waiting for a sound signal.", "cyan")
        elif state == "receiving":
            self._set_label(self.rx_status, "Sound signal detected - capturing.", "amber")
        elif state == "decoding":
            self._set_label(self.rx_status, "Decoding the signal...", "purple")

    def on_audio_waveform(self, wave, rms_db):
        self.rx_scope.set_values(wave)
        self.level_meter.set_level(rms_db)
        self.level_label.text = f"{rms_db:.0f} dB"

    def on_audio_level(self, rms_db):
        self.level_meter.set_level(rms_db)
        self.level_label.text = f"{rms_db:.0f} dB"

    def on_audio_message(self, result):
        self._last_message = result.text
        self.last_text.text = result.text
        meta = f"Received via sound · {result.bit_rate} bit/s · confidence {result.confidence:.0%}"
        repaired = int(getattr(result, "repaired_bits", 0) or 0)
        if repaired:
            meta += f" · {repaired} weak bit{'s' if repaired > 1 else ''} repaired"
        self.last_meta.text = meta
        self.copy_button.opacity = 1.0

    def on_audio_error(self, error):
        self._set_label(self.rx_status, str(error), "red")
