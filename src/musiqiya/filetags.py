"""Stars, tags and the YouTube address, kept inside the audio files themselves.

Keeping them in the file means they travel with it: to another folder, to
another machine (Sync Master), and to other music players.

- Stars (0-5): FMPS_RATING (0.0-1.0), read by Strawberry, Clementine, Amarok,
  Quod Libet…; in MP3s also a POPM frame, read by Windows and most players.
- Tags: the Grouping field, as "tag1; tag2".
- YouTube address: written by yt-dlp on download (purl / comment); it lets
  Musiqiya recognise a file after it was moved or synced.

MP3, M4A/AAC, Opus, Ogg and FLAC files are supported; other formats (WebM,
WAV…) keep stars and tags only in Musiqiya's library.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

TAG_SEPARATOR = "; "
_VIDEO_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:\S*&)?v=|shorts/)|youtu\.be/)([\w-]{11})")
# Windows Media Player's POPM scale, the one most players read
_POPM_EMAIL = "Windows Media Player 9 Series"
_POPM_VALUES = {0: 0, 1: 1, 2: 64, 3: 128, 4: 196, 5: 255}
_MP4_RATING = "----:com.apple.iTunes:FMPS_Rating"


class UnsupportedFile(Exception):
    """The file's format cannot hold stars or tags."""


@dataclass
class FileInfo:
    video_id: str | None = None
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: int | None = None
    rating: int = 0
    tags: list[str] = field(default_factory=list)
    holds_tags: bool = False   # the format can store stars and tags (so what it says counts, even "none")


def video_id_in(text: str) -> str | None:
    match = _VIDEO_ID.search(text or "")
    return match.group(1) if match else None


def split_tags(text: str) -> list[str]:
    seen, result = set(), []
    for tag in re.split(r"[;,]", text or ""):
        tag = " ".join(tag.split())
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            result.append(tag)
    return result


def join_tags(tags: list[str]) -> str:
    return TAG_SEPARATOR.join(split_tags(TAG_SEPARATOR.join(tags)))


def _stars_from_fraction(value: str) -> int:
    try:
        return max(0, min(5, round(float(value) * 5)))
    except ValueError:
        return 0


def _stars_from_popm(rating: int) -> int:
    if rating <= 0:
        return 0
    return min(range(1, 6), key=lambda stars: abs(_POPM_VALUES[stars] - rating))


def _open(path: Path):
    import mutagen
    try:
        audio = mutagen.File(path)
    except mutagen.MutagenError:
        return None
    return audio


def _kind(audio) -> str:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4
    if audio is None:
        return ""
    if isinstance(audio.tags, ID3) or audio.__class__.__name__ in ("MP3", "AIFF", "WAVE") and audio.tags is None:
        return "id3"
    if isinstance(audio, MP4):
        return "mp4"
    if audio.__class__.__name__ in ("OggOpus", "OggVorbis", "FLAC", "OggFLAC", "OggSpeex"):
        return "vorbis"
    return ""


def read(path: Path) -> FileInfo:
    """What the file says about itself; empty when it cannot be read."""
    audio = _open(path)
    info = FileInfo()
    if audio is None:
        return info
    if getattr(audio, "info", None) and getattr(audio.info, "length", None):
        info.duration = int(audio.info.length)
    tags, kind = audio.tags, _kind(audio)
    info.holds_tags = bool(kind)
    if not tags:
        return info
    if kind == "id3":
        text = lambda key: str(tags[key].text[0]) if key in tags and tags[key].text else ""  # noqa: E731
        info.title, info.artist, info.album = text("TIT2"), text("TPE1"), text("TALB")
        info.tags = split_tags(text("TIT1"))
        fmps = [f.text[0] for f in tags.getall("TXXX") if f.desc.lower() == "fmps_rating" and f.text]
        popm = tags.getall("POPM")
        if fmps:
            info.rating = _stars_from_fraction(fmps[0])
        elif popm:
            info.rating = _stars_from_popm(popm[0].rating)
        urls = [str(t) for f in tags.getall("TXXX") if f.desc.lower() in ("purl", "comment") for t in f.text]
        urls += [str(t) for f in tags.getall("COMM") for t in f.text]
    elif kind == "mp4":
        first = lambda key: str(tags[key][0]) if key in tags and tags[key] else ""  # noqa: E731
        info.title, info.artist, info.album = first("\xa9nam"), first("\xa9ART"), first("\xa9alb")
        info.tags = split_tags(first("\xa9grp"))
        if _MP4_RATING in tags and tags[_MP4_RATING]:
            info.rating = _stars_from_fraction(bytes(tags[_MP4_RATING][0]).decode(errors="ignore"))
        urls = [first("\xa9cmt"), first("----:com.apple.iTunes:purl"), first("desc")]
    else:  # Vorbis comments (Opus, Ogg, FLAC) and anything with a dict-like tag
        try:
            get = lambda key: str(tags.get(key, [""])[0]) if tags.get(key) else ""  # noqa: E731
            info.title, info.artist, info.album = get("title"), get("artist"), get("album")
            info.tags = split_tags(get("grouping"))
            if get("fmps_rating"):
                info.rating = _stars_from_fraction(get("fmps_rating"))
            elif get("rating"):  # 0-100 in some players, 0-5 in others
                value = float(get("rating") or 0)
                info.rating = max(0, min(5, round(value / 20 if value > 5 else value)))
            urls = [get("purl"), get("comment"), get("description")]
        except (TypeError, ValueError, AttributeError):
            urls = []
    for url in urls:
        info.video_id = video_id_in(url)
        if info.video_id:
            break
    return info


def write(path: Path, rating: int | None = None, tags: list[str] | None = None) -> None:
    """Store stars and/or tags in the file. Raises UnsupportedFile for formats that cannot hold them."""
    audio = _open(path)
    kind = _kind(audio)
    if not kind:
        raise UnsupportedFile(f"{Path(path).suffix or 'This'} files cannot hold stars or tags")
    if audio.tags is None:
        audio.add_tags()
    t = audio.tags
    if kind == "id3":
        from mutagen.id3 import POPM, TIT1, TXXX
        if rating is not None:
            t.delall("TXXX:FMPS_Rating")
            t.delall("POPM")
            if rating:
                t.add(TXXX(encoding=3, desc="FMPS_Rating", text=[f"{rating / 5:g}"]))
                t.add(POPM(email=_POPM_EMAIL, rating=_POPM_VALUES[rating], count=0))
        if tags is not None:
            t.delall("TIT1")
            if tags:
                t.add(TIT1(encoding=3, text=[join_tags(tags)]))
    elif kind == "mp4":
        from mutagen.mp4 import MP4FreeForm
        if rating is not None:
            t.pop(_MP4_RATING, None)
            if rating:
                t[_MP4_RATING] = [MP4FreeForm(f"{rating / 5:g}".encode())]
        if tags is not None:
            t.pop("\xa9grp", None)
            if tags:
                t["\xa9grp"] = [join_tags(tags)]
    else:
        if rating is not None:
            if "fmps_rating" in t:  # Vorbis keys ignore case
                del t["fmps_rating"]
            if rating:
                t["FMPS_RATING"] = [f"{rating / 5:g}"]
        if tags is not None:
            if "grouping" in t:
                del t["grouping"]
            if tags:
                t["GROUPING"] = [join_tags(tags)]
    audio.save()
