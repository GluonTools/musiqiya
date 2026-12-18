"""One track: stars, tags, playlists, and where its file is."""
from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gtk

from .. import filetags
from ..library import Track
from .common import choose_folder, short_path


class TrackDialog(Adw.Dialog):
    def __init__(self, window, track: Track):
        super().__init__(title=track.title, content_width=480, content_height=600)
        self.window = window
        self.track = track

        self.page = page = Adw.PreferencesPage()
        header = Adw.HeaderBar()
        view = Adw.ToolbarView(content=page)
        view.add_top_bar(header)
        self.set_child(view)

        about = Adw.PreferencesGroup(title=track.title, description=track.subtitle)
        stars = Adw.ActionRow(title="Stars")
        box = Gtk.Box(css_classes=["stars"], valign=Gtk.Align.CENTER)
        self.star_buttons = []
        for n in range(1, 6):
            button = Gtk.Button(css_classes=["flat", "circular", "star"], tooltip_text=f"{n} star{'s' if n > 1 else ''}")
            button.connect("clicked", lambda _b, n=n: self.set_rating(0 if n == self.track.rating else n))
            self.star_buttons.append(button)
            box.append(button)
        stars.add_suffix(box)
        about.add(stars)

        self.tags_row = Adw.EntryRow(title="Tags, separated by ;", show_apply_button=True,
                                     text=self.track.tags)
        self.tags_row.connect("apply", lambda row: self.set_tags(row.get_text()))
        about.add(self.tags_row)
        self.inherited_row = Adw.ActionRow(title="From its folders", use_markup=False, subtitle_lines=3,
                                           css_classes=["property"])
        about.add(self.inherited_row)
        self._show_inherited()
        page.add(about)

        self.playlists_group = Adw.PreferencesGroup(title="Playlists")
        page.add(self.playlists_group)
        self.new_playlist = Adw.EntryRow(title="New playlist with this track", show_apply_button=True)
        self.new_playlist.connect("apply", lambda row: self.create_playlist(row.get_text()))

        self.file_group = Adw.PreferencesGroup(title="File")
        self.file_row = Adw.ActionRow(use_markup=False, subtitle_selectable=True)
        show = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show in folder", valign=Gtk.Align.CENTER,
                          css_classes=["flat"])
        show.connect("clicked", lambda *_: window.show_in_folder(self.track.path))
        move = Gtk.Button(label="Move to…", valign=Gtk.Align.CENTER)
        move.connect("clicked", lambda *_: choose_folder(window, self.move_to, initial=Path(self.track.path).parent,
                                                         title="Move To"))
        self.file_row.add_suffix(show)
        self.file_row.add_suffix(move)
        self.file_group.add(self.file_row)
        page.add(self.file_group)
        self.update()

    def update(self) -> None:
        track = self.window.library.get(self.track.id) or self.track
        self.track = track
        for n, button in enumerate(self.star_buttons, start=1):
            button.set_icon_name("starred-symbolic" if n <= track.rating else "non-starred-symbolic")
            button.set_css_classes(["flat", "circular", "star"] + (["lit"] if n <= track.rating else []))
        path = Path(track.path) if track.path else None
        self.file_row.set_title(path.name if path else "Not on this device")
        note = ""
        if path and not filetags.read(path).holds_tags:
            note = f"\n{path.suffix} files cannot hold stars and tags: Musiqiya keeps them"
        self.file_row.set_subtitle(short_path(path.parent) + note if path else "")
        self._fill_playlists()

    def _fill_playlists(self) -> None:
        group = Adw.PreferencesGroup(title="Playlists")
        member = set(id(p) for p in self.window.playlists_with(self.track))
        self.playlist_rows = {}
        for playlist in self.window.playlists:
            row = Adw.SwitchRow(title=playlist.name, subtitle=f"{len(playlist.entries)} tracks", use_markup=False,
                                active=id(playlist) in member)
            row.connect("notify::active", self._on_playlist_toggled, playlist)
            self.playlist_rows[playlist.name] = row
            group.add(row)
        page = self.page
        if self.new_playlist.get_parent() is not None:
            self.playlists_group.remove(self.new_playlist)
        group.add(self.new_playlist)
        page.remove(self.playlists_group)
        page.remove(self.file_group)
        page.add(group)
        page.add(self.file_group)
        self.playlists_group = group

    def _on_playlist_toggled(self, row: Adw.SwitchRow, _param, playlist) -> None:
        if row.get_active():
            self.window.add_to_playlist(playlist, self.track)
        else:
            self.window.remove_from_playlist(playlist, self.track)
        row.set_subtitle(f"{len(playlist.entries)} tracks")

    def set_rating(self, stars: int) -> None:
        self.window.rate(self.track, stars)
        self.update()

    def _show_inherited(self) -> None:
        """Tags the song gets from the folders it is in (see browse): dimmed, with where they come from."""
        tree = self.window.library_page.tree
        inherited = tree.inherited_tags(self.track)
        given = [f"{tag} (from {folder.name})" for tag, folder, kind in inherited if kind == "folder"]
        names = [tag for tag, _, kind in inherited if kind == "name"]
        parts = []
        if given:
            parts.append(", ".join(given))
        if names:
            parts.append("folder names: " + ", ".join(names))
        self.inherited_row.set_subtitle("\n".join(parts))
        self.inherited_row.set_visible(bool(parts))

    def set_tags(self, text: str) -> None:
        self.window.set_tags(self.track, filetags.split_tags(text))
        self.update()
        self.tags_row.set_text(self.track.tags)

    def create_playlist(self, name: str) -> None:
        playlist = self.window.create_playlist(name)
        if playlist is not None:
            self.window.add_to_playlist(playlist, self.track)
            self.new_playlist.set_text("")
            self.update()

    def move_to(self, folder: Path) -> None:
        moved = self.window.move_track(self.track, folder)
        if moved is not None:
            self.track = moved
            self.update()
