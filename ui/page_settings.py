"""Settings page: sound, light and general options saved to the local JSON file."""

from __future__ import annotations

from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from core import __version__
from core.audio_io import default_input_label, default_output_label, list_devices
from core.paths import app_data_dir

from .page_base import BasePage, row, spacer, vcenter
from .theme import FONT_MED, FONT_SEMI, hex_rgba
from .widgets import (
    AutoLabel,
    Card,
    FitLabel,
    GlowButton,
    NeonSlider,
    SectionLabel,
    SegmentedControl,
    ToggleSwitch,
)


class SettingsPage(BasePage):
    name = "settings"
    title = "Settings"
    subtitle = "Tune sound, light and storage. Changes save automatically."

    def build(self):
        self._build_sound_card()
        self._build_light_card()
        self._build_general_card()
        self._load_values()

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _caption(text: str) -> FitLabel:
        return FitLabel(text=text, font_name=FONT_SEMI, font_size=sp(13.5),
                        color=hex_rgba("text"))

    @staticmethod
    def _value(text: str, color="cyan") -> FitLabel:
        return FitLabel(text=text, font_name=FONT_SEMI, font_size=sp(13.5),
                        color=hex_rgba(color))

    def _caption_row(self, text: str, value: FitLabel):
        r = row(height=28, spacing=dp(8))
        r.add_widget(vcenter(self._caption(text)))
        r.add_widget(Widget())
        r.add_widget(vcenter(value))
        return r

    def _toggle_row(self, text: str, toggle: ToggleSwitch):
        r = row(height=44, spacing=dp(10))
        label = AutoLabel(text=text, font_name=FONT_MED, font_size=sp(13.5),
                          color=hex_rgba("text"), valign="middle")
        r.add_widget(vcenter(label, fill_x=True))
        r.add_widget(vcenter(toggle))
        return r

    # -------------------------------------------------------------- sound
    def _build_sound_card(self):
        card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        card.add_widget(SectionLabel("SOUND"))
        self.volume_value = self._value("55%")
        card.add_widget(self._caption_row("Speaker volume", self.volume_value))
        self.volume_slider = NeonSlider(
            value=0.5, accent="cyan",
            on_change=self._on_volume, on_release=self._on_volume_release,
        )
        card.add_widget(self.volume_slider)

        card.add_widget(SectionLabel("SEND SPEED (BIT RATE)"))
        self.rate_control = SegmentedControl(
            ["Slow · 150", "Normal · 300", "Fast · 600"], selected=1, accent="cyan",
            on_change=lambda idx: self.app.settings.set("audio_bit_rate", (150, 300, 600)[idx]),
        )
        card.add_widget(self.rate_control)
        card.add_widget(AutoLabel(
            text="Slow is the most reliable in a noisy room. Fast is shorter but needs a quiet setup.",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))

        card.add_widget(SectionLabel("SQUELCH SENSITIVITY"))
        self.sensitivity_control = SegmentedControl(
            ["Low", "Normal", "High"], selected=1, accent="cyan",
            on_change=lambda idx: self.app.settings.set("squelch_sensitivity", ("low", "normal", "high")[idx]),
        )
        card.add_widget(self.sensitivity_control)
        card.add_widget(AutoLabel(
            text="High starts receiving on quieter sounds but may react to room noise.",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))

        self.auto_rate_toggle = ToggleSwitch(
            active=True, on_change=lambda active: self.app.settings.set("auto_try_other_bit_rates", bool(active)),
        )
        card.add_widget(self._toggle_row("Try other bit rates automatically", self.auto_rate_toggle))

        card.add_widget(self._device_row("Speaker device", "output"))
        card.add_widget(self._device_row("Microphone device", "input"))
        self.add(card)

    def _device_row(self, caption: str, kind: str):
        box = BoxLayout(orientation="vertical", spacing=dp(4), size_hint_y=None)
        col = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(46), spacing=dp(10))
        texts = BoxLayout(orientation="vertical", spacing=dp(1), size_hint_x=1)
        texts.add_widget(vcenter(self._caption(caption)))
        label = AutoLabel(text="", font_name=FONT_MED, font_size=sp(12),
                          color=hex_rgba("text_muted"))
        texts.add_widget(label)
        col.add_widget(texts)
        button = GlowButton(
            "Change", icon="settings", variant="secondary", height=36, font_size=13, width=108,
            on_click=lambda *_: self._choose_device(kind, label),
        )
        col.add_widget(vcenter(button))
        box.add_widget(col)
        box.add_widget(AutoLabel(
            text=f"Used when 'Automatic' is selected: {self._auto_label(kind)}",
            font_name=FONT_MED, font_size=sp(11.5), color=hex_rgba("text_muted"),
        ))
        if kind == "output":
            self.output_label = label
        else:
            self.input_label = label
        return box

    @staticmethod
    def _auto_label(kind: str) -> str:
        try:
            return default_output_label() if kind == "output" else default_input_label()
        except Exception:
            return "Automatic"

    def _device_display(self, kind: str) -> str:
        key = "output_device" if kind == "output" else "input_device"
        value = self.app.settings.get(key)
        if value in ("", None):
            return self._auto_label(kind)
        return str(value)

    def _choose_device(self, kind: str, label: AutoLabel):
        key = "output_device" if kind == "output" else "input_device"
        current = self.app.settings.get(key)
        options = [("", f"Automatic - {self._auto_label(kind)}")]
        try:
            devices = list_devices(kind)
        except Exception:
            devices = []
        for dev in devices:
            options.append((dev.index, dev.label()))

        def on_select(value):
            # Store the device name (not the index) so it survives a restart.
            if value == "":
                chosen = ""
            else:
                chosen = next((text for val, text in options if val == value), "")
            self.app.settings.set(key, chosen)
            label.text = self._device_display(kind)
            self.app.toast(f"{'Speaker' if kind == 'output' else 'Microphone'} device updated.", "info")

        selected = ""
        if current not in ("", None):
            for value, text in options:
                if text == current:
                    selected = value
                    break
        self.app.modal.show_select(
            "Choose speaker device" if kind == "output" else "Choose microphone device",
            options, selected=selected, on_select=on_select,
            subtitle="Changes apply the next time you send or receive.",
        )

    # -------------------------------------------------------------- light
    def _build_light_card(self):
        card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        card.add_widget(SectionLabel("LIGHT"))

        card.add_widget(SectionLabel("FLASH SPEED (CELL SIZE)"))
        self.cell_control = SegmentedControl(
            ["Fast · 60 ms", "Normal · 80 ms", "Slow · 120 ms"], selected=1, accent="purple",
            on_change=lambda idx: self.app.settings.set("light_cell_ms", (60, 80, 120)[idx]),
        )
        card.add_widget(self.cell_control)
        card.add_widget(AutoLabel(
            text="A longer flash is easier for a camera to see. A shorter flash is faster.",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))

        card.add_widget(SectionLabel("LIGHT SOURCE"))
        self.source_control = SegmentedControl(
            ["Screen Flash", "Flashlight"], selected=0, accent="purple",
            on_change=self._on_source_change,
        )
        card.add_widget(self.source_control)

        self.countdown_toggle = ToggleSwitch(
            active=True, accent="purple",
            on_change=lambda active: self.app.settings.set("light_countdown", bool(active)),
        )
        card.add_widget(self._toggle_row("3-2-1 countdown before sending light", self.countdown_toggle))

        card.add_widget(SectionLabel("CAMERA FOR RECEIVING"))
        self.camera_control = SegmentedControl(
            ["Camera 0", "Camera 1", "Camera 2"], selected=0, accent="purple",
            on_change=lambda idx: self.app.settings.set("camera_index", idx),
        )
        card.add_widget(self.camera_control)

        self.contrast_value = self._value("12", "purple")
        card.add_widget(self._caption_row("Minimum flash contrast", self.contrast_value))
        self.contrast_slider = NeonSlider(
            value=0.15, accent="purple",
            on_change=self._on_contrast, on_release=self._on_contrast_release,
        )
        card.add_widget(self.contrast_slider)
        self.add(card)

    def _on_source_change(self, index):
        source = "torch" if index == 1 else "screen"
        if source == "torch" and not self.app.torch_available:
            self.source_control.select(0, notify=False)
            self.app.settings.set("light_source", "screen")
            self.app.toast("Flashlight is only available on Android phones. Screen flash is used instead.", "warn")
            return
        self.app.settings.set("light_source", source)

    # ------------------------------------------------------------ general
    def _build_general_card(self):
        card = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(10))
        card.add_widget(SectionLabel("GENERAL"))

        card.add_widget(SectionLabel("MAXIMUM HISTORY ENTRIES"))
        self.history_control = SegmentedControl(
            ["100", "250", "500", "1000"], selected=2, accent="cyan",
            on_change=self._on_history_limit,
        )
        card.add_widget(self.history_control)

        self.hints_toggle = ToggleSwitch(
            active=True, on_change=lambda active: self.app.settings.set("show_hints", bool(active)),
        )
        card.add_widget(self._toggle_row("Show helpful hints", self.hints_toggle))

        reset_row = row(height=44, spacing=dp(10))
        reset_row.add_widget(Widget())
        reset_row.add_widget(GlowButton(
            "Reset Settings", icon="refresh", variant="danger", height=40, font_size=13, width=172,
            on_click=lambda *_: self._confirm_reset(),
        ))
        card.add_widget(reset_row)
        self.add(card)

        about = Card(bg="surface", padding=(dp(16), dp(14)), spacing=dp(8))
        about.add_widget(SectionLabel("ABOUT"))
        about.add_widget(AutoLabel(
            text=f"EchoLink {__version__} · Offline text messaging over sound and light.",
            font_name=FONT_SEMI, font_size=sp(14), color=hex_rgba("text"),
        ))
        about.add_widget(AutoLabel(
            text="EchoLink works fully offline. It does not use the Internet, Wi-Fi, Bluetooth, "
                 "USB cables, mobile data or external servers. It only uses the speaker, microphone, "
                 "screen and camera of this device.",
            font_name=FONT_MED, font_size=sp(12.5), color=hex_rgba("text_dim"),
        ))
        about.add_widget(AutoLabel(
            text=f"Data folder: {app_data_dir()}",
            font_name=FONT_MED, font_size=sp(12), color=hex_rgba("text_muted"),
        ))
        self.add(about)

    def _on_volume(self, value):
        volume = round(0.10 + float(value) * 0.80, 2)
        self.app.settings.set("volume", volume, save=False)
        self.volume_value.text = f"{int(round(volume * 100))}%"

    def _on_volume_release(self, _value):
        self.app.settings.save()

    def _on_contrast(self, value):
        contrast = round(3.0 + float(value) * 57.0, 1)
        self.app.settings.set("light_min_contrast", contrast, save=False)
        self.contrast_value.text = f"{contrast:.0f}"

    def _on_contrast_release(self, _value):
        self.app.settings.save()

    def _on_history_limit(self, index):
        limit = (100, 250, 500, 1000)[index]
        self.app.settings.set("max_history", limit)
        self.app.history.max_entries = limit

    def _confirm_reset(self):
        self.app.modal.show_confirm(
            "Reset settings",
            "Restore all settings to their default values? Your message history is not deleted.",
            confirm_text="Reset",
            danger=True,
            on_confirm=self._reset,
        )

    def _reset(self):
        self.app.settings.reset()
        self.app.history.max_entries = self.app.settings.get("max_history")
        self._load_values()
        self.app.toast("Settings reset to defaults.", "info")

    # ------------------------------------------------------- load / refresh
    def _load_values(self):
        s = self.app.settings
        volume = float(s.get("volume"))
        self.volume_slider.set_value((volume - 0.10) / 0.80, notify=False)
        self.volume_value.text = f"{int(round(volume * 100))}%"

        rate = int(s.get("audio_bit_rate"))
        self.rate_control.select({150: 0, 300: 1, 600: 2}.get(rate, 1), notify=False)
        sensitivity = str(s.get("squelch_sensitivity"))
        self.sensitivity_control.select({"low": 0, "normal": 1, "high": 2}.get(sensitivity, 1), notify=False)
        self.auto_rate_toggle.set_active(bool(s.get("auto_try_other_bit_rates")), animate=False, notify=False)

        cell = int(s.get("light_cell_ms"))
        cell_index = min(range(3), key=lambda i: abs((60, 80, 120)[i] - cell))
        self.cell_control.select(cell_index, notify=False)
        source = str(s.get("light_source"))
        if source == "torch" and not self.app.torch_available:
            source = "screen"
        self.source_control.select(1 if source == "torch" else 0, notify=False)
        self.countdown_toggle.set_active(bool(s.get("light_countdown")), animate=False, notify=False)
        self.camera_control.select(int(s.get("camera_index")) % 3, notify=False)
        contrast = float(s.get("light_min_contrast"))
        self.contrast_slider.set_value((contrast - 3.0) / 57.0, notify=False)
        self.contrast_value.text = f"{contrast:.0f}"

        maximum = int(s.get("max_history"))
        history_choices = (100, 250, 500, 1000)
        self.history_control.select(
            min(range(4), key=lambda i: abs(history_choices[i] - maximum)), notify=False
        )
        self.hints_toggle.set_active(bool(s.get("show_hints")), animate=False, notify=False)

        self.output_label.text = self._device_display("output")
        self.input_label.text = self._device_display("input")

    def on_enter(self):
        self._load_values()
