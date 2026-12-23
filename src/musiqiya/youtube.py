"""Search YouTube and download audio with yt-dlp (the maintained youtube-dl).

Runs on worker threads: nothing here touches GTK or the library database.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import sysconfig
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from . import paths
from .library import Track

log = logging.getLogger(__name__)

SEARCH_MODES = {"any": "Anything", "song": "Song", "artist": "Artist", "album": "Album"}
SEARCH_LIMIT = 20

# youtube.com/watch?v=…, youtu.be/…, music.youtube.com/…, /shorts/…, /playlist?list=…
_LINK = re.compile(r"^(https?://)?([\w-]+\.)?(youtube\.com|youtu\.be|youtube-nocookie\.com)/\S+$", re.IGNORECASE)


def is_link(text: str) -> bool:
    """Whether the search text is a YouTube link rather than words to search for."""
    return bool(_LINK.match(text.strip()))


Progress = Callable[[float | None, str], None]   # (fraction 0..1 or None, status text)


class YouTubeError(RuntimeError):
    pass


def build_query(text: str, mode: str) -> str:
    """YouTube search is plain text: the mode adds words that steer it."""
    text = " ".join(text.split())
    if not text:
        raise YouTubeError("Type what to search for")
    if mode == "song":
        return f"{text} audio"
    if mode == "artist":
        return f"{text} songs"
    if mode == "album":
        return f"{text} full album"
    return text


def thumbnail_url(video_id: str) -> str:
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def track_from_entry(entry: dict) -> Track | None:
    """A search result (yt-dlp flat entry) as a library Track."""
    video_id = entry.get("id")
    if not video_id or entry.get("ie_key") not in (None, "Youtube"):
        return None  # channels, playlists
    return Track(
        id=video_id,
        title=entry.get("title") or video_id,
        artist=entry.get("artist") or entry.get("channel") or entry.get("uploader") or "",
        album=entry.get("album") or "",
        duration=int(entry["duration"]) if entry.get("duration") else None,
        webpage_url=entry.get("url") or entry.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}",
    )


def find_ffmpeg() -> str | None:
    """The system's ffmpeg, else the static build of the `bundled-ffmpeg` extra, if installed."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def find_deno() -> str | None:
    """Deno on PATH, else the one the `deno` package installed next to this Python, or the .deb's."""
    found = shutil.which("deno")
    if found:
        return found
    for folder in (Path(sysconfig.get_path("scripts")), Path(sys.executable or "/").parent,
                   Path(__file__).resolve().parents[2] / "bin"):      # see packaging/build_deb.py
        candidate = folder / "deno"
        if candidate.is_file():
            return str(candidate)
    return None


class _Logger:
    """yt-dlp's messages go to logging instead of the terminal."""

    def debug(self, msg):
        log.debug(msg)

    def info(self, msg):
        log.info(msg)

    def warning(self, msg):
        log.warning(msg)

    def error(self, msg):
        log.error(msg)


