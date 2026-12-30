# Changelog

What changed in each romm_tools release. The section for a version becomes the text of its GitHub
release. Newest first.

romm_tools continues two projects; their own changelogs are kept as they were:
[romm_sync (save sync)](docs/history/romm_sync-CHANGELOG.md), up to 2.11.0, and
[ROM Mapper (ROM folders)](docs/history/rom-mapper-CHANGELOG.md), up to 1.0.14.

## [Unreleased]

## [2.2.17] - 2026-12-30

Save sync catches up with five things amn-96's romm_syncthing_sync does well.

### New
- **States in core folders sync.** RetroBat keeps RetroArch states in `<system>/libretro.<core>/`, and
  RetroArch can sort by core (`<system>/Snes9x/`); both were skipped. States downloaded from RomM now go
  to the folder of the core that wrote them, so RetroBat finds them. The first sync after this update
  uploads the states it didn't see before.
- **DOSBox Pure (`Game.pure.zip`) and Dreamcast memory card (`Game.A1.bin`) saves** sync with their game.
- **Syncthing conflict copies** (`Game.sync-conflict-...srm`) are listed on the dashboard under *Syncthing
  copies*: use the copy or discard it. The one you don't keep is backed up.

### Changed
- **Two different copies without sync history always ask.** Before, a newer copy in the sync folder was
  uploaded without asking, and a state RomM has no hash for could be taken as already in sync.

### Fixed
- **A state overwritten with the same size and date is noticed** (some Android devices keep reporting the
  old date). Files are fingerprinted once more after this update.
- Two backups of the same file within one second no longer replace each other.

## [2.2.16] - 2026-12-24

### Fixed
- **Space:** rows saved while a size calculation was running were left without a size; they're now
  sized as soon as that run ends.

## [2.2.15] - 2026-12-24

### New
- **Disk images:** `.vhdx` files in a source folder are rows you can map like folders; the column
  gets a link `<name>.vhdx` to the image, which RetroBat Folder Switcher (1.11) mirrors out as the
  folder `<name>`.

## [2.2.14] - 2026-12-23

### Fixed
- The ROM folders page could stay on the old version after an update until a hard refresh: it's no
  longer cached.

## [2.2.13] - 2026-12-23

### New
- **Grouped columns:** `retrobat/sdcard`, `retrobat/usb`, ... collapse into one column that shows which
  places each folder is in, with each place's folders and size in the header, and a **Not in retrobat**
  filter.

### Fixed
- **Space:** a folder's `media/` is now sized too, on its own. Collections that keep their games in
  `media/roms` (like the WinUAE ones) showed only their small config files.

## [2.2.12] - 2026-12-22

### Improved
- **Space:** every folder gets a size, mapped or not. **Size new folders** sizes only folders without
  a size yet (and custom sets whose games changed) in seconds, and runs on its own after a save.

## [2.2.11] - 2026-12-21

### New
- **Frontends inside a folder:** a frontend's name can contain `/` (`retrobat/sdcard`,
  `retrobat/usb`), so each place gets its own column and total while the links stay under one folder.

## [2.2.10] - 2026-12-21

### New
- **Folders inside folders:** a row's name can sit inside another row's name (`TurboGrafx-16/CD`
  under `TurboGrafx-16`). The outer folder becomes a real folder with one link per file, and goes
  back to a single link when nothing is inside it any more.

## [2.2.9] - 2026-12-21

### New
- **Each frontend's column shows its size.** Under a frontend's name: how many folders it links and how big they are
  (from the last Space calculation), and what's left of the size you typed for it. It updates as you edit.
- **Frontends can share one media folder.** A media location that starts with `/` is a folder under the mapping
  folder, so `retrobat-sdcard`, `retrobat-drive` and `retrobat-network` can all link their media into
  `/retrobat/MEDIA_FULL`.

## [2.2.8] - 2026-12-21

### New
- **Space: how much each place needs, and whether it fits.** The new **Space** button on Frontend links adds up the
  folders mapped into each place (`SDCARD`, `DRIVE`...) per frontend, with custom sets counted by their picked games
  only. Type a place's size to see what's left or how much it's over, and each row shows its own size in the grid. It
  reads the library only when you click **Calculate sizes**, so it doesn't wake the disks by itself.

