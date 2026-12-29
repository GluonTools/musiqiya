"""Musiqiya tests.

The unit tests run anywhere and never touch the network. The GUI tests drive
the real window with a fake YouTube, so they only run when `run_tests.py`
provides a headless display (gui tier).
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import json
import sqlite3

from musiqiya import browse, carbon, devicelog, filetags, listening, playlists, rediscover, savings, space, updates
from musiqiya.library import ALL, ON_DEVICE, ONLINE, Library, Track, format_duration, format_size, storage_report
from musiqiya.settings import Settings
from musiqiya.wanted import WantedList
from musiqiya.youtube import YouTubeError, build_query, is_link, track_from_entry

GUI = "gui" in (os.environ.get("AUTOMATALL_TEST_TIERS") or "").split(",")


class SandboxTestCase(unittest.TestCase):
    """Private XDG dirs and a private music folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.tmp / "config"),
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        # never the network: the tests that need an answer give one
        network = mock.patch.object(updates, "_fetch", side_effect=OSError("offline"))
        self.fetch = network.start()
        self.addCleanup(network.stop)
        self.music = self.tmp / "Music" / "Musiqiya"
        self.music.mkdir(parents=True)

    def write(self, path: Path, size: int = 100) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path


def silent_mp3(path: Path, seconds: int = 200, video_id: str | None = None, title: str = "") -> Path:
    """A real (silent) MP3, tagged like a yt-dlp download when `video_id` is given."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = bytes([0xFF, 0xFB, 0x90, 0x64]) + bytes(413)  # MPEG-1 Layer III, 128 kbit/s, 44.1 kHz
    path.write_bytes(frame * int(seconds * 44100 / 1152 + 1))
    from mutagen.id3 import ID3, TIT2, TXXX
    tags = ID3()
    if video_id:
        tags.add(TXXX(encoding=3, desc="purl", text=[f"https://www.youtube.com/watch?v={video_id}"]))
    if title:
        tags.add(TIT2(encoding=3, text=[title]))
    tags.save(path)
    return path


def online(video_id: str, title: str = "Song", artist: str = "Band") -> Track:
    return Track(id=video_id, title=title, artist=artist, duration=200,
                 webpage_url=f"https://www.youtube.com/watch?v={video_id}")


class TestSettings(SandboxTestCase):
    def test_defaults_and_round_trip(self):
        settings = Settings.load()
        self.assertEqual(settings.audio_format, "mp3")
        self.assertTrue(settings.music_folder.endswith(os.path.join("Music", "Musiqiya")))
        settings.music_folder = str(self.music)
        settings.save()
        self.assertEqual(Settings.load().music_folder, str(self.music))

    def test_last_download_folder_is_the_default(self):
        settings = Settings(music_folder=str(self.music))
        self.assertEqual(settings.download_folder, self.music)
        other = self.tmp / "Elsewhere"
        settings.remember_download_folder(other)
        self.assertEqual(settings.download_folder, other)
        self.assertEqual(settings.music_folders(), [self.music, other])

    def test_subfolders_are_scanned_with_their_parent(self):
        settings = Settings(music_folder=str(self.music))
        settings.remember_download_folder(self.music / "Jazz")
        self.assertEqual(settings.music_folders(), [self.music])

    def test_broken_or_unknown_settings_fall_back(self):
        path = self.tmp / "config" / "automatall" / "musiqiya" / "settings.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json")
        self.assertEqual(Settings.load().audio_format, "mp3")
        path.write_text('{"audio_format": "wav", "future_option": 1}')
        self.assertEqual(Settings.load().audio_format, "mp3")


class TestUpdates(SandboxTestCase):
    def test_versions(self):
        self.assertTrue(updates.is_newer("0.10.0", "0.9.1") and updates.is_newer("v1.0.0", "0.9.1"))
        for found in ("0.9.1", "0.9.0", "1.0.0-rc1", "", None, 3, "1.0.0; rm"):
            self.assertFalse(updates.is_newer(found, "0.9.1"), found)

    def test_only_a_version_is_taken_from_the_answer(self):
        self.fetch.side_effect = [b'{"tag_name": "v0.3.0"}', b'{"tag_name": "<b>now</b>"}', b"{}", b"[]", b"not json"]
        self.assertEqual(updates.latest_version(), "0.3.0")
        for _ in range(4):
            self.assertRaises(ValueError, updates.latest_version)

    def test_once_a_day(self):
        day = 24 * 3600
        with mock.patch.dict(os.environ):
            os.environ.pop(updates.OFF, None)
            self.assertEqual([updates.is_due(at, 10 * day) for at in (0, "x", 8 * day, 9.5 * day, 11 * day)],
                             [True, True, True, False, True])
            os.environ[updates.OFF] = "1"
            self.assertFalse(updates.is_due(0, 10 * day))

    def test_with_the_apt_repository_the_system_updates_it(self):
        self.assertEqual(updates.APT_SOURCE.name, "musiqiya.sources")       # what the README sets up
        for exists in (True, False):
            source = self.tmp / "musiqiya.sources"
            source.touch() if exists else source.unlink()
            with mock.patch.object(updates, "APT_SOURCE", source):
                self.assertEqual(updates.from_apt(), exists)

    def test_the_version_is_the_same_everywhere(self):
        """The app compares __version__ with the release's tag, which is checked against pyproject.toml."""
        import re

        from musiqiya import __version__
        root = Path(__file__).resolve().parents[1]
        for project in (root / "pyproject.toml", root / "mobile" / "pyproject.toml"):
            found = re.search(r'^version = "(.+)"', project.read_text(), re.M)
            self.assertEqual(found.group(1), __version__, project)


class TestLibrary(SandboxTestCase):
    def setUp(self):
        super().setUp()
        self.library = Library()
        self.addCleanup(self.library.close)

    def test_filters(self):
        self.library.save_for_later(online("aaa", "Later"))
        self.library.mark_downloaded(online("bbb", "Here"), self.write(self.music / "Here.mp3"))
        self.assertEqual([t.title for t in self.library.tracks(ON_DEVICE)], ["Here"])
        self.assertEqual([t.title for t in self.library.tracks(ONLINE)], ["Later"])
        self.assertEqual(len(self.library.tracks(ALL)), 2)
        self.assertEqual([t.title for t in self.library.tracks(ALL, "lat")], ["Later"])

    def test_plays_order_the_list(self):
        for name in ("One", "Two"):
            self.library.mark_downloaded(online(name.lower(), name), self.write(self.music / f"{name}.mp3"))
        self.library.record_play("two")
        self.library.record_play("two")
        tracks = self.library.tracks(ON_DEVICE)
        self.assertEqual([t.title for t in tracks], ["Two", "One"])
        self.assertEqual(tracks[0].plays, 2)

    def test_scan_finds_files_and_notices_deletions(self):
        loose = self.write(self.music / "Album" / "Loose.flac")
        self.write(self.music / "notes.txt")
        downloaded = self.library.mark_downloaded(online("ccc", "Got"), self.write(self.music / "Got.mp3"))
        self.library.scan([self.music])
        self.assertEqual({t.title for t in self.library.tracks(ON_DEVICE)}, {"Loose", "Got"})

        loose.unlink()
        Path(downloaded.path).unlink()
        self.library.scan([self.music])
        self.assertEqual(self.library.tracks(ON_DEVICE), [])
        # the download stays known, as something to download again; the loose file is forgotten
        self.assertEqual([t.title for t in self.library.tracks(ONLINE)], ["Got"])

    def test_downloading_a_scanned_file_replaces_it(self):
        path = self.write(self.music / "Band - Song.mp3")
        self.library.scan([self.music])
        self.library.mark_downloaded(online("ddd"), path)
        self.assertEqual([t.id for t in self.library.tracks(ALL)], ["ddd"])

    def test_plays_survive_downloading_again(self):
        track = self.library.mark_downloaded(online("eee"), self.write(self.music / "a.mp3"))
        self.library.record_play(track.id)
        self.library.mark_downloaded(online("eee"), self.write(self.music / "b.mp3"))
        self.assertEqual(self.library.get("eee").plays, 1)


class TestStorage(SandboxTestCase):
    def test_report_by_file_and_folder_most_listened_first(self):
        library = Library()
        self.addCleanup(library.close)
        big = library.mark_downloaded(online("big", "Big"), self.write(self.music / "Rock" / "Big.mp3", 5000))
        small = library.mark_downloaded(online("small", "Small"), self.write(self.music / "Jazz" / "Small.mp3", 10))
        self.write(self.music / "Jazz" / "Other.ogg", 20)
        library.record_play(small.id)

        report = storage_report([self.music], library.listened())
        self.assertEqual(report.total_size, 5030)
        self.assertEqual(report.total_files, 3)
        self.assertEqual([f.title for f in report.files], ["Small", "Big", "Other"])
        self.assertEqual([f.path.name for f in report.folders], ["Jazz", "Rock"])
        self.assertEqual(report.folders[0].files, 2)
        self.assertEqual(report.folders[0].plays, 1)
        self.assertEqual(Path(big.path).parent, report.folders[1].path)

    def test_formatting(self):
        self.assertEqual(format_size(512), "512 B")
        self.assertIn("MB", format_size(5 * 1024 * 1024))
        self.assertEqual(format_duration(185), "3:05")
        self.assertEqual(format_duration(3725), "1:02:05")
        self.assertEqual(format_duration(None), "")


class TestYouTubeHelpers(unittest.TestCase):
    def test_search_modes_steer_the_query(self):
        self.assertEqual(build_query("  daft   punk ", "any"), "daft punk")
        self.assertEqual(build_query("Around the World", "song"), "Around the World audio")
        self.assertEqual(build_query("Daft Punk", "artist"), "Daft Punk songs")
        self.assertEqual(build_query("Discovery", "album"), "Discovery full album")
        with self.assertRaises(YouTubeError):
            build_query("   ", "any")

    def test_links_are_recognised(self):
        for link in ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "youtu.be/jNQXAC9IVRw?t=3",
                     "  https://music.youtube.com/watch?v=abc&list=xyz ", "https://youtube.com/shorts/abc",
                     "http://m.youtube.com/playlist?list=PL123"):
            self.assertTrue(is_link(link), link)
        for words in ("daft punk", "youtube.com", "https://vimeo.com/123", "watch?v=abc", "youtu.be/a b"):
            self.assertFalse(is_link(words), words)

    def test_search_entries_become_tracks(self):
        track = track_from_entry({"id": "abc", "title": "T", "channel": "C", "duration": 61.0,
                                  "url": "https://www.youtube.com/watch?v=abc", "ie_key": "Youtube"})
        self.assertEqual((track.id, track.title, track.artist, track.duration), ("abc", "T", "C", 61))
        self.assertFalse(track.on_device)
        self.assertIsNone(track_from_entry({"id": "UCx", "ie_key": "YoutubeTab"}))


class TestFileTags(SandboxTestCase):
    def test_stars_tags_and_address_round_trip(self):
        path = silent_mp3(self.music / "a.mp3", video_id="abcdefghijk")
        info = filetags.read(path)
        self.assertEqual((info.video_id, info.duration, info.rating, info.tags), ("abcdefghijk", 199, 0, []))
        filetags.write(path, rating=4, tags=["Chill", "focus", "chill"])
        info = filetags.read(path)
        self.assertEqual((info.rating, info.tags), (4, ["Chill", "focus"]))
        from mutagen.id3 import ID3
        self.assertEqual(ID3(path).getall("POPM")[0].rating, 196)  # what Windows and most players read
        filetags.write(path, rating=0, tags=[])
        self.assertEqual((filetags.read(path).rating, filetags.read(path).tags), (0, []))

    def test_formats_without_tags_are_refused(self):
        path = self.write(self.music / "a.webm")
        self.assertFalse(filetags.read(path).holds_tags)
        with self.assertRaises(filetags.UnsupportedFile):
            filetags.write(path, rating=3)

    def test_video_ids_in_addresses(self):
        for text in ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "https://youtu.be/jNQXAC9IVRw?t=1",
                     "https://music.youtube.com/watch?list=x&v=jNQXAC9IVRw"):
            self.assertEqual(filetags.video_id_in(text), "jNQXAC9IVRw", text)
        self.assertIsNone(filetags.video_id_in("https://example.com"))