class YouTube:
    def __init__(self):
        self.ffmpeg = find_ffmpeg()
        self.deno = find_deno()

    def _options(self, **extra) -> dict:
        options = {"quiet": True, "no_warnings": False, "noprogress": True, "logger": _Logger(),
                   "noplaylist": True}
        if self.deno:
            options["js_runtimes"] = {"deno": {"path": self.deno}}
        if self.ffmpeg:
            options["ffmpeg_location"] = self.ffmpeg
        options.update(extra)
        return options

    def search(self, text: str, mode: str = "any", limit: int = SEARCH_LIMIT) -> list[Track]:
        """Tracks matching `text`; a YouTube link gives its video, or its playlist's videos."""
        import yt_dlp
        if is_link(text):
            return self.resolve(text.strip())
        query = build_query(text, mode)
        try:
            with yt_dlp.YoutubeDL(self._options(extract_flat="in_playlist", skip_download=True)) as ydl:
                info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
        except yt_dlp.utils.DownloadError as e:
            raise YouTubeError(_clean(str(e))) from None
        return [t for t in (track_from_entry(e) for e in info.get("entries") or []) if t]

    def resolve(self, url: str) -> list[Track]:
        import yt_dlp
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        try:
            with yt_dlp.YoutubeDL(self._options(extract_flat="in_playlist", skip_download=True)) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as e:
            raise YouTubeError(_clean(str(e))) from None
        if info.get("_type") == "playlist" or "entries" in info:
            return [t for t in (track_from_entry(e) for e in info.get("entries") or []) if t]
        track = track_from_entry({k: v for k, v in info.items() if k != "url"})  # "url" is the media stream
        if track is None:
            raise YouTubeError("This link is not a YouTube video or playlist")
        track.webpage_url = info.get("webpage_url") or track.webpage_url
        return [track]

    def download(self, track: Track, folder: Path, audio_format: str = "mp3",
                 progress: Progress | None = None) -> Track:
        """Download `track`'s audio into `folder`; returns it with path and metadata filled in."""
        import yt_dlp
        folder = Path(folder).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        report = progress or (lambda fraction, text: None)

        def on_progress(d):
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                report(d["downloaded_bytes"] / total if total else None, "Downloading")
            elif d["status"] == "finished":
                report(1.0, "Processing")

        def on_postprocess(d):
            if d["status"] == "started":
                report(None, {"ExtractAudio": "Converting", "EmbedThumbnail": "Adding cover art",
                              "Metadata": "Adding tags"}.get(d.get("postprocessor"), "Processing"))

        options = self._options(
            format="bestaudio",  # the audio-only stream: never a video
            outtmpl=str(folder / "%(artist,uploader,channel)s - %(track,title)s.%(ext)s"),
            progress_hooks=[on_progress],
            postprocessor_hooks=[on_postprocess],
            postprocessors=self._postprocessors(audio_format),
            writethumbnail=bool(self.ffmpeg),
        )
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(track.webpage_url or track.id, download=True)
        except yt_dlp.utils.DownloadError as e:
            raise YouTubeError(_clean(str(e))) from None

        downloads = info.get("requested_downloads") or []
        filepath = downloads[0].get("filepath") if downloads else None
        if not filepath or not Path(filepath).is_file():
            raise YouTubeError("yt-dlp finished without producing a file")
        artists = info.get("artists") or []
        track.title = info.get("track") or info.get("title") or track.title
        track.artist = info.get("artist") or (artists[0] if artists else "") or info.get("uploader") or track.artist
        track.album = info.get("album") or track.album
        track.duration = int(info["duration"]) if info.get("duration") else track.duration
        track.path = filepath
        return track

    def _postprocessors(self, audio_format: str) -> list[dict]:
        if not self.ffmpeg:
            return []  # no ffmpeg at all: keep YouTube's audio stream as it is
        if audio_format == "original":
            audio_format = "best"  # copy YouTube's audio as it is, into an audio file (.opus, .m4a)
        return [
            {"key": "FFmpegExtractAudio", "preferredcodec": audio_format, "preferredquality": "0"},
            {"key": "FFmpegMetadata", "add_metadata": True},
            {"key": "EmbedThumbnail"},
        ]


def fetch_thumbnail(video_id: str) -> Path | None:
    """The video's thumbnail, from the cache or downloaded into it."""
    target = paths.cache_dir() / "thumbnails" / f"{video_id}.jpg"
    if target.is_file():
        return target
    try:
        request = urllib.request.Request(thumbnail_url(video_id), headers={"User-Agent": "Musiqiya"})
        with urllib.request.urlopen(request, timeout=15) as response:
            data = response.read()
    except OSError as e:
        log.info("thumbnail %s: %s", video_id, e)
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    partial.write_bytes(data)
    partial.replace(target)
    return target


def _clean(message: str) -> str:
    return message.replace("ERROR: ", "").strip()


def describe(video_id: str) -> Track:
    """The video's title and channel, without yt-dlp (which needs a JavaScript runtime for one video)."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    query = urllib.parse.urlencode({"url": url, "format": "json"})
    request = urllib.request.Request(f"https://www.youtube.com/oembed?{query}", headers={"User-Agent": "Musiqiya"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.loads(response.read(1024 * 1024))
    except urllib.error.HTTPError:
        raise YouTubeError("This video does not exist, or is private") from None
    except (OSError, ValueError) as e:
        raise YouTubeError(f"Could not reach YouTube: {e}") from None
    return Track(video_id, str(data.get("title") or video_id), str(data.get("author_name") or ""), webpage_url=url)
