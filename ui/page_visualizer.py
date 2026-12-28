"""Signal Visualizer page: a live picture of the sound and light signals.

The page itself touches no hardware.  It only listens to the events the
controller sends to every page:

* ``on_status_changed(status, mode)`` - overall state (orb + labels)
* ``on_audio_waveform(wave, rms_db)`` / ``on_audio_level(rms_db)`` - microphone
* ``on_audio_tx_start/progress/done/error`` - outgoing sound signal
* ``on_audio_message(result)`` - last decoded sound message
* ``on_light_level(luma, contrast)`` - camera brightness while receiving
* ``on_light_tx_start/progress/done/error`` - outgoing light cell pattern
* ``on_light_rx_state(state)`` / ``on_light_message(result)`` - light receiver

So the visualizer works on every platform, also where no audio or camera is
present, because it just displays what the engines report.
"""

from __future__ import annotations

import math

from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from core.audio_encoder import downsample_for_display

from .page_base import BasePage, row, vcenter
from .theme import FONT_BOLD, FONT_MED, FONT_SEMI, STATUS_META, hex_rgba
from .widgets import (
    AutoLabel,
    Card,
    CellStrip,
    Chip,
    FitLabel,
    IconButton,
    LevelMeter,
    SectionLabel,
    StatusOrb,
    WaveformScope,
)


def _luma_to_db(luma: float) -> float:
    """Map a 0-255 camera brightness to the dBFS scale of the level meter."""
    return 20.0 * math.log10(max(float(luma), 0.5) / 255.0)