class TestMoves(SandboxTestCase):
    def setUp(self):
        super().setUp()
        self.library = Library()
        self.addCleanup(self.library.close)

    def test_a_download_moved_elsewhere_keeps_its_history(self):
        old = silent_mp3(self.music / "Song.mp3", video_id="abcdefghijk")
        self.library.mark_downloaded(online("abcdefghijk"), old)
        self.library.record_play("abcdefghijk")
        filetags.write(old, rating=5)
        new = self.music / "Sorted" / "Renamed.mp3"
        new.parent.mkdir()
        old.rename(new)  # as a file manager would
        moves = self.library.scan([self.music])
        self.assertEqual(moves, {old: new})
        track = self.library.get("abcdefghijk")
        self.assertEqual((track.path, track.plays, track.rating), (str(new), 1, 5))
        self.assertEqual(len(self.library.tracks(ALL)), 1)

    def test_a_local_file_moved_is_found_by_name(self):
        old = self.write(self.music / "mine.ogg")
        self.library.scan([self.music])
        self.library.record_play(f"file:{old}")
        new = self.music / "Elsewhere" / "mine.ogg"
        new.parent.mkdir()
        old.rename(new)
        self.assertEqual(self.library.scan([self.music]), {old: new})
        track = self.library.get(f"file:{new}")
        self.assertEqual(track.plays, 1)
        self.assertEqual(len(self.library.play_history()), 1)
        self.assertEqual(self.library.play_history()[0][0], f"file:{new}")

    def test_a_file_synced_from_another_machine_is_recognised(self):
        self.library.save_for_later(online("abcdefghijk", "Wanted"))
        silent_mp3(self.music / "Wanted.mp3", video_id="abcdefghijk")
        silent_mp3(self.music / "Other.mp3", video_id="zyxwvutsrqp", title="Other")
        self.library.scan([self.music])
        self.assertTrue(self.library.get("abcdefghijk").on_device)
        self.assertEqual(self.library.get("zyxwvutsrqp").title, "Other")

    def test_stars_set_in_another_player_are_picked_up(self):
        path = silent_mp3(self.music / "a.mp3")
        self.library.scan([self.music])
        filetags.write(path, rating=2, tags=["road"])
        os.utime(path, (1, 1))  # another mtime, as an edit would give
        self.library.scan([self.music])
        track = self.library.get(f"file:{path}")
        self.assertEqual((track.rating, track.tags), (2, "road"))

    def test_move_inside_the_app(self):
        path = silent_mp3(self.music / "a.mp3", video_id="abcdefghijk")
        self.library.mark_downloaded(online("abcdefghijk"), path)
        old, new = self.library.move("abcdefghijk", self.tmp / "Other")
        self.assertEqual((old, new), (path, self.tmp / "Other" / "a.mp3"))
        self.assertTrue(new.is_file())
        self.assertEqual(self.library.get("abcdefghijk").path, str(new))
        with self.assertRaises(FileExistsError):
            silent_mp3(self.music / "a.mp3")
            self.library.scan([self.music])
            self.library.move(f"file:{self.music / 'a.mp3'}", self.tmp / "Other")



class TestDevices(SandboxTestCase):
    """Two devices whose music folders are kept in step by some sync tool."""

    def setUp(self):
        super().setUp()
        self.phone_music = self.tmp / "phone" / "Music"
        self.phone_music.mkdir(parents=True)
        self.laptop = Library(self.tmp / "laptop.sqlite3")
        self.phone = Library(self.tmp / "phone.sqlite3")
        self.addCleanup(self.laptop.close)
        self.addCleanup(self.phone.close)
        self.laptop.attach_log(devicelog.DeviceLog(self.music, "laptop"))
        self.phone.attach_log(devicelog.DeviceLog(self.phone_music, "phone"))

    def sync(self, audio: bool = True) -> None:
        """What Syncthing would do: the newer copy of every file goes both ways."""
        import shutil
        for a, b in ((self.music, self.phone_music), (self.phone_music, self.music)):
            for path in a.rglob("*"):
                if path.is_file() and (audio or devicelog.FOLDER in path.parts):
                    target = b / path.relative_to(a)
                    if not target.exists() or target.stat().st_mtime < path.stat().st_mtime:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, target)

    def test_plays_on_every_device_add_up(self):
        song = silent_mp3(self.music / "Band" / "Song.mp3", video_id="abcdefghijk", title="Song")
        self.laptop.mark_downloaded(online("abcdefghijk"), song)
        self.laptop.record_listen("abcdefghijk", 150, counted=True)

        self.sync(audio=False)                      # the log arrives before the music
        self.assertTrue(self.phone.import_logs())
        track = self.phone.get("abcdefghijk")
        self.assertEqual((track.title, track.plays, track.on_device), ("Song", 1, False))
        self.assertFalse(self.phone.import_logs())  # unchanged: not read again

        self.sync()
        self.phone.scan([self.phone_music])
        track = self.phone.get("abcdefghijk")
        self.assertTrue(track.on_device)
        self.assertEqual(track.plays, 1)
        self.phone.record_listen("abcdefghijk", 30, counted=False)   # skipped after 30 s
        self.phone.record_listen("abcdefghijk", 200, counted=True)

        self.sync()
        self.laptop.import_logs()
        self.assertEqual(self.laptop.get("abcdefghijk").plays, 2)
        self.assertEqual(self.laptop.device_totals(), [(None, 150, 1), ("phone", 230, 1)])
        self.assertEqual(self.laptop.listen_totals()["measured"], 380)
        downloaded = song.stat().st_size
        self.assertEqual(self.laptop.downloaded_bytes(), downloaded)
        self.phone.import_logs()
        self.assertEqual(self.phone.downloaded_bytes(), downloaded)  # the laptop's download, not twice
        self.assertEqual(self.phone.get("abcdefghijk").plays, 2)

        self.laptop.record_play("abcdefghijk")      # opened in another app: estimated, still shared
        self.sync()
        self.phone.import_logs()
        self.assertEqual(self.phone.get("abcdefghijk").plays, 3)
        self.assertEqual(len(self.phone.play_history()), 4)

    def test_local_music_is_matched_by_its_place_in_the_folder(self):
        mine = self.write(self.music / "Mine" / "track.ogg")
        self.laptop.scan([self.music])
        self.laptop.record_play(f"file:{mine}")
        self.sync()
        self.phone.scan([self.phone_music])
        self.phone.import_logs()
        self.assertEqual(self.phone.get(f"file:{self.phone_music / 'Mine' / 'track.ogg'}").plays, 1)

    def test_history_from_before_sharing_is_written_once(self):
        library = Library(self.tmp / "old.sqlite3")
        self.addCleanup(library.close)
        song = silent_mp3(self.music / "Old.mp3", video_id="zyxwvutsrqp")
        library.mark_downloaded(online("zyxwvutsrqp", "Old"), song)
        library.record_listen("zyxwvutsrqp", 100, counted=True)
        library.record_play("zyxwvutsrqp")
        log = devicelog.DeviceLog(self.music, "desktop")
        library.attach_log(log)
        kinds = [e["kind"] for e in devicelog.LogFile("desktop", log.path).entries()]
        self.assertEqual(sorted(kinds), ["download", "listen", "listen"])
        library.attach_log(log)                     # already written: not again
        self.assertEqual(len(list(devicelog.LogFile("desktop", log.path).entries())), 3)

    def test_incomplete_lines_conflict_copies_and_vanished_logs(self):
        folder = self.phone_music / devicelog.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"kind": "listen", "at": 1.0, "seconds": 60, "measured": 1, "counted": 1,
                           "video": "abcdefghijk", "title": "Song"})
        (folder / "tablet.jsonl").write_text(line + "\n" + line[:20])       # the last line is still arriving
        (folder / "tablet.sync-conflict-20260101-120000-ABC.jsonl").write_text(line + "\n")
        (folder / "tablet_My Phone_conflicted_copy.jsonl").write_text(line + "\n")     # Sync Master's
        self.phone.import_logs()
        self.assertEqual(self.phone.device_totals(), [("tablet", 60, 1)])
        (folder / "tablet.jsonl").write_text(line + "\n" + line + "\n")
        self.phone.import_logs()
        self.assertEqual(self.phone.get("abcdefghijk").plays, 2)            # read again, not added twice
        (folder / "tablet.jsonl").unlink()
        self.phone.import_logs()
        self.assertEqual(self.phone.device_totals(), [])
        self.assertEqual(self.phone.get("abcdefghijk").plays, 0)

    def test_renaming_this_device_moves_its_log(self):
        self.laptop.record_play("nothing")          # an unknown track is still logged
        log = self.laptop.log
        old = log.path
        log.rename("my laptop!")
        self.assertEqual(log.device, "my-laptop")
        self.assertFalse(old.exists())
        self.assertTrue(log.path.exists())

    def test_device_names(self):
        self.assertEqual(devicelog.safe_name(" Agus's phone / 2 "), "Agus-s-phone-2")
        self.assertEqual(devicelog.safe_name("..."), "device")
        with mock.patch("socket.gethostname", return_value="localhost"):
            self.assertEqual(devicelog.default_device_name(), "device")
        with mock.patch("socket.gethostname", return_value="desk.lan"):
            self.assertEqual(Settings().device, "desk")


