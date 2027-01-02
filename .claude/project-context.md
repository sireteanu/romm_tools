# Project context: how romm_tools got here and how the owner uses it

Background for Claude sessions, gathered from the owner's conversations with Claude (Oct 2026 - Jan 2027).
CLAUDE.md has the rules; this file has the why, the owner's way of working and what's still open. The
owner's real addresses, shares and paths are deliberately **not** here (public repo, CLAUDE.md Privacy):
they're in the owner's own `CLAUDE.local.md` (git-ignored) or their Claude memory. Use placeholders.

## Working with the owner
- **Plan first for improvements.** For "any improvements / what would you change" questions, give a short
  list and wait for a yes before building. Clear bug fixes and explicit requests can go straight ahead.
- **Every change is released.** The owner wants each update pushed to `main` (which releases it). Push
  only what they asked for; dev-only changes get `[skip release]`. Ask before raising `VERSION`.
- **Ask only when something is genuinely unclear**; otherwise pick the sensible default and say so.
- **Credit the original authors** (amn-96 for save sync; ideas taken from other projects get a NOTICE.md
  line). Other projects' GPL/AGPL code (RetroBridge, RomM's frontend) is never copied: rewrite, credit.
- **Disks must stay asleep** (Unraid array): no background reads of ROM or save folders beyond what
  CLAUDE.md allows; size calculations and scans only on demand or on the owner's schedule.
- **Copy, don't move** the owner's originals; back up before destructive changes; confirm deletions.
- **Files the app creates for the owner are world-writable** (they asked for 0777 on synced files/links).
- Say plainly when something was only tested against the mock RomM, not the owner's real server.
- Replies in plain words, short; the owner reads on a phone as often as on a PC.

## History (what each part is and why)
- **Save sync** started as a fork of amn-96/romm_syncthing_sync (MIT) to add a web UI, two-way sync with
  approvals and conflicts, recycle bin, backups, version history, notifications (Pushbullet and others).
- **ROM folders** started as rom-mapper: per-frontend folders of links into one ROM library, and the
  RomM library mapping (which folder is which RomM platform, volume lines + config.yml for RomM).
- **Oct 2026:** both merged into romm_tools (history kept with a subtree merge). Old repos
  (rom-mapper, romm_syncthing_sync) are archived with a pointer here. Don't use or update them.
- **Nov 2026:** Game names page (rename RomM games from EmulationStation `gamelist.xml`, incl.
  subfolders up to 4 deep); RomM-styled UI (rewritten from scratch, RomM is AGPL); 2.0 (RomM 5.4 devices,
  pairing, standalone emulators, FastAPI everywhere); 2.1 (Grout/NextUI save names, grouped menu).
- **Dec 2026:** 2.2.0 for RomM 5.5 (held saves upload into the save's `slot`, device list read with the
  configured login, arcade slug split, `with_provider_metadata=false`, `device_id` on states, save
  conversion via `core=`) - all backwards compatible with 5.4. Then custom sets, space calculator, media
  sizes, frontend names with `/` (places inside a frontend), grouped columns, `.vhdx` rows, and 2.2.17
  (core folders incl. RetroBat `libretro.<core>`, `.pure.zip` / `.A1.bin`, Syncthing conflict copies,
  always ask without history, ctime change detection - ported from upstream 3.2.0 with credit).
- **Jan 2027:** `.claude/` workspace (settings, hook, /test /demo /romm-check /release).

## How the owner's setup uses it (placeholders; real values in CLAUDE.local.md)
- One Unraid server runs RomM (latest release, not pinned; Compose Manager stack with MariaDB),
  romm-tools (compose stack, web UI on a port of its own), Syncthing, and a RetroArch streaming container.
- **Save sync:** RetroBat on a Windows PC syncs through Syncthing. Saves and states now share one folder
  (`ALL_SYNC_FOLDER`, merged in Nov 2026). Batocera (in a VM on a handheld) may be added later, same
  layout. Handhelds with Grout sync with RomM directly. romm_tools is paired with RomM (device token), so
  the compose file needs no API token.
- **ROM folders:** one ROM library (`/path/to/roms/<system>`, zipped No-Intro/curated sets; organisation
  matters more than getting more games). Frontends mapped as columns: `retrobat/sdcard`,
  `retrobat/drive`, `retrobat/usb`, `retrobat/network` (+ shared `retrobat/media`), knulli, nextui,
  spruceos, zyperos. The links folder lives in the app's data folder (`/data/rom-links`, on SSD/cache),
  not on the array, so listing it never wakes disks or triggers cache_dirs.
- **retrobat-folder-switcher** (the owner's Windows app) copies the RetroBat columns out of the links
  folder over the network with robocopy (`/MIR /XD media`, media copied separately) and mirrors
  `.vhdx` rows out as folders. Changing a column's folder name means updating its job sources too.
- **Custom sets replaced `<system>-custom` copies** (Dec 2026, fuzzy-matched). `mame` and `scummvm` stay
  as `-custom` folders. `-custom` folders and SquashFS packs are never handed to RomM.
- `<system>-retrobat.zip`: Windows-only systems with huge file counts, zipped on purpose; unzipped by hand.
- Don't change the `scummvm` ROM folder without asking.
- RomM library mapping examples the owner set up: `win311` -> `win3x`, `win98` -> `win9x` (subfolders
  as categories, `_saves_` excluded); DOS games shared between RomM (in-browser) and RetroBat.
- BIOS packs are kept on the PC per frontend; romm_tools doesn't handle BIOS (yet).

## Open items and ideas (not started unless the owner says so)
- **2.2.18 double-click fix** on Frontend links (a real space after `span.name`, the next element's left
  margin cut to 2px; not `user-select: none`). Built in a Dec 31 session but never committed - redo it.
- **ZyperOS saves** (Jan 2027, asked): battery saves are RetroArch-style `.srm` (+ `.rtc`) in `Saves/`
  or `Saves/<system>/` with ZyperOS Sync; PSP in `Saves/PSP/SAVEDATA`. States are
  `.userdata/shared/.zyperos/<system>/<rom file>.<slot>.state` (slots `auto`, 1-6, `undo`; `.bmp`
  previews) in ZyperOS's own `DIATOMST` format that only its own core loads: sync them between ZyperOS
  devices only, never mix with RetroArch states. Needs a plan first.
- **Latest RomM check** (Jan 2027, asked): 5.5.2 was the newest seen; run /romm-check and report before
  changing anything.
- Ideas offered, no answer yet: library audits (unindexed files, duplicates, broken disc sets, misplaced
  arcade BIOS), a health check, BIOS/firmware out to frontends, per-OS mapping tables (from a RetroBridge
  review - rewrite, it's GPL); RomM 5.5 snapshots; an Unraid template choice for one saves+states folder.
- **emulator-sync** (separate repo, paused): per-device profiles that would later replace link folders
  and robocopy. romm_tools stays as it is meanwhile.
