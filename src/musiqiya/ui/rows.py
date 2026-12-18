"""A track in a list: thumbnail, title, artist · album · duration, and its state."""
from __future__ import annotations

from typing import Callable

from gi.repository import Adw, Gtk

from ..browse import FolderEntry
from ..library import Track


DOWNLOAD_MODE, LISTEN_MODE = "download", "listen"


class TrackRow(Adw.ActionRow):
    """In the Download tab a row only shows the track's state (select rows, then act on them);
    in the Listen tab it also has its own Play (or Download…) button, and the track's details."""

    def __init__(self, window, track: Track, on_activate: Callable[[Track], None], mode: str = DOWNLOAD_MODE,
                 context: str = ""):
        super().__init__(title=track.title, subtitle=track.subtitle, use_markup=False, activatable=True)
        self.window = window
        self.track = track
        self.mode = mode
        self.context = context          # e.g. the folder it is in, in search results
        self.set_title_lines(2)
        self.set_subtitle_lines(1)
        self.connect("activated", lambda *_: on_activate(self.current_track()))
        self.add_prefix(window.thumbnails.picture(track.video_id))

        self.progress = Gtk.ProgressBar(valign=Gtk.Align.CENTER, show_text=True, css_classes=["download-progress"])
        self.status = Gtk.Label(css_classes=["caption"])
        self.plays = Gtk.Label(css_classes=["dim-label", "caption", "plays"])
        self.stars = Gtk.Label(css_classes=["caption", "stars-label"])
        widgets = [self.stars, self.plays, self.status, self.progress]
        if mode == LISTEN_MODE:
            self.play_button = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Play",
                                          valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
            self.play_button.connect("clicked", lambda *_: on_activate(self.current_track()))
            self.download_button = Gtk.Button(icon_name="folder-download-symbolic", tooltip_text="Download…",
                                              valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
            self.download_button.connect("clicked", lambda *_: window.open_download_dialog(self.current_track()))
            self.folder_button = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show in folder",
                                            valign=Gtk.Align.CENTER, css_classes=["flat"])
            self.folder_button.connect("clicked", lambda *_: window.show_in_folder(self.current_track().path))
            self.more_button = Gtk.Button(icon_name="view-more-symbolic", tooltip_text="Stars, tags, playlists, move…",
                                          valign=Gtk.Align.CENTER, css_classes=["flat"])
            self.more_button.connect("clicked", lambda *_: window.open_track_dialog(self.current_track()))
            widgets += [self.play_button, self.download_button, self.folder_button, self.more_button]
        for widget in widgets:
            self.add_suffix(widget)
        self.update()

    def current_track(self) -> Track:
        """The library's copy when there is one (it knows the file and the plays)."""
        return self.window.library.get(self.track.id) or self.track

    def update(self) -> None:
        track = self.current_track()
        state = self.window.downloads.state(track.id)
        saved = self.window.library.get(track.id) is not None
        downloading = state is not None
        on_device = track.on_device and not downloading

        self.progress.set_visible(downloading)
        if downloading:
            fraction, text = state
            if fraction is None:
                self.progress.pulse()
            else:
                self.progress.set_fraction(fraction)
            self.progress.set_text(text)
        player = getattr(self.window, "player", None)
        playing = player is not None and player.current is not None and player.current.id == track.id
        if playing:
            self.status.set_label("Playing")
            self.status.set_css_classes(["caption", "accent"])
        elif on_device:
            self.status.set_label("On device")
            self.status.set_css_classes(["caption", "status-downloaded"])
        elif self.mode == LISTEN_MODE:
            self.status.set_label("Online")
            self.status.set_css_classes(["caption", "dim-label"])
        else:
            self.status.set_label("Saved")
            self.status.set_css_classes(["caption", "dim-label"])
        # In Listen, "On device" goes without saying: the Play button says it
        self.status.set_visible(not downloading and (playing or (
            (not on_device) if self.mode == LISTEN_MODE else (on_device or saved))))
        self.plays.set_visible(self.mode == LISTEN_MODE and track.plays > 0)
        self.plays.set_label(f"{track.plays} play{'s' if track.plays != 1 else ''}")
        self.stars.set_visible(self.mode == LISTEN_MODE and track.rating > 0)
        self.stars.set_label("★" * track.rating)
        self.stars.set_tooltip_text(f"{track.rating} star{'s' if track.rating != 1 else ''}")
        if self.mode == LISTEN_MODE:
            self.play_button.set_visible(on_device)
            self.download_button.set_visible(not on_device and not downloading)
            self.folder_button.set_visible(on_device)
            self.more_button.set_visible(on_device)
        subtitle = track.subtitle + (f" · {track.tags}" if track.tags and self.mode == LISTEN_MODE else "")
        if self.context:
            subtitle += f" · in {self.context}"
        if self.get_subtitle() != subtitle:
            self.set_subtitle(subtitle)


class FolderRow(Adw.ActionRow):
    """A folder in the Listen tab's folder view: open it (double-click, Enter or ›) or play all of it."""

    def __init__(self, entry: FolderEntry, tracks: Callable[[], list[Track]],
                 on_open: Callable[[FolderEntry], None], on_play: Callable[[FolderEntry], None]):
        details = [f"{entry.songs} song{'s' if entry.songs != 1 else ''}"]
        if entry.plays:
            details.append(f"{entry.plays} play{'s' if entry.plays != 1 else ''}")
        if entry.tags:
            details.append("; ".join(entry.tags))
        super().__init__(title=entry.name, subtitle=" · ".join(details), use_markup=False, activatable=True)
        self.entry = entry
        self.folder = entry.path
        self.tracks = tracks
        self.add_css_class("folder-row")
        self.add_prefix(Gtk.Image(icon_name="folder-symbolic", pixel_size=32, css_classes=["folder-icon"]))
        play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Play all of it",
                          valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        play.connect("clicked", lambda *_: on_play(entry))
        self.play_button = play
        open_button = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Open",
                                 valign=Gtk.Align.CENTER, css_classes=["flat"])
        open_button.connect("clicked", lambda *_: on_open(entry))
        self.open_button = open_button
        self.add_suffix(play)
        self.add_suffix(open_button)
        self.connect("activated", lambda *_: on_open(entry))
