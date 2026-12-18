"""A selectable list of tracks, with a bar of actions for the selection and a right-click menu.

Selecting works as in a file manager: click selects one, Ctrl+click adds or
removes, Shift+click selects a range; Ctrl+arrows move without changing the
selection, Ctrl+Space toggles, Ctrl+A selects all. Double-click or Enter opens
a track. Right-click (or the Menu key, or Shift+F10) opens the menu for the
selection.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk, Pango

from ..library import Track
from .rows import FolderRow, TrackRow


@dataclass
class Action:
    name: str                                   # action name, in the "sel" group
    label: str                                  # menu label and button label
    run: Callable[[list[Track]], None]
    enabled: Callable[[list[Track]], bool] = lambda tracks: bool(tracks)
    button: bool = False                        # also a button in the bar
    suggested: bool = False
    icon: str | None = None


class TrackList(Gtk.Box):
    """`make_row(track)` builds each row; `actions` are offered for the selection."""

    def __init__(self, make_row: Callable[[Track], TrackRow], actions: list[Action],
                 hint: str = "Select tracks: Ctrl+click for several, Shift+click for a range",
                 extra_menu: Callable[[list[Track]], Gio.MenuModel | None] | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.make_row = make_row
        self.actions = actions
        self.extra_menu = extra_menu
        self.hint = hint
        self.rows: dict[str, TrackRow] = {}
        self.folder_rows: list[FolderRow] = []

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE, activate_on_single_click=False,
                                css_classes=["boxed-list", "track-list"], valign=Gtk.Align.START,
                                margin_top=6, margin_bottom=12, margin_start=12, margin_end=12)
        self.list.connect("selected-rows-changed", lambda *_: self.update_actions())
        clamp = Adw.Clamp(maximum_size=900, child=self.list)
        self.scroller = Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.append(self.scroller)

        self.group = Gio.SimpleActionGroup()
        for action in actions:
            simple = Gio.SimpleAction.new(action.name, None)
            simple.connect("activate", lambda _a, _p, action=action: action.run(self.selected_tracks()))
            self.group.add_action(simple)
        add = Gio.SimpleAction.new("extra", GLib.VariantType.new("s"))
        add.connect("activate", lambda _a, param: self.on_extra(param.get_string()))
        self.group.add_action(add)
        self.insert_action_group("sel", self.group)
        self.on_extra: Callable[[str], None] = lambda value: None

        bar = Gtk.ActionBar()
        self.count = Gtk.Label(css_classes=["dim-label"], ellipsize=Pango.EllipsizeMode.END)
        bar.pack_start(self.count)
        self.buttons: dict[str, Gtk.Button] = {}
        for action in reversed([a for a in actions if a.button]):
            button = Gtk.Button(label=action.label, action_name=f"sel.{action.name}")
            if action.suggested:
                button.add_css_class("suggested-action")
            bar.pack_end(button)
            self.buttons[action.name] = button
        self.select_all_button = Gtk.Button(label="Select All")
        self.select_all_button.connect("clicked", lambda *_: self.list.select_all())
        self.clear_button = Gtk.Button(label="Clear", tooltip_text="Clear the selection")
        self.clear_button.connect("clicked", lambda *_: self.list.unselect_all())
        bar.pack_start(self.select_all_button)
        bar.pack_start(self.clear_button)
        self.bar = bar
        self.append(bar)

        right_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", self._on_right_click)
        self.list.add_controller(right_click)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.list.add_controller(keys)
        self.menu: Gtk.PopoverMenu | None = None
        self.update_actions()

    # ----- contents -----

    def set_tracks(self, tracks: list[Track], folders: list[FolderRow] = ()) -> None:
        """Show these folders, then these tracks, keeping the selection of the tracks still listed."""
        selected = {r.track.id for r in self.list.get_selected_rows() if isinstance(r, TrackRow)}
        self.list.remove_all()
        self.rows.clear()
        self.folder_rows = list(folders)
        for row in self.folder_rows:
            self.list.append(row)
        for track in tracks:
            row = self.make_row(track)
            self.rows[track.id] = row
            self.list.append(row)
            if track.id in selected:
                self.list.select_row(row)
        self.update_actions()

    def refresh_row(self, track_id: str) -> None:
        if track_id in self.rows:
            self.rows[track_id].update()
        self.update_actions()

    def refresh(self) -> None:
        for row in self.rows.values():
            row.update()
        self.update_actions()

    # ----- selection -----

    def selected_tracks(self) -> list[Track]:
        """The selected tracks, in list order; a selected folder stands for every track in it."""
        rows = sorted(self.list.get_selected_rows(), key=lambda r: r.get_index())
        result, seen = [], set()
        for row in rows:
            for track in row.tracks() if isinstance(row, FolderRow) else [row.current_track()]:
                if track.id not in seen:
                    seen.add(track.id)
                    result.append(track)
        return result

    def selected_folders(self) -> list[FolderRow]:
        return [r for r in self.list.get_selected_rows() if isinstance(r, FolderRow)]

    def select(self, track_ids: list[str]) -> None:
        self.list.unselect_all()
        for track_id in track_ids:
            if track_id in self.rows:
                self.list.select_row(self.rows[track_id])

    def update_actions(self) -> None:
        tracks = self.selected_tracks()
        for action in self.actions:
            self.group.lookup_action(action.name).set_enabled(action.enabled(tracks))
        n = len(tracks)
        folders = len(self.selected_folders())
        if folders:
            label = f"{folders} folder{'s' if folders != 1 else ''}, {n} track{'s' if n != 1 else ''} selected"
        else:
            label = f"{n} selected" if n else self.hint
        self.count.set_label(label)
        selected_rows = len(self.list.get_selected_rows())
        self.clear_button.set_visible(selected_rows > 0)
        listed = len(self.rows) + len(self.folder_rows)
        self.select_all_button.set_visible(listed > 0 and selected_rows < listed)
        self.bar.set_revealed(listed > 0)

    # ----- menu -----

    def _on_right_click(self, gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        row = self.list.get_row_at_y(int(y))
        if row is None:
            return
        if not row.is_selected():  # right-clicking outside the selection acts on that row alone
            self.list.unselect_all()
            self.list.select_row(row)
        row.grab_focus()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.popup_menu(x, y)

    def _on_key(self, _controller, keyval: int, _code: int, state: Gdk.ModifierType) -> bool:
        if keyval == Gdk.KEY_Menu or (keyval == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK):
            focus = self.get_root().get_focus() if self.get_root() else None
            row = focus if isinstance(focus, (TrackRow, FolderRow)) else None
            if row is not None and not row.is_selected():
                self.list.unselect_all()
                self.list.select_row(row)
            if self.list.get_selected_rows():
                target = row or self.list.get_selected_rows()[0]
                ok, bounds = target.compute_bounds(self.list)
                self.popup_menu(bounds.get_x() + 40 if ok else 40, bounds.get_y() + 20 if ok else 20)
            return True
        return False

    def build_menu(self) -> Gio.Menu:
        tracks = self.selected_tracks()
        menu = Gio.Menu()
        main = Gio.Menu()
        for action in self.actions:
            if action.enabled(tracks):
                main.append(action.label, f"sel.{action.name}")
        menu.append_section(None, main)
        extra = self.extra_menu(tracks) if self.extra_menu else None
        if extra is not None:
            menu.append_section(None, extra)
        return menu

    def popup_menu(self, x: float, y: float) -> Gtk.PopoverMenu:
        if self.menu is not None:
            self.menu.unparent()
        self.menu = Gtk.PopoverMenu.new_from_model(self.build_menu())
        # Parented to this box, not to the list: GtkListBox.remove_all() would loop forever on a non-row child
        self.menu.set_parent(self)
        self.menu.set_has_arrow(False)
        ok, point = self.list.compute_point(self, Graphene.Point().init(x, y))
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(point.x if ok else x), int(point.y if ok else y), 1, 1
        self.menu.set_pointing_to(rect)
        self.menu.set_halign(Gtk.Align.START)
        self.menu.popup()
        return self.menu
