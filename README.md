# Sensitivity Randomizer

Keeps changing players' mouse sensitivity, to even out FPS parties. The host picks how
slow and how fast everyone can go. It works below the game, so there is nothing to
set up per game.

## Install

One installer, for everyone, on Windows 10 or 11:

1. Download **[SensRandSetup.exe](https://github.com/ryan-schunk/sens-randomizer/releases/latest/download/SensRandSetup.exe)**
   and run it.
2. Restart the PC.

That's everything. Setup also downloads [Raw Accel](https://github.com/RawAccelOfficial/rawaccel),
which does the actual speed change, from its official release page and installs its mouse
driver. If a Raw Accel window asks you to press a key, press one. After that the app updates
itself when you open it.

**If you get a warning:** in Chrome, choose **Keep**. In Windows, choose **More info**, then
**Run anyway**. New apps that aren't signed get these prompts. If Windows names a virus or
removes the file, stop and tell your host.

> **Anti-cheat:** only play on servers with anti-cheat off, and uninstall this before playing
> games that have anti-cheat. Closing the app leaves the mouse driver loaded. Nothing here has
> been tested with any anti-cheat.

## Play

Open **Sensitivity Randomizer** from the Start menu. It stays in the system tray.

- **Join a party:** enter your name and the join code.
- **Host a party:** press **Create lobby** and share the code. Drag the ends of
  the lit bar to set the slowest and fastest speed for everyone, set how often speeds change,
  then press **Start all**. You can also host from a phone at
  [sens.ryanschunk.com](https://sens.ryanschunk.com).
- **Play alone:** create a lobby, keep the code to yourself, and press **Start all**. This
  needs an internet connection too.

The app counts down to your next change, but nobody can see what it will be, the host
included. **Mini** shrinks the window to your speed and the countdown, on top of the game;
drag it wherever you like. Games in exclusive fullscreen cover it, so use borderless.

**Ctrl+Alt+F9** pauses and resumes, including from inside a game. 1.00x is your normal speed.
Don't click Apply in Raw Accel while the app is running; the two would overwrite each other.

The host can see when someone pauses, quits, closes the app by force or loses contact. The app
can't detect someone changing their mouse DPI or in-game sensitivity.

## Get your normal speed back

Pausing or quitting restores it within a second or two. If the app crashes or is killed, a
helper restores it a few seconds later. After 10 seconds without the site, the app restores it
too.

If your mouse still feels wrong, open **Restore mouse speed** from the Start menu, or restart
the PC.

## Uninstall

Quit the app from the tray, uninstall **Sensitivity Randomizer** in Windows Settings under
Apps, then restart. This also removes the Raw Accel driver, unless you had Raw Accel before.

---

# For developers

Nobody needs this part to play.

## How it works

- **The site** (`lobby/`) picks each player's multiplier, always within the lobby's one range. **The app** (`sensrand/tray.py` and
  `window.py`) checks in every second and applies it through Raw Accel's `writer.exe`. It only
  accepts numbers from 0.1 to 10, so the site can't do anything else.
- Speeds are planned ahead with start times, and the app and the site follow the same plan by
  the site's clock, so they change together. The app starts each change early by however long
  the driver takes.
- So that nobody can look ahead, the site only sends a speed shortly before it starts: 12
  seconds to that player's own app, which has to act on it and to ride out a short
  disconnection, and 2.5 seconds to everything that shows it. Neither is ever displayed.
- Values are spread evenly by ratio: 0.5x is as likely as 2x. The interval can't go below
  3 seconds because the driver waits a second on every change.
- Lost contact means nothing heard for 10 seconds. A PC that is switched off or unplugged from
  the network can only show as that.
- Anyone can create a lobby. The join code only lets people join; the app or browser that
  created the lobby holds the key that controls it.
- When something goes wrong, the lobby sees the error without any file paths, since those often
  hold a Windows user name. The full error stays in `app.log` on that PC.
- Behind a proxy that sets `X-Forwarded-Proto`, the site only works over https.
- "Normal speed" means Raw Accel's `settings.json`, which is only read, never changed.
  `writer.exe` can't read the driver's live settings, so if those differed from the file,
  restoring applies the file. Only each profile's `Output DPI` is scaled, so existing
  acceleration settings stay.
- Settings and logs are in `%LOCALAPPDATA%\sensitivity-randomizer`. The hotkey is `hotkey` in
  `config.json` there (for example `ctrl+shift+p`); reopen the app after editing.

## Releases and updates

The installed `.exe` is a small launcher (`launcher.py`). The app itself (`sensrand/`)
is one signed file, `SensRandUpdate.bin`. It and the installer are on this repo's
[Releases](https://github.com/ryan-schunk/sens-randomizer/releases) page; the site only
says which version is newest and links there.

- On opening, the launcher asks the site for the newest version. If there is a newer one
  it downloads it from GitHub (about 26 KB) to `%LOCALAPPDATA%\sensitivity-randomizer\versions`;
  if not, or if the site doesn't answer, it runs what it has. It never updates while open.
- A version that crashes before its window has been up for two seconds is dropped, and
  the one before it runs. See `launcher.log` in `%LOCALAPPDATA%\sensitivity-randomizer`.
- The key is only given to the build's `sign` job, which installs nothing. The outside packages
  and actions the build uses are pinned to exact versions (`packaging/requirements.txt`,
  `packaging/build-tools.txt` and `build.yml`), so they only change when someone changes them.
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

## Run from source

- **Tests:** `python3 -m unittest`. They run on Linux too, against a fake `writer.exe`.
- **Site:** `DATA_DIR=./data python3 -m lobby.server`, or use the Dockerfile (port 8080, state
  in `/data`). To point the app at another server, use Settings in its window; the default is
  in `sensrand/core.py`.
- **Offline window:** `run.bat` opens the original one-PC window, which needs no site. It uses
  your own Python 3 and Raw Accel 1.7.1 (installed, with Apply clicked once), and `restore.bat`
  is its restore command. It isn't part of the installed app.

## Not tested yet

Updates with the real mouse driver, installing on a PC without Raw Accel, uninstalling,
exclusive fullscreen, games run as administrator, and any anti-cheat.
