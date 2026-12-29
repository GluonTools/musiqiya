"""User settings, stored as JSON in the config dir."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import paths
from .devicelog import DeviceLog, default_device_name

# Audio formats offered for downloads. "original" keeps YouTube's own audio
# stream (no conversion); the others are converted with ffmpeg.
AUDIO_FORMATS = {
    "mp3": "MP3 (plays everywhere)",
    "m4a": "M4A / AAC",
    "opus": "Opus (smallest)",
    "flac": "FLAC (lossless container)",
    "original": "Original stream, no conversion",
}


@dataclass
class Settings:
    music_folder: str = field(default_factory=lambda: str(paths.default_music_folder()))
    last_download_folder: str = ""   # empty: use music_folder
    audio_format: str = "mp3"
    extra_folders: list[str] = field(default_factory=list)  # every folder music was downloaded or moved to
    play_in: str = "musiqiya"          # "musiqiya": the built-in player (measures listening); "app": the system's
    country: str = ""                  # ISO code for the CO2 figures; empty: detect it
    kwh_per_gb: float = 0.02           # energy to move 1 GB over the internet (see savings.py)
    device_name: str = ""              # names this device's listening log; empty: the computer's name
    # Newer versions (see updates.py)
    check_updates: bool = True
    updates_checked_at: float = 0.0
    latest_version: str = ""           # the latest release, when last asked
    dismissed_version: str = ""        # do not tell about this one again
    space_limit_gb: float = 0.0        # for the music folders (see space.py); 0: no limit
    # Songs not played in a long time (see rediscover.py)
    suggest_forgotten: bool = True
    suggested_at: float = 0.0
    mix_forgotten: bool = False        # mix them into what is playing
    # Listen: how it was last left
    listen_view: str = "folders"       # "folders" or "tracks"
    track_sort: str = "plays"          # see browse.SORTS
    folder_sort: str = "name"
    sort_reversed: bool = False
    listen_folder: str = ""            # the folder last browsed; empty: the top
    asked_access: bool = False         # the phone's "All files access" page was opened once by itself
    tag_mode: str = "all"              # several tags: songs with all of them, or with "any"

    @property
    def device(self) -> str:
        return self.device_name or default_device_name()

    def device_log(self) -> DeviceLog:
        """Where this device writes its plays for the other devices to read (see devicelog)."""
        return DeviceLog(Path(self.music_folder), self.device)

    @property
    def download_folder(self) -> Path:
        """The folder the next download goes to by default: the last one used."""
        return Path(self.last_download_folder or self.music_folder).expanduser()

    def remember_download_folder(self, folder: Path) -> None:
        folder = Path(folder).expanduser()
        self.last_download_folder = str(folder)
        self.add_folder(folder)

    def add_folder(self, folder: Path) -> None:
        """Scan this folder too (music was downloaded or moved there)."""
        folder = Path(folder).expanduser()
        if str(folder) not in self.extra_folders and folder != Path(self.music_folder).expanduser():
            self.extra_folders.append(str(folder))

    def music_folders(self) -> list[Path]:
        """Every folder Musiqiya scans for music: the main folder and the ones downloaded to."""
        main = Path(self.music_folder).expanduser()
        folders = {main} | {Path(f).expanduser() for f in self.extra_folders}
        result: list[Path] = []
        for folder in sorted(folders, key=lambda p: (len(p.parts), str(p))):  # parents first
            if not any(kept == folder or kept in folder.parents for kept in result):
                result.append(folder)  # subfolders of a kept folder are scanned with it
        return sorted(result, key=lambda p: p != main)  # the main folder first

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or paths.config_dir() / "settings.json"
        try:
            data = json.loads(path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return cls()
        known = {f.name for f in fields(cls)}
        settings = cls(**{k: v for k, v in data.items() if k in known})
        if settings.audio_format not in AUDIO_FORMATS:
            settings.audio_format = "mp3"
        return settings

    def save(self, path: Path | None = None) -> None:
        path = path or paths.config_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2) + "\n")