class TestPhone(SandboxTestCase):
    """The phone app's logic (no Flet needed)."""

    def make_phone(self):
        from musiqiya.mobile.phone import Phone
        settings = Settings(music_folder=str(self.music), device_name="phone")
        phone = Phone(settings, Library(self.tmp / "phone.sqlite3"))
        self.addCleanup(phone.library.close)
        return phone

    def test_first_start_on_android(self):
        from musiqiya.mobile import phone
        env = {"FLET_APP_STORAGE_DATA": str(self.tmp / "app"), "ANDROID_ROOT": "/system"}
        fresh = dict(env)
        phone.setup_storage(fresh)
        self.assertEqual(fresh["XDG_DATA_HOME"], str(self.tmp / "app" / "data"))
        self.assertEqual(fresh["XDG_CACHE_HOME"], str(self.tmp / "app" / "cache"))
        settings = phone.load_settings(env)
        self.assertEqual(settings.music_folder, "/storage/emulated/0/Music/Musiqiya")
        self.assertEqual(settings.device, "phone")
        self.assertFalse(phone.on_android({}))

    def test_playing_a_queue_measures_and_shares(self):
        phone = self.make_phone()
        for n, vid in enumerate(("aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc")):
            silent_mp3(self.music / f"{n}.mp3", seconds=100, video_id=vid, title=f"Song {n}")
        phone.rescan()
        tracks = sorted(phone.tracks(ON_DEVICE), key=lambda t: t.title)
        self.assertEqual(phone.start(tracks, tracks[1]).title, "Song 1")
        for second in range(0, 61):
            phone.report(float(second), True)
        self.assertEqual(phone.next().title, "Song 2")          # 60 s of 100: a play
        phone.report(10.0, True)                                # less than a second's worth was heard
        self.assertIsNone(phone.next())                         # the end of the queue
        phone.start(tracks, tracks[0])
        phone.report(1.0, True)
        self.assertEqual(phone.previous().title, "Song 0")      # first track: restarts
        self.assertEqual(self.phone_plays(phone), {"Song 1": 1})
        log = devicelog.LogFile("phone", self.music / devicelog.FOLDER / "phone.jsonl")
        self.assertEqual([round(e["seconds"]) for e in log.entries()], [60, 1])
        stats = phone.stats()
        self.assertEqual((stats.plays, stats.by_device[0][0]), (1, "phone"))

    def phone_plays(self, phone):
        return {t.title: t.plays for t in phone.tracks(ALL) if t.plays}

    def test_a_listen_stopped_midway_counts_even_if_the_app_is_closed(self):
        from musiqiya.mobile.phone import Phone
        phone = self.make_phone()
        silent_mp3(self.music / "Long.mp3", seconds=300, title="Long")
        phone.rescan()
        track = phone.tracks(ON_DEVICE)[0]
        phone.start([track], track)
        for second in range(0, 26):
            phone.report(float(second), True)
        phone.seeked(200.0)                                     # skipping ahead is not listening
        phone.report(201.0, True)
        phone.report(201.0, False)                              # paused: what was heard is saved
        self.assertEqual(round(phone.heard_now), 26)
        stats = phone.stats()                                   # shown before it is recorded
        self.assertEqual((round(stats.seconds), stats.plays), (26, 0))
        self.assertEqual(round(stats.by_device[0][2]), 26)
        self.assertTrue(phone.pending_path.exists())
        # Android closes the app without a word; the next start records the listen
        again = Phone(phone.settings, Library(phone.library.db_path))
        self.addCleanup(again.library.close)
        self.assertFalse(again.pending_path.exists())
        self.assertEqual(round(again.library.listen_totals()["measured"]), 26)
        self.assertEqual(self.phone_plays(again), {})           # 26 s of 300 s is not a play
        self.assertIn("heard before the app closed", "\n".join(again.diagnose()))
        self.assertIsNone(again.record_pending())               # recorded once only

    def test_a_listen_is_recorded_once(self):
        phone = self.make_phone()
        silent_mp3(self.music / "Song.mp3", seconds=100, title="Song")
        phone.rescan()
        track = phone.tracks(ON_DEVICE)[0]
        phone.start([track], track)
        for second in range(0, 61):
            phone.report(float(second), True)
        self.assertTrue(phone.pending_path.exists())            # saved every few seconds
        phone.stop()
        self.assertFalse(phone.pending_path.exists())
        self.assertIsNone(phone.record_pending())
        self.assertEqual(round(phone.library.listen_totals()["measured"]), 60)
        self.assertEqual(phone.stats().seconds, 60)

    def test_the_end_of_a_track_is_seen_without_the_players_word(self):
        phone = self.make_phone()
        self.assertTrue(phone.ended(199.2, 199.2, 200))         # stays at the end
        self.assertTrue(phone.ended(199.0, 0.0, 200))           # went back to the start once done
        self.assertFalse(phone.ended(198.9, 199.8, 200))        # still playing its last second
        self.assertFalse(phone.ended(120.0, 120.0, 200))        # paused in the middle
        self.assertFalse(phone.ended(10.0, 0.0, 0))             # length unknown

    def test_music_anywhere_in_a_readable_folder_is_found(self):
        phone = self.make_phone()
        shared = self.music.parent                      # the phone's Music folder
        silent_mp3(shared / "Copied by hand.mp3", seconds=30, title="Copied by hand")
        silent_mp3(self.music / "Synced.mp3", seconds=30, title="Synced")
        phone.settings.extra_folders.append(str(shared))
        os.chmod(self.music, 0o555)                     # readable, not writable: no "All files access" yet
        self.addCleanup(os.chmod, self.music, 0o755)
        report = phone.rescan()
        self.assertEqual(report.files, 2)
        self.assertEqual(report.folders, [(shared, True)])   # Musiqiya/ is scanned with its parent
        self.assertFalse(report.writable)
        self.assertEqual(sorted(t.title for t in phone.tracks(ON_DEVICE)), ["Copied by hand", "Synced"])
        self.assertTrue(phone.folder_readable())
        self.assertFalse(phone.folder_ready())

    def test_whether_it_can_write_is_tried_not_asked(self):
        from musiqiya.mobile.phone import NO_ACCESS
        phone = self.make_phone()
        song = silent_mp3(self.music / "Song.mp3", seconds=10)
        phone.rescan()
        self.assertTrue(phone.folder_ready())
        self.assertFalse((self.music / devicelog.FOLDER / ".write-test").exists())
        with mock.patch("os.access", return_value=True):    # what Android answers without "All files access"
            os.chmod(song, 0o444)                           # a song another app put there
            self.addCleanup(os.chmod, song, 0o644)
            self.assertFalse(phone.folder_ready())
            track = phone.tracks(ON_DEVICE)[0]
            self.assertEqual(phone.rate(track, 4), NO_ACCESS)

    def test_opening_folders_does_not_ask_the_disk_again(self):
        phone = self.make_phone()
        for n in range(5):
            silent_mp3(self.music / "Album" / f"{n}.mp3", seconds=10, title=str(n))
        self.assertTrue(phone.rescan().changed)
        self.assertFalse(phone.rescan().changed)
        with mock.patch("os.path.isfile", side_effect=AssertionError("asked the disk")), \
                mock.patch.object(browse, "read_folder_tags", side_effect=AssertionError("asked the disk")):
            phone.open_folder(self.music / "Album")
            self.assertEqual(len(phone.everything(phone.listen())), 5)
            tree = phone.tree
            phone.open_folder(self.music)
            phone.listen()
            self.assertIs(phone.tree, tree)                 # nothing changed: not built again
        phone.library.record_play(phone.tracks(ON_DEVICE)[0].id)
        phone.listen()
        self.assertIsNot(phone.tree, tree)
        (self.music / "Album" / "3.mp3").unlink()
        self.assertTrue(phone.rescan().changed)
        self.assertEqual(len(phone.everything(phone.listen())), 4)

    def test_moving_songs_and_folders(self):
        phone = self.make_phone()
        silent_mp3(self.music / "Rock" / "Loud.mp3", seconds=30, title="Loud")
        silent_mp3(self.music / "Folk" / "Calm.mp3", seconds=30, title="Calm", video_id="aaaaaaaaaaa")
        phone.rescan()
        phone.set_folder_tags(self.music / "Rock", ["energy"])
        by_title = lambda: {t.title: t for t in phone.tracks(ON_DEVICE)}  # noqa: E731
        phone.library.record_listen(by_title()["Loud"].id, 30, counted=True)
        playlist = phone.create_playlist("Mix")
        for track in by_title().values():
            phone.set_in_playlist(playlist, track, True)
        phone.start(list(by_title().values()), by_title()["Loud"])
        self.assertEqual([name for name, _ in phone.destinations(self.music / "Rock" / "Loud.mp3")],
                         ["Musiqiya", "Musiqiya / Folk"])
        phone.move(self.music / "Rock" / "Loud.mp3", phone.new_folder(self.music / "Rock", "Live"))
        phone.move(self.music / "Rock", self.music / "Folk")
        loud = self.music / "Folk" / "Rock" / "Live" / "Loud.mp3"
        self.assertTrue(loud.is_file())
        self.assertEqual((by_title()["Loud"].path, by_title()["Loud"].plays), (str(loud), 1))
        self.assertEqual((phone.current.path, phone.current.id), (str(loud), f"file:{loud}"))
        self.assertEqual({p.name for p in playlist.entries}, {"Loud.mp3", "Calm.mp3"})
        self.assertIn(loud, playlists.read(playlist.path).entries)
        self.assertEqual(phone.folder_tags, {self.music / "Folk" / "Rock": ["energy"]})
        self.assertFalse(phone.rescan().changed)                    # the scan sees nothing left to do
        with self.assertRaises(ValueError):
            phone.move(self.music / "Folk", self.music / "Folk" / "Rock")
        silent_mp3(self.music / "Calm.mp3", seconds=30, title="Another")
        with self.assertRaises(FileExistsError):
            phone.move(self.music / "Folk" / "Calm.mp3", self.music)
        self.assertTrue((self.music / "Folk" / "Calm.mp3").exists())

    def test_deleting_songs_and_folders(self):
        phone = self.make_phone()
        phone.settings.extra_folders.append(str(self.music.parent))
        for name, video in (("a", "aaaaaaaaaaa"), ("b", None), ("c", None)):
            silent_mp3(self.music / "Album" / f"{name}.mp3", seconds=30, title=name, video_id=video)
        silent_mp3(self.music / "Album 2" / "d.mp3", seconds=30, title="d")      # not inside "Album"
        (self.music / "Album" / "cover.jpg").write_bytes(b"x")
        phone.rescan()
        phone.listen()
        self.assertEqual(phone.contents(self.music / "Album"), (3, 1))
        tracks = sorted(phone.tracks(ON_DEVICE), key=lambda t: t.title)
        phone.start(tracks, tracks[1])
        self.assertFalse(phone.delete(Path(tracks[0].path)))        # before the one playing
        self.assertEqual(phone.current.title, "b")
        self.assertFalse(phone.library.get("aaaaaaaaaaa").on_device)        # it can be downloaded again
        self.assertTrue(phone.delete(Path(tracks[1].path)))
        self.assertEqual(phone.resume_queue().title, "c")
        self.assertTrue(phone.delete(self.music / "Album"))
        self.assertFalse((self.music / "Album").exists())
        self.assertEqual(phone.resume_queue().title, "d")
        self.assertEqual([t.title for t in phone.tracks(ON_DEVICE)], ["d"])
        self.assertFalse(phone.rescan().changed)
        outside = self.tmp / "outside.mp3"
        outside.write_bytes(b"x")
        for kept in (self.music, self.music.parent, outside, self.music / ".." / ".." / "outside.mp3"):
            with self.assertRaises(ValueError):
                phone.delete(kept)
        self.assertTrue(outside.exists() and self.music.is_dir())

    def test_diagnosis_lists_what_the_app_sees(self):
        phone = self.make_phone()
        silent_mp3(self.music / "Song.mp3", seconds=10)
        (self.music / "Album").mkdir()
        phone.rescan()
        text = "\n".join(phone.diagnose())
        self.assertIn("Android: not Android", text)
        self.assertIn("2 entries: 1 music files, 1 folders", text)
        self.assertIn("Last scan: 1 music files", text)
        from musiqiya.mobile.phone import look_into
        self.assertIn("cannot list it", look_into(self.tmp / "missing")[1])

    def test_android_scans_the_whole_music_folder(self):
        from musiqiya.mobile import phone
        settings = phone.load_settings({"ANDROID_ROOT": "/system"})
        self.assertIn("/storage/emulated/0/Music", settings.extra_folders)
        self.assertEqual(settings.music_folders(), [Path("/storage/emulated/0/Music")])

    def test_browsing_on_the_phone(self):
        phone = self.make_phone()
        silent_mp3(self.music / "Folklore" / "2 Kilometro.mp3", seconds=30, title="Kilometro")
        silent_mp3(self.music / "Folklore" / "10 Gratitud.mp3", seconds=30, title="Gratitud")
        silent_mp3(self.music / "Rock" / "Loud.mp3", seconds=30, title="Loud")
        phone.rescan()
        shown = phone.listen()
        self.assertEqual(([f.name for f in shown.folders], shown.tracks), (["Folklore", "Rock"], []))
        self.assertFalse(phone.can_go_up())
        phone.open_folder(self.music / "Folklore")
        shown = phone.listen()
        self.assertEqual([t.title for t in shown.tracks], ["Kilometro", "Gratitud"])
        self.assertEqual([c for c, _ in shown.crumbs], ["Musiqiya", "Folklore"])
        self.assertTrue(phone.go_up())
        shown = phone.listen()
        self.assertEqual([t.title for t in phone.everything(shown)], ["Kilometro", "Gratitud", "Loud"])
        self.assertEqual(phone.start_many(phone.everything(shown)).title, "Kilometro")
        self.assertEqual(len(phone.queue), 3)
        phone.stop()
        phone.set_folder_tags(self.music / "Rock", ["energy"])
        phone.toggle_tag("energy", True)
        shown = phone.listen()
        self.assertEqual(([t.title for t in shown.tracks], shown.contexts),
                         (["Loud"], {shown.tracks[0].id: "Rock"}))
        self.assertEqual(phone.available_tags(), (["energy"], ["Folklore", "Rock"]))
        phone.toggle_tag("energy", False)
        phone.set_view("tracks")
        phone.set_sort("title", reverse=True)
        self.assertEqual([t.title for t in phone.listen().tracks], ["Loud", "Kilometro", "Gratitud"])
        self.assertEqual([t.title for t in phone.listen("gra").tracks], ["Gratitud"])

    def test_renaming_the_phone_and_changing_folder(self):
        phone = self.make_phone()
        self.assertEqual(phone.set_device_name("Pixel 8"), "Pixel-8")
        other = self.tmp / "Elsewhere"
        other.mkdir()
        phone.set_music_folder(str(other))
        self.assertEqual(phone.library.log.music_folder, other)
        self.assertTrue(phone.folder_ready())


    def test_stars_tags_and_playlists_are_edited(self):
        phone = self.make_phone()
        for name in ("One", "Two", "Three"):
            silent_mp3(self.music / f"{name}.mp3", seconds=10, title=name)
        phone.rescan()
        one, three, two = sorted(phone.tracks(ON_DEVICE), key=lambda t: t.title)
        self.assertEqual((phone.rate(one, 4), phone.set_tags(one, ["calm", "Calm", "night"])), ("", ""))
        info = filetags.read(Path(one.path))                    # in the file: it reaches the computer
        self.assertEqual((info.rating, info.tags), (4, ["calm", "night"]))
        webm = self.write(self.music / "Raw.webm")
        phone.rescan()
        raw = next(t for t in phone.tracks(ON_DEVICE) if t.path == str(webm))
        self.assertIn("kept on this phone only", phone.rate(raw, 2))
        self.assertEqual(phone.library.get(raw.id).rating, 2)

        phone.set_view("playlists")
        evening = phone.create_playlist("Evening")
        self.assertRaises(FileExistsError, phone.create_playlist, "Evening")
        for track in (one, two, three):
            phone.set_in_playlist(evening, track, True)
        gone = self.music / "Not synced.mp3"
        phone._change_playlist(evening, [evening.entries[0], gone, *evening.entries[1:]])
        phone.move_in_playlist(evening, two, -1)                # past the song that is not here
        phone.move_in_playlist(evening, two, -1)                # already the first
        self.assertEqual([e.stem for e in playlists.read(evening.path).entries], ["Two", "Not synced", "One", "Three"])
        phone.set_in_playlist(evening, one, False)
        self.assertEqual([p.name for p in phone.listen().playlists], ["Evening"])
        phone.open_list = evening.path
        self.assertEqual([t.title for t in phone.listen().tracks], ["Two", "Three"])
        renamed = phone.rename_playlist(evening, "Night")
        self.assertEqual(phone.listen().playlist, renamed)
        self.assertTrue(phone.go_up())
        self.assertFalse(phone.can_go_up())
        phone.delete_playlist(renamed)
        self.assertEqual((phone.listen().playlists, len(phone.tracks(ON_DEVICE))), ([], 4))

    def test_a_playlist_that_cannot_be_written_stays_as_it_was(self):
        phone = self.make_phone()
        silent_mp3(self.music / "One.mp3", seconds=10, title="One")
        phone.rescan()
        playlist = phone.create_playlist("Evening")
        with mock.patch.object(playlists, "write", side_effect=PermissionError("read-only")):
            self.assertRaises(OSError, phone.set_in_playlist, playlist, phone.tracks(ON_DEVICE)[0], True)
        self.assertEqual(playlist.entries, [])

    def test_songs_asked_for_until_they_arrive(self):
        phone = self.make_phone()
        phone.ask_for(online("aaaaaaaaaaa", "Wanted"))
        phone.ask_for(online("aaaaaaaaaaa", "Wanted"))          # once
        phone.ask_for(online("bbbbbbbbbbb", "Changed my mind"))
        phone.ask_for(online("bbbbbbbbbbb"), on=False)
        phone.set_device_name("pixel")                          # the list follows
        computer = WantedList(self.music, "desk")
        [asked] = computer.others()["pixel"]
        self.assertEqual((asked.id, asked.title, asked.duration), ("aaaaaaaaaaa", "Wanted", 200))
        phone.rescan()
        self.assertEqual(len(phone.wanted.tracks()), 1)
        silent_mp3(self.music / "Wanted.mp3", seconds=10, video_id="aaaaaaaaaaa", title="Wanted")
        phone.rescan()
        self.assertEqual((phone.wanted.tracks(), computer.others()), ([], {}))

    def test_forgotten_songs_are_mixed_in_after_the_song_chosen(self):
        phone = self.make_phone()
        for n in range(6):
            silent_mp3(self.music / "New" / f"{n}.mp3", seconds=10, title=str(n))
        silent_mp3(self.music / "Old.mp3", seconds=10, title="Old")
        phone.rescan()
        with phone.library.db:
            phone.library.db.execute("UPDATE tracks SET artist = 'Band'")
            phone.library.db.execute("UPDATE tracks SET added_at = 1, downloaded_at = 1 WHERE title = 'Old'")
        tracks = [t for t in sorted(phone.tracks(ON_DEVICE), key=lambda t: t.title) if t.title != "Old"]
        phone.start(tracks, tracks[1])
        self.assertEqual(len(phone.queue), 6)                   # off by default
        phone.settings.mix_forgotten = True
        self.assertEqual(phone.start(tracks, tracks[1]).title, "1")
        self.assertEqual([t.title for t in phone.queue], ["0", "1", "2", "3", "4", "Old", "5"])
        self.assertEqual(phone.start_forgotten().title, "Old")


