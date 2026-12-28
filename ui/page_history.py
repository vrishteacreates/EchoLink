"""Message History page: search, filter, copy, delete and clear stored messages."""

from __future__ import annotations

from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget

from .page_base import BasePage, row, spacer, vcenter
from .theme import FONT_BOLD, FONT_MED, FONT_MSG, FONT_SEMI, hex_rgba
from .widgets import (
    AutoLabel,
    Card,
    Chip,
    FitLabel,
    GlowButton,
    IconBadge,
    IconButton,
    NeonTextInput,
    SectionLabel,
    SegmentedControl,
)


def make_record_row(record, on_copy=None, on_delete=None):
    """Build one message card from a ``HistoryRecord``."""
    sent = record.direction == "sent"
    color = "amber" if sent else "green"
    mode_color = "cyan" if record.mode == "sound" else "purple"
    card = Card(bg="surface", border="border", padding=(dp(14), dp(10)), spacing=dp(6))

    top = row(height=30, spacing=dp(6))
    top.add_widget(vcenter(IconBadge("arrow_up" if sent else "arrow_down", color, 26, icon_size=14, radius=8)))
    top.add_widget(vcenter(Chip("SENT" if sent else "RECEIVED", color=color)))
    top.add_widget(vcenter(Chip("SOUND" if record.mode == "sound" else "LIGHT",
                               icon="sound" if record.mode == "sound" else "bolt", color=mode_color)))
    if record.status != "ok":
        card_color = "red" if record.status == "error" else "amber"
        top.add_widget(vcenter(Chip(record.status.upper(), color=card_color)))
    top.add_widget(Widget())
    top.add_widget(vcenter(FitLabel(text=record.short_time(), font_name=FONT_MED, font_size=sp(12),
                                    color=hex_rgba("text_muted"))))
    if on_copy is not None:
        top.add_widget(IconButton("copy", "text_dim", 30, 15, on_click=lambda *_: on_copy(record.text)))
    if on_delete is not None:
        top.add_widget(IconButton("trash", "text_dim", 30, 15, danger=True, on_click=lambda *_: on_delete(record.id)))
    card.add_widget(top)

    card.add_widget(AutoLabel(text=record.text, font_name=FONT_MSG, font_size=sp(15),
                              color=hex_rgba("text")))
    if record.detail:
        card.add_widget(AutoLabel(text=record.detail, font_name=FONT_MED, font_size=sp(11.5),
                                  color=hex_rgba("text_muted")))
    return card


class HistoryPage(BasePage):
    name = "history"
    title = "Message History"
    subtitle = "Messages sent and received on this device. Stored offline in SQLite."

    def build(self):
        self._mode = "all"
        self._direction = "all"
        self._search = ""

        self.search_input = NeonTextInput(
            hint="Search messages...", height=44, multiline=False,
            on_text=self._on_search,
        )
        self.add(self.search_input)

        self.add(SectionLabel("MODE"))
        self.mode_control = SegmentedControl(
            ["All", "Sound", "Light"], selected=0, accent="cyan",
            on_change=lambda idx: self._set_mode(("all", "sound", "light")[idx]),
        )
        self.add(self.mode_control)

        self.add(SectionLabel("DIRECTION"))
        self.direction_control = SegmentedControl(
            ["All", "Sent", "Received"], selected=0, accent="purple",
            on_change=lambda idx: self._set_direction(("all", "sent", "received")[idx]),
        )
        self.add(self.direction_control)

        bar = row(height=44, spacing=dp(10))
        self.count_label = FitLabel(text="0 messages", font_name=FONT_SEMI, font_size=sp(14),
                                    color=hex_rgba("text_dim"))
        bar.add_widget(vcenter(self.count_label))
        bar.add_widget(Widget())
        self.clear_button = GlowButton(
            "Clear All", icon="trash", variant="danger", height=38, font_size=13, width=128,
            on_click=lambda *_: self._confirm_clear(),
        )
        bar.add_widget(vcenter(self.clear_button))
        self.add(bar)

        self.list_box = BoxLayout(orientation="vertical", spacing=dp(10), size_hint_y=None)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        self.add(self.list_box)

        self.empty_label = AutoLabel(
            text="No messages yet. Send or receive a message and it will appear here.",
            font_name=FONT_MED, font_size=sp(14), color=hex_rgba("text_muted"),
        )
        self.add(self.empty_label)

    # ------------------------------------------------------------- callbacks
    def _on_search(self, _instance, text):
        self._search = text.strip()
        self.refresh()

    def _set_mode(self, mode):
        self._mode = mode
        self.refresh()

    def _set_direction(self, direction):
        self._direction = direction
        self.refresh()

    def _confirm_clear(self):
        self.app.modal.show_confirm(
            "Clear history",
            "Delete all stored messages? This cannot be undone.",
            confirm_text="Clear All",
            danger=True,
            on_confirm=self._clear_all,
        )

    def _clear_all(self):
        self.app.history.clear()
        self.refresh()
        self.app.notify_history_changed()
        self.app.toast("History cleared.", "info")

    # -------------------------------------------------------------- refresh
    def refresh(self):
        records = self.app.history.list(
            mode=None if self._mode == "all" else self._mode,
            direction=None if self._direction == "all" else self._direction,
            search=self._search or None,
        )
        self.list_box.clear_widgets()
        for record in records:
            self.list_box.add_widget(make_record_row(
                record,
                on_copy=self.app.copy_text,
                on_delete=self._delete_record,
            ))
        self.empty_label.opacity = 1.0 if not records else 0.0
        self.empty_label.height = self.empty_label.texture_size[1] if not records else dp(1)
        if not records and (self._mode != "all" or self._direction != "all" or self._search):
            self.empty_label.text = "No messages match this filter."
        else:
            self.empty_label.text = "No messages yet. Send or receive a message and it will appear here."
        word = "message" if len(records) == 1 else "messages"
        self.count_label.text = f"{len(records)} {word}"
        self.clear_button.set_enabled(bool(records))

    def _delete_record(self, record_id):
        if self.app.history.delete(record_id):
            self.refresh()
            self.app.notify_history_changed()
            self.app.toast("Message deleted.", "info")

    def on_enter(self):
        self.refresh()

    def on_history_changed(self):
        self.refresh()
