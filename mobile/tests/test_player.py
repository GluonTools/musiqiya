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
            app = view.PhoneApp(mock.MagicMock(height=800), phone)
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

    async def test_the_lock_screen_and_headphones(self):
        class FakeControls:
            shown = []

            async def show(self, **what):
                self.shown.append(what)

            async def hide(self):
                self.shown.append(None)
        app, phone = await self.make_app()
        app.controls = controls = FakeControls()
        press = lambda action, position=0: app._on_media_action(  # noqa: E731
            mock.Mock(action=action, position=position))
        await press("play")                                      # nothing loaded: nothing happens
        await self.play_folder(app, phone)
        self.assertEqual((controls.shown[-1]["title"], controls.shown[-1]["playing"]), ("First", True))
        await press("pause")
        self.assertEqual((app.audio.playing, controls.shown[-1]["playing"]), (False, False))
        await press("pause")                                     # twice is not a toggle
        self.assertFalse(app.audio.playing)
        await press("play")
        self.assertTrue(app.audio.playing)
        await press("seek", 3000)
        self.assertGreaterEqual(app.audio.position, 3)
        await press("next")
        self.assertEqual(controls.shown[-1]["title"], "Second")
        await press("stop")
        self.assertEqual((phone.current, controls.shown[-1]), (None, None))

    async def test_music_plays_when_the_lock_screen_does_not_work(self):
        app, phone = await self.make_app()
        app.controls = mock.Mock()
        app.controls.show = mock.AsyncMock(side_effect=RuntimeError("no such control"))
        app.controls.hide = mock.AsyncMock(side_effect=RuntimeError("no such control"))
        await self.play_folder(app, phone)
        await self.wait_for(lambda: phone.current is None and not app.starting)
        self.assertEqual(app.audio.played, ["1 First", "2 Second", "3 Third"])
        self.assertIn("lock screen failed", "\n".join(phone.trace_lines))

    async def test_editing_a_song(self):
        app, phone = await self.make_app()
        track = next(t for t in phone.tracks(ON_DEVICE) if t.title == "First")
        await app._edit_track(track)
        sheet = app.page.show_dialog.call_args.args[0]
        controls = sheet.content.content.controls
        await controls[2].controls[3].on_click(None)             # the fourth star
        self.assertEqual(phone.library.get(track.id).rating, 4)
        tags = controls[3]
        tags.value = "calm; night"
        await tags.on_blur(None)
        self.assertEqual(phone.library.get(track.id).tags, "calm; night")
        with mock.patch.object(phone, "set_tags") as again:
            await tags.on_submit(None)                           # unchanged: the file is left alone
        again.assert_not_called()
        phone.create_playlist("Evening")
        await app._edit_track(track)
        controls = app.page.show_dialog.call_args.args[0].content.content.controls
        box = next(c for c in controls if isinstance(c, ft.Checkbox))
        await box.on_change(mock.Mock(control=mock.Mock(value=True)))
        phone.set_view("playlists")
        await app._refresh_list()
        self.assertEqual(app.list.controls[0].subtitle.value, "1 song")

    async def test_back_goes_up_a_folder_and_never_leaves_an_empty_screen(self):
        app, phone = await self.make_app()
        app.main_view.confirm_pop = mock.AsyncMock()
        await app._refresh_list()
        self.assertTrue(app.main_view.can_pop)                   # at the top, Back leaves the app
        await app._open_folder(self.music / "Album")
        self.assertEqual((app.main_view.can_pop, app.appbar.leading), (False, app.back_button))
        await app._on_back()
        app.main_view.confirm_pop.assert_awaited_once_with(False)
        self.assertEqual(phone.folder, self.music)
        self.assertEqual((app.main_view.can_pop, app.appbar.leading), (True, None))
        app.page.views.insert.assert_not_called()                # one screen only

    async def test_holding_what_is_playing_opens_its_stars_and_tags(self):
        app, phone = await self.make_app()
        await app._edit_current()
        app.page.show_dialog.assert_not_called()                 # nothing playing
        await self.play_folder(app, phone)
        await app._edit_current()
        self.assertEqual(app.page.show_dialog.call_args.args[0].content.content.controls[0].value, "First")

    async def test_deleting_what_is_playing_goes_on_with_the_next(self):
        app, phone = await self.make_app()
        await self.play_folder(app, phone)
        first = Path(phone.current.path)
        app._confirm_delete(first, "First")
        await app.page.show_dialog.call_args.args[0].actions[1].on_click(None)
        self.assertFalse(first.exists())
        self.assertEqual((phone.current.title, app.audio.played[-1]), ("Second", "2 Second"))

    async def test_changes_made_during_a_scan_are_not_lost(self):
        app, phone = await self.make_app()
        track = next(t for t in phone.tracks(ON_DEVICE) if t.title == "First")
        real, looks = phone.look, []

        def look(*args):                                         # on the other thread
            looks.append(1)
            found = real(*args)
            if len(looks) == 1:
                asyncio.run_coroutine_threadsafe(moved(), loop).result(5)
            return found

        async def moved():
            phone.move(Path(track.path), self.music)
        loop = asyncio.get_running_loop()
        with mock.patch.object(phone, "look", look):
            await app._rescan()
        self.assertEqual(len(looks), 2)
        self.assertEqual({Path(t.path).parent.name for t in phone.tracks(ON_DEVICE) if t.title == "First"}, {"Musiqiya"})

    async def test_long_lists_are_drawn_in_parts(self):
        app, phone = await self.make_app()
        phone.set_view("tracks")
        with mock.patch.object(view, "ROWS", 2):
            app.rows = 2
            app.rows_for = None
            await app._refresh_list()
            self.assertEqual(len(app.list.controls), 3)
            await app.list.controls[-1].on_click(None)
            self.assertEqual(len(app.list.controls), 3)          # all three songs, no button
            self.assertIsInstance(app.list.controls[-1], ft.ListTile)

    async def test_asking_the_computer_for_a_song(self):
        from musiqiya.library import Track
        app, phone = await self.make_app()
        found = Track("aaaaaaaaaaa", "Wanted", "Band", duration=200)
        with mock.patch.object(view.youtube, "YouTube") as youtube:
            youtube.return_value.search.return_value = [found]
            app.find_field.value = "wanted"
            await app._find()
        await app.find_list.controls[0].on_click(None)
        self.assertEqual([t.id for t in phone.wanted.tracks()], ["aaaaaaaaaaa"])
        self.assertIn("asked for", app.find_list.controls[0].subtitle.value)
        app.find_field.value = ""
        await app._find()                                        # no search: what was asked for
        await app.find_list.controls[0].on_click(None)           # and take it back
        self.assertEqual(phone.wanted.tracks(), [])
        with mock.patch.object(view.youtube, "describe", side_effect=view.youtube.YouTubeError("offline")):
            app.find_field.value = "https://youtu.be/aaaaaaaaaaa"
            await app._find()
        self.assertIn("offline", app.find_note.value)


if __name__ == "__main__":
    unittest.main()