class TestWanted(SandboxTestCase):
    def test_what_other_devices_write_is_not_trusted(self):
        folder = self.music / devicelog.FOLDER / "wanted"
        folder.mkdir(parents=True)
        items = [{"video": "../../../etc"}, {"video": "--exec=evil"}, "x", {"video": 3}, {},
                 {"video": "aaaaaaaaaaa", "title": 5, "duration": "long", "at": None, "webpage_url": "file:///etc/passwd"}]
        (folder / "phone.json").write_text(json.dumps({"tracks": items}))
        (folder / "tablet.json").write_text('{"tracks": [{"vid')                 # still arriving
        (folder / "list.json").write_text("[]")
        (folder / "phone.sync-conflict-20260101-120000-ABC.json").write_text(json.dumps({"tracks": items}))
        (folder / "phone_Pixel_conflicted_copy.json").write_text(json.dumps({"tracks": items}))
        found = WantedList(self.music, "desk").others()
        self.assertEqual(list(found), ["phone"])
        # eleven characters of an id's alphabet can only ever be an id: the address is made from it
        self.assertEqual([(t.id, t.webpage_url) for t in found["phone"]][-1],
                         ("aaaaaaaaaaa", "https://www.youtube.com/watch?v=aaaaaaaaaaa"))
        self.assertTrue(all(t.webpage_url.startswith("https://www.youtube.com/watch?v=") for t in found["phone"]))
        self.assertRaises(ValueError, WantedList(self.music, "desk").add, Track("file:/x.mp3", "Local"))


class TestSpace(SandboxTestCase):
    NOW = 1_000 * 24 * 3600.0

    def propose(self, limit, **changes):
        report_files = []
        tracks = []
        for name, plays, kw in (("Loved", 0, {"rating": 5}), ("Listed", 0, {}), ("New", 0, {"downloaded_at": self.NOW}),
                                ("Never", 0, {}), ("Seldom", 1, {"last_played": 5.0}), ("Often", 50, {})):
            path = self.write(self.music / f"{name}.mp3", 100)
            report_files.append(path)
            tracks.append(Track(f"file:{path}", name, path=str(path), plays=plays, **{"added_at": 1.0, **kw}))
        report = storage_report([self.music], {t.path: (t.plays, t.title) for t in tracks})
        return space.propose(report, tracks, {str(self.music / "Listed.mp3")}, limit, now=self.NOW)

    def test_the_least_played_go_first_and_only_as_many_as_needed(self):
        names = lambda proposal: [t.title for t, _ in proposal.songs]  # noqa: E731
        self.assertIsNone(self.propose(0))                      # no limit
        self.assertIsNone(self.propose(600))                    # not passed
        self.assertEqual(names(self.propose(599)), ["Never"])
        self.assertEqual(names(self.propose(450)), ["Never", "Seldom"])
        proposal = self.propose(10)                             # stars, playlists and new songs are kept
        self.assertEqual((names(proposal), proposal.freed, proposal.enough), (["Never", "Seldom", "Often"], 300, False))


class TestRediscover(SandboxTestCase):
    NOW = 1_000 * 24 * 3600.0
    DAY = 24 * 3600

    def song(self, name, **kw) -> Track:
        path = self.write(self.music / f"{name}.mp3")
        return Track(f"file:{path}", Path(name).name, path=str(path), **{"added_at": 1.0, **kw})

    def test_what_is_forgotten(self):
        songs = [self.song("Never"), self.song("Just arrived", added_at=self.NOW - self.DAY),
                 self.song("Long ago", plays=3, last_played=self.NOW - 240 * self.DAY),
                 self.song("Lately", plays=1, last_played=self.NOW - 100 * self.DAY),
                 Track("aaaaaaaaaaa", "Not here", added_at=1.0)]
        found = rediscover.forgotten(songs, self.NOW)
        self.assertEqual([t.title for t in found], ["Never", "Long ago"])
        self.assertEqual(rediscover.how_long(found[0], self.NOW), "You have never listened to it")
        self.assertEqual(rediscover.how_long(found[1], self.NOW), "You have not listened to it in 7 months")
        self.assertEqual({t.title for t in rediscover.pick(songs, 5, self.NOW)}, {"Never", "Long ago"})

    def test_only_songs_that_go_with_the_queue_are_mixed_in(self):
        recent = {"plays": 1, "last_played": self.NOW}
        queue = [self.song(f"q{n}", artist="Band" if n < 4 else "Other", tags="calm" if n >= 4 else "", **recent)
                 for n in range(9)]
        same_artist = self.song("same artist", artist="band")
        same_tag = self.song("same tag", artist="X", tags="Calm")
        stranger = self.song("stranger", artist="Y")
        library = queue + [stranger, same_tag, same_artist]
        tree = browse.FolderTree([self.music], library)
        mix = lambda **kw: [t.title for t in rediscover.mix(queue, kw.pop("start", 0), library, tree,  # noqa: E731
                                                            kw.pop("lists", []), self.NOW)]
        self.assertEqual(mix(), ["q0", "q1", "q2", "q3", "same artist", "q4", "q5", "q6", "q7", "same tag", "q8"])
        self.assertEqual(mix(start=6), [f"q{n}" for n in range(9)])     # fewer than four left
        together = playlists.Playlist(self.music / "L.m3u8", [Path(queue[0].path), Path(queue[1].path),
                                                              Path(stranger.path)])
        self.assertNotIn("stranger", mix(lists=[together]))             # the same artist is closer
        library.remove(same_artist)
        self.assertIn("stranger", mix(lists=[together]))


class TestStandaloneInstall(SandboxTestCase):
    def test_add_to_and_remove_from_the_menu(self):
        from musiqiya import cli
        exe = self.write(self.tmp / "bin" / "musiqiya")
        with mock.patch.object(cli.sys, "argv", [str(exe), "--add-to-menu"]), \
                mock.patch.object(cli, "_refresh"):
            self.assertEqual(cli.main(), 0)
            entry = self.tmp / "data" / "applications" / "automatall-musiqiya.desktop"
            text = entry.read_text()
            self.assertIn(f"Exec={exe}", text)
            self.assertIn(f"Icon={cli.APP_ID}", text)
            icon = self.tmp / "data" / "icons" / "hicolor" / "scalable" / "apps" / f"{cli.APP_ID}.svg"
            self.assertTrue(icon.read_text().startswith("<svg"))
            self.assertEqual(cli.main([str(exe), "--remove-from-menu"]), 0)
            self.assertFalse(entry.exists() or icon.exists())

    def test_the_app_id_matches(self):
        from musiqiya import cli
        source = (Path(cli.__file__).parent / "app.py").read_text()
        self.assertIn(f'APP_ID = "{cli.APP_ID}"', source)


