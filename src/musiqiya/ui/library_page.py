"""Listen: your music, browsed by folder or as one sorted list, filtered by text and tags.

Folders: the music folder as in a file manager. Double-click (or ›) opens a
folder, ▶ plays all of it; double-clicking a song plays it and the rest of its
folder. Typing or choosing tags shows the matching songs below the folder.
Tracks: every track, on device / online / all, sorted as chosen.
Tags include the ones inherited from folders (see browse).
"""
from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gdk, Gio, Gtk

from .. import browse, filetags
from ..browse import ALL_TAGS, ANY_TAG, FOLDER_SORTS, SORTS, TRACK_SORTS, FolderEntry, FolderTree
from ..library import ALL, FILTERS, ON_DEVICE, Track
from .rows import LISTEN_MODE, FolderRow, TrackRow
from .track_list import Action, TrackList

FOLDERS, TRACKS = "folders", "tracks"
TOP = object()   # "the top" before the tree is known


def matches_text(track: Track, text: str) -> bool:
    return text in f"{track.title} {track.artist} {track.album} {track.tags}".lower()


class LibraryPage(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        settings = window.settings
        self.view = settings.listen_view if settings.listen_view in (FOLDERS, TRACKS) else FOLDERS
        self.which = ON_DEVICE
        self.folder: Path | None | object = Path(settings.listen_folder) if settings.listen_folder else TOP
        self.selected_tags: list[str] = []
        self.tree = FolderTree([], [])
        self.contexts: dict[str, str] = {}     # track id -> its folder, in search results
        self.shown: list[Track] = []

        # Row 1: view, search, sort, tags
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=12, margin_end=12)
        views = Gtk.Box(css_classes=["linked"])
        self.view_buttons: dict[str, Gtk.ToggleButton] = {}
        group = None
        for key, label, icon in ((FOLDERS, "Folders", "folder-symbolic"), (TRACKS, "Tracks", "view-list-symbolic")):
            content = Adw.ButtonContent(label=label, icon_name=icon)
            button = Gtk.ToggleButton(child=content, group=group,
                                      tooltip_text="Browse your music folder" if key == FOLDERS
                                      else "Every track in one list")
            group = group or button
            button.connect("toggled", self._on_view, key)
            self.view_buttons[key] = button
            views.append(button)
        bar.append(views)
        self.entry = Gtk.SearchEntry(placeholder_text="Filter by title, artist, album or tag", hexpand=True)
        self.entry.connect("search-changed", lambda *_: self.refresh())
        bar.append(self.entry)
        self.sort_button = Gtk.MenuButton(icon_name="view-sort-descending-symbolic", tooltip_text="Sort")
        self.sort_popover = Gtk.Popover()
        self.sort_popover.connect("show", lambda *_: self._fill_sort())
        self.sort_button.set_popover(self.sort_popover)
        bar.append(self.sort_button)
        self.tags_button = Gtk.MenuButton(label="Tags", tooltip_text="Show only songs with some tags")
        self.tags_popover = Gtk.Popover()
        self.tags_popover.connect("show", lambda *_: self._fill_tags())
        self.tags_button.set_popover(self.tags_popover)
        bar.append(self.tags_button)
        self.append(bar)

        # Row 2: where you are (folders) or which tracks (tracks), and play all / shuffle
        nav = Gtk.Box(spacing=12, margin_bottom=6, margin_start=12, margin_end=12)
        self.crumbs = Gtk.Box(css_classes=["linked", "crumbs"], hexpand=True, halign=Gtk.Align.START)
        nav.append(self.crumbs)
        self.filters = Gtk.Box(css_classes=["linked"], hexpand=True, halign=Gtk.Align.START)
        self.filter_buttons: dict[str, Gtk.ToggleButton] = {}
        group = None
        for key, label in FILTERS.items():
            button = Gtk.ToggleButton(label=label, group=group)
            group = group or button
            button.connect("toggled", self._on_filter, key)
            self.filter_buttons[key] = button
            self.filters.append(button)
        nav.append(self.filters)
        self.play_all_button = Gtk.Button(child=Adw.ButtonContent(label="Play All",
                                                                  icon_name="media-playback-start-symbolic"),
                                          tooltip_text="Play everything shown, in this order")
        self.play_all_button.connect("clicked", lambda *_: self.play_all())
        self.shuffle_button = Gtk.Button(child=Adw.ButtonContent(label="Shuffle",
                                                                 icon_name="media-playlist-shuffle-symbolic"),
                                         tooltip_text="Play everything shown, in a random order")
        self.shuffle_button.connect("clicked", lambda *_: self.play_all(shuffle=True))
        nav.append(self.play_all_button)
        nav.append(self.shuffle_button)
        self.append(nav)

        # Row 3: the tags chosen
        self.chips = Gtk.Box(spacing=6, margin_bottom=6, margin_start=12, margin_end=12, visible=False)
        self.append(self.chips)

        self.stack = Gtk.Stack(vexpand=True)
        self.empty = Adw.StatusPage(icon_name="audio-x-generic-symbolic")
        self.stack.add_named(self.empty, "empty")
        on_device = lambda tracks: [t for t in tracks if t.on_device]  # noqa: E731
        one_track = lambda tracks: (len(tracks) == 1 and tracks[0].on_device  # noqa: E731
                                    and not self.tracks.selected_folders())
        self.tracks = TrackList(
            lambda track: TrackRow(window, track, self.play_from, LISTEN_MODE, self.contexts.get(track.id, "")),
            [Action("play", "Play", lambda tracks: window.play_many(on_device(tracks)),
                    enabled=lambda tracks: bool(on_device(tracks)), button=True, suggested=True),
             Action("app", "Open in Music App", lambda tracks: window.open_in_app(on_device(tracks)),
                    enabled=lambda tracks: bool(on_device(tracks))),
             Action("add", "Add to Playlist…", lambda tracks: window.choose_playlist(on_device(tracks)),
                    enabled=lambda tracks: bool(on_device(tracks)), button=True),
             Action("download", "Download…", lambda tracks: window.open_download_dialog(
                        [t for t in tracks if not t.on_device]),
                    enabled=lambda tracks: any(not t.on_device and not window.downloads.state(t.id)
                                               for t in tracks)),
             Action("folder", "Show in Folder", lambda tracks: window.show_in_folder(tracks[0].path),
                    enabled=one_track),
             Action("details", "Stars, Tags, Move…", lambda tracks: window.open_track_dialog(tracks[0]),
                    enabled=one_track)],
            hint="Double-click a folder to open it, a song to play it; Ctrl+click to select several",
            extra_menu=self._extra_menu)
        self.tracks.on_extra = self._on_extra
        self.stack.add_named(self.tracks, "tracks")
        self.append(self.stack)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.filter_buttons[ON_DEVICE].set_active(True)
        self.view_buttons[self.view].set_active(True)
        self._update_controls()
        window.downloads.listeners.append(self._on_download_changed)

    # ----- view, filter, sort -----

    def set_view(self, view: str) -> None:
        self.view_buttons[view].set_active(True)

    def set_filter(self, which: str) -> None:
        self.set_view(TRACKS)
        self.filter_buttons[which].set_active(True)

    def _on_view(self, button: Gtk.ToggleButton, view: str) -> None:
        if button.get_active() and view != self.view:
            self.view = view
            self.window.settings.listen_view = view
            self.window.settings.save()
            self._update_controls()
            self.refresh()

    def _on_filter(self, button: Gtk.ToggleButton, which: str) -> None:
        if button.get_active():
            self.which = which
            self.refresh()

    def _update_controls(self) -> None:
        self.crumbs.set_visible(self.view == FOLDERS)
        self.filters.set_visible(self.view == TRACKS)

    @property
    def sort(self) -> str:
        settings = self.window.settings
        sort = settings.folder_sort if self.view == FOLDERS else settings.track_sort
        allowed = FOLDER_SORTS if self.view == FOLDERS else TRACK_SORTS
        return sort if sort in allowed else allowed[0]

    def set_sort(self, sort: str, reverse: bool | None = None) -> None:
        settings = self.window.settings
        if self.view == FOLDERS:
            settings.folder_sort = sort
        else:
            settings.track_sort = sort
        if reverse is not None:
            settings.sort_reversed = reverse
        settings.save()
        self.refresh()

    def _fill_sort(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6,
                      margin_start=6, margin_end=6)
        group = None
        for key in FOLDER_SORTS if self.view == FOLDERS else TRACK_SORTS:
            check = Gtk.CheckButton(label=SORTS[key][0], group=group, active=key == self.sort)
            group = group or check
            check.connect("toggled", lambda c, key=key: c.get_active() and self.set_sort(key))
            box.append(check)
        box.append(Gtk.Separator(margin_top=4, margin_bottom=4))
        reverse = Gtk.CheckButton(label="Reverse order", active=self.window.settings.sort_reversed)
        reverse.connect("toggled", lambda c: self.set_sort(self.sort, c.get_active()))
        box.append(reverse)
        self.sort_popover.set_child(box)

    # ----- tags -----

    def _fill_tags(self) -> None:
        tags, names = self.tree.available_tags(self.window.library.tracks(ALL))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6,
                      margin_start=6, margin_end=6)
        chosen = {t.casefold() for t in self.selected_tags}

        def check(tag: str) -> Gtk.CheckButton:
            button = Gtk.CheckButton(label=tag, active=tag.casefold() in chosen)
            button.connect("toggled", lambda b, tag=tag: self.toggle_tag(tag, b.get_active()))
            return button
        if not tags and not names:
            box.append(Gtk.Label(label="No tags yet. Give songs tags with ⋯, or folders\n"
                                       "with right-click → Folder Tags…", css_classes=["dim-label"]))
        if tags:
            box.append(Gtk.Label(label="Tags", xalign=0, css_classes=["heading"]))
            for tag in tags:
                box.append(check(tag))
        if names:
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            for name in names:
                inner.append(check(name))
            expander = Gtk.Expander(label="Folder names", child=inner, margin_top=6,
                                    expanded=any(n.casefold() in chosen for n in names))
            box.append(expander)
        if tags or names:
            mode = Gtk.Box(css_classes=["linked"], margin_top=8, halign=Gtk.Align.CENTER)
            all_button = Gtk.ToggleButton(label="Songs with all of them",
                                          active=self.window.settings.tag_mode != ANY_TAG)
            any_button = Gtk.ToggleButton(label="Any of them", group=all_button,
                                          active=self.window.settings.tag_mode == ANY_TAG)
            all_button.connect("toggled", lambda b: b.get_active() and self.set_tag_mode(ALL_TAGS))
            any_button.connect("toggled", lambda b: b.get_active() and self.set_tag_mode(ANY_TAG))
            mode.append(all_button)
            mode.append(any_button)
            box.append(mode)
        scroller = Gtk.ScrolledWindow(child=box, propagate_natural_height=True, max_content_height=420,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.tags_popover.set_child(scroller)

    def toggle_tag(self, tag: str, on: bool) -> None:
        present = [t for t in self.selected_tags if t.casefold() == tag.casefold()]
        if on and not present:
            self.selected_tags.append(tag)
        elif not on:
            self.selected_tags = [t for t in self.selected_tags if t.casefold() != tag.casefold()]
        self.refresh()

    def set_tag_mode(self, mode: str) -> None:
        self.window.settings.tag_mode = mode
        self.window.settings.save()
        self.refresh()

    def _fill_chips(self) -> None:
        while (child := self.chips.get_first_child()) is not None:
            self.chips.remove(child)
        for tag in self.selected_tags:
            chip = Gtk.Button(child=Adw.ButtonContent(label=tag, icon_name="window-close-symbolic"),
                              css_classes=["pill", "tag-chip"], tooltip_text=f"Stop filtering by “{tag}”")
            chip.connect("clicked", lambda *_, tag=tag: self.toggle_tag(tag, False))
            self.chips.append(chip)
        if len(self.selected_tags) > 1:
            any_mode = self.window.settings.tag_mode == ANY_TAG
            self.chips.append(Gtk.Label(label="any of them" if any_mode else "all of them",
                                        css_classes=["dim-label", "caption"]))
        self.chips.set_visible(bool(self.selected_tags))
        self.tags_button.set_label(f"Tags ({len(self.selected_tags)})" if self.selected_tags else "Tags")

    # ----- folders -----

    def open_folder(self, folder: Path | None) -> None:
        self.folder = folder
        self.window.settings.listen_folder = str(folder) if folder else ""
        self.window.settings.save()
        if self.entry.get_text():
            self.entry.set_text("")   # refreshes
        else:
            self.refresh()
        self.tracks.scroller.get_vadjustment().set_value(0)

    def go_up(self) -> bool:
        crumbs = self.tree.crumbs(self.current_folder)
        if self.view != FOLDERS or len(crumbs) < 2:
            return False
        self.open_folder(crumbs[-2][1])
        return True

    @property
    def current_folder(self) -> Path | None:
        return self.tree.valid(None if self.folder is TOP else self.folder)

    def _fill_crumbs(self) -> None:
        while (child := self.crumbs.get_first_child()) is not None:
            self.crumbs.remove(child)
        crumbs = self.tree.crumbs(self.current_folder)
        for index, (label, folder) in enumerate(crumbs):
            last = index == len(crumbs) - 1
            button = Gtk.Button(label=label, css_classes=["crumb"] + (["current"] if last else []),
                                tooltip_text=str(folder) if folder else "All your music folders")
            button.connect("clicked", lambda *_, folder=folder: self.open_folder(folder))
            self.crumbs.append(button)

    def _folder_row(self, entry: FolderEntry) -> FolderRow:
        return FolderRow(entry, lambda folder=entry.path: self.tree.below(folder, self.sort, self._reverse),
                         lambda e: self.open_folder(e.path),
                         lambda e: self.window.play_many(self.tree.below(e.path, self.sort, self._reverse)))

    def edit_folder_tags(self, folder: Path) -> Adw.AlertDialog:
        current = browse.read_folder_tags(folder)
        above = [f"{tag} (from {source.name})" for tag, source, kind in
                 self.tree.inherited_tags(Track(id="x", title="x", path=str(folder / "x"))) if kind == "folder"
                 and source != folder]
        body = ("Every song in this folder and its subfolders gets these tags too. They are kept in a "
                "hidden file in the folder, so they travel with it.")
        if above:
            body += "\n\nAlready inherited from the folders above: " + ", ".join(above)
        dialog = Adw.AlertDialog(heading=f"Tags for “{folder.name}”", body=body)
        entry = Gtk.Entry(text="; ".join(current), placeholder_text="Tags, separated by ;", activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.entry = entry

        def on_response(_dialog, response):
            if response == "save":
                try:
                    browse.write_folder_tags(folder, filetags.split_tags(entry.get_text()))
                except OSError as e:
                    self.window.toast(f"Could not save the folder's tags: {e}")
                self.refresh()
        dialog.connect("response", on_response)
        dialog.present(self.window)
        return dialog

    # ----- menus -----

    def _extra_menu(self, tracks: list[Track]) -> Gio.Menu | None:
        menu = Gio.Menu()
        folders = self.tracks.selected_folders()
        if len(folders) == 1 and len(self.tracks.list.get_selected_rows()) == 1:
            menu.append("Open", "sel.extra::folder-open")
            menu.append("Folder Tags…", "sel.extra::folder-tags")
            menu.append("Show in File Manager", "sel.extra::folder-show")
        if any(t.on_device for t in tracks) and self.window.playlists:
            submenu = Gio.Menu()
            for index, playlist in enumerate(self.window.playlists):
                submenu.append(playlist.name, f"sel.extra::playlist:{index}")
            menu.append_submenu("Add to Playlist", submenu)
        return menu if menu.get_n_items() else None

    def _on_extra(self, value: str) -> None:
        if value.startswith("playlist:"):
            playlist = self.window.playlists[int(value.split(":", 1)[1])]
            tracks = [t for t in self.tracks.selected_tracks() if t.on_device]
            self.window.add_to_playlist(playlist, tracks)
            return
        folders = self.tracks.selected_folders()
        if not folders:
            return
        folder = folders[0].folder
        if value == "folder-open":
            self.open_folder(folder)
        elif value == "folder-tags":
            self.edit_folder_tags(folder)
        elif value == "folder-show":
            self.window.show_in_folder(folder)

    def _on_key(self, _controller, keyval: int, _code: int, state: Gdk.ModifierType) -> bool:
        back = (keyval == Gdk.KEY_Left and state & Gdk.ModifierType.ALT_MASK) or (
            keyval == Gdk.KEY_BackSpace and not self.entry.has_focus() and not self.entry.get_text())
        return bool(back) and self.go_up()

    # ----- playing -----

    @property
    def rows(self) -> dict[str, TrackRow]:
        return self.tracks.rows

    def play_from(self, track: Track) -> None:
        """Play this track, then the ones after it in the list as shown."""
        self.window.play(track, [r.current_track() for r in self.rows.values()])

    def everything_shown(self) -> list[Track]:
        """What Play All plays: the folder and all below it, or the list as shown."""
        if self.view == FOLDERS and not self._filtering:
            return self.tree.below(self.current_folder, self.sort, self._reverse)
        return [t for t in self.shown if t.on_device]

    def play_all(self, shuffle: bool = False) -> None:
        tracks = self.everything_shown()
        self.window.play_many(browse.shuffled(tracks) if shuffle else tracks)

    # ----- contents -----

    @property
    def _reverse(self) -> bool:
        return self.window.settings.sort_reversed

    @property
    def _filtering(self) -> bool:
        return bool(self.entry.get_text().strip() or self.selected_tags)

    def _on_download_changed(self, track_id: str) -> None:
        if track_id in self.rows and self.window.downloads.state(track_id) is not None:
            self.rows[track_id].update()  # progress: update in place
        else:
            self.refresh()                # finished: it may move between filters

    def refresh(self) -> None:
        window, settings = self.window, self.window.settings
        library = window.library
        self.tree = FolderTree(settings.music_folders(), library.tracks(ON_DEVICE))
        text = self.entry.get_text().strip().lower()
        mode = settings.tag_mode
        self.contexts = {}
        folders: list[FolderRow] = []
        if self.view == TRACKS:
            tracks = self.tree.filter(library.tracks(self.which, text), self.selected_tags, mode)
            tracks = browse.sort_tracks(tracks, self.sort, self._reverse)
        else:
            folder = self.current_folder
            if self._filtering:
                below = self.tree.below(folder, self.sort, self._reverse)
                tracks = self.tree.filter([t for t in below if matches_text(t, text)], self.selected_tags, mode)
                for track in tracks:
                    parent = Path(track.path).parent
                    root = folder or self.tree.root_of(parent)
                    if root is not None and parent != root:
                        self.contexts[track.id] = str(parent.relative_to(root))
            else:
                listing = self.tree.listing(folder, self.sort, self._reverse)
                tracks = listing.tracks
                folders = [self._folder_row(entry) for entry in listing.folders]
            self._fill_crumbs()
        self.shown = tracks
        self._fill_chips()
        self.tracks.set_tracks(tracks, folders)
        everything = self.everything_shown()
        self.play_all_button.set_sensitive(bool(everything))
        self.shuffle_button.set_sensitive(len(everything) > 1)
        if tracks or folders:
            self.stack.set_visible_child_name("tracks")
            return
        if self._filtering:
            self.empty.set_title("No Matches")
            self.empty.set_description("No song here has that text or those tags"
                                       if self.view == FOLDERS else "Nothing in this list matches the filter")
        elif self.view == FOLDERS or self.which == ON_DEVICE:
            self.empty.set_title("No Music on This Device Yet")
            self.empty.set_description("Search for music and download it, or put files in your music folder")
        elif self.which == ALL:
            self.empty.set_title("Your Library Is Empty")
            self.empty.set_description("Search for music to download it or save it for later")
        else:
            self.empty.set_title("Nothing Waiting to Download")
            self.empty.set_description("Tracks you save for later show up here")
        self.stack.set_visible_child_name("empty")
