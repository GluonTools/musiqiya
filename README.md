<img src="icon.svg" alt="" width="64" align="right">

# Musiqiya

<!-- footprint-ai:start -->
[![AI footprint](.footprint-ai/badge.svg)](.footprint-ai/SUMMARY.md)
<!-- footprint-ai:end -->

Find music on YouTube, download the sound only, and listen to it from your own
files. Musiqiya keeps track of what you listen to most, keeps stars, tags and
playlists inside the music files themselves, and shows how much data (and,
roughly, electricity and CO₂) listening locally saved compared to streaming.

## Install

On Ubuntu 24.04 or newer, Debian 13 or newer, and systems based on them (64-bit
Intel/AMD): download `musiqiya_…_amd64.deb` from the
[latest release](https://github.com/GluonTools/musiqiya/releases/latest) and
open it with your software installer, or in a terminal:

    sudo apt install ./musiqiya_*_amd64.deb

It brings everything it needs, yt-dlp and the JavaScript runtime it uses for
YouTube (Deno) included, and adds Musiqiya to the app menu (the command is
`musiqiya`). To update, install the newer file the same way; to remove it,
`sudo apt remove musiqiya` (your music and library stay).

YouTube changes often, and yt-dlp with it: if searches or downloads stop
working, install the latest release.

### Other ways

On other Linux distributions, with
[uv](https://docs.astral.sh/uv/getting-started/installation/), GTK 4,
libadwaita 1.5 or newer, ffmpeg, a C compiler and the GObject-introspection and
Cairo headers (to build PyGObject) installed:

    uv tool install --managed-python "git+https://github.com/GluonTools/musiqiya.git"
    musiqiya --add-to-menu

The second line adds it, with its icon, to the app menu
(`musiqiya --remove-from-menu` takes it out). `uv tool upgrade automatall-musiqiya`
updates it, yt-dlp included.

Or with the [Automatall](https://github.com/agussomacal/Automatall) manager,
which checks those for you: `automatall install musiqiya`.

All of them use the same settings and library; install it only one way, or it
appears twice in the app menu.

### On the phone

An Android version plays the music synced to the phone and shares its
statistics with the computers: see [mobile/README.md](mobile/README.md).

## How to use

The window has three tabs.

**Download**: find music and get it.

1. Type a song, artist or album, pick what you are looking for (Anything,
   Song, Artist, Album) and press **Search**. You can also paste a YouTube
   link: a video opens the download dialog straight away; a playlist or album
   lists its tracks, all selected.
2. Select tracks: click one, **Ctrl+click** to add or remove, **Shift+click**
   for a range, **Ctrl+A** for all. With the keyboard, Ctrl+arrows move
   without changing the selection and Ctrl+Space toggles.
3. Press **Download…** in the bar at the bottom (or right-click the
   selection). Choose the folder (the last one used is the default) and the
   format, then **Download**. Two downloads run at a time; the rest wait.
   **Save for Later** remembers tracks without downloading them.

**Listen**: the music you have, in two views.

- **Folders**: your music folder as in a file manager. Double-click a folder
  (or press ›) to open it; the path bar above goes back up, and so do
  Alt+← and Backspace. ▶ on a folder plays everything in it and below.
  Folders come first, then songs, in name order ("2 …" before "10 …", so
  albums play in order); the sort button can put the most played first.
- **Tracks**: every track in one list, **On device**, **Online** (saved, not
  downloaded) or **All**, sorted by plays, title, artist, date added, last
  played or length (and reversed).
- The filter box matches titles, artists, albums and tags; in Folders it
  shows the matching songs below the current folder, each with its folder.
- **Tags** shows only the songs with the tags you pick: all of them, or any.
  A song has its own tags (⋯ → Stars, Tags) and the ones it inherits from
  the folders above it: tags you give a folder (right-click it → **Folder
  Tags…**), and the folders' names themselves (listed apart, under "Folder
  names"). A folder's tags are kept in a hidden `.musiqiya-folder` file
  inside it, so they travel with it; moving a song elsewhere gives it that
  folder's tags instead. The song's ⋯ shows what it inherits.
- **Play All** and **Shuffle** play everything shown. Double-clicking a song
  (or its ▶) plays it in Musiqiya's own player, at the bottom of the window
  (play/pause, previous, next, seek, volume); the songs after it follow.
  Select several (a selected folder counts as all its songs) and press
  **Play** to play just those. A track that is not downloaded yet offers to
  download it instead.
- Right-click for **Open in Music App**, **Add to Playlist**, **Show in
  Folder** and **Stars, Tags, Move…**; the ⋯ button opens the same details:
  stars, tags, playlists, and moving the file to another folder.

**Playlists**: create, rename, reorder (up and down buttons), play in
Musiqiya or send to your music app, or delete (to the trash; the music stays).

In the menu: **Preferences** (music folder, download folder, audio format,
whether tracks play in Musiqiya or in your music app),
**Storage** (space used in total, by folder and by file, most listened first,
each with a button to open it in the file manager), **Listening and Savings**,
and **Rescan Music Folders**.

## Where things are kept

- Music: `~/Music/Musiqiya` by default (Preferences → Music folder); every
  folder you download or move music to is scanned too.
- Stars and tags: inside the audio files (FMPS_RATING, and POPM in MP3s, which
  most players read; tags in the Grouping field), so they travel with the
  files to other folders, machines and players. WebM and WAV files cannot hold
  them: Musiqiya keeps those in its library only.
- Playlists: `.m3u8` files in `Playlists/` inside the music folder, with paths
  relative to the playlist, so they keep working when synced to another
  machine. Playlists made by other apps in your music folders are listed too.
- Library (plays, what is saved for later): `~/.local/share/automatall/musiqiya/library.sqlite3`.
- Settings: `~/.config/automatall/musiqiya/settings.json`; thumbnails and
  grid figures: `~/.cache/automatall/musiqiya/`.

Files you move or rename in the file manager are recognised when you come
back to Musiqiya (by the YouTube address yt-dlp stores in each download, or
else by file name): they keep their plays, stars and tags, and playlists are
updated.

## Statistics on several devices

Each device writes what it listens to (and downloads) to a file of its own,
`.musiqiya/<device>.jsonl` inside the music folder, and reads the other
devices' files. Keep the music folder in step between your devices with any
sync tool (Syncthing, Sync Master, a USB stick) and plays, listening time and
savings add up across all of them; Preferences → Savings shows them by
device. A track listened to elsewhere but not synced here yet shows as
Online. The device's name (by default the computer's name) is in
Preferences → General → Listening.

Each file has a single writer and only grows, so syncing never conflicts.
Plays from before this existed are written to this device's file the first
time.

## Savings

Musiqiya's player measures listening time: only the seconds actually heard
count (pauses and skipping ahead with the seek bar do not). A track counts as
a play, for "most played", once you have heard half of it or four minutes,
whichever comes first, as Last.fm does. A track opened in another app cannot
be measured, so it counts as one full listen; Preferences → Savings shows
both figures apart. The badge in the header compares the listening time with
streaming the same music, two ways:

- audio only (YouTube Music, Spotify…), about 128 kbit/s;
- YouTube videos at 480p, about 1.1 Mbit/s.

Downloads are subtracted, so a track never played saved nothing. Electricity
is data × energy per GB (default 0.02 kWh/GB; published estimates range from
about 0.005 to 0.06, and you can change it), and CO₂ is electricity × the
carbon intensity of the electricity where you are, from
[Our World in Data](https://ourworldindata.org/grapher/carbon-intensity-electricity)
(refreshed monthly when online). The country comes from your time zone (with
GNOME's Automatic Time Zone on, that follows your location), or you can choose
it. The data figure is solid; electricity and CO₂ are orders of magnitude.

## Good to know

- Playing in Musiqiya stops when its window closes.
- Music played in another app without going through Musiqiya is not counted.
- Without ffmpeg, downloads keep YouTube's audio stream as it is (no MP3, no
  cover art).
- Only YouTube is supported.

## Roadmap

- **A space limit for the music folder.** Choose how much disk the music may
  take; when it is reached, Musiqiya proposes deleting the songs you play
  least, shows the list, and deletes nothing unless you agree. Starred songs
  and songs in playlists are kept.
- **Rediscover what you have.** From time to time, point out songs you have
  not listened to in a long time (or never), and optionally mix into what is
  playing other songs from your library that match it (same tags, artist or
  playlist neighbours).
- **Local recommendations.** From what you listen to most, suggest artists
  and songs you might like to search for online. Worked out on your computer
  from your own library and plays, with no account and nothing sent to a
  service.
- **More installers.** Windows and macOS; for Linux, an `.rpm`, a PKGBUILD, a
  Flatpak and ARM computers.
- **Updates by themselves** (an apt repository, rebuilt when yt-dlp changes)
  instead of downloading each release.
- On the phone: see [mobile/README.md](mobile/README.md#not-yet) (searching
  from the phone, editing stars, tags and playlists, lock-screen controls).

## Develop

    uv run musiqiya                              # run from a checkout
    python3 run_tests.py                         # the tests, headless (a fake YouTube: no network)
    uv run python tools/update_carbon_data.py    # refresh the bundled grid figures
    python3 packaging/build_deb.py --check       # build the .deb in dist/ and open it, headless
    python3 run_tests.py --packaged build/deb    # the tests, on what was packaged

Releases: set the version in `pyproject.toml`, `mobile/pyproject.toml` and
`src/musiqiya/__init__.py`, and push the tag `v<version>`
(`git tag v0.1.1 && git push origin v0.1.1`). The *Release builds* workflow
builds the `.deb` and the Android APK, tests the `.deb` on Ubuntu and Debian,
and publishes both in one release. About the APK, see
[mobile/README.md](mobile/README.md).
