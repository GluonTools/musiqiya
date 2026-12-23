"""What is playing, on Android's lock screen and notifications, and the buttons there and on headphones.

It plays nothing itself: the app tells it what its player does (`show`), and
hears what the user pressed (`on_action`). While shown, a foreground service
keeps Android from stopping the music with the screen off.
"""
from dataclasses import dataclass
from typing import Optional

import flet as ft

__all__ = ["MediaActionEvent", "MediaControls"]


@dataclass
class MediaActionEvent(ft.Event["MediaControls"]):
    action: str
    """"play", "pause", "next", "previous", "stop" or "seek"."""

    position: int = 0
    """For "seek": where to, in milliseconds."""


@ft.control("MediaControls")
class MediaControls(ft.Service):
    on_action: Optional[ft.EventHandler[MediaActionEvent]] = None

    async def show(self, title: str, artist: str, duration: int, position: int, playing: bool) -> None:
        """Times in milliseconds. Call it when any of these changes; Android moves the position by itself."""
        await self._invoke_method("show", {"title": title, "artist": artist, "duration": duration,
                                           "position": position, "playing": playing})

    async def hide(self) -> None:
        await self._invoke_method("hide")
