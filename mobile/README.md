<img src="../icon.svg" alt="" width="64" align="right">

# Musiqiya on Android

Listen on the phone to the music Musiqiya downloaded on your computer, and see
one set of statistics for all your devices. This is a first version: it plays
and counts; searching and downloading stay on the computer for now.

## Install on the phone

1. On the phone, open this repository's
   [Releases](https://github.com/GluonTools/musiqiya/releases) page, find
   the latest **Musiqiya** and download `musiqiya-….apk`.
2. Open the downloaded file. Android asks once to allow installing apps from
   your browser (or file manager): allow it, then **Install**.
3. Start Musiqiya. Under **Settings**, press **Allow access to the music
   folder** and turn on *All files access* for Musiqiya: it needs it to read
   the synced music and the other devices' plays, and to write its own.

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
  tags); **Tracks** lists everything, sorted as you choose; **All** also
  shows tracks only on other devices. Tap a song to play it; the ones after
  it follow. ⏵ plays everything shown, ⤮ shuffles it. The tag button shows
  only songs with some tags, including the ones inherited from folders (see
  the computer's README).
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
(`src/musiqiya/mobile/`).

    cd mobile
    uv run flet build apk --arch arm64-v8a      # the APK lands in build/apk/

The first build downloads Flutter, a JDK and the Android SDK (several GB, into
`~/flutter`, `~/java` and `~/Android`). Install the APK on a phone connected
with USB debugging with `adb install build/apk/*.apk`.

### Releases

The workflow `.github/workflows/release.yml` builds the APK on GitHub and
publishes it, next to the computer's package, when a tag is pushed:

    git tag v0.1.1 && git push origin v0.1.1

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

- Searching and downloading on the phone. YouTube now needs a JavaScript
  runtime to download, which is hard to fit in an Android app; the plan is a
  "download later" list the computer downloads at the next sync.
- Stars, tags and playlists can be seen but not edited on the phone.
- Lock-screen and headphone controls.
