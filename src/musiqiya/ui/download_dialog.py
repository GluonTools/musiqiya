"""Ask where (and in which format) to download a track."""
from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gtk

from ..library import Track
from ..settings import AUDIO_FORMATS
from .common import choose_folder, short_path

DOWNLOAD, LATER, CANCEL = "download", "later", "cancel"


LISTED = 6   # titles named in the dialog; the rest are counted


class DownloadDialog(Adw.AlertDialog):
    """Download one or several tracks now (to the last folder used, or another), save them for later, or cancel."""

    def __init__(self, window, tracks: Track | list[Track], reason: str = ""):
        tracks = [tracks] if isinstance(tracks, Track) else list(tracks)
        self.window = window
        self.tracks = [t for t in tracks if not (window.library.get(t.id) or t).on_device]
        self.track = tracks[0]   # the first, for a single-track dialog
        here = len(tracks) - len(self.tracks)
        if len(tracks) == 1:
            heading = "Not Downloaded Yet" if reason else "Download"
            body = "\n".join(filter(None, [reason, self.track.title, self.track.subtitle]))
        else:
            heading = f"Download {len(self.tracks)} Tracks"
            names = [f"• {t.title}" for t in self.tracks[:LISTED]]
            if len(self.tracks) > LISTED:
                names.append(f"and {len(self.tracks) - LISTED} more")
            if here:
                names.append(f"({here} already on this device)")
            body = "\n".join(filter(None, [reason] + names))
        super().__init__(heading=heading, body=body)
        self.folder = window.settings.download_folder

        self.add_response(CANCEL, "Cancel")
        if any(not window.library.get(t.id) for t in self.tracks):
            self.add_response(LATER, "Save for Later")
        self.add_response(DOWNLOAD, "Download" if len(self.tracks) <= 1 else f"Download {len(self.tracks)}")
        self.set_response_enabled(DOWNLOAD, bool(self.tracks))
        self.set_response_appearance(DOWNLOAD, Adw.ResponseAppearance.SUGGESTED)
        self.set_default_response(DOWNLOAD)
        self.set_close_response(CANCEL)

        group = Adw.PreferencesGroup()
        self.folder_row = Adw.ActionRow(title="Folder", subtitle=short_path(self.folder), use_markup=False)
        change = Gtk.Button(label="Change…", valign=Gtk.Align.CENTER)
        change.connect("clicked", lambda *_: choose_folder(window, self.set_folder, initial=self.folder,
                                                           title="Download To"))
        self.folder_row.add_suffix(change)
        group.add(self.folder_row)

        self.format_keys = list(AUDIO_FORMATS)
        self.format_row = Adw.ComboRow(title="Format", model=Gtk.StringList.new(list(AUDIO_FORMATS.values())))
        self.format_row.set_selected(self.format_keys.index(window.settings.audio_format))
        if not window.backend.ffmpeg:
            self.format_row.set_sensitive(False)
            self.format_row.set_subtitle("No ffmpeg found: YouTube's audio is kept as it is")
        group.add(self.format_row)
        self.set_extra_child(group)
        self.connect("response", self._on_response)

    @property
    def audio_format(self) -> str:
        return self.format_keys[self.format_row.get_selected()]

    def set_folder(self, folder: Path) -> None:
        self.folder = folder
        self.folder_row.set_subtitle(short_path(folder))

    def _on_response(self, _dialog, response: str) -> None:
        if response == DOWNLOAD:
            self.window.download(self.tracks, self.folder, self.audio_format)
        elif response == LATER:
            self.window.save_for_later(self.tracks)
