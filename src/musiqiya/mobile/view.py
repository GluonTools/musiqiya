"""The phone app's screens (Flet): Listen, Find, Statistics and Settings, and a player.

Every handler is async, so everything runs on Flet's event loop thread and
the SQLite library is only ever used from that one thread.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import flet as ft
import flet_audio as fta

from .. import browse, filetags, savings, youtube
from ..browse import ALL_TAGS, ANY_TAG, FOLDER_SORTS, SORTS, TRACK_SORTS, FolderEntry
from ..library import ALL, ON_DEVICE, Library, Track, format_duration
from ..playlists import Playlist
from .phone import NO_ACCESS, ListenView, Phone, explain, load_settings, on_android, setup_storage

FILTERS = {ON_DEVICE: "On this phone", ALL: "All"}
POLL_S = 1.0           # how often the player is asked where it is
LOAD_WAIT_S = 5.0      # how long a new track may take to load before playing it anyway
CALL_WAIT_S = 4.0      # how long a call to the player may take
ROWS = 200             # songs drawn at once: thousands of rows take long to draw; "Show more" adds as many
LISTEN, FIND, STATISTICS, SETTINGS = range(4)      # the tabs


def media_controls(on_action):
    """The lock screen and headphone buttons: only in the Android app (see mobile/media_controls)."""
    if not on_android():
        return None
    try:
        from flet_media_controls import MediaControls
    except ImportError:
        return None
    return MediaControls(on_action=on_action)


class PhoneApp:
    def __init__(self, page: ft.Page, phone: Phone):
        self.page = page
        self.phone = phone
        self.shown = ListenView([], [], [], {}, False)
        self.tab = 0
        self.playing = False
        self.duration = 0.0
        self.permissions = None
        self.load_token = 0            # which track was loaded last: events for an earlier one are ignored
        self.ended_token = -1          # the load whose track already moved on to the next
        self.loaded = asyncio.Event()
        self.polled = None             # the last position the player gave when asked, if it answers
        self.starting = False          # a track is being loaded: what the player says is about the last one
        self.loaded_at = 0.0
        self.watcher = None
        self.audio = fta.Audio(
            release_mode=fta.ReleaseMode.STOP,
            on_position_change=self._on_position,
            on_state_change=self._on_state,
            on_duration_change=self._on_duration,
            on_loaded=self._on_loaded,
        )
        self.controls = media_controls(self._on_media_action)
        self.scanning = self.scan_again = False
        self.report = None             # the last scan's
        self.rows = ROWS               # how many songs of the list are drawn
        self.rows_for = None           # the list that is about: another one starts from ROWS again
        self.found: list[Track] = []   # the last search's results
        self.search_token = 0
        self._build()

    # ----- layout -----

    def _build(self) -> None:
        page = self.page
        page.title = "Musiqiya"
        page.theme_mode = ft.ThemeMode.SYSTEM
        page.theme = ft.Theme(color_scheme_seed=ft.Colors.DEEP_PURPLE)
        page.dark_theme = ft.Theme(color_scheme_seed=ft.Colors.DEEP_PURPLE)
        page.on_app_lifecycle_state_change = self._on_lifecycle

        # Listen
        self.view_button = ft.SegmentedButton(
            segments=[ft.Segment(value=key, label=ft.Text(label, max_lines=1))      # with icons they do not fit
                      for key, label in (("folders", "Folders"), ("tracks", "Tracks"), ("playlists", "Playlists"))],
            selected=[self.phone.view], on_change=self._on_view, show_selected_icon=False)
        self.sort_menu = ft.PopupMenuButton(icon=ft.Icons.SORT, tooltip="Sort", items=[])
        self.tags_button = ft.IconButton(ft.Icons.LABEL_OUTLINE, tooltip="Tags", on_click=self._open_tags)
        self.search = ft.TextField(hint_text="Title, artist, album or tag", prefix_icon=ft.Icons.SEARCH,
                                   dense=True, on_change=self._refresh_list, expand=True)
        self.crumbs = ft.Row([], spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
        self.filter_button = ft.SegmentedButton(
            segments=[ft.Segment(value=key, label=ft.Text(label)) for key, label in FILTERS.items()],
            selected=[self.phone.which], on_change=self._on_filter, show_selected_icon=False)
        self.filter_box = ft.Row([self.filter_button], expand=True)
        self.play_all_button = ft.IconButton(ft.Icons.PLAY_CIRCLE, tooltip="Play all", icon_size=30,
                                             on_click=self._play_all)
        self.shuffle_button = ft.IconButton(ft.Icons.SHUFFLE, tooltip="Shuffle", on_click=self._shuffle)
        self.list_title = ft.Text("", theme_style=ft.TextThemeStyle.TITLE_MEDIUM, max_lines=1,
                                  overflow=ft.TextOverflow.ELLIPSIS, expand=True)
        self.list_menu = ft.PopupMenuButton(icon=ft.Icons.MORE_VERT, tooltip="This playlist", items=[
            ft.PopupMenuItem(content=ft.Text("Rename…"), on_click=self._rename_playlist),
            ft.PopupMenuItem(content=ft.Text("Delete…"), on_click=self._delete_playlist)])
        self.new_list_button = ft.TextButton("New playlist", icon=ft.Icons.ADD, on_click=self._new_playlist)
        self.list_box = ft.Row([self.list_title, self.new_list_button, self.list_menu], expand=True)
        self.chips = ft.Row([], wrap=True, spacing=6, visible=False)
        self.empty = ft.Text("", text_align=ft.TextAlign.CENTER, color=ft.Colors.ON_SURFACE_VARIANT)
        self.list = ft.ListView(expand=True, spacing=0)
        self.scan_bar = ft.ProgressBar(visible=False, height=2)
        self.access_banner = ft.Container(
            visible=False, bgcolor=ft.Colors.ERROR_CONTAINER, border_radius=8,
            padding=ft.Padding.only(left=12, right=4),
            content=ft.Row([ft.Text("Stars, tags and plays cannot be saved in your music folder yet.", size=13,
                                    color=ft.Colors.ON_ERROR_CONTAINER, expand=True),
                            ft.TextButton("Allow", on_click=self._ask_access)]))
        listen = ft.Column([
            self.access_banner,
            ft.Row([ft.Container(self.view_button, expand=True), self.sort_menu, self.tags_button]),
            ft.Row([self.search]),
            ft.Row([self.crumbs, self.filter_box, self.list_box, self.play_all_button, self.shuffle_button]),
            self.scan_bar, self.chips, self.empty, self.list], expand=True, spacing=6)

        # Find
        self.find_field = ft.TextField(hint_text="Song, artist or YouTube link", prefix_icon=ft.Icons.SEARCH,
                                       dense=True, on_submit=self._find, expand=True)
        self.find_button = ft.IconButton(ft.Icons.ARROW_FORWARD, tooltip="Search YouTube", on_click=self._find)
        self.find_note = ft.Text("", size=13, color=ft.Colors.ON_SURFACE_VARIANT)
        self.find_list = ft.ListView(expand=True, spacing=0)
        find = ft.Column([ft.Row([self.find_field, self.find_button]), self.find_note, self.find_list],
                         expand=True, spacing=6)

        # Statistics
        self.stats_list = ft.ListView(expand=True, spacing=4)

        # Settings
        settings = self.phone.settings
        self.folder_field = ft.TextField(label="Music folder", value=settings.music_folder,
                                         on_submit=self._on_folder, dense=True)
        self.device_field = ft.TextField(label="This device's name", value=settings.device,
                                         on_submit=self._on_device, dense=True,
                                         helper="Its plays go to .musiqiya/<name>.jsonl in the music folder")
        self.access_button = ft.FilledButton("Allow access to the music folder", icon=ft.Icons.FOLDER_OPEN,
                                             on_click=self._ask_access, visible=False)
        self.access_note = ft.Text("", color=ft.Colors.ERROR)
        self.scan_note = ft.Text("", size=12, color=ft.Colors.ON_SURFACE_VARIANT, selectable=True)
        self.diagnosis = ft.Text("", size=12, selectable=True, font_family="monospace")
        settings_view = ft.ListView([
            ft.Text("Folders", theme_style=ft.TextThemeStyle.TITLE_MEDIUM),
            self.folder_field, self.access_note, self.access_button, self.scan_note,
            ft.Text("Keep this folder in step with your computer's Musiqiya folder (Syncthing, or a cable "
                    "and Sync Master): the music, playlists, stars and tags travel with it, and so do the "
                    "plays of every device.", color=ft.Colors.ON_SURFACE_VARIANT),
            ft.Divider(),
            ft.Text("Listening", theme_style=ft.TextThemeStyle.TITLE_MEDIUM),
            ft.Switch(label="Mix forgotten songs into what is playing", value=settings.mix_forgotten,
                      on_change=self._on_mix),
            ft.Text("One after every four songs: not played in six months, with the same tags, artist or "
                    "playlists.", size=12, color=ft.Colors.ON_SURFACE_VARIANT),
            ft.OutlinedButton("Play songs I forgot", icon=ft.Icons.HISTORY, on_click=self._play_forgotten),
            ft.Divider(),
            ft.Text("Sharing statistics", theme_style=ft.TextThemeStyle.TITLE_MEDIUM),
            self.device_field,
            ft.Divider(),
            ft.Row([ft.Text("What Musiqiya sees", theme_style=ft.TextThemeStyle.TITLE_MEDIUM, expand=True),
                    ft.TextButton("Check", icon=ft.Icons.SEARCH, on_click=self._diagnose)]),
            ft.Text("If your music does not show up, press Check and send this text along.", size=12,
                    color=ft.Colors.ON_SURFACE_VARIANT),
            self.diagnosis,
        ], expand=True, spacing=12, padding=ft.Padding.symmetric(vertical=8))

        self.views = [listen, find, self.stats_list, settings_view]
        self.body = ft.Container(content=listen, expand=True, padding=ft.Padding.symmetric(horizontal=12))

        # Player
        self.now_title = ft.Text("", weight=ft.FontWeight.BOLD, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
        self.now_artist = ft.Text("", size=12, color=ft.Colors.ON_SURFACE_VARIANT, max_lines=1,
                                  overflow=ft.TextOverflow.ELLIPSIS)
        self.elapsed = ft.Text("0:00", size=12)
        self.total = ft.Text("0:00", size=12)
        self.seek = ft.Slider(min=0, max=1, value=0, expand=True, on_change_end=self._on_seek)
        self.play_button = ft.IconButton(ft.Icons.PLAY_ARROW, on_click=self._toggle, icon_size=36)
        self.player = ft.Container(
            visible=False, padding=ft.Padding.only(left=12, right=12, top=6),
            bgcolor=ft.Colors.SURFACE_CONTAINER,
            content=ft.Column([
                ft.Row([ft.Container(ft.Column([self.now_title, self.now_artist], spacing=0), expand=True,
                                     on_click=self._edit_current, on_long_press=self._edit_current),
                        ft.IconButton(ft.Icons.SKIP_PREVIOUS, on_click=self._previous),
                        self.play_button,
                        ft.IconButton(ft.Icons.SKIP_NEXT, on_click=self._next),
                        ft.IconButton(ft.Icons.CLOSE, on_click=self._stop, tooltip="Stop")]),
                ft.Row([self.elapsed, self.seek, self.total]),
            ], spacing=0))

        self.appbar = ft.AppBar(title=ft.Text("Musiqiya"), actions=[
            ft.IconButton(ft.Icons.REFRESH, tooltip="Look for new music and plays", on_click=self._rescan)])
        self.nav = ft.NavigationBar(on_change=self._on_tab, destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.PLAY_CIRCLE_OUTLINE, selected_icon=ft.Icons.PLAY_CIRCLE,
                                        label="Listen"),
            ft.NavigationBarDestination(icon=ft.Icons.SEARCH, label="Find"),
            ft.NavigationBarDestination(icon=ft.Icons.INSIGHTS_OUTLINED, selected_icon=ft.Icons.INSIGHTS,
                                        label="Statistics"),
            ft.NavigationBarDestination(icon=ft.Icons.SETTINGS_OUTLINED, selected_icon=ft.Icons.SETTINGS,
                                        label="Settings"),
        ])
        # One screen only: inside a folder it cannot be popped (see _sync_back), so Android's Back
        # closes what is open over it (a dialog, a sheet) or else asks us, and we go up a folder.
        # Never put a second one under it: Flet hides a popped screen for good, leaving the other.
        self.back_button = ft.IconButton(ft.Icons.ARROW_BACK, tooltip="Up", on_click=self._go_up)
        self.main_view = ft.View(route="/", appbar=self.appbar, navigation_bar=self.nav, padding=0,
                                 on_confirm_pop=self._on_back,
                                 controls=[ft.SafeArea(ft.Column([self.body, self.player], expand=True,
                                                                  spacing=0), expand=True)])
        page.views.clear()
        page.views.append(self.main_view)
        page.update()

    def _sync_back(self) -> None:
        up = self.tab == LISTEN and self.phone.can_go_up()
        self.main_view.can_pop = not up
        self.appbar.leading = self.back_button if up else None

    async def _on_back(self, e=None) -> None:
        """Android's Back, when nothing is open over the screen."""
        up = self.tab == LISTEN and self.phone.can_go_up()
        await self.main_view.confirm_pop(not up)        # not up: leave the app
        if up:
            await self._go_up()

    async def _go_up(self, e=None) -> None:
        if self.phone.go_up():
            await self._refresh_list()

    # ----- start -----

    async def start(self) -> None:
        self.watcher = asyncio.create_task(self._watch())
        self.scan_bar.visible = True
        await self._refresh_list()        # what the last scan found, at once
        if not self._check_access() and on_android() and not self.phone.settings.asked_access:
            self.phone.settings.asked_access = True      # by itself only once; the banner stays
            self.phone.settings.save()
            await self._ask_access()
        else:
            await self._rescan()

    def _check_access(self) -> bool:
        """Whether this phone's plays can be written; says what is missing otherwise."""
        folder = self.phone.music_folder
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        ready = self.phone.folder_ready()
        self.access_button.visible = self.access_banner.visible = not ready and on_android()
        if ready:
            self.access_note.value = ""
        elif self.phone.folder_readable():
            self.access_note.value = (f"Musiqiya can read {folder} but not write to it: this phone's plays "
                                      "are not shared with your other devices yet.")
        else:
            self.access_note.value = f"Musiqiya cannot read {folder} yet."
        self.page.update()
        return ready

    async def _ask_access(self, e=None) -> None:
        """Android: reading the music needs the audio permission; writing this phone's plays, stars and
        tags into a shared folder needs "All files access", granted in a system page."""
        from flet_permission_handler import Permission, PermissionHandler
        if self.permissions is None:
            self.permissions = PermissionHandler()
        try:
            await self.permissions.request(Permission.AUDIO)       # Android 13 and newer
            await self.permissions.request(Permission.STORAGE)     # older Android
            await self.permissions.request(Permission.MANAGE_EXTERNAL_STORAGE)
        except Exception as error:
            self._tell(f"Could not ask for access: {error}")
        await self._back_from_settings()
        if not self.phone.folder_ready():
            self._tell("Not allowed yet. In Android's Settings, look for “All files access” (under Apps, "
                       "Special app access) and turn on Musiqiya.")

    async def _back_from_settings(self) -> None:
        if self._check_access():
            self.phone.library.attach_log(self.phone.settings.device_log())  # the folder can be written now
        await self._rescan()

    async def _diagnose(self, e=None) -> None:
        lines = []
        if on_android():
            from flet_permission_handler import Permission, PermissionHandler
            if self.permissions is None:
                self.permissions = PermissionHandler()
            for name in ("AUDIO", "STORAGE", "MANAGE_EXTERNAL_STORAGE"):
                try:
                    status = await self.permissions.get_status(getattr(Permission, name))
                    lines.append(f"Permission {name}: {status.name if status else 'unknown'}")
                except Exception as error:
                    lines.append(f"Permission {name}: could not check ({error})")
        lines += self.phone.diagnose()
        self.diagnosis.value = "\n".join(lines)
        self.page.update()

    def _tell(self, message: str) -> None:
        allow = message == NO_ACCESS and on_android()
        self.page.show_dialog(ft.SnackBar(ft.Text(message), duration=ft.Duration(seconds=8), persist=False,
                                          action="Allow" if allow else None,
                                          on_action=self._ask_access if allow else None))

    # ----- tabs -----

    async def _on_tab(self, e) -> None:
        self._show_tab(e.control.selected_index)

    def _show_tab(self, index: int) -> None:
        self.tab = index
        self.nav.selected_index = index
        self.body.content = self.views[index]
        self._sync_back()
        if index == FIND:
            self._fill_found()
        if index == STATISTICS:
            self._fill_stats()
        self.page.update()
        if index == SETTINGS:
            self.page.run_task(self._diagnose)

    # ----- Listen -----

    async def _rescan(self, e=None) -> None:
        """Look for changes on another thread: the app can be used meanwhile."""
        if self.scanning:
            self.scan_again = True
            return
        self.scanning = self.scan_bar.visible = True
        self.page.update()
        first = self.report is None
        try:
            while True:
                self.scan_again = False
                edits, folders = self.phone.edits, self.phone.settings.music_folders()
                found = await asyncio.to_thread(self.phone.look, folders, self.phone.library.known_files())
                if edits == self.phone.edits and not self.scan_again:
                    break                # else something was changed here meanwhile: look again
            report = self.phone.take_in(found)
        except Exception as error:
            self._tell(f"Looking for music failed: {error}")
            return
        finally:
            self.scanning = self.scan_bar.visible = False
            self.page.update()
        self.report = report
        looked = "\n".join(f"{folder}{'' if readable else '  (cannot be read)'}" for folder, readable in report.folders)
        self.scan_note.value = f"{report.files} music file{'s' if report.files != 1 else ''} found in:\n{looked}"
        if report.error:
            self._tell(f"Looking for music failed: {report.error}")
        elif e is not None:
            self._tell(f"{report.files} music file{'s' if report.files != 1 else ''} found")
        if first or report.changed:
            await self._refresh_list()
        if self.tab == STATISTICS:
            self._fill_stats()
            self.page.update()
        elif self.tab == FIND:
            self._fill_found()
            self.page.update()

    async def _on_filter(self, e) -> None:
        self.phone.which = (e.control.selected or [ON_DEVICE])[0]
        await self._refresh_list()

    async def _on_view(self, e) -> None:
        self.phone.set_view((e.control.selected or ["folders"])[0])
        await self._refresh_list()

    async def _set_sort(self, sort: str, reverse: bool | None = None) -> None:
        self.phone.set_sort(sort, reverse)
        await self._refresh_list()

    def _fill_sort_menu(self) -> None:
        items = []
        for key in FOLDER_SORTS if self.phone.view == "folders" else TRACK_SORTS:
            async def choose(e, key=key):
                await self._set_sort(key)
            items.append(ft.PopupMenuItem(content=ft.Text(SORTS[key][0]), checked=key == self.phone.sort,
                                          on_click=choose))
        reverse = self.phone.settings.sort_reversed

        async def flip(e):
            await self._set_sort(self.phone.sort, not reverse)
        items += [ft.PopupMenuItem(), ft.PopupMenuItem(content=ft.Text("Reverse order"), checked=reverse,
                                                       on_click=flip)]
        self.sort_menu.items = items

    async def _open_folder(self, folder: Path | None) -> None:
        self.phone.open_folder(folder)
        self.search.value = ""
        await self._refresh_list()

    def _fill_crumbs(self) -> None:
        buttons = []
        for index, (label, folder) in enumerate(self.shown.crumbs):
            last = index == len(self.shown.crumbs) - 1

            async def go(e, folder=folder):
                await self._open_folder(folder)
            if index:
                buttons.append(ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=ft.Colors.ON_SURFACE_VARIANT))
            buttons.append(ft.TextButton(label, on_click=go, style=ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=6),
                text_style=ft.TextStyle(weight=ft.FontWeight.BOLD if last else None))))
        self.crumbs.controls = buttons

    async def _play_all(self, e=None, shuffle: bool = False) -> None:
        await self._load(self.phone.start_many(self.phone.everything(self.shown), shuffle))

    async def _shuffle(self, e=None) -> None:
        await self._play_all(shuffle=True)

    # ----- tags -----

    def _fill_chips(self) -> None:
        chips = []
        for tag in self.phone.selected_tags:
            async def remove(e, tag=tag):
                self.phone.toggle_tag(tag, False)
                await self._refresh_list()
            chips.append(ft.Chip(label=ft.Text(tag), on_delete=remove))
        if len(self.phone.selected_tags) > 1:
            any_mode = self.phone.settings.tag_mode == ANY_TAG
            chips.append(ft.Text("any of them" if any_mode else "all of them", size=12,
                                 color=ft.Colors.ON_SURFACE_VARIANT))
        self.chips.controls = chips
        self.chips.visible = bool(chips)
        self.tags_button.icon = ft.Icons.LABEL if self.phone.selected_tags else ft.Icons.LABEL_OUTLINE

    async def _open_tags(self, e=None) -> None:
        tags, names = self.phone.available_tags()
        chosen = {t.casefold() for t in self.phone.selected_tags}

        def box(tag: str) -> ft.Checkbox:
            async def changed(e, tag=tag):
                self.phone.toggle_tag(tag, e.control.value)
                await self._refresh_list()
            return ft.Checkbox(label=tag, value=tag.casefold() in chosen, on_change=changed)
        controls: list[ft.Control] = [ft.Text("Show songs with these tags", theme_style=ft.TextThemeStyle.TITLE_MEDIUM)]
        if not tags and not names:
            controls.append(ft.Text("No tags yet: give a folder tags by long-pressing it.",
                                    color=ft.Colors.ON_SURFACE_VARIANT))
        controls += [box(t) for t in tags]
        if names:
            controls.append(ft.ExpansionTile(title=ft.Text("Folder names"), controls=[box(n) for n in names],
                                             expanded=any(n.casefold() in chosen for n in names)))

        async def mode(e):
            self.phone.set_tag_mode((e.control.selected or [ALL_TAGS])[0])
            await self._refresh_list()
        controls.append(ft.SegmentedButton(
            segments=[ft.Segment(value=ALL_TAGS, label=ft.Text("All of them")),
                      ft.Segment(value=ANY_TAG, label=ft.Text("Any of them"))],
            selected=[self.phone.settings.tag_mode], on_change=mode, show_selected_icon=False))
        sheet = ft.BottomSheet(ft.Container(ft.Column(controls, scroll=ft.ScrollMode.AUTO, tight=True),
                                            padding=16), show_drag_handle=True)
        self.page.show_dialog(sheet)

    async def _edit_folder(self, entry: FolderEntry) -> None:
        """Long-pressing a folder: its tags, moving it, deleting it."""
        field = ft.TextField(label="Tags, separated by ;", value="; ".join(browse.read_folder_tags(entry.path)),
                             dense=True, expand=True)

        async def save(e):
            self.page.pop_dialog()
            await self._try(lambda: self.phone.set_folder_tags(entry.path, filetags.split_tags(field.value or "")))
        self._sheet([
            ft.Text(entry.name, theme_style=ft.TextThemeStyle.TITLE_MEDIUM, max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS),
            ft.Row([field, ft.FilledButton("Save", on_click=save)]),
            ft.Text("Every song in this folder and its subfolders gets these tags too.", size=12,
                    color=ft.Colors.ON_SURFACE_VARIANT),
            self._file_buttons(entry.path, entry.name)])

    # ----- moving and deleting -----

    def _sheet(self, controls: list[ft.Control]) -> None:
        self.page.show_dialog(ft.BottomSheet(
            ft.Container(ft.Column(controls, scroll=ft.ScrollMode.AUTO, tight=True), padding=16),
            show_drag_handle=True, draggable=True, scrollable=True,       # some room above it, to tap and close it
            size_constraints=ft.BoxConstraints(max_height=(self.page.height or 800) * 0.7)))

    def _file_buttons(self, path: Path, name: str) -> ft.Row:
        async def move(e):
            self.page.pop_dialog()
            self._choose_folder(path, name)

        async def delete(e):
            self.page.pop_dialog()
            self._confirm_delete(path, name)
        return ft.Row([ft.TextButton("Move…", icon=ft.Icons.DRIVE_FILE_MOVE_OUTLINED, on_click=move),
                       ft.TextButton("Delete…", icon=ft.Icons.DELETE_OUTLINE, on_click=delete)])

    def _choose_folder(self, path: Path, name: str) -> None:
        def go(folder: Path):
            async def handler(e):
                self.page.pop_dialog()
                await self._try(lambda: self.phone.move(path, folder))
            return handler

        async def new(e):
            self.page.pop_dialog()
            self._ask_name(f"New folder in “{path.parent.name}”", "", "Move there",
                           lambda text: self.phone.move(path, self.phone.new_folder(path.parent, text)))
        self._sheet([
            ft.Text(f"Move “{name}” to", theme_style=ft.TextThemeStyle.TITLE_MEDIUM, max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS),
            ft.ListTile(title=ft.Text("New folder…"), leading=ft.Icon(ft.Icons.CREATE_NEW_FOLDER_OUTLINED),
                        dense=True, on_click=new),
            *[ft.ListTile(title=ft.Text(label), leading=ft.Icon(ft.Icons.FOLDER, color=ft.Colors.PRIMARY),
                          dense=True, on_click=go(folder)) for label, folder in self.phone.destinations(path)]])

    def _confirm_delete(self, path: Path, name: str) -> None:
        what = ""
        if path.is_dir():
            songs, others = self.phone.contents(path)
            what = f"{songs} song{'s' if songs != 1 else ''}"
            what += f" and {others} other file{'s' if others != 1 else ''}. " if others else ". "

        async def delete(e):
            self.page.pop_dialog()
            playing, gone = self.playing, False

            def change():
                nonlocal gone
                gone = self.phone.delete(path)
            await self._try(change)
            if gone:         # what was playing: go on with the next one, or stay quiet if it was paused
                if not playing:
                    self.phone.stop()
                await self._load(self.phone.resume_queue())

        async def cancel(e):
            self.page.pop_dialog()
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text(f"Delete “{name}”?"),
            content=ft.Text(f"{what}It cannot be undone on this phone, and the next sync takes it off your other "
                            "devices too."),
            actions=[ft.TextButton("Cancel", on_click=cancel), ft.FilledButton("Delete", on_click=delete)]))

    # ----- the list -----

    async def _refresh_list(self, e=None) -> None:
        shown = self.phone.listen(self.search.value or "")
        self.shown = shown
        folders_view, lists_view = self.phone.view == "folders", self.phone.view == "playlists"
        self.view_button.selected = [self.phone.view]
        self.crumbs.visible = folders_view
        self.filter_box.visible = not folders_view and not lists_view
        self.list_box.visible = lists_view
        self.list_title.value = shown.playlist.name if shown.playlist else ""
        self.list_menu.visible = shown.playlist is not None
        self.new_list_button.visible = shown.playlist is None
        self.play_all_button.visible = self.shuffle_button.visible = not lists_view or shown.playlist is not None
        self.sort_menu.visible = self.tags_button.visible = not lists_view
        self._fill_crumbs()
        self._fill_sort_menu()
        self._fill_chips()
        self.chips.visible = self.chips.visible and not lists_view
        everything = self.phone.everything(shown)
        self.play_all_button.disabled = not everything
        self.shuffle_button.disabled = len(everything) < 2
        current = self.phone.current
        about = (self.phone.view, self.phone.folder, self.phone.open_list, self.phone.which, self.phone.sort,
                 self.phone.settings.sort_reversed, self.search.value, tuple(self.phone.selected_tags))
        if about != self.rows_for:
            self.rows, self.rows_for = ROWS, about
        self.list.controls = ([self._playlist_row(p) for p in shown.playlists] +
                              [self._folder_row(f) for f in shown.folders] +
                              [self._row(t, current is not None and t.id == current.id, shown.contexts.get(t.id))
                               for t in shown.tracks[:self.rows]])
        if (more := len(shown.tracks) - self.rows) > 0:
            self.list.controls.append(ft.TextButton(f"Show more ({more} left)", on_click=self._show_more))
        self._sync_back()
        if shown.folders or shown.tracks or shown.playlists:
            self.empty.value = ""
        elif shown.filtering:
            self.empty.value = "Nothing here has that text or those tags."
        elif lists_view:
            self.empty.value = ("None of its songs are on this phone yet. Long-press a song to add it to a playlist."
                                if shown.playlist else "No playlists yet.")
        elif self.report is None:
            self.empty.value = "Looking for music…"
        else:
            report = self.report
            unreadable = [str(f) for f, ok in report.folders if not ok] if report else []
            self.empty.value = (
                f"Cannot read {', '.join(unreadable)}: allow access in Settings." if unreadable and report.files == 0
                else f"No music found yet in {self.phone.music_folder.parent}. Copy or sync your computer's "
                     "Musiqiya folder there.")
        self.page.update()

    async def _show_more(self, e=None) -> None:
        self.rows += ROWS
        await self._refresh_list()

    def _folder_row(self, entry: FolderEntry) -> ft.ListTile:
        details = [f"{entry.songs} song{'s' if entry.songs != 1 else ''}"]
        if entry.plays:
            details.append(f"{entry.plays} play{'s' if entry.plays != 1 else ''}")
        if entry.tags:
            details.append("; ".join(entry.tags))

        async def open_it(e, entry=entry):
            await self._open_folder(entry.path)

        async def play_it(e, entry=entry):
            await self._load(self.phone.start_many(self.phone.below(entry.path)))

        async def edit(e, entry=entry):
            await self._edit_folder(entry)
        return ft.ListTile(
            title=ft.Text(entry.name, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            subtitle=ft.Text(" · ".join(details), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            leading=ft.Icon(ft.Icons.FOLDER, color=ft.Colors.PRIMARY),
            trailing=ft.IconButton(ft.Icons.PLAY_ARROW, tooltip="Play all of it", on_click=play_it),
            dense=True, on_click=open_it, on_long_press=edit)

    def _row(self, track: Track, now_playing: bool, context: str | None = None) -> ft.ListTile:
        details = [track.artist, format_duration(track.duration)]
        if track.plays:
            details.append(f"{track.plays} play{'s' if track.plays != 1 else ''}")
        if track.rating:
            details.append("★" * track.rating)
        if not track.on_device:
            details.append("not on this phone")
        if context:
            details.append(f"in {context}")

        async def play(e, track=track):
            await self._play(track)

        async def edit(e, track=track):
            await self._edit_track(track)
        return ft.ListTile(
            title=ft.Text(track.title, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            subtitle=ft.Text(" · ".join(d for d in details if d), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            leading=ft.Icon(ft.Icons.EQUALIZER if now_playing else
                            ft.Icons.MUSIC_NOTE if track.on_device else ft.Icons.CLOUD_OUTLINED),
            selected=now_playing, dense=True,
            on_click=play if track.on_device else None, disabled=not track.on_device,
            on_long_press=edit if track.on_device else None)

    def _playlist_row(self, playlist: Playlist) -> ft.ListTile:
        songs = len(self.phone.playlist_tracks(playlist))
        details = f"{songs} song{'s' if songs != 1 else ''}"
        if songs < len(playlist.entries):
            details += f" · {len(playlist.entries) - songs} not on this phone"

        async def open_it(e, path=playlist.path):
            self.phone.open_list = path
            self.search.value = ""
            await self._refresh_list()

        async def play_it(e, playlist=playlist):
            await self._load(self.phone.start_many(self.phone.playlist_tracks(playlist)))
        return ft.ListTile(
            title=ft.Text(playlist.name, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), subtitle=ft.Text(details),
            leading=ft.Icon(ft.Icons.QUEUE_MUSIC, color=ft.Colors.PRIMARY),
            trailing=ft.IconButton(ft.Icons.PLAY_ARROW, tooltip="Play all of it", on_click=play_it, disabled=not songs),
            dense=True, on_click=open_it)

    # ----- stars, tags and playlists -----

    async def _edit_current(self, e=None) -> None:
        """Pressing what is playing, in the bar at the bottom."""
        if self.phone.current is not None:
            await self._edit_track(self.phone.current)

    async def _edit_track(self, track: Track) -> None:
        """Long-pressing a song: everything about it that can be changed."""
        track = self.phone.library.get(track.id) or track
        stars = ft.Row([], alignment=ft.MainAxisAlignment.CENTER, spacing=0)

        def draw_stars(count: int) -> None:
            stars.controls = [
                ft.IconButton(ft.Icons.STAR if n <= count else ft.Icons.STAR_BORDER, on_click=rate(n, count),
                              icon_color=ft.Colors.AMBER, tooltip=f"{n} star{'s' if n > 1 else ''}")
                for n in range(1, 6)]

        def rate(n: int, count: int):
            async def handler(e):
                chosen = 0 if n == count else n         # the same star again: none
                if problem := self.phone.rate(track, chosen):
                    self._tell(problem)
                draw_stars(chosen)
                await self._refresh_list()
            return handler
        draw_stars(track.rating)

        saved = filetags.split_tags(track.tags)

        async def save_tags(e):
            nonlocal saved
            wanted = filetags.split_tags(tags.value or "")
            if wanted == saved:
                return          # leaving the field without a change does not write to the file
            saved = wanted
            if problem := self.phone.set_tags(track, wanted):
                self._tell(problem)
            await self._refresh_list()
        tags = ft.TextField(label="Tags, separated by ;", value=track.tags, dense=True, on_submit=save_tags,
                            on_blur=save_tags)
        controls: list[ft.Control] = [
            ft.Text(track.title, theme_style=ft.TextThemeStyle.TITLE_MEDIUM, max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS),
            ft.Text(track.artist, color=ft.Colors.ON_SURFACE_VARIANT), stars, tags,
            ft.Text("Playlists", theme_style=ft.TextThemeStyle.TITLE_SMALL)]

        opened = self.shown.playlist
        if opened is not None and Path(track.path) in opened.entries:
            def move(delta: int):
                async def handler(e):
                    await self._try(lambda: self.phone.move_in_playlist(opened, track, delta))
                return handler
            controls.append(ft.Row([
                ft.TextButton("Move up", icon=ft.Icons.ARROW_UPWARD, on_click=move(-1)),
                ft.TextButton("Move down", icon=ft.Icons.ARROW_DOWNWARD, on_click=move(1))]))

        def box(playlist: Playlist) -> ft.Checkbox:
            async def changed(e):
                on = bool(e.control.value)
                if not await self._try(lambda: self.phone.set_in_playlist(playlist, track, on)):
                    e.control.value = not on
                    self.page.update()
            return ft.Checkbox(label=playlist.name, value=Path(track.path) in playlist.entries, on_change=changed)
        controls += [box(p) for p in self.phone.playlists]

        async def new(e):
            self.page.pop_dialog()
            await self._new_playlist(track=track)
        controls.append(ft.TextButton("New playlist", icon=ft.Icons.ADD, on_click=new))
        controls += [ft.Text("File", theme_style=ft.TextThemeStyle.TITLE_SMALL),
                     self._file_buttons(Path(track.path), track.title)]
        self._sheet(controls)

    async def _try(self, change) -> bool:
        """Do `change` and show the result; say what went wrong instead if it fails."""
        try:
            change()
        except (OSError, ValueError) as error:
            self._tell(explain(error))
            await self._refresh_list()       # it may be done in part
            return False
        await self._refresh_list()
        return True

    def _ask_name(self, title: str, value: str, button: str, on_name) -> None:
        field = ft.TextField(value=value, autofocus=True, label="Name")

        async def done(e):
            self.page.pop_dialog()
            await self._try(lambda: on_name(field.value or ""))

        async def cancel(e):
            self.page.pop_dialog()
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text(title), content=field,
            actions=[ft.TextButton("Cancel", on_click=cancel), ft.FilledButton(button, on_click=done)]))

    async def _new_playlist(self, e=None, track: Track | None = None) -> None:
        def create(name: str) -> None:
            playlist = self.phone.create_playlist(name)
            if track is not None:
                self.phone.set_in_playlist(playlist, track, True)
        self._ask_name("New playlist", "", "Create", create)

    async def _rename_playlist(self, e=None) -> None:
        playlist = self.shown.playlist
        if playlist is not None:
            self._ask_name("Rename the playlist", playlist.name, "Rename",
                           lambda name: self.phone.rename_playlist(playlist, name))

    async def _delete_playlist(self, e=None) -> None:
        playlist = self.shown.playlist
        if playlist is None:
            return

        async def delete(e):
            self.page.pop_dialog()
            await self._try(lambda: self.phone.delete_playlist(playlist))

        async def cancel(e):
            self.page.pop_dialog()
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text(f"Delete “{playlist.name}”?"),
            content=ft.Text("On your other devices too, once synced. The music in it stays."),
            actions=[ft.TextButton("Cancel", on_click=cancel), ft.FilledButton("Delete", on_click=delete)]))

    # ----- Find: songs for the computer to download -----

    async def _find(self, e=None) -> None:
        text = (self.find_field.value or "").strip()
        if not text:
            self.found = []
            self._fill_found()
            self.page.update()
            return
        self.search_token += 1
        token = self.search_token
        self.find_note.value = "Searching…"
        self.page.update()
        video = filetags.video_id_in(text) if youtube.is_link(text) else None
        try:      # on another thread: neither touches the library
            found = await asyncio.to_thread(lambda: [youtube.describe(video)] if video
                                            else youtube.YouTube().search(text))
            problem = "" if found else "Nothing found."
        except Exception as error:
            found, problem = [], f"Could not search: {error}"
        if token != self.search_token:
            return          # a newer search is under way
        self.found = found
        self._fill_found()
        if problem:
            self.find_note.value = problem
        self.page.update()

    def _fill_found(self) -> None:
        asked = self.phone.wanted.tracks()
        ids = {t.id for t in asked}
        self.find_note.value = (
            "Tap a song to ask for it. Your computer downloads it when Musiqiya opens there, after the music "
            "folder is synced; the next sync brings it here." if self.found or not asked
            else "Asked for, not here yet. Tap one to take it back.")
        self.find_list.controls = [self._found_row(t, t.id in ids) for t in (self.found or asked)]

    def _found_row(self, track: Track, asked: bool) -> ft.ListTile:
        here = self.phone.on_phone(track.id)

        async def ask(e):
            try:
                self.phone.ask_for(track, not asked)
            except (OSError, ValueError) as error:
                self._tell(f"Could not note it down: {error}")
            self._fill_found()
            self.page.update()
        details = [track.artist, format_duration(track.duration),
                   "on this phone" if here else "asked for" if asked else ""]
        return ft.ListTile(
            title=ft.Text(track.title, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
            subtitle=ft.Text(" · ".join(d for d in details if d), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            leading=ft.Icon(ft.Icons.CHECK if here else ft.Icons.SCHEDULE if asked else ft.Icons.ADD),
            dense=True, on_click=None if here else ask)

    # ----- playing -----

    async def _play(self, track: Track) -> None:
        await self._load(self.phone.start(self.shown.tracks, track))

    async def _load(self, track: Track | None) -> None:
        self.load_token += 1
        token = self.load_token
        self.polled = None
        self.playing = False
        if track is None:
            self.phone.trace("stopped")
            await self._call(self.audio.pause(), "pause")
            self.player.visible = False
            self.starting = False
            await self._show_controls()
            await self._refresh_list()
            return
        self.duration = float(track.duration or 0)
        self.now_title.value = track.title
        self.now_artist.value = track.artist
        self.seek.max, self.seek.value = max(self.duration, 1), 0
        self.total.value = format_duration(self.duration) or "0:00"
        self.elapsed.value = "0:00"
        self.player.visible = True
        self.play_button.icon = ft.Icons.PAUSE
        await self._refresh_list()
        src = str(Path(track.path))
        self.phone.trace(f"loading {track.title}")
        self.starting = True
        try:
            await self._start_playing(token, track, src)
        finally:
            if token == self.load_token:
                self.starting = False
                self.loaded_at = asyncio.get_running_loop().time()

    async def _start_playing(self, token: int, track: Track, src: str) -> None:
        if src != self.audio.src:
            self.loaded.clear()
            self.audio.src = src
            self.audio.update()
            try:      # playing before the new file is ready could start the previous one again
                await asyncio.wait_for(self.loaded.wait(), LOAD_WAIT_S)
            except asyncio.TimeoutError:      # not the built-in one before Python 3.11
                self.phone.trace(f"not loaded after {LOAD_WAIT_S:.0f} s, playing anyway")
            if token != self.load_token:
                return
        if await self._call(self.audio.play(), "play"):
            self.playing = True
            await self._show_controls()
        elif token == self.load_token:
            self._tell(f"Could not play {track.title}")

    async def _call(self, call, name: str):
        """Call the player; a call that fails or hangs is noted in the trace, not raised."""
        try:
            result = await asyncio.wait_for(call, CALL_WAIT_S)
            return True if result is None else result
        except Exception as error:
            self.phone.trace(f"{name} failed: {type(error).__name__} {error}".strip())
            return None

    async def _on_loaded(self, e=None) -> None:
        self.loaded.set()

    def _show_position(self, position: float) -> None:
        self.elapsed.value = format_duration(position) or "0:00"
        self.seek.value = min(position, self.seek.max)
        self.player.update()

    async def _on_position(self, e: fta.AudioPositionChangeEvent) -> None:
        if self.starting:
            return
        position = e.position / 1000
        if self.polled is None:          # the player does not answer when asked: use what it says itself
            self.phone.report(position, self.playing)
        self._show_position(position)

    async def _watch(self) -> None:
        """Asks the player where it is every second while a track is loaded.

        This measures what was heard even if the player's own reports stop
        (Android may hold them back), and moves on to the next track when one
        ends even if the player never says so.
        """
        ticks = 0
        while True:
            await asyncio.sleep(POLL_S)
            ticks += 1
            try:
                if self.phone.current is not None and not self.starting:
                    await self._poll()
                if self.tab == STATISTICS and ticks % 5 == 0:
                    self._fill_stats()
                    self.page.update()
            except Exception as error:     # the watch must go on
                self.phone.trace(f"watch: {type(error).__name__} {error}")

    async def _poll(self) -> None:
        token = self.load_token
        answer = await self._call(self.audio.get_current_position(), "position")
        if token != self.load_token or self.starting:
            return
        if not isinstance(answer, ft.Duration):     # no position: done with the track, or no answer
            if self.polled is not None and self.phone.ended(self.polled, 0.0, self.duration):
                self.phone.trace("the track ended (the player has no position any more)")
                await self._track_ended(token)
            return
        position = answer.in_milliseconds / 1000
        before, self.polled = self.polled, position
        self.phone.report(position, self.playing)
        self._show_position(position)
        if before is not None and self.phone.ended(before, position, self.duration):
            self.phone.trace("the track ended (seen by asking the player)")
            await self._track_ended(token)

    async def _track_ended(self, token: int) -> None:
        if token != self.load_token or token == self.ended_token:
            return              # already moved on
        self.ended_token = token
        if self.duration:
            self.phone.report(self.duration, True)   # the last second before the end
        await self._load(self.phone.next())

    async def _on_duration(self, e: fta.AudioDurationChangeEvent) -> None:
        seconds = e.duration.in_milliseconds / 1000 if hasattr(e.duration, "in_milliseconds") else 0
        if seconds > 0:
            self.duration = seconds
            self.seek.max = seconds
            self.total.value = format_duration(seconds)
            self.player.update()

    async def _on_state(self, e: fta.AudioStateChangeEvent) -> None:
        self.phone.trace(f"player: {getattr(e.state, 'value', e.state)}")
        if e.state == fta.AudioState.COMPLETED:
            since = asyncio.get_running_loop().time() - self.loaded_at
            if self.starting or since < 2.0:
                return          # late news about the track before: this one only just started
            await self._track_ended(self.load_token)
            return
        playing = e.state == fta.AudioState.PLAYING
        if playing != self.playing:
            self.playing = playing
            self.phone.report(self.phone.position, playing)
            self.play_button.icon = ft.Icons.PAUSE if playing else ft.Icons.PLAY_ARROW
            self.player.update()
            if not self.starting:
                await self._show_controls()

    # ----- the lock screen and headphones -----

    async def _show_controls(self) -> None:
        """Tell Android what is playing. Without it the music still plays: problems only go to the trace."""
        if self.controls is None:
            return
        track = self.phone.current
        if track is None:
            await self._call(self.controls.hide(), "lock screen")
            return
        await self._call(self.controls.show(title=track.title, artist=track.artist, duration=int(self.duration * 1000),
                                            position=int(self.phone.position * 1000), playing=self.playing),
                         "lock screen")

    async def _on_media_action(self, e) -> None:
        self.phone.trace(f"lock screen or headphones: {e.action}")
        if self.phone.current is None:
            return
        if e.action == "seek":
            await self._seek(e.position / 1000)
            await self._show_controls()
        elif e.action == "next":
            await self._next()
        elif e.action == "previous":
            await self._previous()
        elif e.action == "stop":
            await self._stop()
        elif (e.action == "play" and not self.playing) or (e.action == "pause" and self.playing):
            await self._toggle()

    async def _toggle(self, e=None) -> None:
        if self.playing:
            await self._call(self.audio.pause(), "pause")
            self.playing = False                          # even if the player does not say so
            self.phone.report(self.phone.position, False)  # saves what was heard
            self.play_button.icon = ft.Icons.PLAY_ARROW
            self.player.update()
            await self._show_controls()
        else:
            await self._call(self.audio.resume(), "resume")

    async def _seek(self, seconds: float) -> None:
        self.phone.seeked(seconds)
        self.polled = None if self.polled is None else seconds
        await self._call(self.audio.seek(ft.Duration(milliseconds=int(seconds * 1000))), "seek")

    async def _on_seek(self, e) -> None:
        await self._seek(float(e.control.value))
        await self._show_controls()

    async def _next(self, e=None) -> None:
        await self._load(self.phone.next())

    async def _previous(self, e=None) -> None:
        await self._load(self.phone.previous())

    async def _stop(self, e=None) -> None:
        self.phone.stop()
        await self._load(None)

    async def _on_lifecycle(self, e) -> None:
        if e.state == ft.AppLifecycleState.RESUME:
            await self._back_from_settings()     # back from a file manager, a sync, or Android's settings
        elif e.state == ft.AppLifecycleState.DETACH:
            self.phone.stop()                    # the app is closing: keep what was heard
        elif e.state in (ft.AppLifecycleState.PAUSE, ft.AppLifecycleState.HIDE, ft.AppLifecycleState.INACTIVE):
            self.phone.save_pending()            # Android may close the app from here without a word

    # ----- Statistics -----

    def _fill_stats(self) -> None:
        stats = self.phone.stats()

        def line(label: str, value: str) -> ft.ListTile:
            return ft.ListTile(title=ft.Text(label), trailing=ft.Text(value, color=ft.Colors.ON_SURFACE_VARIANT),
                               dense=True)
        controls: list[ft.Control] = [
            ft.Text("Listening", theme_style=ft.TextThemeStyle.TITLE_MEDIUM),
            line("Plays", str(stats.plays)),
            line("Listening time", savings.format_hours(stats.seconds)),
            line("Downloaded", savings.format_bytes(stats.downloaded)),
        ]
        if len(stats.by_device) > 1 or any(name != self.phone.settings.device for name, _, _ in stats.by_device):
            controls.append(ft.Text("By device", theme_style=ft.TextThemeStyle.TITLE_MEDIUM))
            for name, plays, seconds in stats.by_device:
                label = f"{name} (this phone)" if name == self.phone.settings.device else name
                controls.append(line(label, f"{plays} plays · {savings.format_hours(seconds)}"))
        for key, (title, description) in savings.COMPARISONS.items():
            result = stats.savings[key]
            controls += [ft.Text(title, theme_style=ft.TextThemeStyle.TITLE_MEDIUM),
                         ft.Text(description, size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                         line("Data not streamed", savings.format_bytes(result.saved_bytes)),
                         line("Electricity", "≈ " + savings.format_energy(result.kwh)),
                         line("CO₂", "≈ " + savings.format_co2(result.grams_co2))]
        controls.append(ft.Text(f"Electricity: {stats.grid.name}, {stats.grid.g_per_kwh:.0f} g CO₂/kWh "
                                f"({stats.grid.year}, Our World in Data)", size=12,
                                color=ft.Colors.ON_SURFACE_VARIANT))
        self.stats_list.controls = controls

    # ----- Settings -----

    async def _on_folder(self, e) -> None:
        self.phone.set_music_folder(e.control.value)
        self._check_access()
        await self._rescan()

    async def _on_mix(self, e) -> None:
        self.phone.settings.mix_forgotten = bool(e.control.value)
        self.phone.settings.save()

    async def _play_forgotten(self, e=None) -> None:
        track = self.phone.start_forgotten()
        if track is None:
            self._tell("You have listened to all the music here in the last six months")
        else:
            await self._load(track)

    async def _on_device(self, e) -> None:
        e.control.value = self.phone.set_device_name(e.control.value)
        self.page.update()


async def main(page: ft.Page) -> None:
    setup_storage()
    if on_android():
        import certifi       # for searching: Android's Python does not find the phone's certificates
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    settings = load_settings()
    phone = Phone(settings, Library())
    app = PhoneApp(page, phone)
    page.data = app          # keeps the app (and its Audio service) alive
    await app.start()


def run() -> None:
    ft.run(main)
