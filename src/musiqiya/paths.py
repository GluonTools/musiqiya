"""Where Musiqiya keeps its files."""
import os
import subprocess
from pathlib import Path

APP_ID = "musiqiya"
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".opus", ".ogg", ".oga", ".flac", ".wav", ".webm", ".aac", ".wma"}


def _xdg(var: str, fallback: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / fallback)


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "automatall" / APP_ID


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "automatall" / APP_ID


def cache_dir() -> Path:
    return _xdg("XDG_CACHE_HOME", ".cache") / "automatall" / APP_ID


def user_music_dir() -> Path:
    """The desktop's Music folder (localized, e.g. ~/Musique), else ~/Music."""
    try:
        out = subprocess.run(["xdg-user-dir", "MUSIC"], capture_output=True, text=True, timeout=5).stdout.strip()
        if out and Path(out) != Path.home():
            return Path(out)
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.home() / "Music"


def default_music_folder() -> Path:
    return user_music_dir() / "Musiqiya"
