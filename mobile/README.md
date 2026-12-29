<img src="../icon.svg" alt="" width="64" align="right">

# Musiqiya on Android

Listen on the phone to the music Musiqiya downloaded on your computer, and see
one set of statistics for all your devices. You can also find songs on the
phone and have the computer download them.

## Install on the phone

1. On the phone, open this repository's
   [Releases](https://github.com/GluonTools/musiqiya/releases) page, find
   the latest **Musiqiya** and download `musiqiya-…-arm64-v8a.apk`. (Only if
   Android says it is not compatible, on an old 32-bit phone: the one ending
   in `armeabi-v7a`.)
2. Open the downloaded file. Android asks once to allow installing apps from
   your browser (or file manager): allow it, then **Install**.
3. Start Musiqiya. It opens Android's *All files access* page: turn it on for
   Musiqiya, which needs it to read the synced music and the other devices'
   plays, and to write its own, stars and tags. While it is off, a red note on
   the Listen screen has an **Allow** button.

To get new versions automatically, add `https://github.com/GluonTools/musiqiya`
to [Obtainium](https://obtainium.imranr.dev/).

## Sync the music folder

The app plays every song in the phone's `Music` folder, and shares its
statistics through `Music/Musiqiya` (Settings can change it). Keep that
folder in step with the computer's music folder (`~/Music/Musiqiya`):

- **Syncthing** (wireless, automatic): share the computer's folder with the
  phone and accept it on the phone into `Music/Musiqiya`. On Android, use the
  community "Syncthing-Fork" from F-Droid.
- **Sync Master** (with a cable): plug the phone in, register it as a PHONE
  device, and sync the `Musiqiya` folder both ways.

The music, playlists, stars and tags travel with the files. Plays travel in
`.musiqiya/<device>.jsonl`, one file per device: keep that hidden folder in
the sync. The app looks for new music and plays every time you come back to
it (↻ does it too); Settings shows where it looked and how many songs it
found.

## What it does

- **Listen**: **Folders** browses the phone's Music folder (tap a folder to
  open it, Back or ← to go up, ▶ to play all of it, long-press to give it
  tags, move it or delete it); **Tracks** lists everything, sorted as you choose; **All** also
  shows tracks only on other devices. Tap a song to play it; the ones after
  it follow. ⏵ plays everything shown, ⤮ shuffles it. The tag button shows
  only songs with some tags, including the ones inherited from folders (see
  the computer's README).
- **Long-press a song**, or press the one playing at the bottom, to give it stars
  and tags, add it to playlists, move it to another folder or delete it.
  **Listen → Playlists** shows them: open one to play, rename or delete it;
  long-press a song in it to move it. All of it is kept in the music folder, so
  it reaches the computer with the next sync.
- **Find** searches YouTube (or takes a link). Tap a song to ask for it: after
  the next sync, Musiqiya on the computer offers to download it, and the sync
  after that brings it to the phone.
- **Lock screen and headphones**: what is playing, with pause, next, previous
  and seek. Unplugging the headphones pauses.
- **Settings → Listening** can mix songs you have not played in a long time into
  what is playing, or play only those.
- Listening is measured as on the computer: only what you hear counts, and a
  track counts as a play after half of it or four minutes. A song stopped or
  paused midway counts for what was heard, even if Android closes the app
  meanwhile (it is recorded the next time the app starts).
- Settings → **What Musiqiya sees** ends with the player's latest events; if a
  folder stops playing after one song, they say why.
- **Statistics**: plays and listening time, per device too, and the data,
  electricity and CO₂ saved by not streaming.
- **Settings**: the music folder and this device's name (`phone` by default;
  it names its file in `.musiqiya/`).

## Build it yourself

The app is written in Python with [Flet](https://flet.dev). `app/musiqiya`
is a link to `../src/musiqiya`: the phone uses the desktop app's code for the
library, tags, playlists, statistics and savings, and adds its own screens
(`src/musiqiya/mobile/`). `media_controls/` is a small Flet extension, in Kotlin,
for the lock screen and headphones.

Most of an APK is not the app but what runs it: Flutter, Python and their
libraries (on Linux the system has them already). So there is one APK for each
kind of processor, with its libraries compressed.

    cd mobile
    uv run flet build apk --arch arm64-v8a      # the APK lands in build/apk/

The first build downloads Flutter, a JDK and the Android SDK (several GB, into
`~/flutter`, `~/java` and `~/Android`). Install the APK on a phone connected
with USB debugging with `adb install build/apk/*.apk`.

### Releases

The workflow `.github/workflows/release.yml` builds the APK on GitHub and
publishes it, next to the computer's package, when a tag is pushed:

    git tag v0.2.0 && git push origin v0.2.0

Android installs an update only when it is signed with the same key as the
installed app. Create a key once and store it in the secrets (for GluonTools
they are organization secrets, shared with this repository)
(without it every release has a throwaway key, and the app must be uninstalled
before each update, losing its settings):

    keytool -genkeypair -v -keystore musiqiya.jks -alias musiqiya \
        -keyalg RSA -keysize 2048 -validity 10000
    gh secret set MUSIQIYA_KEYSTORE --org GluonTools --repos musiqiya < <(base64 -w0 musiqiya.jks)
    gh secret set MUSIQIYA_KEYSTORE_PASSWORD --org GluonTools --repos musiqiya   # the password chosen above

Keep `musiqiya.jks` and its password somewhere safe and out of the
repository.

## Not yet

- Downloading on the phone itself: YouTube needs a JavaScript runtime for it,
  which is hard to fit in an Android app. The computer does it (see **Find**).
- A space limit, and pointing out forgotten songs once a week, as on the
  computer.