class TestBrowse(SandboxTestCase):
    """Sorted lists, folders and inherited tags (shared by the computer and the phone)."""

    def song(self, rel: str, plays: int = 0, tags: str = "", added: float = 0, **kw) -> Track:
        path = self.write(self.music / rel)
        return Track(id=f"file:{path}", title=kw.pop("title", path.stem), path=str(path), plays=plays,
                     tags=tags, added_at=added, **kw)

    def setUp(self):
        super().setUp()
        self.songs = [
            self.song("Folklore/Chango Spasiuk/10 Gratitud.mp3", plays=1, added=3),
            self.song("Folklore/Chango Spasiuk/2 Kilometro 11.mp3", plays=5, tags="chill", added=2),
            self.song("Folklore/Mercedes Sosa/Alfonsina.mp3", plays=2, added=1),
            self.song("Rock/Loud.mp3", plays=9, tags="energy; Chill", added=4),
            self.song("Loose.mp3", added=5),
        ]
        self.tree = browse.FolderTree([self.music], self.songs)

    def names(self, tracks):
        return [Path(t.path).name for t in tracks]

    def test_natural_order_and_sorts(self):
        self.assertEqual(sorted(["10 a", "2 a", "B", "a"], key=browse.natural_key), ["2 a", "10 a", "a", "B"])
        self.assertEqual(self.names(browse.sort_tracks(self.songs, "plays"))[:2], ["Loud.mp3", "2 Kilometro 11.mp3"])
        self.assertEqual(self.names(browse.sort_tracks(self.songs, "added"))[0], "Loose.mp3")
        self.assertEqual(self.names(browse.sort_tracks(self.songs, "added", reverse=True))[0], "Alfonsina.mp3")
        self.assertEqual(len(browse.shuffled(self.songs)), 5)

    def test_browsing_folders(self):
        top = self.tree.listing(self.tree.top)
        self.assertEqual([f.name for f in top.folders], ["Folklore", "Rock"])
        self.assertEqual(self.names(top.tracks), ["Loose.mp3"])
        folklore = top.folders[0]
        self.assertEqual((folklore.songs, folklore.plays), (3, 8))
        chango = self.music / "Folklore" / "Chango Spasiuk"
        self.assertEqual(self.names(self.tree.listing(chango).tracks), ["2 Kilometro 11.mp3", "10 Gratitud.mp3"])
        self.assertEqual([f.name for f in self.tree.listing(self.music / "Folklore", "plays").folders],
                         ["Chango Spasiuk", "Mercedes Sosa"])
        self.assertEqual(self.names(self.tree.below(self.music / "Folklore")),
                         ["2 Kilometro 11.mp3", "10 Gratitud.mp3", "Alfonsina.mp3"])
        self.assertEqual(len(self.tree.below(self.tree.top)), 5)
        self.assertEqual([label for label, _ in self.tree.crumbs(chango)], ["Musiqiya", "Folklore", "Chango Spasiuk"])
        self.assertEqual(self.tree.valid(self.music / "Gone"), self.music)

    def test_several_music_folders(self):
        other = self.tmp / "Elsewhere"
        song = self.write(other / "x.mp3")
        tree = browse.FolderTree([self.music, other], self.songs + [Track(id="x", title="x", path=str(song))])
        self.assertIsNone(tree.top)
        self.assertEqual([f.path for f in tree.listing(None).folders], [self.music, other])
        self.assertEqual([label for label, _ in tree.crumbs(other)], ["Music", "Elsewhere"])
        self.assertEqual(len(tree.below(None)), 6)

    def test_tags_inherited_from_folders(self):
        browse.write_folder_tags(self.music / "Folklore", ["argentina", " Chill ", "argentina"])
        self.assertEqual(browse.read_folder_tags(self.music / "Folklore"), ["argentina", "Chill"])
        tree = browse.FolderTree([self.music], self.songs)
        alfonsina = self.songs[2]
        self.assertEqual(tree.inherited_tags(alfonsina), [
            ("argentina", self.music / "Folklore", "folder"), ("Chill", self.music / "Folklore", "folder"),
            ("Folklore", self.music / "Folklore", "name"), ("Mercedes Sosa", self.music / "Folklore" / "Mercedes Sosa", "name")])
        tags, names = tree.available_tags(self.songs)
        self.assertEqual(tags, ["argentina", "chill", "energy"])
        self.assertEqual(names, ["Chango Spasiuk", "Folklore", "Mercedes Sosa", "Rock"])
        self.assertEqual(self.names(tree.filter(self.songs, ["chill"])),
                         ["10 Gratitud.mp3", "2 Kilometro 11.mp3", "Alfonsina.mp3", "Loud.mp3"])
        self.assertEqual(self.names(tree.filter(self.songs, ["chill", "folklore"])),
                         ["10 Gratitud.mp3", "2 Kilometro 11.mp3", "Alfonsina.mp3"])
        self.assertEqual(self.names(tree.filter(self.songs, ["energy", "Mercedes Sosa"], browse.ANY_TAG)),
                         ["Alfonsina.mp3", "Loud.mp3"])
        browse.write_folder_tags(self.music / "Folklore", [])
        self.assertFalse((self.music / "Folklore" / browse.FOLDER_FILE).exists())

    def test_folder_file_is_not_music_and_keeps_other_keys(self):
        folder = self.music / "Rock"
        (folder / browse.FOLDER_FILE).write_text('{"color": "red"}')
        browse.write_folder_tags(folder, ["loud"])
        self.assertEqual(json.loads((folder / browse.FOLDER_FILE).read_text()), {"color": "red", "tags": ["loud"]})
        (folder / browse.FOLDER_FILE).write_text("not json")
        self.assertEqual(browse.read_folder_tags(folder), [])
        from musiqiya.library import iter_audio_files
        self.assertNotIn(browse.FOLDER_FILE, [p.name for p in iter_audio_files([self.music])])


class TestUpgrade(SandboxTestCase):
    def test_databases_from_the_first_version_are_upgraded(self):
        db = self.tmp / "data" / "automatall" / "musiqiya" / "library.sqlite3"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE tracks (id TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL DEFAULT '',"
                    " album TEXT NOT NULL DEFAULT '', duration INTEGER, webpage_url TEXT, path TEXT,"
                    " plays INTEGER NOT NULL DEFAULT 0, last_played REAL, added_at REAL NOT NULL, downloaded_at REAL)")
        con.execute("INSERT INTO tracks (id, title, plays, added_at) VALUES ('abc', 'Old', 3, 1)")
        con.commit()
        con.close()
        library = Library()
        self.addCleanup(library.close)
        track = library.get("abc")
        self.assertEqual((track.title, track.plays, track.rating, track.tags), ("Old", 3, 0, ""))


class TestPlaylists(SandboxTestCase):
    def test_create_write_read_with_relative_paths(self):
        a, b = silent_mp3(self.music / "A" / "a.mp3"), silent_mp3(self.music / "b.mp3")
        playlist = playlists.create(self.music, "Road / trip")
        self.assertEqual(playlist.path, self.music / "Playlists" / "Road trip.m3u8")
        playlist.entries = [a, b]
        playlists.write(playlist, {str(a): Track(id="x", title="Ay", artist="Band", duration=200)})
        text = playlist.path.read_text()
        self.assertIn("#EXTINF:200,Band - Ay\n../A/a.mp3\n", text)
        self.assertIn("\n../b.mp3\n", text)
        self.assertEqual(playlists.read(playlist.path).entries, [a, b])
        with self.assertRaises(FileExistsError):
            playlists.create(self.music, "Road trip")

    def test_other_apps_playlists_are_read(self):
        a = silent_mp3(self.music / "a.mp3")
        (self.music / "theirs.m3u").write_text(f"#EXTM3U\n{a}\nfile://{self.music}/b%20c.mp3\nhttp://radio/stream\n")
        found = playlists.find([self.music])
        self.assertEqual([p.name for p in found], ["theirs"])
        self.assertEqual(found[0].entries, [a, self.music / "b c.mp3"])

    def test_moves_and_renames(self):
        a = silent_mp3(self.music / "a.mp3")
        playlist = playlists.create(self.music, "Mix")
        playlist.entries = [a]
        playlists.write(playlist)
        moved = self.music / "Sub" / "a.mp3"
        self.assertEqual(playlists.apply_moves([playlist], {a: moved}), 1)
        self.assertEqual(playlists.read(playlist.path).entries, [moved])
        renamed = playlists.rename(playlist, "Best")
        self.assertEqual(renamed.path.name, "Best.m3u8")
        self.assertFalse(playlist.path.exists())
        self.assertEqual(playlists.read(renamed.path).entries, [moved])


class TestSavings(unittest.TestCase):
    def test_both_comparisons(self):
        history = [("a", 0, 3600), ("a", 0, 3600), ("b", 0, None)]
        result = savings.compare(history, downloaded_bytes=50e6, kwh_per_gb=0.02, g_per_kwh=50)
        video, audio = result["video"], result["audio"]
        self.assertAlmostEqual(video.streamed_bytes, 2 * 3600 * 1100e3 / 8)
        self.assertAlmostEqual(video.saved_bytes, 990e6 - 50e6)
        self.assertAlmostEqual(audio.saved_bytes, 2 * 3600 * 128e3 / 8 - 50e6)
        self.assertAlmostEqual(video.kwh, 0.94 * 0.02)
        self.assertAlmostEqual(video.grams_co2, 0.94 * 0.02 * 50)
        use = savings.usage(history, now=1)
        self.assertEqual((use.plays, use.seconds, use.unknown_length, use.plays_last_30_days), (3, 7200, 1, 3))

    def test_a_download_never_played_saved_nothing(self):
        self.assertLess(savings.compare([], 5e6, 0.02, 50)["video"].saved_bytes, 0)

    def test_formatting(self):
        self.assertEqual(savings.format_bytes(940e6), "940 MB")
        self.assertEqual(savings.format_bytes(-5e6), "−5.0 MB")
        self.assertEqual(savings.format_energy(0.0188), "18.8 Wh")
        self.assertEqual(savings.format_co2(0.94), "0.9 g CO₂")
        self.assertEqual(savings.format_hours(7260), "2 h 01 min")


class TestListening(unittest.TestCase):
    def test_only_time_really_heard_counts(self):
        clock = listening.ListenClock()
        for t in (0, 0.5, 1.0, 1.5):
            clock.tick(t, True)
        clock.tick(1.5, False)                 # paused
        clock.tick(1.5, False)
        clock.tick(1.5, True)                  # resumed
        clock.tick(2.0, True)
        clock.tick(60.0, True)                 # a seek forward
        clock.tick(60.5, True)
        clock.tick(10.0, True)                 # a seek back
        clock.tick(10.25, True)
        self.assertAlmostEqual(clock.heard, 1.5 + 0.5 + 0.5 + 0.25)
        self.assertAlmostEqual(clock.reset(), 2.75)
        self.assertEqual(clock.heard, 0)

    def test_a_long_gap_counts_when_the_wall_clock_agrees(self):
        now = [0.0]
        clock = listening.ListenClock(clock=lambda: now[0])
        clock.tick(0.0, True)
        now[0] = 60.0
        clock.tick(60.0, True)                 # screen off: one report a minute later
        now[0] = 61.0
        clock.tick(120.0, True)                # but this is a seek: 59 s in 1 s
        self.assertAlmostEqual(clock.heard, 60.0)

    def test_what_counts_as_a_play(self):
        self.assertFalse(listening.counts_as_play(60, 200))    # less than half
        self.assertTrue(listening.counts_as_play(100, 200))    # half
        self.assertTrue(listening.counts_as_play(240, 3600))   # four minutes of a long one
        self.assertFalse(listening.counts_as_play(200, 3600))
        self.assertTrue(listening.counts_as_play(9, 10))       # nearly all of a very short one
        self.assertFalse(listening.counts_as_play(5, 10))
        self.assertTrue(listening.counts_as_play(120, None))   # length unknown: two minutes
        self.assertFalse(listening.counts_as_play(0, 200))


