"""The songs proposed for deletion when the music passes its space limit: nothing goes unless you agree."""
from __future__ import annotations

from typing import Callable

from gi.repository import Adw, Gtk

from ..library import Track, format_size
from ..space import Proposal


class SpaceDialog(Adw.Dialog):
    def __init__(self, proposal: Proposal, on_delete: Callable[[list[Track]], None]):
        super().__init__(title="Free Some Space", content_width=560, content_height=560)
        self.proposal = proposal
        self.on_delete = on_delete
        text = (f"Your music takes {format_size(proposal.used)}, over the limit of {format_size(proposal.limit)}. "
                "These are the songs you play least. Songs with stars, in playlists, or new or played in the last "
                "30 days are not listed. If you sync the music folder, they are deleted on your other devices too.")
        if not proposal.enough:
            text += " Deleting them all is not enough to get below the limit."
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(description=text)
        self.checks: list[tuple[Gtk.CheckButton, Track, int]] = []
        for track, size in proposal.songs:
            plays = f"{track.plays} play{'s' if track.plays != 1 else ''}" if track.plays else "Never played"
            row = Adw.ActionRow(title=track.title, use_markup=False,
                                subtitle=" · ".join(p for p in (track.artist, plays, format_size(size)) if p))
            check = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
            check.connect("toggled", lambda *_: self._update())
            row.add_prefix(check)
            row.set_activatable_widget(check)
            group.add(row)
            self.checks.append((check, track, size))
        page.add(group)
        cancel = Gtk.Button(label="Keep Them")
        cancel.connect("clicked", lambda *_: self.close())
        self.delete = Gtk.Button(css_classes=["destructive-action"])
        self.delete.connect("clicked", self._on_delete)
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        header.pack_start(cancel)
        header.pack_end(self.delete)
        view = Adw.ToolbarView(content=page)
        view.add_top_bar(header)
        self.set_child(view)
        self._update()

    def chosen(self) -> list[Track]:
        return [track for check, track, _ in self.checks if check.get_active()]

    def _update(self) -> None:
        size = sum(size for check, _, size in self.checks if check.get_active())
        self.delete.set_label(f"Move to Trash ({format_size(size)})")
        self.delete.set_sensitive(bool(self.chosen()))

    def _on_delete(self, *_) -> None:
        tracks = self.chosen()
        self.close()
        self.on_delete(tracks)