## [2.2.7] - 2026-12-21

### Removed
- **Import -custom folders** is gone from Frontend links. It was a one-time move from hand-made `<system>-custom`
  folders to custom sets; sets made with it keep working, and **+ Set** / **Edit games** are unchanged.

## [2.2.6] - 2026-12-21

### Improved
- **Custom sets can pick games inside `+` folders.** Folders like `+best` or `+translations` are categories: the
  picker lists the games inside them one by one, and the set gets its own `+best` folder with just the picked ones.
  Import -custom folders matches those games one by one too.

### Fixed
- **"(CD DOS)" or "(CD Windows)" in a name is no longer taken for a disc number**, so two editions of a game stay two
  games in the picker. "(CD 1)", "(Disc 2)" and "(Disc 1 of 3)" still group a game's discs.

## [2.2.5] - 2026-12-21

### Fixed
- **Import -custom folders suggests a match when the `-custom` game's title has extra words** (for example a
  subtitle the full folder's copy doesn't have). 2.2.4 missed those.

## [2.2.4] - 2026-12-21

### Fixed
- **Import -custom folders opens quickly on big folders.** Matching games by title compared every game with every
  other one, which took minutes for a folder with tens of thousands of games. It now takes a second or two.

## [2.2.3] - 2026-12-21

### Improved
- **Import -custom folders matches more games.** A game in a `-custom` folder without an exact twin in the full folder
  is now matched by its title, whatever its file type, region or punctuation. Likely matches (an edition, a subtitle)
  are listed for you to tick or untick, and games with no match can be left out of the set instead of blocking the
  whole system. A match takes the whole game, all discs included, and covers or notes in the `-custom` folder are
  ignored.

## [2.2.2] - 2026-12-21

### New
- **Custom sets: a smaller copy of a system without storing games twice.** On Frontend links, click **+ Set** next to a
  folder and pick the games (discs of one game are picked together). The set is its own row under the folder, so it can
  have the same name as the full folder somewhere else - for example all of GameCube in `NETWORK/gamecube` and a few
  games in `SDCARD/gamecube`. A resync builds it as a folder of links to the picked games, with a link to `media/` and a
  `gamelist.xml` that lists only those games.
- **Import -custom folders.** Turns `<system>-custom` folders into custom sets of `<system>`, with the games found in the
  full folder and the `-custom` row's names. Systems with games that exist only in the `-custom` folder are listed and
  left alone, and no folder on disk is deleted.

## [2.2.1] - 2026-12-09

### Fixed
- **No more "choose Arcade" warning for CPS1-3, Model 1 and System 16/32 folders your RomM already has.** RomM 5.5
  keeps those folders working and shows their games under Arcade by itself. Following the warning would have made
  RomM treat the games as new ones in a new folder. The ROM folders page now warns only for a folder RomM doesn't
  have yet.

## [2.2.0] - 2026-12-05

Ready for RomM 5.5 (in beta now), and still works the same on RomM 5.4. Existing setups keep working: settings, data
folder and stored files are unchanged.

### New
- **Saves converted for your emulator (RomM 5.5).** When RomM's newest save was written by a different emulator than
  the one set for the folder (Platforms → Options → Emulator), RomM 5.5 converts it (GBA, DS, Sega cartridge saves
  and more) and it's downloaded ready to load, without asking. A save RomM can't convert waits for your approval as
  before. States are never converted.
- **State uploads name this device** on RomM 5.5, the same as save uploads.

### Improved
- **Faster RomM library reads**: romm_tools asks RomM 5.5 to leave out the raw metadata from IGDB, ScreenScraper and
  the other providers, which it never uses.
- **Platform list for RomM pre-releases**: on a version like 5.5.0-beta.3, the platform list and folder aliases come
  from that exact version.