class TestCarbon(SandboxTestCase):
    def test_country_from_time_zone_and_language(self):
        tab = self.tmp / "zone.tab"
        tab.write_text("# comment\nFR\t+4852+00220\tEurope/Paris\nAR\t-3436-05827\tAmerica/Argentina/Buenos_Aires\n")
        self.assertEqual(carbon.country_of_time_zone("Europe/Paris", tab), "FR")
        self.assertEqual(carbon.country_of_time_zone("America/Argentina/Buenos_Aires", tab), "AR")
        self.assertIsNone(carbon.country_of_time_zone("Mars/Olympus", tab))
        with mock.patch.dict(os.environ, {"LC_ALL": "", "LC_MEASUREMENT": "", "LANG": "es_AR.UTF-8"}):
            self.assertEqual(carbon.country_of_locale(), "AR")
        with mock.patch.dict(os.environ, {"TZ": "Europe/Paris"}):
            self.assertEqual(carbon.system_time_zone(), "Europe/Paris")

    def test_grid_figures(self):
        table = carbon.bundled_table()
        self.assertIn("FR", table["countries"])
        france = carbon.grid_intensity("FR", table)
        self.assertEqual((france.name, france.how), ("France", "chosen in Preferences"))
        self.assertLess(france.g_per_kwh, carbon.grid_intensity("PL", table).g_per_kwh)
        with mock.patch.object(carbon, "detect_country", return_value=(None, "not found")):
            self.assertEqual(carbon.grid_intensity("", table).code, carbon.WORLD)
        self.assertEqual(list(carbon.country_names(table))[0], carbon.WORLD)

    def test_refresh_from_our_world_in_data(self):
        csv_text = ("entity,code,year,co2_intensity__gco2_kwh\nFrance,FRA,2024,50\nFrance,FRA,2030,12.34\n"
                    "World,OWID_WRL,2030,400\nEurope,,2030,300\n")
        self.assertTrue(carbon.refresh(fetch=lambda url: csv_text))
        table = carbon.load_table()
        self.assertEqual(table["countries"]["FR"], {"name": "France", "year": 2030, "g_per_kwh": 12.3})
        self.assertEqual(table["countries"]["WORLD"]["g_per_kwh"], 400)
        self.assertFalse(carbon.refresh(fetch=lambda url: csv_text))  # fresh enough: not again
        self.assertFalse(carbon.refresh(force=True, fetch=mock.Mock(side_effect=OSError("offline"))))
        self.assertEqual(json.loads((self.tmp / "cache" / "automatall" / "musiqiya" / "carbon_intensity.json")
                                    .read_text())["countries"]["FR"]["year"], 2030)


def menu_labels(menu) -> list[str]:
    labels = []
    for i in range(menu.get_n_items()):
        section = menu.get_item_link(i, "section")
        for j in range(section.get_n_items() if section else 0):
            labels.append(section.get_item_attribute_value(j, "label", None).get_string())
    return labels


def respond(dialog, response: str) -> None:
    """Answer an Adw.AlertDialog as a click would (choose_response needs libadwaita 1.6)."""
    dialog.emit("response", response)
    dialog.force_close()


class FakeEngine:
    """Stands in for the GStreamer player: silent; the test moves `position` itself."""

    def __init__(self):
        self.path = None
        self.position = 0.0
        self.duration = 0.0
        self.playing = False
        self.ended = False
        self.error = None
        self.volume = 1.0
        self.loaded = []

    def load(self, path):
        self.path, self.position, self.ended = path, 0.0, False
        self.duration = float(filetags.read(path).duration or 0)
        self.loaded.append(path)

    def unload(self):
        self.path, self.playing = None, False

    def play(self):
        self.playing = self.path is not None

    def pause(self):
        self.playing = False

    def seek(self, seconds):
        self.position = seconds

    def set_volume(self, volume):
        self.volume = volume


def listen(window, seconds: float, step: float = 0.5) -> None:
    """Let the player play for `seconds`, as its timer would see it."""
    engine = window.player.engine
    for _ in range(int(seconds / step)):
        if engine.playing:
            engine.position = min(engine.position + step, engine.duration or float("inf"))
            if engine.duration and engine.position >= engine.duration:
                engine.playing, engine.ended = False, True
        window.player._tick()


class FakeYouTube:
    """Stands in for musiqiya.youtube.YouTube: no network."""
    ffmpeg = "/usr/bin/ffmpeg"
    deno = None

    def __init__(self, results):
        self.results = results
        self.searches = []
        self.downloads = []

    def search(self, text, mode="any"):
        self.searches.append((text, mode))
        return [Track(**vars(t)) for t in self.results]

    def download(self, track, folder, audio_format="mp3", progress=None):
        self.downloads.append((track.id, Path(folder), audio_format))
        if progress:
            progress(0.5, "Downloading")
        path = silent_mp3(Path(folder) / f"{track.artist} - {track.title}.mp3", track.duration or 200,
                          video_id=track.id, title=track.title)
        track.path = str(path)
        return track


