"""The player: a bar at the bottom of the window that plays a queue of tracks.

It plays with GTK's own media support (GStreamer) and measures what is really
heard (see listening.py), so the statistics do not have to guess.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from gi.repository import GLib, Gtk, Pango

from ..library import Track, format_duration
from ..listening import ListenClock, counts_as_play

TICK_MS = 250


class GtkEngine:
    """Plays one file at a time with Gtk.MediaFile. Tests use a fake with the same methods."""

    def __init__(self):
        self.media: Gtk.MediaFile | None = None
        self.volume = 1.0

    def load(self, path: Path) -> None:
        self.unload()
        self.media = Gtk.MediaFile.new_for_filename(str(path))
        self.media.set_volume(self.volume)

    def unload(self) -> None:
        if self.media is not None:
            self.media.set_playing(False)
            self.media.close()
            self.media = None

    def play(self) -> None:
        if self.media:
            self.media.play()

    def pause(self) -> None:
        if self.media:
            self.media.pause()

    def seek(self, seconds: float) -> None:
        if self.media and self.media.is_seekable():
            self.media.seek(int(seconds * 1_000_000))

    def set_volume(self, volume: float) -> None:
        self.volume = volume
        if self.media:
            self.media.set_volume(volume)

    @property
    def position(self) -> float:
        return self.media.get_timestamp() / 1_000_000 if self.media else 0.0

    @property
    def duration(self) -> float:
        return self.media.get_duration() / 1_000_000 if self.media else 0.0

    @property
    def playing(self) -> bool:
        return bool(self.media and self.media.get_playing())

    @property
    def ended(self) -> bool:
        return bool(self.media and self.media.get_ended())

    @property
    def error(self) -> str | None:
        error = self.media.get_error() if self.media else None
        return error.message if error else None


class PlayerBar(Gtk.Revealer):
    def __init__(self, window, engine=None):
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_UP, reveal_child=False)
        self.window = window
        self.engine = engine or GtkEngine()
        self.clock = ListenClock()
        self.queue: list[Track] = []
        self.index = -1
        self.listeners: list[Callable[[str | None], None]] = []   # told the track id now playing (or None)
        self._timer = 0

        bar = Gtk.Box(spacing=10, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12,
                      css_classes=["player-bar"])
        self.cover = Gtk.Box(valign=Gtk.Align.CENTER)
        bar.append(self.cover)
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, width_request=180)
        self.title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=28,
                               css_classes=["heading"])
        self.artist = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=28,
                                css_classes=["caption", "dim-label"])
        names.append(self.title)
        names.append(self.artist)
        bar.append(names)

        controls = Gtk.Box(spacing=2, valign=Gtk.Align.CENTER)
        self.prev_button = Gtk.Button(icon_name="media-skip-backward-symbolic", tooltip_text="Previous",
                                      css_classes=["flat", "circular"])
        self.prev_button.connect("clicked", lambda *_: self.previous())
        self.play_button = Gtk.Button(icon_name="media-playback-pause-symbolic", tooltip_text="Pause",
                                      css_classes=["circular", "suggested-action"])
        self.play_button.connect("clicked", lambda *_: self.toggle())
        self.next_button = Gtk.Button(icon_name="media-skip-forward-symbolic", tooltip_text="Next",
                                      css_classes=["flat", "circular"])
        self.next_button.connect("clicked", lambda *_: self.next())
        for b in (self.prev_button, self.play_button, self.next_button):
            controls.append(b)
        bar.append(controls)

        self.elapsed = Gtk.Label(css_classes=["caption", "numeric"], width_chars=5, xalign=1)
        self.seek = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, hexpand=True, draw_value=False,
                              valign=Gtk.Align.CENTER, adjustment=Gtk.Adjustment(upper=1, step_increment=5))
        self.seek.connect("change-value", self._on_seek)
        self.total = Gtk.Label(css_classes=["caption", "numeric", "dim-label"], width_chars=5, xalign=0)
        for w in (self.elapsed, self.seek, self.total):
            bar.append(w)

        self.volume = Gtk.ScaleButton(icons=["audio-volume-muted-symbolic", "audio-volume-high-symbolic",
                                             "audio-volume-low-symbolic", "audio-volume-medium-symbolic"],
                                      adjustment=Gtk.Adjustment(lower=0, upper=1, step_increment=0.05,
                                                                value=self.engine.volume),
                                      valign=Gtk.Align.CENTER)
        self.volume.connect("value-changed", lambda _b, v: self.engine.set_volume(v))
        bar.append(self.volume)
        close = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Stop", valign=Gtk.Align.CENTER,
                           css_classes=["flat", "circular"])
        close.connect("clicked", lambda *_: self.stop())
        bar.append(close)
        self.set_child(bar)

    # ----- queue -----

    @property
    def current(self) -> Track | None:
        return self.queue[self.index] if 0 <= self.index < len(self.queue) else None

    def play_queue(self, tracks: list[Track], start: int = 0) -> None:
        tracks = [t for t in tracks if t.on_device]
        if not tracks:
            return
        self._finish()
        self.queue = tracks
        self._load(max(0, min(start, len(tracks) - 1)))

    def _load(self, index: int) -> None:
        previous = self.current.id if self.current else None
        self.index = index
        track = self.current
        self.engine.load(Path(track.path))
        self.engine.play()
        self.clock.reset()
        self.clock.tick(0.0, True)   # counting starts now, not at the first report
        self.title.set_label(track.title)
        self.artist.set_label(track.artist)
        old_cover = self.cover.get_first_child()
        if old_cover is not None:
            self.cover.remove(old_cover)
        self.cover.append(self.window.thumbnails.picture(track.video_id))
        self.prev_button.set_sensitive(True)
        self.next_button.set_sensitive(index < len(self.queue) - 1)
        self.set_reveal_child(True)
        self._start_timer()
        self._update()
        self._notify(previous)
        self._notify(track.id)

    def toggle(self) -> None:
        if self.current is None:
            return
        if self.engine.playing:
            self.engine.pause()
        else:
            if self.engine.ended:
                self.engine.seek(0)
            self.engine.play()
            self.clock.tick(self.engine.position, True)   # counting resumes from here
        self._tick()

    def next(self) -> None:
        if self.current is None:
            return
        self._finish()
        if self.index < len(self.queue) - 1:
            self._load(self.index + 1)
        else:
            self.stop()

    def previous(self) -> None:
        if self.current is None:
            return
        if self.engine.position > 3 or self.index == 0:
            self.clock.tick(self.engine.position, False)  # the jump back is not listening
            self.engine.seek(0)
            self._update()
            return
        self._finish()
        self._load(self.index - 1)

    def stop(self) -> None:
        current = self.current.id if self.current else None
        self._finish()
        self.engine.unload()
        self.queue, self.index = [], -1
        self.set_reveal_child(False)
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._notify(current)

    # ----- measuring -----

    def _finish(self) -> None:
        """Record what was heard of the current track."""
        track = self.current
        if track is None:
            return
        self.clock.tick(self.engine.position, self.engine.playing)
        heard = self.clock.reset()
        if heard >= 1:
            duration = track.duration or self.engine.duration or None
            self.window.listened(track, heard, counts_as_play(heard, duration))

    def _start_timer(self) -> None:
        if not self._timer:
            self._timer = GLib.timeout_add(TICK_MS, self._tick)

    def _tick(self) -> bool:
        if self.current is None:
            self._timer = 0
            return False
        error = self.engine.error
        if error:
            self.window.toast(f"Could not play “{self.current.title}”: {error}")
            self.next()
            return bool(self._timer)
        # at the end the engine stops "playing": the last stretch up to the end was still heard
        self.clock.tick(self.engine.position, self.engine.playing or self.engine.ended)
        if self.engine.ended:
            self.next()
            return bool(self._timer)
        self._update()
        return True

    def _update(self) -> None:
        playing = self.engine.playing
        self.play_button.set_icon_name("media-playback-pause-symbolic" if playing else "media-playback-start-symbolic")
        self.play_button.set_tooltip_text("Pause" if playing else "Play")
        duration = self.engine.duration or (self.current.duration if self.current else 0) or 0
        position = self.engine.position
        adjustment = self.seek.get_adjustment()
        adjustment.set_upper(max(duration, 1))
        adjustment.set_value(position)
        self.elapsed.set_label(format_duration(position) or "0:00")
        self.total.set_label(format_duration(duration) or "")

    def _on_seek(self, _scale, _scroll, value: float) -> bool:
        self.clock.tick(self.engine.position, False)  # a seek is not listening
        self.engine.seek(max(0.0, value))
        self.clock.tick(max(0.0, value), self.engine.playing)
        return False

    def _notify(self, track_id: str | None) -> None:
        for listener in list(self.listeners):
            listener(track_id)
