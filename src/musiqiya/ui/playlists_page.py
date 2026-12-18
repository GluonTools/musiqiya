"""Playlists: .m3u8 files in the music folders. Open one, reorder it, play it in the music app."""
from __future__ import annotations

from gi.repository import Adw, Gtk

from ..library import Track, format_duration
from ..playlists import Playlist
from .common import short_path


class PlaylistsPage(Adw.Bin):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.nav = Adw.NavigationView()
        self.set_child(self.nav)
        self.detail: PlaylistView | None = None

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"],
                                valign=Gtk.Align.START)
        self.new_row = Adw.EntryRow(title="New playlist", show_apply_button=True)
        self.new_row.connect("apply", lambda row: self._create(row.get_text()))
        new_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        new_list.append(self.new_row)
        self.empty = Adw.StatusPage(icon_name="view-list-bullet-symbolic", title="No Playlists Yet",
                                    description="Name one below, or add tracks to playlists from a "
                                                "track's ⋯ button in the Library")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(self.empty)
        box.append(self.list)
        box.append(new_list)
        clamp = Adw.Clamp(maximum_size=900, child=box)
        root = Adw.NavigationPage(title="Playlists", tag="playlists",
                                  child=Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.nav.add(root)
        self.nav.connect("popped", lambda *_: setattr(self, "detail", None))

    def refresh(self) -> None:
        self.list.remove_all()
        self.rows = {}
        for playlist in self.window.playlists:
            missing = sum(1 for e in playlist.entries if not e.is_file())
            subtitle = f"{len(playlist.entries)} tracks · {short_path(playlist.path.parent)}"
            if missing:
                subtitle += f" · {missing} missing"
            row = Adw.ActionRow(title=playlist.name, subtitle=subtitle, use_markup=False, activatable=True)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda _r, p=playlist: self.open(p))
            self.rows[playlist.name] = row
            self.list.append(row)
        self.list.set_visible(bool(self.window.playlists))
        self.empty.set_visible(not self.window.playlists)
        if self.detail is not None:
            current = next((p for p in self.window.playlists if p.path == self.detail.playlist.path), None)
            if current is None:
                self.nav.pop()
            else:
                self.detail.show(current)

    def _create(self, name: str) -> None:
        playlist = self.window.create_playlist(name)
        if playlist is not None:
            self.new_row.set_text("")
            self.open(playlist)

    def open(self, playlist: Playlist) -> None:
        if self.detail is not None:
            self.nav.pop()
        self.detail = PlaylistView(self.window, playlist)
        self.nav.push(self.detail)


class PlaylistView(Adw.NavigationPage):
    def __init__(self, window, playlist: Playlist):
        super().__init__(title=playlist.name, tag="playlist")
        self.window = window
        self.playlist = playlist
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)  # the window has them
        play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Play",
                          css_classes=["suggested-action"])
        play.connect("clicked", lambda *_: window.play_many(self.tracks()))
        header.pack_start(play)
        external = Gtk.Button(icon_name="send-to-symbolic", tooltip_text="Open in the music app")
        external.connect("clicked", lambda *_: window.play_playlist(self.playlist))
        header.pack_start(external)
        folder = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show in folder")
        folder.connect("clicked", lambda *_: window.show_in_folder(self.playlist.path))
        delete = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete playlist (the music stays)")
        delete.connect("clicked", lambda *_: self.confirm_delete())
        header.pack_end(delete)
        header.pack_end(folder)

        self.name_row = Adw.EntryRow(title="Name", show_apply_button=True, text=playlist.name)
        self.name_row.connect("apply", lambda row: self.rename(row.get_text()))
        names = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        names.append(self.name_row)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"],
                                valign=Gtk.Align.START)
        self.empty = Gtk.Label(label="Add tracks from the Library: a track's ⋯ button lists the playlists",
                               css_classes=["dim-label"], wrap=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(names)
        box.append(self.list)
        box.append(self.empty)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=Adw.Clamp(maximum_size=900, child=box),
                                                         hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(header)
        self.set_child(view)
        self.show(playlist)

    def show(self, playlist: Playlist) -> None:
        self.playlist = playlist
        self.set_title(playlist.name)
        by_path = self.window.tracks_by_path()
        self.list.remove_all()
        self.entry_rows = []
        last = len(playlist.entries) - 1
        for index, entry in enumerate(playlist.entries):
            track: Track | None = by_path.get(str(entry))
            if track is not None:
                row = Adw.ActionRow(title=track.title, use_markup=False, activatable=True,
                                    subtitle=" · ".join(p for p in (track.artist, format_duration(track.duration)) if p))
                row.connect("activated", lambda _r, t=track: self.window.play(t, self.tracks()))
            else:
                row = Adw.ActionRow(title=entry.name, subtitle="Missing: " + short_path(entry.parent), use_markup=False)
                row.add_css_class("dim-label")
            row.add_prefix(Gtk.Label(label=str(index + 1), css_classes=["dim-label", "numeric"], width_chars=3))
            for icon, tip, delta, enabled in (("go-up-symbolic", "Move up", -1, index > 0),
                                              ("go-down-symbolic", "Move down", 1, index < last)):
                button = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER,
                                    css_classes=["flat"], sensitive=enabled)
                button.connect("clicked", lambda _b, i=index, d=delta: self.move(i, d))
                row.add_suffix(button)
            remove = Gtk.Button(icon_name="list-remove-symbolic", tooltip_text="Remove from the playlist",
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            remove.connect("clicked", lambda _b, i=index: self.remove(i))
            row.add_suffix(remove)
            self.entry_rows.append(row)
            self.list.append(row)
        self.list.set_visible(bool(playlist.entries))
        self.empty.set_visible(not playlist.entries)

    def tracks(self) -> list[Track]:
        """The playlist's tracks that are on this device, in order."""
        by_path = self.window.tracks_by_path()
        return [by_path[str(e)] for e in self.playlist.entries if str(e) in by_path]

    def move(self, index: int, delta: int) -> None:
        entries = self.playlist.entries
        target = index + delta
        if 0 <= target < len(entries):
            entries[index], entries[target] = entries[target], entries[index]
            self.window.save_playlist(self.playlist)

    def remove(self, index: int) -> None:
        del self.playlist.entries[index]
        self.window.save_playlist(self.playlist)

    def rename(self, name: str) -> None:
        self.playlist = self.window.rename_playlist(self.playlist, name)
        self.name_row.set_text(self.playlist.name)

    def confirm_delete(self) -> None:
        dialog = Adw.AlertDialog(heading=f"Delete “{self.playlist.name}”?",
                                 body="The playlist goes to the trash. The music in it is not touched.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, r: r == "delete" and self.window.delete_playlist(self.playlist))
        self.window.present_dialog(dialog)

