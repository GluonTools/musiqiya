"""Small UI helpers: background work, thumbnails, folder choosers."""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from gi.repository import Gdk, Gio, GLib, Gtk

from ..youtube import fetch_thumbnail

THUMB_WIDTH, THUMB_HEIGHT = 96, 54


def in_background(work: Callable[[], object], on_done: Callable[[object], None],
                  on_error: Callable[[Exception], None]) -> None:
    """Run `work` on a thread; its result or error comes back on the GTK main thread."""
    def target():
        try:
            result = work()
        except Exception as e:  # reported in the UI
            GLib.idle_add(on_error, e)
        else:
            GLib.idle_add(on_done, result)
    threading.Thread(target=target, daemon=True).start()


class Thumbnails:
    """Loads video thumbnails off the main thread (4 at a time), cached on disk."""

    def __init__(self, fetch: Callable[[str], Path | None] = fetch_thumbnail):
        self.fetch = fetch
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="thumbnail")
        self.textures: dict[str, Gdk.Texture] = {}

    def picture(self, video_id: str | None) -> Gtk.Widget:
        """A fixed-size picture that fills in when the thumbnail arrives."""
        frame = Gtk.Box(css_classes=["thumbnail"], valign=Gtk.Align.CENTER, hexpand=False)  # the picture must not widen it
        frame.set_size_request(THUMB_WIDTH, THUMB_HEIGHT)
        picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True, hexpand=True)
        frame.append(picture)
        if not video_id:
            frame.remove(picture)
            frame.append(Gtk.Image(icon_name="audio-x-generic-symbolic", pixel_size=28, hexpand=True))
            return frame
        if video_id in self.textures:
            picture.set_paintable(self.textures[video_id])
            return frame

        def loaded(future):
            path = future.result() if not future.exception() else None
            GLib.idle_add(self._show, video_id, picture, path)
        self.pool.submit(self.fetch, video_id).add_done_callback(loaded)
        return frame

    def _show(self, video_id: str, picture: Gtk.Picture, path: Path | None) -> bool:
        if path is not None:
            try:
                texture = self.textures.get(video_id) or Gdk.Texture.new_from_filename(str(path))
            except GLib.Error:
                return False
            self.textures[video_id] = texture
            picture.set_paintable(texture)
        return False

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)


# Folder choosers waiting for an answer: held here until GTK calls back, so
# Python never frees one that is still on screen (that crashes GTK).
_PENDING: set[Gtk.FileDialog] = set()


def choose_folder(parent: Gtk.Window, on_chosen: Callable[[Path], None], initial: Path | None = None,
                  title: str = "Choose a Folder") -> None:
    dialog = Gtk.FileDialog(title=title, accept_label="Select", modal=True)
    if initial and os.path.isdir(initial):
        dialog.set_initial_folder(Gio.File.new_for_path(str(initial)))

    def done(dlg, result):
        _PENDING.discard(dlg)
        try:
            folder = dlg.select_folder_finish(result)
        except GLib.Error:  # cancelled
            return
        if folder is not None and folder.get_path():
            on_chosen(Path(folder.get_path()))

    _PENDING.add(dialog)
    dialog.select_folder(parent, None, done)


def short_path(path: Path | str) -> str:
    """~/Music/… instead of /home/you/Music/…"""
    text = str(path)
    home = str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


CSS = b"""
.thumbnail { border-radius: 6px; background: alpha(currentColor, 0.08); }
.thumbnail picture { border-radius: 6px; }
.plays { font-feature-settings: "tnum"; }
.status-downloaded { color: @success_color; }
.download-progress { min-width: 90px; }
.stars-label, .star.lit { color: @warning_color; }
.savings-badge { color: @success_color; font-weight: bold; }
.tag-chip { padding: 0 10px; min-height: 26px; }
.crumbs .crumb.current { font-weight: bold; }
.folder-icon { color: @accent_color; }
"""