class VisualizerPage(BasePage):
    name = "visualizer"
    title = "Signal Visualizer"
    subtitle = "Live view of the signals EchoLink sends and receives."

    def build(self):
        self._last_text = ""
        self._tx_sound = False          # True while our own sound is playing
        self._tx_light = False          # True while our own light is flashing
        self._rx_audio_state = "idle"   # idle / listening / receiving / decoding
        self._rx_light_state = "idle"   # idle / searching / receiving
        self._luma_seen = False

        # ------------------------------------------------------------ status
        status_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        status_row = row(height=64, spacing=dp(14))
        self.orb = StatusOrb("ready", size=60)
        status_row.add_widget(self.orb)
        col = BoxLayout(orientation="vertical", spacing=dp(2), size_hint_x=1)
        self.status_title = FitLabel(text="Ready", font_name=FONT_BOLD, font_size=sp(19),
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

        # ------------------------------------------------------- sound signal
        sound_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        head = row(height=26, spacing=dp(8))
        head.add_widget(vcenter(SectionLabel("SOUND SIGNAL")))
        head.add_widget(Widget())
        self.sound_chip = Chip("Idle", color="text_muted", icon="activity")
        head.add_widget(vcenter(self.sound_chip))
        sound_card.add_widget(head)

        self.scope = WaveformScope(style="line", color="cyan", height=124)
        sound_card.add_widget(self.scope)

        level_head = row(height=22, spacing=dp(8))
        level_head.add_widget(vcenter(FitLabel(
            text="Signal level", font_name=FONT_SEMI, font_size=sp(12), color=hex_rgba("text_muted"),
        )))
        level_head.add_widget(Widget())
        self.level_label = FitLabel(text="-- dB", font_name=FONT_SEMI, font_size=sp(12),
                                    color=hex_rgba("text_dim"))
        level_head.add_widget(vcenter(self.level_label))
        sound_card.add_widget(level_head)

        self.level_meter = LevelMeter(color="cyan", height=10)
        sound_card.add_widget(self.level_meter)

        self.sound_info = AutoLabel(
            text="", font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        )
        sound_card.add_widget(self.sound_info)
        self.add(sound_card)

        # ------------------------------------------------------- light signal
        light_card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        head = row(height=26, spacing=dp(8))
        head.add_widget(vcenter(SectionLabel("LIGHT SIGNAL")))
        head.add_widget(Widget())
        self.light_chip = Chip("Idle", color="text_muted", icon="activity")
        head.add_widget(vcenter(self.light_chip))
        light_card.add_widget(head)

        self.cell_strip = CellStrip(color="purple", height=54)
        light_card.add_widget(self.cell_strip)

        bright_head = row(height=22, spacing=dp(8))
        bright_head.add_widget(vcenter(FitLabel(
            text="Camera brightness", font_name=FONT_SEMI, font_size=sp(12), color=hex_rgba("text_muted"),
        )))
        bright_head.add_widget(Widget())
        self.luma_label = FitLabel(text="--", font_name=FONT_SEMI, font_size=sp(12),
                                   color=hex_rgba("text_dim"))
        bright_head.add_widget(vcenter(self.luma_label))
        light_card.add_widget(bright_head)

        self.luma_meter = LevelMeter(color="purple", height=10)
        light_card.add_widget(self.luma_meter)

        self.light_info = AutoLabel(
            text="", font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        )
        light_card.add_widget(self.light_info)
        self.add(light_card)

        # -------------------------------------------------- last decoded signal
        last_card = Card(bg="surface", border="border_hi", padding=(dp(16), dp(14)), spacing=dp(8))
        last_head = row(height=30, spacing=dp(8))
        last_head.add_widget(vcenter(SectionLabel("LAST DECODED SIGNAL")))
        last_head.add_widget(Widget())
        self.copy_button = IconButton("copy", "text_dim", 30, 15,
                                      on_click=lambda *_: self.app.copy_text(self._last_text))
        self.copy_button.opacity = 0.35
        last_head.add_widget(vcenter(self.copy_button))
        last_card.add_widget(last_head)

        self.last_text = AutoLabel(
            text="No signal decoded yet.", font_name=FONT_MED, font_size=sp(16),
            color=hex_rgba("text"),
        )
        last_card.add_widget(self.last_text)
        self.last_meta = AutoLabel(
            text="", font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        )
        last_card.add_widget(self.last_meta)
        self.add(last_card)

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _set_label(label, text: str, color: str = "text_dim") -> None:
        label.text = text
        label.color = hex_rgba(color)

    def _idle_sound_hint(self) -> str:
        rate = int(self.app.settings.get("audio_bit_rate"))
        return f"Sound is set to {rate} bit/s. Start receiving or send a message to watch the waveform."

    def _idle_light_hint(self) -> str:
        cell_ms = int(self.app.settings.get("light_cell_ms"))
        return f"Light is set to {cell_ms} ms per flash. Start the camera or send a message to watch the light cells."

    def _reset_sound_view(self) -> None:
        self.scope.set_color("cyan")
        self.scope.set_values([0.0] * WaveformScope.N)
        self.level_meter.set_level(-120.0)
        self._set_label(self.level_label, "-- dB", "text_dim")

    def _reset_light_view(self) -> None:
        self.luma_meter.set_level(-120.0)
        self._set_label(self.luma_label, "--", "text_dim")
        self._luma_seen = False

    # ------------------------------------------------------ app notifications
    def on_enter(self):
        self.app.refresh_status()
        if not self._tx_sound and self._rx_audio_state == "idle":
            self._set_label(self.sound_info, self._idle_sound_hint(), "text_muted")
        if not self._tx_light and self._rx_light_state == "idle":
            self._set_label(self.light_info, self._idle_light_hint(), "text_muted")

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

    # ----------------------------------------------------------- sound events
    def on_audio_rx_state(self, state):
        self._rx_audio_state = state
        if self._tx_sound:
            return
        if state == "idle":
            self.sound_chip.set(text="Idle", color="text_muted", icon="activity")
            self._reset_sound_view()
            self._set_label(self.sound_info, self._idle_sound_hint(), "text_muted")
        elif state == "listening":
            self.sound_chip.set(text="Microphone", color="cyan", icon="mic")
            self._set_label(self.sound_info, "Listening for a sound signal.", "cyan")
        elif state == "receiving":
            self.sound_chip.set(text="Capturing", color="amber", icon="arrow_down")
            self._set_label(self.sound_info, "Sound signal detected - capturing.", "amber")
        elif state == "decoding":
            self.sound_chip.set(text="Decoding", color="purple", icon="activity")
            self._set_label(self.sound_info, "Decoding the sound signal...", "purple")

    def on_audio_waveform(self, wave, rms_db):
        if self._tx_sound:
            return
        self.scope.set_color("cyan")
        self.scope.set_values(wave)
        self.level_meter.set_level(rms_db)
        self._set_label(self.level_label, f"{rms_db:.0f} dB", "text_dim")

    def on_audio_level(self, rms_db):
        if self._tx_sound:
            return
        self.level_meter.set_level(rms_db)
        self._set_label(self.level_label, f"{rms_db:.0f} dB", "text_dim")

    def on_audio_tx_start(self, encoded):
        self._tx_sound = True
        self.scope.set_color("amber")
        self.scope.set_values(downsample_for_display(encoded.samples, WaveformScope.N))
        self.sound_chip.set(text="Transmitting", color="amber", icon="send")
        self._set_label(
            self.sound_info,
            f"Sending {len(encoded.payload)} bytes at {encoded.bit_rate} bit/s ({encoded.duration_s:.1f} s).",
            "amber",
        )
        rms = float((encoded.samples.astype("float64") ** 2).mean()) ** 0.5
        rms_db = 20.0 * math.log10(max(rms, 1e-9))
        self.level_meter.set_level(rms_db)
        self._set_label(self.level_label, f"{rms_db:.0f} dB", "amber")

    def on_audio_tx_progress(self, fraction):
        if self._tx_sound:
            self.sound_chip.set(text=f"Sending {int(fraction * 100)}%", color="amber", icon="send")

    def on_audio_tx_done(self, encoded, cancelled):
        self._tx_sound = False
        self._reset_sound_view()
        self.sound_chip.set(text="Idle", color="text_muted", icon="activity")
        if cancelled:
            self._set_label(self.sound_info, "Transmission stopped.", "amber")
        elif encoded is not None:
            self._set_label(
                self.sound_info,
                f"Sent {len(encoded.payload)} bytes at {encoded.bit_rate} bit/s.",
                "green",
            )
        if self._rx_audio_state != "idle":
            # The microphone is still listening: show its state again.
            self.on_audio_rx_state(self._rx_audio_state)

    def on_audio_tx_error(self, message):
        self._tx_sound = False
        self._reset_sound_view()
        self.sound_chip.set(text="Idle", color="text_muted", icon="activity")
        self._set_label(self.sound_info, str(message), "red")

    def on_audio_message(self, result):
        self._last_text = result.text
        self.last_text.text = result.text
        meta = f"Received via sound · {result.bit_rate} bit/s · confidence {result.confidence:.0%}"
        repaired = int(getattr(result, "repaired_bits", 0) or 0)
        if repaired:
            meta += f" · {repaired} weak bit{'s' if repaired > 1 else ''} repaired"
        self.last_meta.text = meta
        self.copy_button.opacity = 1.0
        self._set_label(
            self.sound_info,
            f"Decoded {len(result.payload)} bytes at {result.bit_rate} bit/s (confidence {result.confidence:.0%}).",
            "green",
        )

    # ----------------------------------------------------------- light events
    def on_light_rx_state(self, state):
        self._rx_light_state = state
        if self._tx_light:
            return
        if state == "idle":
            self.light_chip.set(text="Idle", color="text_muted", icon="activity")
            self._reset_light_view()
            self._set_label(self.light_info, self._idle_light_hint(), "text_muted")
        elif state == "searching":
            self.light_chip.set(text="Camera on", color="purple", icon="camera")
            self._set_label(self.light_info, "Watching for a flashing light...", "purple")
        elif state == "receiving":
            self.light_chip.set(text="Capturing light", color="amber", icon="arrow_down")
            self._set_label(self.light_info, "Light pattern detected - capturing.", "amber")

    def on_light_level(self, luma, contrast):
        if self._tx_light:
            return
        self._luma_seen = True
        self.luma_meter.set_level(_luma_to_db(luma))
        self._set_label(self.luma_label, f"{luma:.0f} / 255 · contrast {contrast:.0f}", "text_dim")

    def on_light_tx_start(self, encoded):
        self._tx_light = True
        self.cell_strip.set_cells(encoded.cells, encoded.preamble_cells)
        self.light_chip.set(text="Flashing", color="purple", icon="bolt")
        self._set_label(
            self.light_info,
            f"Sending {len(encoded.payload)} bytes as light: {encoded.total_cells} flashes, "
            f"about {encoded.duration_s:.1f} s at {encoded.config.cell_ms} ms per flash.",
            "purple",
        )

    def on_light_tx_progress(self, fraction):
        if self._tx_light:
            self.light_chip.set(text=f"Flashing {int(fraction * 100)}%", color="purple", icon="bolt")

    def on_light_tx_done(self, encoded, cancelled):
        self._tx_light = False
        self.light_chip.set(text="Idle", color="text_muted", icon="activity")
        if cancelled:
            self._set_label(self.light_info, "Transmission stopped.", "amber")
        elif encoded is not None:
            self._set_label(
                self.light_info,
                f"Sent {len(encoded.payload)} bytes as light ({encoded.total_cells} flashes).",
                "green",
            )
        if self._rx_light_state != "idle":
            self.on_light_rx_state(self._rx_light_state)

    def on_light_tx_error(self, message):
        self._tx_light = False
        self.light_chip.set(text="Idle", color="text_muted", icon="activity")
        self._set_label(self.light_info, str(message), "red")

    def on_light_message(self, result):
        self._last_text = result.text
        self.last_text.text = result.text
        self.last_meta.text = (
            f"Received via light · {result.cell_s * 1000:.0f} ms per flash · "
            f"confidence {result.confidence:.0%}"
        )
        self.copy_button.opacity = 1.0
        self._set_label(
            self.light_info,
            f"Decoded {len(result.payload)} bytes as light (confidence {result.confidence:.0%}).",
            "green",
        )
