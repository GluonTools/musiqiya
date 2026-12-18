"""Search YouTube; pick a result to download it."""
from __future__ import annotations

from gi.repository import Adw, Gtk

from ..library import Track
from ..youtube import SEARCH_MODES, is_link
from .common import in_background
from .rows import DOWNLOAD_MODE, TrackRow
from .track_list import Action, TrackList


class SearchPage(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.searching = False
        self.from_link = False

        bar = Gtk.Box(spacing=6, margin_top=12, margin_bottom=6, margin_start=12, margin_end=12)
        self.entry = Gtk.SearchEntry(placeholder_text="Song, artist, album or YouTube link", hexpand=True)
        self.entry.connect("activate", lambda *_: self.search())
        self.mode_keys = list(SEARCH_MODES)
        self.mode = Gtk.DropDown.new_from_strings(list(SEARCH_MODES.values()))
        self.mode.set_tooltip_text("What you are searching for")
        self.button = Gtk.Button(label="Search", css_classes=["suggested-action"])
        self.button.connect("clicked", lambda *_: self.search())
        for widget in (self.entry, self.mode, self.button):
            bar.append(widget)
        self.append(bar)

        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(Adw.StatusPage(icon_name="system-search-symbolic", title="Find Music",
                                            description="Search YouTube by song, artist or album"), "empty")
        spinner = Gtk.Spinner(spinning=True, width_request=32, height_request=32,
                              halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.stack.add_named(spinner, "searching")
        self.error = Adw.StatusPage(icon_name="dialog-warning-symbolic", title="Search Failed")
        self.stack.add_named(self.error, "error")
        self.tracks = TrackList(
            lambda track: TrackRow(window, track, window.activate_from_search, DOWNLOAD_MODE),
            [Action("download", "Download…", lambda tracks: window.open_download_dialog(tracks),
                    enabled=lambda tracks: any(not self._known(t).on_device and not window.downloads.state(t.id)
                                               for t in tracks),
                    button=True, suggested=True),
             Action("save", "Save for Later", lambda tracks: window.save_for_later(tracks),
                    enabled=lambda tracks: any(not window.library.get(t.id) for t in tracks), button=True)],
            hint="Select tracks to download: Ctrl+click for several, Shift+click for a range, Ctrl+A for all")
        self.stack.add_named(self.tracks, "results")
        self.append(self.stack)
        window.downloads.listeners.append(self.refresh_row)

    @property
    def search_mode(self) -> str:
        return self.mode_keys[self.mode.get_selected()]

    def search(self, text: str | None = None, mode: str | None = None) -> None:
        if text is not None:
            self.entry.set_text(text)
        if mode is not None:
            self.mode.set_selected(self.mode_keys.index(mode))
        query, mode = self.entry.get_text(), self.search_mode
        if not query.strip() or self.searching:
            return
        self.searching = True
        self.from_link = is_link(query)  # a link to one video goes straight to downloading it
        self.button.set_sensitive(False)
        self.stack.set_visible_child_name("searching")
        in_background(lambda: self.window.backend.search(query, mode), self.show_results, self.show_error)

    def show_results(self, tracks: list[Track]) -> None:
        self.searching = False
        self.button.set_sensitive(True)
        if not tracks:
            self.tracks.set_tracks([])
            self.show_error(Exception("Nothing found. Try other words."), title="No Results")
            return
        self.tracks.set_tracks(tracks)
        self.stack.set_visible_child_name("results")
        if self.from_link and len(tracks) == 1:
            self.window.activate_from_search(self.rows[tracks[0].id].current_track())
        elif self.from_link:
            self.tracks.list.select_all()   # a playlist or album: ready to download in one go

    def show_error(self, error: Exception, title: str = "Search Failed") -> None:
        self.searching = False
        self.button.set_sensitive(True)
        self.error.set_title(title)
        self.error.set_description(str(error))
        self.stack.set_visible_child_name("error")

    @property
    def rows(self) -> dict[str, TrackRow]:
        return self.tracks.rows

    def _known(self, track: Track) -> Track:
        return self.window.library.get(track.id) or track

    def refresh_row(self, track_id: str) -> None:
        self.tracks.refresh_row(track_id)

    def refresh(self) -> None:
        self.tracks.refresh()
