# Sensitivity Randomizer

Randomly changes players' mouse sensitivity through
[Raw Accel](https://github.com/RawAccelOfficial/rawaccel), to even out FPS parties.

- **Lobby:** a site (`lobby/`) where the host sets each player's range, and a tray
  app (`sensrand/tray.py`) that asks the site what its sensitivity should be.
- **Solo:** the original one-PC window (`run.bat`), described further down.

## Lobby

- The site picks each player's multiplier and the app checks in every second. The
  app only accepts a number from 0.1 to 10, so the site can't do anything else.
- Speeds are planned ahead (the current one and the next five, with start times), and
  the app and the site follow the same plan by the site's clock, so they change
  together. The app starts each change early by however long the driver takes.
- Players start switched off. Ctrl+Alt+F9 pauses and resumes.
- The host sees pausing, quitting, force-closing (the guardian process reports it)
  and lost contact (nothing heard for 10 seconds). A PC that is switched off or
  unplugged from the network can only show as lost contact.
- After 10 seconds without the site, the app restores normal speed.
- It can't detect someone changing their mouse DPI or in-game sensitivity.

Anyone can create a lobby. The join code only lets people join; the browser that
created the lobby holds the key that controls it.

Run the site: `DATA_DIR=./data python3 -m lobby.server`, or use the
Dockerfile (port 8080, state in `/data`). To point the app at another server, use
Settings in its window; the default is in `sensrand/core.py`.

Players can create, join and run lobbies in the app (`sensrand/window.py`) and see
everyone's status and range there. The site's page does the same from a phone.

### Updates

The installed `.exe` is a small launcher (`launcher.py`). The app itself (`sensrand/`)
is one signed file, `SensRandUpdate.bin`. It and the installer are on this repo's
[Releases](https://github.com/ryan-schunk/sens-randomizer/releases) page; the site only
says which version is newest and links there.

- On opening, the launcher asks the site for the newest version. If there is a newer one
  it downloads it from GitHub (about 26 KB) to `%LOCALAPPDATA%\sensitivity-randomizer\versions`; if
  not, or if the site doesn't answer, it runs what it has. It never updates while open.
- A version that crashes before its window has been up for two seconds is dropped, and
  the one before it runs. See `launcher.log` in the folder above.
- Merging to `main` publishes a release. The version number goes up only when `sensrand/`,
  `launcher.py` or `packaging/` changes.
- Updates are signed with the `UPDATE_KEY` GitHub secret. The launcher refuses anything
  else, whichever server it came from. **If that key is lost, everyone needs a new
  installer**, so keep a copy. It must never be on the web server.
- Changes to `launcher.py`, Python, the libraries or Raw Accel do need a new installer. If
  `sensrand/` depends on such a change, raise `RUNTIME` in `launcher.py`; older installs
  then tell people to get the installer.

`.github/workflows/build.yml` builds the installer and the update, publishes them
as a release, and builds the site's image. Raw Accel isn't in any of them: setup downloads
1.7.1 from its official GitHub release and checks the checksum.

**Not tested yet:** updates with the real mouse driver, installing on a PC without Raw
Accel, uninstalling, and any anti-cheat.

# Solo mode (one PC)

Every so often, picks a random multiplier and applies it to your mouse through
[Raw Accel](https://github.com/RawAccelOfficial/rawaccel). It works below the
game, so nothing is set up per game. Windows 10/11 and a mouse only.

> **Anti-cheat:** use this only on private servers with anti-cheat off, and close
> it before playing anything online. Raw Accel's authors say it works with some
> anti-cheats but can't promise it, and that doesn't cover an app that keeps
> changing its settings. Closing this app leaves the Raw Accel driver installed;
> uninstall it if a game objects to the driver itself.

## Install (once)

1. Install Python 3 from [python.org](https://www.python.org/downloads/windows/).
2. Download `RawAccel_v1.7.1.zip` from the
   [official release page](https://github.com/RawAccelOfficial/rawaccel/releases/tag/v1.7.1)
   (nowhere else) and extract it to a folder you'll keep.
3. Run `installer.exe` from that folder, then **restart the PC**.
4. Open `rawaccel.exe`, click **Apply** once, and close it. This saves the
   `settings.json` that the randomizer backs up. If Raw Accel won't open, its
   [guide](https://github.com/RawAccelOfficial/rawaccel/blob/master/doc/Guide.md#installation)
   lists two Microsoft runtimes it needs.
5. Copy this `sensitivity-randomizer` folder to the PC.

## Run the test

1. Double-click `run.bat`.
2. Click **Choose...** and pick the Raw Accel folder.
3. Set min, max and seconds between changes, then press **Start**.
4. **Ctrl+Alt+F9** starts and pauses, including from inside a game.

The big number is the current multiplier: 1.00x is your normal sensitivity. The
window stays on top, but exclusive fullscreen hides it, so use borderless.

Don't click Apply in Raw Accel while this is running. The two would overwrite
each other.

## Restore

Pausing or closing the window restores your original settings, which takes a
second or two. If the app crashes or is killed, a small helper process restores
them a few seconds later.

If your mouse still feels wrong, double-click **`restore.bat`**. If that fails
too, open Raw Accel and click Apply, or restart the PC (the driver forgets its
settings on restart).

## Uninstall

1. Close the app, run `uninstaller.exe` from the Raw Accel folder, and restart.
2. Delete this folder, the Raw Accel folder, and
   `%LOCALAPPDATA%\sensitivity-randomizer`.

## Details

- "Original settings" means Raw Accel's `settings.json`, which is only read,
  never changed. `writer.exe` can't read the driver's live settings, so if those
  differed from the file, restoring applies the file.
- Only each profile's `Output DPI` (Raw Accel's sensitivity multiplier) changes.
  It is scaled from your own value, so existing acceleration settings stay.
- Values are spread evenly by ratio: 0.5x is as likely as 2x. The interval can't
  go below 3 seconds because the driver waits a second on every change.
- The hotkey is `hotkey` in `%LOCALAPPDATA%\sensitivity-randomizer\config.json`
  (for example `ctrl+shift+p`). Restart the app after editing. Logs are there too.

## Tests

`python3 -m unittest` runs on Linux against a fake `writer.exe`.

**Not tested until it runs on Windows:**

- the real `writer.exe` and driver accepting the files this writes
- the sensitivity actually changing, on the desktop and in games
- the hotkey, especially inside fullscreen games or games run as administrator
- `run.bat`, `restore.bat`, and finding Python through them
- the helper restoring after Task Manager ends the app
- the single-instance lock, and the window staying above games
- whether any anti-cheat reacts
