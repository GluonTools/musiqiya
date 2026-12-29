**Computer** (Ubuntu 24.04 or newer, Debian 13 or newer, and systems based on
them; 64-bit Intel/AMD): download the `.deb` below and open it with your
software installer, or run:

    sudo apt install ./musiqiya_*_amd64.deb

It adds itself to the app menu. Other distributions:
[see the README](https://github.com/GluonTools/musiqiya#install).

**Android**: download the `…-arm64-v8a.apk` on the phone and open it to install
(the `…-armeabi-v7a.apk` is only for old 32-bit phones);
[more here](https://github.com/GluonTools/musiqiya/blob/main/mobile/README.md).

## New in 0.3.0

On the phone:

- Fixed: going back from a folder, or while a dialog was open, could leave an
  empty screen that only closing the app cured.
- Fixed: stars and tags could not be saved, and Musiqiya did not say why. It now
  tries whether it can write, and opens Android's “All files access” page if not.
- Folders open at once, however much music there is: looking for new music
  happens in the background.
- Songs and folders can be moved and deleted: long-press them.
- Press what is playing, at the bottom, for its stars, tags and playlists.