### Fixed
- **Saves kept in a RomM 5.5 save channel.** RomM 5.5 doesn't let a save in a channel be replaced. romm_tools used to
  upload the new copy as a separate save outside the channel (so RetroArch, Grout and the web player didn't get it),
  and RomM could refuse that too. It now uploads into the save's slot, which RomM keeps as the channel's next
  version.
- **Device list after pairing.** On RomM 5.5 the token from *Pair with RomM* only sees its own device, so RetroArch
  Cloud Sync and Grout devices went unnoticed. With a login also set, the device list is read with that login.
- **Arcade platforms on RomM 5.5**, which has platforms of its own for MAME, FinalBurn Neo, FB Alpha, Naomi, Naomi 2,
  Atomiswave, Chihiro, Triforce and Lindbergh, and moved CPS1-3, Model 1 and System 16/32 into Arcade:
  - save sync sends `mame`, `fbneo` and `fba` folders to those platforms when your RomM has them (Arcade on RomM 5.4,
    through RomM's own folder aliases). The built-in mapping no longer sends `mame` and `fba` to Arcade, and a saved
    mapping that still has exactly those defaults is updated once.
  - ROM folders writes `system.versions` lines only for boards your RomM has no platform for, and warns when a folder
    points at a platform RomM 5.5 retired.

## [2.1.1] - 2026-11-15

### Fixed
- The dashboard's *Finish setting up* list couldn't be closed while a step was left. **✕ Hide** now
  always closes it; it comes back only when a different step is left to do.

## [2.1.0] - 2026-11-15

Works alongside Grout on handhelds (NextUI, Knulli, Batocera, muOS), and an easier page to find your
way around. Existing setups keep working: settings, data folder and stored files are unchanged.

### New
- **Grout and NextUI save names.** A handheld with Grout uploads its saves to RomM under its own
  name: NextUI's `Game (USA).gba.sav` where RetroArch uses `Game (USA).srm`. romm_tools now treats
  `Game.srm`, `Game.sav` and `Game.gba.sav` of one game as the same save: a download is named the way
  the folder expects, and an upload updates the save the handheld made instead of adding a second one.
- **Save names per system** (Platforms → Options): Automatic (like the saves already in the folder),
  RetroArch (`.srm`), MinUI / NextUI (`.gba.sav`), Generic (`.sav`) or RomM's name.
- **Grout** as a *Synced by* choice on the Platforms page, for a handheld whose saves folder is also
  shared with this app through Syncthing. The dashboard shows a note when RomM knows a Grout device.
- **Getting started**: on a new install the dashboard lists what's left to do (RomM connected, system
  folders found and matched, plus the optional device registration and Syncthing), each with a button.
- **Settings tabs**: Sync, RomM, Emulators, Syncthing, Notifications and Access (`#settings/romm` opens
  one directly).

### Improved
- **Menu**: grouped into Dashboard, Saves ▾ (Saves, Platforms, Devices, Recycle bin), ROMs ▾ (Frontend
  links, RomM library, Game names), Logs and Settings. On a phone it's one ☰ button instead of a row
  that scrolled off the screen. The ROM folders pages have the same top bar, with the connection and
  **Sync now**.
- **Dashboard**: shorter. The game cards moved to the Saves page (**Cards**); clicking a system opens
  the Saves page for it, and the counts (*unmatched*, *in sync*, *conflicts*, *failed*) open the
  matching list.
- **Saves page**: opens on *Not in sync* when anything isn't, and a file marked *Different* says what the
  next sync does with it (uploads, downloads, or asks you).
- **Platforms page**: folders without a platform come first; who syncs a folder, its save names and its
  emulator are under one **Options** button, with a chip on the row when they're not the default.
- **Settings**: times are a number and a unit (10 minutes) instead of seconds; fields for the other sync
  mode are hidden; notifications are saved with **Save settings** like everything else.
- **Devices page**: each device is labelled (this app, Grout, RetroArch), and one game's save is one row
  even when devices name it differently.
- **ROM folders**: with no frontend yet, the grid explains how to add one; the storage paths are folded
  into one line.
- Built-in folder names for NextUI: `mgba`, `supa`, `sgb`, `gg`, `sms`, `pce`, `pkm`, `ws`/`wsc`,
  `lynx`, `p8`.

### Fixed
- PC Engine folders (`pcengine`, `pc-engine`, `tg16`, `turbografx`…) were mapped to the PC Engine **CD**
  platform; they now point at TurboGrafx-16/PC Engine (`tg16`), and `pcenginecd` at the CD system. A
  saved mapping that still has the old entries is fixed at startup.
- The RetroArch Cloud Sync check could skip RomM's device list during the first hour after the host
  started.

## [2.0.0] - 2026-11-15

Ready for RomM's own device sync and RomM 5.5, saves of standalone emulators, and a tidier app
underneath. Existing setups keep working: settings, data folder and stored files are unchanged.

### New
- **romm_tools is a RomM device** (RomM 5.4+). It registers itself as *romm_tools on <host>* and sends
  its device id with uploads and downloads. RomM then knows which version this app last synced: if a
  save changed on RomM in the meantime, RomM refuses the upload and you're asked instead of anything
  being overwritten. Settings → RomM connection; `DEVICE_SYNC=off` turns it off.
- **Pair with RomM instead of an API token** (RomM 5.4+): Settings → RomM connection → *Pair with RomM*,
  then approve the short code in RomM. RomM issues a token for this device; *Forget pairing* goes back
  to the login from the container settings.
- **Standalone emulators** (Settings → Standalone emulators): DuckStation memory cards, PCSX2 memory
  cards, Dolphin GameCube saves and PPSSPP save folders. Per-game saves sync as RomM saves (matched
  by title, or linked by hand); cards shared by many games sync as RomM memory cards. PPSSPP folders
  use RomM's own `PSP-<folder>.zip` name, so RetroArch Cloud Sync and romm_tools share them.
- **Devices page**: for each save, which device last synced it and whether it has the newest version
  (from RomM), plus your Syncthing devices.
- **RetroArch Cloud Sync**: each system on the Platforms page can be synced by romm_tools, left to
  RetroArch Cloud Sync, or not synced. The dashboard warns when RetroArch Cloud Sync also uploads
  saves for games romm_tools syncs, which can make saves bounce back and forth.
- **Emulator per system** (Platforms page): sent to RomM with uploads; the Saves page shows which
  emulator wrote RomM's copy, and a download written by a different emulator waits for your approval.
- **gamelist.xml through RomM**: on the RomM library page, `config.yml` can tell RomM to take names
  from your gamelists first and to write gamelists after scans; the Game names page can ask RomM to
  write `gamelist.xml` files now.

### Improved
- **RomM 5.5**: saves held by RomM 5.5's save snapshots can't be replaced in place; romm_tools then
  uploads the new copy as the next version instead of failing.
- RomM's download receipts are sent after each download, so RomM's device list stays right.
- **One platform list** for both parts: the built-in list, RomM's GitHub, and your own RomM's list of
  supported platforms (always right for your RomM version).
- A different content hash on RomM counts as a change even within the same second.
- The menu moves to its own row on narrower screens instead of being cut off.

### Changed
- ROM folders runs on the same web framework as the rest of the app (FastAPI); Flask and a2wsgi
  are no longer needed. Addresses and behaviour are unchanged.
- Under the hood: one RomM client for both parts, one shared stylesheet, the save sync engine and the
  ROM folders server split into smaller modules, and unused code from the original one-way sync removed.

## [1.0.3] - 2026-10-31

### Improved
- **Looks like RomM.** Buttons, text fields, drop-downs, checkboxes, tables and tags on every page
  now look and behave like RomM's own: RomM's checkboxes with the purple fill, fields with RomM's
  hover and focus glow, RomM's drop-down arrow, tables with RomM's small uppercase headers and row
  highlight, and RomM's flat buttons. The Frontend links, RomM library and Game names pages now
  match the save sync pages.

### Changed
- Example addresses in the settings, Unraid template and docs read `http://YOUR-SERVER:8384`.

## [1.0.2] - 2026-10-31

### New
- **Game names** page (menu: *Game names*, `/roms/#names`): RomM's name for each game next to the
  name in your frontend's `gamelist.xml` (ES-DE, Batocera, RetroBat, Knulli). Where they differ, give
  RomM the gamelist's name, type your own, or keep RomM's - one game or many at once, with
  **Undo last rename**. Only the name shown in RomM changes; files and gamelists aren't touched, and
  RomM keeps the new name when it scans again.
- The gamelists are read from the platform folders of the RomM library page and their subfolders
  (a gamelist in `snes/Hacks/` counts for the games in `Hacks/`); folders without one are skipped and
  listed. Gamelists kept elsewhere (ES-DE's `gamelists` folder) can be added on the page.
- Renaming needs a RomM API token with write access to ROMs (`roms.write`) or a RomM login.

## [1.0.1] - 2026-10-27

### Fixed
- Runs on Python 3.10 and 3.11 outside Docker, as the README says: a log line in save sync needed
  Python 3.12. The Docker image (Python 3.13) wasn't affected.

## [1.0.0] - 2026-10-27

The first romm_tools release: **romm_sync** (save sync, sireteanu/romm_syncthing_sync 2.11.0, based
on [romm_syncthing_sync](https://github.com/amn-96/romm_syncthing_sync) by amn-96) and **ROM Mapper**
(ROM folders, sireteanu/rom-mapper 1.0.14) in one container. Everything both did before works the
same.

### New
- **One container, one web page.** Save sync's pages (Dashboard, Saves, Platforms, Recycle bin) and
  ROM Mapper's (now **Frontend links** and **RomM library**, at `/roms/`) share one menu, one port
  (8080), one look (RomM's colours, light and dark) and the theme switch.
- **Use either part on its own.** `SAVE_SYNC` (`auto`, `true`, `false`) and `ROM_FOLDERS` (`true`,
  `false`). With `auto`, save sync runs once a RomM address or sync folder is set; a container set up
  only for ROM folders opens on Frontend links and hides the save sync menu items.
- **Missing save sync settings no longer stop the container.** The problem is shown on the ROM
  folders page and in the log, and ROM folders keeps running.
- **The password covers everything.** `WEB_USERNAME` / `WEB_PASSWORD` (or the Settings page) now
  also protect the ROM folders pages.
- **One log.** ROM folders' scans and resyncs appear on the **Logs** page and in
  `/data/logs/romm_tools.log`, next to save sync.
- **Newer RomM platforms in the RomM library picker**, from the platform catalog save sync downloads
  from RomM's GitHub, on top of ROM Mapper's built-in list.
- **Frontend links belong to your share's user.** The container runs as root (for save sync); with
  `PUID` / `PGID` set, every link and folder ROM folders makes is handed to that user.
- **Unraid:** one template, `unraid/romm-tools.xml`, with the emulation folder and ROM folders
  settings added; or `unraid/docker-compose.yml` for Compose Manager.
- Docker image `ghcr.io/sireteanu/romm_tools` (amd64 + arm64). Every push to `main` is tested and
  released; the release text comes from this changelog.

### Changed
- ROM folders' settings and mapping live in the app data folder (`/data`) with save sync's;
  `CONFIG_DIR` still points them elsewhere. The page moved from port 8085 to `/roms/` on port 8080,
  and the one-off resync is `docker exec romm-tools python romm_tools.py --resync`.
- `SRC_BASE` and `DEST_PATH` have no defaults any more: set them, or the source folders in the page.
- Notification titles, the log file and the zip download are named romm_tools. Save sync's stored
  files (`romm_sync_state.json`, `platform_mapping.yaml`, backups, recycle bin) keep their names, so
  an existing `/data` folder carries on.

### Moving over
- From **romm_sync**: point `/data` at its app data folder - history, approvals, backups, recycle
  bin, settings and platform mapping are picked up as they are.
- From **ROM Mapper**: copy `rom-mapper-mapping.json`, `rom-mapper-state.json` and `romm-mapper.json`
  into the app data folder (or set `CONFIG_DIR` to the old config folder) and mount the same
  emulation folder at the same path.