@unittest.skipUnless(GUI, "gui tier: run with `python3 run_tests.py`")
class TestWindow(SandboxTestCase):
    """Drives the real window: each test is a script of steps run inside GTK's main loop."""

    def run_app(self, steps, results=(), timeout_s=30):
        """Run `steps(window)` (a generator; `yield <ms>` waits with the loop running) in the app."""
        from gi.repository import GLib

        from musiqiya.app import MusiqiyaApp
        from musiqiya.ui.common import Thumbnails

        self.backend = FakeYouTube(list(results))
        self.opened = []   # files the "system music app" was asked to open
        self.library = Library()
        self.addCleanup(self.library.close)
        self.settings = Settings(music_folder=str(self.music), listen_view=getattr(self, "listen_view", "tracks"))
        errors = []
        state = {}

        class Driven(MusiqiyaApp):
            def do_activate(self):
                super().do_activate()
                state["steps"] = steps(self.window)
                GLib.timeout_add(200, self.advance)

            def advance(self):
                try:
                    delay = next(state["steps"])
                except StopIteration:
                    self.quit()
                    return False
                except Exception as e:  # report it from the test, not from GTK's loop
                    errors.append(e)
                    self.quit()
                    return False
                GLib.timeout_add(delay or 50, self.advance)
                return False

        app = Driven(f"org.automatall.test.Musiqiya{id(self)}",
                     library=self.library, settings=self.settings, backend=self.backend,
                     opener=lambda path, window, on_error, reveal=False: self.opened.append((path, reveal)),
                     thumbnails=Thumbnails(fetch=lambda video_id: None),  # no network
                     player_engine=FakeEngine())                          # no sound

        def give_up():
            errors.append(TimeoutError(f"the app did not finish within {timeout_s} s"))
            app.quit()
            return False
        timer = GLib.timeout_add_seconds(timeout_s, give_up)
        with mock.patch.object(carbon, "refresh", return_value=False):  # no network
            app.run([])
        if not errors:
            GLib.source_remove(timer)
        if errors:
            raise errors[0]

    def wait_for(self, condition, timeout_ms=5000):
        """Use as `yield from self.wait_for(...)`."""
        waited = 0
        while not condition():
            if waited >= timeout_ms:
                raise AssertionError("timed out waiting for the app")
            waited += 50
            yield 50

    def test_search_download_and_play(self):
        results = [online("vid1", "First", "Band"), online("vid2", "Second", "Band")]

        def steps(win):
            from musiqiya.ui.download_dialog import DownloadDialog
            win.search_page.search("band", "artist")
            yield from self.wait_for(lambda: win.search_page.stack.get_visible_child_name() == "results")
            self.assertEqual(self.backend.searches, [("band", "artist")])
            self.assertEqual(list(win.search_page.rows), ["vid1", "vid2"])

            # Picking a result that is not on the device offers to download it, to the last folder used
            win.search_page.rows["vid1"].emit("activated")
            yield 100
            dialog = win.last_dialog
            self.assertIsInstance(dialog, DownloadDialog)
            self.assertEqual(dialog.folder, self.music)
            other = self.tmp / "Other"
            dialog.set_folder(other)
            respond(dialog, "download")
            yield from self.wait_for(lambda: win.library.get("vid1") and win.library.get("vid1").on_device)
            self.assertEqual(self.backend.downloads, [("vid1", other, "mp3")])
            self.assertEqual(self.settings.download_folder, other)        # remembered for next time
            self.assertEqual(Settings.load().download_folder, other)      # and saved
            self.assertEqual(win.search_page.rows["vid1"].status.get_label(), "On device")

            # The second one is saved for later
            win.save_for_later(results[1])
            yield 50

            # Library: on device by default, then online, then all
            win.show_view("library")
            yield 50
            page = win.library_page
            self.assertEqual(list(page.rows), ["vid1"])
            page.set_filter(ONLINE)
            yield 50
            self.assertEqual(list(page.rows), ["vid2"])
            page.set_filter(ALL)
            yield 50
            self.assertEqual(set(page.rows), {"vid1", "vid2"})

            # On the device: plays in Musiqiya's player, which measures what is heard
            page.rows["vid1"].emit("activated")
            yield 50
            path = Path(win.library.get("vid1").path)
            self.assertEqual(win.player.current.id, "vid1")
            self.assertTrue(win.player.get_reveal_child())
            self.assertEqual(page.rows["vid1"].status.get_label(), "Playing")
            listen(win, 120)                                              # 2 of its 3:19
            win.player.stop()
            yield 50
            self.assertEqual(self.opened, [])                             # not the system app
            self.assertEqual(win.library.get("vid1").plays, 1)
            self.assertEqual(win.library.listen_totals()["measured"], 120)
            self.assertEqual(page.rows["vid1"].plays.get_label(), "1 play")

            # Its folder opens in the file manager, with the file selected
            self.assertTrue(page.rows["vid1"].folder_button.get_visible())
            self.assertFalse(page.rows["vid2"].folder_button.get_visible())
            page.rows["vid1"].folder_button.emit("clicked")
            yield 50
            self.assertEqual(self.opened[-1], (path, True))
            self.assertEqual(win.library.get("vid1").plays, 1)            # showing it is not playing it

            # Online only: says it has to be downloaded, and offers to
            page.rows["vid2"].emit("activated")
            yield 100
            self.assertIsInstance(win.last_dialog, DownloadDialog)
            self.assertEqual(win.last_dialog.get_heading(), "Not Downloaded Yet")
            self.assertEqual(win.last_dialog.folder, other)               # the last folder used
            self.assertEqual(len(self.opened), 1)
            respond(win.last_dialog, "cancel")
            yield 50
        self.run_app(steps, results)

    def test_select_many_then_download_them(self):
        results = [online(f"vid{i}xxxxxx", f"Song {i}") for i in range(5)]
        ids = [t.id for t in results]

        def steps(win):
            win.search_page.search("https://www.youtube.com/playlist?list=OLAK5uy_example")
            yield from self.wait_for(lambda: win.search_page.stack.get_visible_child_name() == "results")
            found = win.search_page.tracks
            self.assertEqual([t.id for t in found.selected_tracks()], ids)   # a playlist arrives selected
            found.select([ids[1], ids[3]])
            yield 50
            self.assertEqual(found.count.get_label(), "2 selected")
            self.assertTrue(found.buttons["download"].get_sensitive())
            self.assertEqual(menu_labels(found.build_menu()), ["Download…", "Save for Later"])  # download only
            menu = found.popup_menu(100, 40)
            yield 100
            self.assertTrue(menu.get_visible())
            menu.popdown()
            found.set_tracks(results)   # refilling the list after a menu was open (this once froze the app)
            found.list.unselect_all()
            yield 50
            self.assertFalse(found.group.lookup_action("download").get_enabled())  # nothing selected

            found.list.select_all()
            found.group.activate_action("download", None)
            yield 100
            self.assertEqual(win.last_dialog.get_heading(), "Download 5 Tracks")
            respond(win.last_dialog, "download")
            from musiqiya.ui.downloads import MAX_PARALLEL
            self.assertEqual(win.downloads.running, MAX_PARALLEL)              # the rest wait their turn
            self.assertEqual(sum(1 for _, s in win.downloads.active.values() if s == "Waiting"), 3)
            yield from self.wait_for(lambda: all((win.library.get(i) or results[0]).on_device for i in ids))
            self.assertEqual(sorted(d[0] for d in self.backend.downloads), ids)

            # Listen: menus are about playing; several tracks play as one queue
            win.show_view("library")
            yield 50
            mine = win.library_page.tracks
            mine.select([ids[0], ids[2]])
            yield 50
            self.assertEqual(menu_labels(mine.build_menu()), ["Play", "Open in Music App", "Add to Playlist…"])
            mine.group.activate_action("app", None)
            yield 50
            queue, reveal = self.opened[-1]
            self.assertEqual(queue.name, "Musiqiya queue.m3u8")
            self.assertEqual(set(playlists.read(queue).entries),   # in the order shown
                             {Path(win.library.get(ids[0]).path), Path(win.library.get(ids[2]).path)})
            self.assertEqual([win.library.get(i).plays for i in ids[:3]], [1, 0, 1])
            mine.select([ids[4]])
            yield 50
            self.assertEqual(menu_labels(mine.build_menu()),
                             ["Play", "Open in Music App", "Add to Playlist…", "Show in Folder", "Stars, Tags, Move…"])

            # Adding the selection to a playlist, from the right-click submenu
            win.create_playlist("Mix")
            mine.select([ids[1], ids[4]])
            yield 50
            self.assertIn("Add to Playlist", menu_labels(mine.build_menu()))
            mine.on_extra("playlist:0")
            self.assertEqual(len(win.playlists[0].entries), 2)
        self.run_app(steps, results)

    def test_the_player_measures_listening(self):
        for i, name in enumerate(("One", "Two", "Three")):
            silent_mp3(self.music / f"{name}.mp3", 200, video_id=f"track{i}xxxxx", title=name)

        def steps(win):
            win.show_view("library")
            yield 50
            page, player, engine = win.library_page, win.player, win.player.engine
            shown = list(page.rows)
            page.rows[shown[1]].emit("activated")                     # the 2nd: plays it, then the 3rd
            yield 50
            self.assertEqual([t.id for t in player.queue], shown)
            self.assertEqual(player.current.id, shown[1])
            listen(win, 30)
            player.toggle()                                           # paused: time stops counting
            self.assertFalse(engine.playing)
            listen(win, 60)
            player.toggle()
            player._on_seek(None, None, 150.0)                        # a seek is not listening
            listen(win, 10)
            player.next()                                             # 40 s heard of 200: not a play
            self.assertEqual(player.current.id, shown[2])
            history = win.library.play_history()
            self.assertEqual([(h[0], h[2]) for h in history], [(shown[1], 40)])
            self.assertEqual(win.library.get(shown[1]).plays, 0)
            self.assertEqual(win.library.listen_totals()["measured"], 40)

            listen(win, 250)                                          # to the end: a play, then the queue ends
            yield 50
            self.assertIsNone(player.current)
            self.assertFalse(player.get_reveal_child())
            self.assertEqual(win.library.get(shown[2]).plays, 1)
            self.assertEqual(win.library.listen_totals(), {"measured": 40 + 199, "estimated": 0, "plays": 1})

            # Previous: back to the start of the track, then to the one before (in the list as now sorted)
            now = list(page.rows)
            page.rows[now[1]].emit("activated")
            listen(win, 5)
            player.previous()
            self.assertEqual((player.current.id, engine.position), (now[1], 0))
            player.previous()
            self.assertEqual(player.current.id, now[0])
            player.stop()

            # Choosing the system's music app instead: estimated, one full listen
            prefs = win.show_preferences()
            yield 100
            prefs.play_row.set_selected(1)
            self.assertEqual(Settings.load().play_in, "app")
            prefs.close()
            yield 50
            page.rows[shown[0]].emit("activated")
            yield 50
            self.assertIsNone(player.current)
            self.assertEqual(self.opened[-1][0], Path(win.library.get(shown[0]).path))
            totals = win.library.listen_totals()
            self.assertEqual(totals["estimated"], win.library.get(shown[0]).duration)
        self.run_app(steps)

    def test_a_link_goes_straight_to_downloading(self):
        link = "https://www.youtube.com/watch?v=vid9"

        def steps(win):
            from musiqiya.ui.download_dialog import DownloadDialog
            win.search_page.search(link)
            yield from self.wait_for(lambda: isinstance(win.last_dialog, DownloadDialog))
            self.assertEqual(self.backend.searches, [(link, "any")])
            self.assertEqual(win.last_dialog.track.id, "vid9")
            respond(win.last_dialog, "download")
            yield from self.wait_for(lambda: win.library.get("vid9") and win.library.get("vid9").on_device)
        self.run_app(steps, [online("vid9", "Linked")])

    def test_stars_tags_playlists_and_moving(self):
        a = silent_mp3(self.music / "Band - A.mp3", 180, video_id="aaaaaaaaaaa", title="A")
        b = silent_mp3(self.music / "Band - B.mp3", 240, video_id="bbbbbbbbbbb", title="B")

        def steps(win):
            from musiqiya.ui.track_dialog import TrackDialog
            self.assertEqual(win.stack.get_visible_child_name(), "search")
            win.show_view("library")
            yield 50
            row = win.library_page.rows["aaaaaaaaaaa"]
            self.assertTrue(row.more_button.get_visible())
            row.more_button.emit("clicked")
            yield 100
            dialog = win.last_dialog
            self.assertIsInstance(dialog, TrackDialog)

            # Stars and tags go into the file
            dialog.star_buttons[3].emit("clicked")
            yield 50
            self.assertEqual(filetags.read(a).rating, 4)
            self.assertEqual(win.library_page.rows["aaaaaaaaaaa"].stars.get_label(), "★★★★")
            dialog.tags_row.set_text("calm; Evening")
            dialog.tags_row.emit("apply")
            yield 50
            self.assertEqual(filetags.read(a).tags, ["calm", "Evening"])
            win.library_page.entry.set_text("evening")   # the filter finds tags
            yield 300
            self.assertEqual(list(win.library_page.rows), ["aaaaaaaaaaa"])
            win.library_page.entry.set_text("")
            yield 300

            # A new playlist, from the dialog
            dialog.new_playlist.set_text("Mix")
            dialog.new_playlist.emit("apply")
            yield 50
            m3u = self.music / "Playlists" / "Mix.m3u8"
            self.assertEqual(playlists.read(m3u).entries, [a])
            self.assertTrue(dialog.playlist_rows["Mix"].get_active())
            win.add_to_playlist(win.playlists[0], win.library.get("bbbbbbbbbbb"))

            # Moving the file keeps the playlist pointing at it
            dialog.move_to(self.tmp / "Moved")
            yield 50
            moved = self.tmp / "Moved" / a.name
            self.assertTrue(moved.is_file())
            self.assertEqual(playlists.read(m3u).entries, [moved, b])
            self.assertIn(str(self.tmp / "Moved"), self.settings.extra_folders)  # scanned from now on
            dialog.force_close()
            yield 50

            # Playlists tab: open, reorder, play
            win.show_view("playlists")
            yield 50
            page = win.playlists_page
            page.rows["Mix"].emit("activated")
            yield 300
            view = page.detail
            self.assertEqual([r.get_title() for r in view.entry_rows], ["A", "B"])
            view.move(1, -1)
            yield 50
            self.assertEqual(playlists.read(m3u).entries, [b, moved])
            self.assertEqual([r.get_title() for r in page.detail.entry_rows], ["B", "A"])
            win.play_playlist(page.detail.playlist)
            self.assertEqual(self.opened[-1], (m3u, False))

            # Moved outside the app (file manager): found on rescan, playlist repaired
            again = self.music / "Elsewhere" / b.name
            again.parent.mkdir()
            b.rename(again)
            win.rescan()
            yield 50
            self.assertEqual(playlists.read(m3u).entries, [again, moved])
            self.assertEqual(win.library.get("bbbbbbbbbbb").path, str(again))

            # Plays show the savings badge
            self.assertFalse(win.badge.get_visible())
            win.play(win.library.get("bbbbbbbbbbb"))
            listen(win, 300)                                             # to the end of its 3:59
            yield 50
            self.assertIsNone(win.player.current)                        # the queue ended
            self.assertTrue(win.badge.get_visible())
            self.assertIn("saved", win.badge.content.get_label())
            prefs = win.show_preferences("impact")
            yield 100
            self.assertEqual(prefs.impact_rows["plays"].get_label(), "1")
            self.assertEqual(prefs.impact_rows["video.data"].get_label(), savings.format_bytes(win.library.get("bbbbbbbbbbb").duration * 1100e3 / 8))
            prefs.country_row.set_selected(prefs.country_codes.index("PL"))
            yield 50
            self.assertEqual(win.grid.name, "Poland")
            self.assertEqual(Settings.load().country, "PL")
            prefs.close()
            yield 50
        self.run_app(steps)

    def test_plays_from_other_devices(self):
        silent_mp3(self.music / "Song.mp3", seconds=200, video_id="abcdefghijk", title="Song")
        folder = self.music / devicelog.FOLDER
        folder.mkdir()
        entry = {"kind": "listen", "at": 1766000000.0, "seconds": 180, "measured": 1, "counted": 1,
                 "video": "abcdefghijk", "file": "Song.mp3", "title": "Song"}
        (folder / "phone.jsonl").write_text(json.dumps(entry) + "\n" + json.dumps(entry) + "\n")

        def steps(win):
            song = win.library.get("abcdefghijk")
            self.assertEqual(song.plays, 2)                       # read at start
            self.assertTrue(win.badge.get_visible())
            win.play(song)
            listen(win, 120)
            win.player.stop()
            self.assertEqual(win.library.get("abcdefghijk").plays, 3)
            own = devicelog.LogFile(win.settings.device, win.library.log.path)
            self.assertEqual(own.path, folder / f"{win.settings.device}.jsonl")
            self.assertEqual([e["seconds"] for e in own.entries()], [120])
            prefs = win.show_preferences("impact")
            yield 50
            self.assertTrue(prefs.devices_group.get_visible())
            self.assertEqual([r.get_title() for r in prefs.device_rows],
                             [f"{win.settings.device} (this device)", "phone"])
            prefs.device_row.set_text("Desk Top")
            prefs.device_row.emit("apply")
            yield 50
            self.assertEqual(win.settings.device_name, "Desk-Top")
            self.assertTrue((folder / "Desk-Top.jsonl").exists())
            self.assertEqual(prefs.device_rows[0].get_title(), "Desk-Top (this device)")
            prefs.close()
        self.run_app(steps)

    def test_browsing_folders_and_tags(self):
        self.listen_view = "folders"
        chango = self.music / "Folklore" / "Chango Spasiuk"
        silent_mp3(chango / "10 Gratitud.mp3", seconds=60, title="Gratitud")
        silent_mp3(chango / "2 Kilometro 11.mp3", seconds=60, title="Kilometro 11")
        silent_mp3(self.music / "Folklore" / "Mercedes Sosa" / "Alfonsina.mp3", seconds=60, title="Alfonsina")
        silent_mp3(self.music / "Rock" / "Loud.mp3", seconds=60, title="Loud")
        silent_mp3(self.music / "Loose.mp3", seconds=60, title="Loose")

        def steps(win):
            page = win.library_page
            listing = lambda: ([r.entry.name for r in page.tracks.folder_rows],  # noqa: E731
                               [r.track.title for r in page.rows.values()])
            self.assertEqual(listing(), (["Folklore", "Rock"], ["Loose"]))
            self.assertEqual([b.get_label() for b in self._children(page.crumbs)], ["Musiqiya"])

            page.tracks.folder_rows[0].activate()                      # double-click: open Folklore
            yield 50
            self.assertEqual(listing(), (["Chango Spasiuk", "Mercedes Sosa"], []))
            self.assertEqual(win.settings.listen_folder, str(self.music / "Folklore"))
            page.tracks.folder_rows[0].open_button.emit("clicked")
            yield 50
            self.assertEqual(listing()[1], ["Kilometro 11", "Gratitud"])   # natural order: 2 before 10
            self.assertEqual([b.get_label() for b in self._children(page.crumbs)],
                             ["Musiqiya", "Folklore", "Chango Spasiuk"])
            next(iter(page.rows.values())).activate()                   # a song: it and the rest of its folder
            yield 50
            self.assertEqual([t.title for t in win.player.queue], ["Kilometro 11", "Gratitud"])
            self.assertTrue(page.go_up())
            yield 50
            page.play_all()                                             # the folder and everything below
            self.assertEqual([t.title for t in win.player.queue], ["Kilometro 11", "Gratitud", "Alfonsina"])
            page.play_all(shuffle=True)
            self.assertEqual(sorted(t.title for t in win.player.queue), ["Alfonsina", "Gratitud", "Kilometro 11"])
            win.player.stop()

            # A selected folder stands for its songs
            page.tracks.list.select_row(page.tracks.folder_rows[1])
            yield 50
            self.assertEqual([t.title for t in page.tracks.selected_tracks()], ["Alfonsina"])
            self.assertIn("Folder Tags…", menu_labels(page.tracks.build_menu()))
            dialog = page.edit_folder_tags(self.music / "Folklore")
            dialog.entry.set_text("argentina; chill")
            respond(dialog, "save")
            yield 50
            self.assertEqual(browse.read_folder_tags(self.music / "Folklore"), ["argentina", "chill"])

            # Filtering: by text or tags, the matching songs below, with their folder
            page.open_folder(self.music)
            page.entry.set_text("o")
            yield 400
            self.assertEqual(listing()[0], [])
            self.assertEqual(page.contexts[win.library.tracks(ALL, "alfonsina")[0].id], "Folklore/Mercedes Sosa")
            page.entry.set_text("")
            page.toggle_tag("chill", True)
            yield 50
            self.assertEqual(sorted(listing()[1]), ["Alfonsina", "Gratitud", "Kilometro 11"])
            page.toggle_tag("Mercedes Sosa", True)                      # all of them: folder name too
            yield 50
            self.assertEqual(listing()[1], ["Alfonsina"])
            page.set_tag_mode(browse.ANY_TAG)
            self.assertEqual(len(listing()[1]), 3)
            page.toggle_tag("chill", False)
            page.toggle_tag("Mercedes Sosa", False)

            # The song's dialog shows what it inherits
            dialog = win.open_track_dialog(win.library.tracks(ALL, "alfonsina")[0])
            self.assertIn("argentina (from Folklore)", dialog.inherited_row.get_subtitle())
            self.assertIn("folder names: Folklore, Mercedes Sosa", dialog.inherited_row.get_subtitle())
            dialog.close()

            # Tracks: one list, sorted as chosen
            page.set_view("tracks")
            page.set_sort("title")
            yield 50
            self.assertEqual(listing(), ([], ["Alfonsina", "Gratitud", "Kilometro 11", "Loose", "Loud"]))
            page.set_sort("title", reverse=True)
            self.assertEqual(listing()[1][0], "Loud")
            self.assertEqual((win.settings.listen_view, win.settings.track_sort), ("tracks", "title"))
        self.run_app(steps)

    @staticmethod
    def _children(widget):
        child, result = widget.get_first_child(), []
        while child is not None:
            result.append(child)
            child = child.get_next_sibling()
        return result

    def test_a_newer_version_is_shown_until_dismissed_or_switched_off(self):
        self.fetch.side_effect = None
        self.fetch.return_value = b'{"tag_name": "v99.0.0"}'

        def steps(win):
            yield from self.wait_for(win.update_notice.get_visible)
            self.assertIn("99.0.0 is available", win.update_notice.label.get_text())
            win.check_updates()                                 # already asked today
            yield 100
            self.assertEqual(self.fetch.call_count, 1)
            win.update_notice.dismiss.emit("clicked")
            self.assertFalse(win.update_notice.get_visible())
            self.assertEqual(Settings.load().dismissed_version, "99.0.0")
            self.fetch.return_value = b'{"tag_name": "v99.1.0"}'
            prefs = win.show_preferences()
            prefs.check_now.emit("clicked")
            yield from self.wait_for(lambda: prefs.version_row.get_subtitle() == "Version 99.1.0 is available")
            self.assertTrue(win.update_notice.get_visible())       # another version: shown again
            prefs.updates_row.set_active(False)
            self.assertFalse(win.update_notice.get_visible())
            win.settings.updates_checked_at = 0
            win.check_updates()
            yield 100
            self.assertEqual(self.fetch.call_count, 2)          # switched off: not asked
            self.fetch.side_effect = OSError("offline")
            prefs.check_now.emit("clicked")
            yield from self.wait_for(lambda: "offline" in prefs.version_row.get_subtitle())
            prefs.close()
            yield 50
        with mock.patch.dict(os.environ):
            os.environ.pop(updates.OFF, None)
            self.run_app(steps)

    def test_songs_asked_for_on_the_phone_are_downloaded(self):
        phone = WantedList(self.music, "phone")
        phone.add(online("aaaaaaaaaaa", "First"))
        phone.add(online("bbbbbbbbbbb", "Second"))

        def steps(win):
            notice = win.wanted_notice
            self.assertTrue(notice.get_visible())
            self.assertEqual(notice.label.get_text(), "2 songs were asked for on phone")
            self.settings.last_download_folder = str(self.tmp / "Elsewhere")    # not synced
            notice.button.emit("clicked")
            self.assertFalse(notice.get_visible())                      # on their way
            yield from self.wait_for(lambda: len(win.library.tracks(ON_DEVICE)) == 2)
            self.assertEqual({folder for _, folder, _ in self.backend.downloads}, {self.music})
            self.assertEqual(self.settings.last_download_folder, str(self.tmp / "Elsewhere"))
            win.rescan()
            self.assertFalse(notice.get_visible())
            phone.add(online("ccccccccccc", "Third"))
            win.rescan()
            self.assertIn("“Third” was asked for", notice.label.get_text())
            notice.dismiss.emit("clicked")
            win.rescan()
            self.assertFalse(notice.get_visible())
            self.assertEqual(len(self.backend.downloads), 2)
        self.run_app(steps)

    def test_over_the_space_limit_songs_go_only_if_agreed(self):
        for name in ("Loud", "Calm"):
            path = silent_mp3(self.music / f"{name}.mp3", seconds=5, title=name)
            os.utime(path, (1, 1))
        trashed = []

        def trash(path):
            trashed.append(path)
            path.unlink()

        def steps(win):
            with win.library.db:
                win.library.db.execute("UPDATE tracks SET added_at = 1, downloaded_at = 1")
                win.library.db.execute("UPDATE tracks SET plays = 3 WHERE title = 'Loud'")
            self.assertFalse(win.space_notice.get_visible())
            win.set_space_limit(100_000 / space.GB)
            yield from self.wait_for(win.space_notice.get_visible)
            dialog = win.review_space()
            self.assertEqual([t.title for t in dialog.chosen()], ["Calm"])      # the other one then fits
            self.assertEqual(trashed, [])
            dialog.checks[0][0].set_active(False)
            self.assertFalse(dialog.delete.get_sensitive())
            dialog.checks[0][0].set_active(True)
            dialog.delete.emit("clicked")
            self.assertEqual(trashed, [self.music / "Calm.mp3"])
            yield from self.wait_for(lambda: not win.space_notice.get_visible())
            self.assertEqual([t.title for t in win.library.tracks(ON_DEVICE)], ["Loud"])
        from musiqiya.ui.window import MainWindow
        with mock.patch.object(MainWindow, "trash", staticmethod(trash)):       # never your trash
            self.run_app(steps)

    def test_one_notice_at_a_time(self):
        def steps(win):
            win.forgotten_notice.show_text("Later")
            win.wanted_notice.show_text("First")
            self.assertEqual((win.wanted_notice.get_visible(), win.forgotten_notice.get_visible()), (True, False))
            win.wanted_notice.dismiss.emit("clicked")
            self.assertEqual((win.wanted_notice.get_visible(), win.forgotten_notice.get_visible()), (False, True))
            yield 50
        self.run_app(steps)

    def test_forgotten_songs_are_pointed_out_once_a_week(self):
        silent_mp3(self.music / "Old.mp3", seconds=5, title="Old")

        def steps(win):
            self.assertFalse(win.forgotten_notice.get_visible())        # it just arrived
            with win.library.db:
                win.library.db.execute("UPDATE tracks SET added_at = 1, downloaded_at = 1")
            win.suggest_forgotten()
            self.assertIn("Remember “Old”", win.forgotten_notice.label.get_text())
            win.forgotten_notice.button.emit("clicked")
            yield 50
            self.assertEqual(win.player.current.title, "Old")
            win.player.stop()
            win.suggest_forgotten()
            self.assertFalse(win.forgotten_notice.get_visible())        # next week
            win.settings.suggested_at = 0
            prefs = win.show_preferences()
            prefs.suggest_row.set_active(False)
            win.suggest_forgotten()
            self.assertFalse(win.forgotten_notice.get_visible())
            prefs.mix_row.set_active(True)
            self.assertTrue(Settings.load().mix_forgotten)
            prefs.close()
            yield 50
        self.run_app(steps)

    def test_storage_views(self):
        self.write(self.music / "Rock" / "Loud.mp3", 3000)
        self.write(self.music / "Jazz" / "Calm.mp3", 1000)

        def steps(win):
            library = win.library
            calm = next(t for t in library.tracks(ALL) if t.title == "Calm")
            library.record_play(calm.id)
            prefs = win.show_preferences("storage")
            yield from self.wait_for(lambda: getattr(prefs, "report", None) is not None)
            self.assertEqual(prefs.report.total_files, 2)
            self.assertIn("2 files", prefs.total_row.get_subtitle())

            def titles():
                rows, child = [], prefs.details
                stack = [child]
                while stack:
                    widget = stack.pop()
                    if hasattr(widget, "get_title") and widget is not prefs.details and widget.get_title():
                        rows.append(widget.get_title())
                    c = widget.get_last_child()
                    while c is not None:
                        stack.append(c)
                        c = c.get_prev_sibling()
                return rows

            prefs.set_storage_view("files")
            yield 50
            self.assertEqual(titles(), ["Calm", "Loud"])                  # most listened first
            prefs.set_storage_view("folders")
            yield 50
            self.assertEqual([Path(t).name for t in titles()], ["Jazz", "Rock"])
            first = prefs.details
            stack, buttons = [first], []
            while stack:
                widget = stack.pop()
                if hasattr(widget, "folder_button"):
                    buttons.append(widget.folder_button)
                c = widget.get_first_child()
                while c is not None:
                    stack.append(c)
                    c = c.get_next_sibling()
            self.assertEqual(len(buttons), 2)
            for button in buttons:
                button.emit("clicked")
            yield 50
            self.assertEqual({p for p, _ in self.opened}, {self.music / "Jazz", self.music / "Rock"})
            self.assertEqual({r for _, r in self.opened}, {False})        # folders open as themselves
            prefs.set_storage_view("total")
            yield 50
            self.assertEqual(len(titles()), 1)                             # the one music folder
            prefs.close()
            yield 50
        self.run_app(steps)


if __name__ == "__main__":
    unittest.main()
