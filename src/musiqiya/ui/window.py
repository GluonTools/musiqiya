"""The main window: Search and Library views, downloads, playing."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from gi.repository import Adw, Gio, GLib, Gtk

import time

from .. import carbon, filetags, paths, playlists, savings
from ..library import ON_DEVICE, Library, Track
from ..playlists import Playlist
from ..settings import Settings
from .common import Thumbnails, in_background, short_path
from .download_dialog import DownloadDialog
from .downloads import Downloads
from .library_page import LibraryPage
from .player_bar import PlayerBar
from .playlists_page import PlaylistsPage
from .preferences import PreferencesDialog
from .search_page import SearchPage
from .track_dialog import TrackDialog

RESCAN_EVERY_S = 5   # at most, when the window comes back to the front


def open_with_default_app(path: Path, window: Gtk.Window, on_error: Callable[[str], None],
                          reveal: bool = False) -> None:
    """Open a file in the desktop's default app for its type (your music player), or a
    folder in the file manager; `reveal` opens the file's folder with the file selected."""
    launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(path)))

    def done(launcher, result):
        try:
            if reveal:
                launcher.open_containing_folder_finish(result)
            else:
                launcher.launch_finish(result)
        except GLib.Error as e:
            if not e.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                on_error(e.message)
    if reveal:
        launcher.open_containing_folder(window, None, done)
    else:
        launcher.launch(window, None, done)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, library: Library, settings: Settings, backend,
                 opener=open_with_default_app, thumbnails: Thumbnails | None = None, player_engine=None):
        super().__init__(application=app, title="Musiqiya", default_width=900, default_height=680)
        self.library = library
        self.settings = settings
        self.backend = backend
        self.opener = opener
        self.thumbnails = thumbnails or Thumbnails()
        self.downloads = Downloads(backend, self._download_finished, self._download_failed)
        self.player = PlayerBar(self, player_engine)
        self.last_dialog: Adw.Dialog | None = None   # the dialog shown most recently (tests read it)
        self.playlists: list[Playlist] = []
        self.grid = carbon.grid_intensity(settings.country)
        self.last_scan = 0.0

        self.stack = Adw.ViewStack()
        self.search_page = SearchPage(self)
        self.library_page = LibraryPage(self)
        self.playlists_page = PlaylistsPage(self)
        # Download: find music and get it. Listen: the music you have, to play.
        self.stack.add_titled_with_icon(self.search_page, "search", "Download", "folder-download-symbolic")
        self.stack.add_titled_with_icon(self.library_page, "library", "Listen", "media-playback-start-symbolic")
        self.stack.add_titled_with_icon(self.playlists_page, "playlists", "Playlists",
                                        "view-list-bullet-symbolic")
        self.stack.connect("notify::visible-child-name", self._on_view_changed)

        header = Adw.HeaderBar(title_widget=Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        menu = Gio.Menu()
        menu.append("Preferences", "win.preferences")
        menu.append("Storage", "win.storage")
        menu.append("Listening and Savings", "win.impact")
        menu.append("Rescan Music Folders", "win.rescan")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        badge_content = Adw.ButtonContent(icon_name="power-profile-power-saver-symbolic", label="")
        self.badge = Gtk.Button(child=badge_content, css_classes=["flat", "savings-badge"], visible=False)
        self.badge.content = badge_content
        self.badge.connect("clicked", lambda *_: self.show_preferences("impact"))
        header.pack_start(self.badge)
        for name, callback in (("preferences", lambda *_: self.show_preferences()),
                               ("storage", lambda *_: self.show_preferences("storage")),
                               ("impact", lambda *_: self.show_preferences("impact")),
                               ("rescan", lambda *_: self.rescan(notify=True))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)

        self.toasts = Adw.ToastOverlay(child=self.stack)
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(header)
        view.add_bottom_bar(self.player)
        self.player.listeners.append(self._on_now_playing)
        self.set_content(view)
        self.connect("close-request", self._on_close)
        self.connect("notify::is-active", self._on_active)
        self.library.attach_log(self.settings.device_log())
        self.rescan()
        self.update_badge()
        # fresher grid figures, at most once a month, when online
        in_background(carbon.refresh, lambda updated: updated and self.update_grid(), lambda error: None)

    # ----- navigation -----

    def show_view(self, name: str) -> None:
        self.stack.set_visible_child_name(name)

    def _on_view_changed(self, *_):
        if self.stack.get_visible_child_name() == "library":
            self.library_page.refresh()

    def present_dialog(self, dialog: Adw.Dialog) -> Adw.Dialog:
        self.last_dialog = dialog
        dialog.present(self)
        return dialog

    def show_preferences(self, page: str = "general") -> PreferencesDialog:
        return self.present_dialog(PreferencesDialog(self, page))

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    # ----- tracks -----

    def activate_from_search(self, track: Track) -> None:
        """A search result: play it if it is on the device, else offer to download it."""
        if track.on_device:
            self.play(track)
        else:
            self.open_download_dialog(track)

    def play(self, track: Track, queue: list[Track] | None = None) -> None:
        """Play a track, then the rest of `queue` after it; one not on the device must be downloaded first."""
        if not track.on_device:
            if self.downloads.state(track.id):
                self.toast(f"“{track.title}” is still downloading")
                return
            self.open_download_dialog(track, reason="This track has to be downloaded before you can listen to it.")
            return
        if self.settings.play_in == "app":
            self.open_in_app([track])
            return
        queue = [t for t in (queue or [track]) if t.on_device]
        ids = [t.id for t in queue]
        if track.id not in ids:
            queue, ids = [track], [track.id]
        self.player.play_queue(queue, ids.index(track.id))

    def listened(self, track: Track, seconds: float, counted: bool) -> None:
        """The player's report: `seconds` of `track` were really heard."""
        self.library.record_listen(track.id, seconds, counted)
        self.library_page.refresh()
        self.update_badge()

    def _on_now_playing(self, track_id: str | None) -> None:
        if track_id:
            self.library_page.tracks.refresh_row(track_id)
            self.search_page.refresh_row(track_id)

    def show_in_folder(self, path: Path | str) -> None:
        """A folder opens in the file manager; a file opens its folder, with the file selected."""
        path = Path(path)
        if not path.exists():
            self.toast(f"{short_path(path)} is no longer there")
            return
        self.opener(path, self, lambda message: self.toast(f"Could not open the folder: {message}"),
                    reveal=path.is_file())

    def open_download_dialog(self, tracks: Track | list[Track], reason: str = "") -> DownloadDialog | None:
        tracks = [tracks] if isinstance(tracks, Track) else list(tracks)
        if not tracks:
            return None
        return self.present_dialog(DownloadDialog(self, tracks, reason))

    def download(self, tracks: Track | list[Track], folder: Path, audio_format: str) -> None:
        tracks = [tracks] if isinstance(tracks, Track) else list(tracks)
        tracks = [t for t in tracks if t.video_id]   # local files did not come from YouTube
        if not tracks:
            self.toast("There is nothing to download")
            return
        self.settings.remember_download_folder(folder)
        self.settings.save()
        started = [t for t in tracks if self.downloads.start(t, folder, audio_format)]
        if len(started) == 1:
            self.toast(f"Downloading “{started[0].title}” to {short_path(folder)}")
        elif started:
            self.toast(f"Downloading {len(started)} tracks to {short_path(folder)}")

    def save_for_later(self, tracks: Track | list[Track]) -> None:
        tracks = [tracks] if isinstance(tracks, Track) else list(tracks)
        new = [t for t in tracks if not self.library.get(t.id)]
        for track in new:
            self.library.save_for_later(track)
            self.search_page.refresh_row(track.id)
        self.library_page.refresh()
        if len(new) == 1:
            self.toast(f"Saved “{new[0].title}” for later")
        elif new:
            self.toast(f"Saved {len(new)} tracks for later")

    def play_many(self, tracks: list[Track]) -> None:
        tracks = [t for t in tracks if t.on_device]
        if not tracks:
            return
        if self.settings.play_in == "app":
            self.open_in_app(tracks)
        else:
            self.player.play_queue(tracks)

    def open_in_app(self, tracks: list[Track]) -> None:
        """Open tracks in the system's music app (several as one queue: a playlist file in the cache).
        Musiqiya cannot see what that app plays, so each counts as one full listen (estimated)."""
        tracks = [t for t in tracks if t.on_device]
        if not tracks:
            return
        if len(tracks) == 1:
            track = tracks[0]
            self.opener(Path(track.path), self, lambda message: self.toast(f"Could not open the track: {message}"))
            self.library.record_play(track.id)
            self.library_page.refresh()
            self.update_badge()
            return
        queue = playlists.Playlist(paths.cache_dir() / "Musiqiya queue.m3u8", [Path(t.path) for t in tracks])
        try:
            playlists.write(queue, {t.path: t for t in tracks})
        except OSError as e:
            self.toast(f"Could not make the queue: {e}")
            return
        self.opener(queue.path, self, lambda message: self.toast(f"Could not open the tracks: {message}"))
        for track in tracks:
            self.library.record_play(track.id)
        self.library_page.refresh()
        self.update_badge()

    def choose_playlist(self, tracks: list[Track]) -> Adw.AlertDialog | None:
        """Ask which playlist (or a new one) to add the tracks to."""
        if not tracks:
            return None
        dialog = Adw.AlertDialog(heading="Add to Playlist",
                                 body=tracks[0].title if len(tracks) == 1 else f"{len(tracks)} tracks")
        names = [p.name for p in self.playlists] + ["New playlist…"]
        choice = Gtk.DropDown.new_from_strings(names)
        name = Gtk.Entry(placeholder_text="Name of the new playlist", visible=not self.playlists)
        choice.connect("notify::selected", lambda *_: name.set_visible(choice.get_selected() == len(self.playlists)))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(choice)
        box.append(name)
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("add", "Add")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("add")
        dialog.set_close_response("cancel")
        dialog.choice, dialog.name = choice, name

        def respond(_dialog, response):
            if response != "add":
                return
            index = choice.get_selected()
            playlist = (self.playlists[index] if index < len(self.playlists)
                        else self.create_playlist(name.get_text()))
            if playlist is not None:
                self.add_to_playlist(playlist, tracks)
                self.toast(f"Added {len(tracks) if len(tracks) > 1 else '“' + tracks[0].title + '”'}"
                           f"{' tracks' if len(tracks) > 1 else ''} to “{playlist.name}”")
        dialog.connect("response", respond)
        return self.present_dialog(dialog)

    def _download_finished(self, track: Track) -> None:
        self.library.mark_downloaded(track, Path(track.path))
        self.search_page.refresh_row(track.id)
        self.toast(f"Downloaded “{track.title}”")
        self.update_badge()

    def _download_failed(self, track: Track, error: Exception) -> None:
        self.toast(f"Could not download “{track.title}”: {error}")

    def rescan(self, notify: bool = False) -> None:
        self.last_scan = time.monotonic()
        moves = self.library.scan(self.settings.music_folders())
        if self.library.import_logs():   # other devices' plays, synced into the music folder
            self.update_badge()
        self.playlists = playlists.find(self.settings.music_folders())
        repaired = playlists.apply_moves(self.playlists, moves, self.tracks_by_path())
        self.library_page.refresh()
        self.search_page.refresh()
        self.playlists_page.refresh()
        if repaired:
            self.toast(f"Updated {repaired} playlist{'s' if repaired != 1 else ''} after files moved")
        if notify:
            count = len(self.library.tracks(ON_DEVICE))
            self.toast(f"{count} track{'s' if count != 1 else ''} on this device")

    def _on_active(self, *_):
        """Back from the file manager: pick up files moved, renamed or added there."""
        if self.is_active() and time.monotonic() - self.last_scan > RESCAN_EVERY_S:
            self.rescan()

    def refresh_all(self) -> None:
        self.library_page.refresh()
        self.search_page.refresh()
        self.playlists_page.refresh()

    # ----- stars, tags, moving -----

    def open_track_dialog(self, track: Track) -> TrackDialog:
        return self.present_dialog(TrackDialog(self, track))

    def _write_file_tags(self, track: Track, **changes) -> None:
        """Stars and tags go into the file when its format allows; the library keeps a copy either way."""
        if not track.on_device:
            return
        try:
            filetags.write(Path(track.path), **changes)
            self.library.file_written(track.id)
        except filetags.UnsupportedFile as e:
            self.toast(f"{e}: kept in Musiqiya only")
        except Exception as e:  # noqa: BLE001  (mutagen raises many kinds)
            self.toast(f"Could not write to the file: {e}")

    def rate(self, track: Track, stars: int) -> None:
        self.library.set_rating(track.id, stars)
        self._write_file_tags(track, rating=stars)
        self.refresh_all()

    def set_tags(self, track: Track, tags: list[str]) -> None:
        tags = filetags.split_tags(filetags.join_tags(tags))
        self.library.set_tags(track.id, tags)
        self._write_file_tags(track, tags=tags)
        self.refresh_all()

    def move_track(self, track: Track, folder: Path) -> Track | None:
        try:
            old, new = self.library.move(track.id, folder)
        except OSError as e:
            self.toast(f"Could not move “{track.title}”: {e}")
            return None
        if not any(new.parent == f or f in new.parents for f in self.settings.music_folders()):
            self.settings.add_folder(new.parent)
            self.settings.save()
        playlists.apply_moves(self.playlists, {old: new}, self.tracks_by_path())
        self.refresh_all()
        self.toast(f"Moved “{track.title}” to {short_path(new.parent)}")
        return self.library.get(track.id if not track.id.startswith("file:") else f"file:{new}")

    # ----- playlists -----

    def tracks_by_path(self) -> dict[str, Track]:
        return {t.path: t for t in self.library.tracks(ON_DEVICE)}

    def playlists_with(self, track: Track) -> list[Playlist]:
        return [p for p in self.playlists if track.path and Path(track.path) in p.entries]

    def create_playlist(self, name: str) -> Playlist | None:
        try:
            playlist = playlists.create(Path(self.settings.music_folder).expanduser(), name)
        except (ValueError, OSError) as e:
            self.toast(str(e))
            return None
        self.playlists = sorted(self.playlists + [playlist], key=lambda p: (p.name.lower(), str(p.path)))
        self.playlists_page.refresh()
        return playlist

    def save_playlist(self, playlist: Playlist) -> None:
        try:
            playlists.write(playlist, self.tracks_by_path())
        except OSError as e:
            self.toast(f"Could not save the playlist: {e}")
        self.playlists_page.refresh()

    def add_to_playlist(self, playlist: Playlist, tracks: Track | list[Track]) -> None:
        tracks = [tracks] if isinstance(tracks, Track) else list(tracks)
        added = False
        for track in tracks:
            if track.on_device and Path(track.path) not in playlist.entries:
                playlist.entries.append(Path(track.path))
                added = True
        if added:
            self.save_playlist(playlist)

    def remove_from_playlist(self, playlist: Playlist, track: Track) -> None:
        if track.path and Path(track.path) in playlist.entries:
            playlist.entries.remove(Path(track.path))
            self.save_playlist(playlist)

    def rename_playlist(self, playlist: Playlist, name: str) -> Playlist:
        try:
            renamed = playlists.rename(playlist, name)
        except (ValueError, OSError) as e:
            self.toast(str(e))
            return playlist
        self.playlists = sorted([renamed if p is playlist else p for p in self.playlists],
                                key=lambda p: (p.name.lower(), str(p.path)))
        self.playlists_page.refresh()
        return renamed

    def delete_playlist(self, playlist: Playlist) -> None:
        """To the trash: the music itself is not touched."""
        try:
            Gio.File.new_for_path(str(playlist.path)).trash(None)
        except GLib.Error:
            try:
                playlist.path.unlink()
            except OSError as e:
                self.toast(f"Could not delete the playlist: {e}")
                return
        self.playlists = [p for p in self.playlists if p is not playlist]
        self.playlists_page.refresh()
        self.toast(f"Moved the playlist “{playlist.name}” to the trash")

    def play_playlist(self, playlist: Playlist) -> None:
        self.opener(playlist.path, self, lambda message: self.toast(f"Could not open the playlist: {message}"))

    # ----- savings -----

    def update_grid(self) -> None:
        self.grid = carbon.grid_intensity(self.settings.country)
        self.update_badge()

    def compute_savings(self) -> dict[str, savings.Savings]:
        return savings.compare(self.library.play_history(), self.library.downloaded_bytes(),
                               self.settings.kwh_per_gb, self.grid.g_per_kwh)

    def update_badge(self) -> None:
        history = self.library.play_history()
        if not history:
            self.badge.set_visible(False)
            return
        result = self.compute_savings()
        low, high = result["audio"], result["video"]
        if high.saved_bytes <= 0:
            label = "No savings yet"
        elif low.saved_bytes <= 0:
            label = f"Up to {savings.format_bytes(high.saved_bytes)} saved"
        else:
            label = f"{savings.format_bytes(low.saved_bytes)}–{savings.format_bytes(high.saved_bytes)} saved"
        self.badge.content.set_label(label)
        self.badge.set_tooltip_text(
            "Data not streamed thanks to local files\n"
            f"vs audio streaming: {savings.format_bytes(low.saved_bytes)}, ≈ {savings.format_energy(low.kwh)}, "
            f"≈ {savings.format_co2(low.grams_co2)}\n"
            f"vs YouTube videos: {savings.format_bytes(high.saved_bytes)}, ≈ {savings.format_energy(high.kwh)}, "
            f"≈ {savings.format_co2(high.grams_co2)}\n"
            f"Electricity: {self.grid.name}, {self.grid.g_per_kwh:.0f} g CO₂/kWh")
        self.badge.set_visible(True)

    def _on_close(self, *_):
        self.player.stop()   # records what was heard
        self.thumbnails.shutdown()
        return False

