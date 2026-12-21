"""The phone app's player screen, driven with a fake audio player.

Android's player does not always say what it does: these tests make sure the
app still measures what was heard and still moves on to the next track when
the player stays silent. Run with the phone app's environment:

    uv run --project mobile python -m unittest discover -s mobile/tests     (or python3 run_tests.py)
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import flet as ft  # noqa: E402

from musiqiya.library import ON_DEVICE, Library  # noqa: E402
from musiqiya.mobile import view  # noqa: E402
from musiqiya.mobile.phone import Phone  # noqa: E402
from musiqiya.settings import Settings  # noqa: E402


def silent_mp3(path: Path, seconds: int, title: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = bytes([0xFF, 0xFB, 0x90, 0x64]) + bytes(413)  # MPEG-1 Layer III, 128 kbit/s, 44.1 kHz
    path.write_bytes(frame * int(seconds * 44100 / 1152 + 1))
    from mutagen.id3 import ID3, TIT2
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.save(path)
    return path


class FakeAudio:
    """Plays in steps of one second each time the app asks where it is.

    `completed_event` says whether it reports the end of a track (Android's
    player sometimes does not); `reports_position` whether it sends position
    events on its own.
    """

    def __init__(self, completed_event=True, reports_position=True, **handlers):
        self.handlers = handlers
        self.completed_event = completed_event
        self.reports_position = reports_position
        self.src = None
        self.loaded_src = None
        self.position = 0.0
        self.playing = False
        self.lengths: dict[str, float] = {}
        self.played: list[str] = []

    def update(self):
        if self.src != self.loaded_src:
            self.loaded_src, self.position, self.playing = self.src, 0.0, False
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.handlers["on_loaded"](None)))

    async def play(self, position=0):
        self.position, self.playing = 0.0, True
        self.played.append(Path(self.loaded_src).stem)
        await self._state(view.fta.AudioState.PLAYING)

    async def pause(self):
        self.playing = False
        await self._state(view.fta.AudioState.PAUSED)

    async def resume(self):
        self.playing = True
        await self._state(view.fta.AudioState.PLAYING)

    async def seek(self, position):
        self.position = position.in_milliseconds / 1000

    async def get_current_position(self):
        length = self.lengths[Path(self.loaded_src).stem]
        if self.playing:
            self.position = min(self.position + 1.0, length)
            if self.reports_position:
                await self.handlers["on_position_change"](
                    mock.Mock(position=int(self.position * 1000)))
            if self.position >= length:
                self.playing = False
                if self.completed_event:
                    asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(
                        self._state(view.fta.AudioState.COMPLETED)))
        return ft.Duration(milliseconds=int(self.position * 1000))

    async def _state(self, state):
        await self.handlers["on_state_change"](mock.Mock(state=state))


class TestPlayerScreen(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "config"),
                                               "XDG_DATA_HOME": str(self.tmp / "data"),
                                               "XDG_CACHE_HOME": str(self.tmp / "cache")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.music = self.tmp / "Music" / "Musiqiya"
        for name, seconds in (("1 First", 6), ("2 Second", 5), ("3 Third", 4)):
            silent_mp3(self.music / "Album" / f"{name}.mp3", seconds, name[2:])
        for name in ("update", "before_update"):        # no Flet client: drawing does nothing
            patcher = mock.patch.object(ft.BaseControl, name, lambda self, *a, **k: None, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (("POLL_S", 0.01), ("LOAD_WAIT_S", 0.5)):
            patcher = mock.patch.object(view, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def make_app(self, **fake):
        phone = Phone(Settings(music_folder=str(self.music), device_name="phone"),
                      Library(self.tmp / "phone.sqlite3"))
        self.addCleanup(phone.library.close)
        with mock.patch.object(view.fta, "Audio", lambda **handlers: FakeAudio(**fake, **handlers)):
            app = view.PhoneApp(mock.MagicMock(), phone)
        app.audio.lengths = {"1 First": 6.0, "2 Second": 5.0, "3 Third": 4.0}
        phone.rescan()
        phone.listen()                                  # what the Listen screen shows
        app.watcher = asyncio.create_task(app._watch())
        self.addCleanup(app.watcher.cancel)
        return app, phone

    async def wait_for(self, condition, seconds=5.0):
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while not condition():
            if loop.time() > end:
                self.fail("timed out")
            await asyncio.sleep(0.01)

    async def play_folder(self, app, phone):
        folder = self.music / "Album"
        await app._load(phone.start_many(phone.below(folder)))

    async def check_whole_folder_plays(self, **fake):
        app, phone = await self.make_app(**fake)
        await self.play_folder(app, phone)
        await self.wait_for(lambda: phone.current is None and not app.starting)
        self.assertEqual(app.audio.played, ["1 First", "2 Second", "3 Third"])
        self.assertEqual(round(phone.library.listen_totals()["measured"]), 15)
        self.assertEqual(sorted(t.plays for t in phone.tracks(ON_DEVICE)), [1, 1, 1])
        return app, phone

    async def test_a_folder_plays_to_its_end(self):
        await self.check_whole_folder_plays()

    async def test_a_folder_plays_on_when_the_player_never_says_a_track_ended(self):
        app, phone = await self.check_whole_folder_plays(completed_event=False, reports_position=False)
        self.assertIn("the track ended (seen by asking the player)", "\n".join(phone.trace_lines))

    async def test_stopping_midway_counts_what_was_heard(self):
        app, phone = await self.make_app(reports_position=False)
        await self.play_folder(app, phone)
        await self.wait_for(lambda: app.audio.position >= 3)
        await app._toggle()                                      # pause
        await asyncio.sleep(0.05)
        self.assertEqual(round(phone.stats().seconds), 3)        # shown already
        self.assertTrue(phone.pending_path.exists())             # kept if Android closes the app
        await app._stop()
        self.assertEqual(round(phone.library.listen_totals()["measured"]), 3)
        self.assertFalse(phone.pending_path.exists())


if __name__ == "__main__":
    unittest.main()
