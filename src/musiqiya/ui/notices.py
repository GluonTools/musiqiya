"""Notices above the pages: a line of text, a button and a × to hide it. One at a time."""
from __future__ import annotations

from typing import Callable

from gi.repository import Gtk


class Notice(Gtk.Box):
    def __init__(self, button: str, on_button: Callable[[], None], on_dismiss: Callable[[], None] | None = None,
                 tooltip: str | None = None, dismiss_tooltip: str = "Hide"):
        self.active = False             # has something to say (it may be waiting its turn)
        self.on_change: Callable[[], None] = lambda: None
        super().__init__(spacing=12, visible=False, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.label = Gtk.Label(xalign=0, hexpand=True, wrap=True, css_classes=["heading"])
        self.button = Gtk.Button(label=button, css_classes=["suggested-action"], valign=Gtk.Align.CENTER,
                                 tooltip_text=tooltip)
        self.button.connect("clicked", lambda *_: on_button())
        self.dismiss = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat"],
                                  valign=Gtk.Align.CENTER, tooltip_text=dismiss_tooltip)
        self.dismiss.connect("clicked", lambda *_: (self.set_active(False), on_dismiss and on_dismiss()))
        for part in (self.label, self.button, self.dismiss):
            self.append(part)

    def show_text(self, text: str) -> None:
        self.label.set_text(text)
        self.set_active(True)

    def set_active(self, active: bool) -> None:
        self.active = active
        self.on_change()


class Notices(Gtk.Box):
    """Shows the first of `notices` that has something to say; the next one when that one is done."""

    def __init__(self, *notices: Notice):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.notices = notices
        for notice in notices:
            notice.on_change = self._update
            self.append(notice)

    def _update(self) -> None:
        first = next((n for n in self.notices if n.active), None)
        for notice in self.notices:
            notice.set_visible(notice is first)
