"""Two-way sync engine with approvals and conflict handling.

Added in the GUI fork of romm_syncthing_sync (original project by amn-96, MIT licensed).

How a decision is made for one file (a save or a state, matched by exact file name):

    baseline = what both sides looked like the last time this file was synced (persisted)

    local only            -> push_new     (confirm by default, PUSH_NEW_MODE=auto to skip)
    RomM only             -> pull_new     (PULL_MODE: off | confirm | auto)
    both, same content    -> in sync (baseline refreshed)
    both, no baseline     -> conflict (always asks: nothing says which copy has the real progress)
    both, only local changed since baseline -> push_update (automatic; this is the original app's job)
    both, only RomM changed since baseline  -> pull_update (PULL_MODE)
    both changed since baseline             -> conflict (always asks; FORCE_PUSH_SYNC overrides)

Nothing that would overwrite a file is done without either an approval or a backup:
every overwrite (local or RomM side) first copies the version being replaced to DATA_DIR/backups.
"""
from __future__ import annotations

import os
import re
import shutil
from datetime import datetime, timezone, timedelta
from time import perf_counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from loguru import logger

from .config import get_config
from .cores import RETROBAT_PREFIX, core_dirs, core_of_folder, same_core, sub_folder
from .games_class import Game
from .sync_state import STATE, PendingAction, ProgressReporter, data_dir, utcnow_iso

from .sync_files import (CONFLICT_MARKER, KIND_API, LocalFile, cached_md5, file_key,  # noqa: F401
                         md5_bytes, md5_file, parse_dt, same_time, save_hash_cache, remote_local_name, save_alias,
                         detect_save_style, _VERSION_TAG)
from .sync_rules import Decision, decide  # noqa: F401
from .sync_errors import explain_error  # noqa: F401
from .romm_client import RommConflict
from .settings import emulator_for


def same_emulator(a: str, b: str) -> bool:
    """'Snes9x', 'snes9x' and 'snes9x_libretro' are the same emulator; 'mgba' and 'vba-m' are not."""
    return same_core(a, b)


_dev_cache: dict = {"at": None, "devices": []}


def _romm_devices(client) -> list:
    """RomM's device list (RomM 5.4+, needs devices.read), cached for an hour; [] if it can't be read."""
    import time
    if _dev_cache["at"] is not None and time.monotonic() - _dev_cache["at"] < 3600:
        return _dev_cache["devices"]
    try:
        devices = list(client.list_devices())
    except Exception:  # noqa: BLE001
        devices = []
    _dev_cache.update(at=time.monotonic(), devices=devices)
    return devices


def retroarch_devices(client) -> set:
    """Ids of the RetroArch Cloud Sync devices RomM knows."""
    return {d["id"] for d in _romm_devices(client) if (d.get("client") or "").lower() == "retroarch"}


def grout_devices(client) -> list:
    """Names of the Grout handhelds RomM knows (Grout: RomM's app for NextUI, Knulli, Batocera, muOS...)."""
    from .device_overview import client_kind
    return sorted(d.get("name") or d["id"] for d in _romm_devices(client) if client_kind(d) == "grout")


class SyncEngine:
    def __init__(self):
        self.cfg = get_config()
        self.romm = self.cfg.ROMM_CREDENTIALS

    # region effective modes
    @property
    def pull_mode(self) -> str:
        if self.cfg.PULL_MODE != "off" and not self.cfg.pull_writable():
            return "off"
        return self.cfg.PULL_MODE
    # endregion

    # region gathering
    def fetch_remote(self) -> Dict[str, Dict[int, List[dict]]]:
        out = {"save": {}, "state": {}}
        for ft in ("save", "state"):
            for item in self.romm.list_all(KIND_API[ft]):
                if CONFLICT_MARKER in item.get("file_name", ""):
                    continue  # conflict copies we created are archive-only
                item["_api"] = KIND_API[ft]  # which RomM list it lives in (used for updates/downloads)
                out[ft].setdefault(item["rom_id"], []).append(item)
        return out

    @classmethod
    def _remote_for_rom(cls, remote, rom_id: int, rom_row: Optional[dict],
                        style: Optional[str] = None) -> Dict[str, Dict[str, dict]]:
        """RomM files for one ROM as {"save": {name: item}, "state": {name: item}}, classified by the name they
        get in the sync folder, not by which RomM list they're in: other clients sometimes upload states
        ("Game.state1") to RomM's saves list. The newest item wins when several map to the same name.
        style: how the folder names its saves (sync_files.name_in_style), so a handheld's "Game.gba.sav" and
        this folder's "Game.srm" are the same file."""
        from .library_classes import LibraryScanner
        items = list(remote["save"].get(rom_id, [])) + list(remote["state"].get(rom_id, []))
        out: Dict[str, Dict[str, dict]] = {"save": {}, "state": {}}
        groups: Dict[str, list] = {}
        for it in items:  # every RomM version of a file (5.x keeps several), so a delete removes them all
            groups.setdefault(remote_local_name(it, rom_row, style), []).append((it.get("_api"), it["id"]))
        for name, it in cls._latest_by_name(items, rom_row, style).items():
            it["_group"] = groups.get(name, [(it.get("_api"), it["id"])])
            _, ftype = LibraryScanner.parse_save_filename(name)
            out["state" if ftype in ("state", "state_screen") else "save"][name] = it
        return out

    @staticmethod
    def _latest_by_name(items: List[dict], rom_row: Optional[dict] = None,
                        style: Optional[str] = None) -> Dict[str, dict]:
        """RomM files by the name they get in the sync folder; if several map to one name, the newest wins."""
        latest: Dict[str, dict] = {}
        for it in items:
            name = remote_local_name(it, rom_row, style)
            cur = latest.get(name)
            if cur is None or (parse_dt(it.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc)) > \
                    (parse_dt(cur.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc)):
                latest[name] = it
        return latest

    @staticmethod
    def save_styles(games) -> Dict[str, Optional[str]]:
        """Per system folder (lower case): how its saves are named. The Platforms page setting, else what most
        of the saves already there use, else None (see sync_files.name_in_style)."""
        from .settings import folder_save_names
        names: Dict[str, list] = {}
        for g in games:
            names.setdefault(g.platform.lower(), []).extend(sf.path.name for sf in g.local_save_files)
        out: Dict[str, Optional[str]] = {k: detect_save_style(v) for k, v in names.items()}
        try:
            out.update(folder_save_names())
        except Exception:  # noqa: BLE001
            pass
        return out

    @staticmethod
    def pair_save_aliases(local: dict, rbt: dict) -> None:
        """A RomM save still under another style's name ("Game.sav" next to the folder's "Game.srm", e.g. a folder
        that mixes styles) is the same save as the one local save of that game: pair them."""
        local_saves = [n for (ft, n) in local if ft == "save"]
        for name in [n for n in rbt["save"] if ("save", n) not in local]:
            alias = save_alias(name)
            if alias is None:
                continue
            mates = [n for n in local_saves if n not in rbt["save"] and save_alias(n) == alias]
            if len(mates) == 1:
                rbt["save"][mates[0]] = rbt["save"].pop(name)

    @staticmethod
    def local_files(game: Game) -> Dict[Tuple[str, str], LocalFile]:
        out = {}
        for sf in game.local_save_files:
            if sf.path.exists():
                have = out.get(("save", sf.path.name))
                if have is not None and have.mtime >= sf.modified_at:
                    continue   # the same save in two core folders: the newest one is synced
                st = sf.path.stat()
                out[("save", sf.path.name)] = LocalFile("save", sf.path, cached_md5(sf.path), st.st_size,
                                                        sf.modified_at, folder=sub_folder(sf.path, game.platform))
        for ss in game.local_state_files.values():
            if ss.path.exists():
                st = ss.path.stat()
                out[("state", ss.path.name)] = LocalFile("state", ss.path, cached_md5(ss.path), st.st_size,
                                                         ss.modified_at, ss.screenshot,
                                                         sub_folder(ss.path, game.platform))
        return out
    # endregion

    def reconcile(self, games: List[Game], srv=None, discover_remote: bool = False, force: bool = False,
                  all_games: Optional[List[Game]] = None, scope: Optional[set] = None) -> dict:
        """Compare local vs RomM for the given games; run automatic actions, queue the rest.
        scope: RomM ROM ids. Limits the search for RomM-only files to those ROMs (a sync triggered by changes on
        RomM); the whole-library clean-ups only run on a full sync (discover_remote and no scope)."""
        full = discover_remote and scope is None
        summary = {"pushed": 0, "pulled": 0, "deleted": 0, "queued": 0, "conflicts": 0, "in_sync": 0, "errors": 0,
                   "unmatched": 0}
        pull_mode = self.pull_mode
        if self.cfg.PULL_MODE != "off" and pull_mode == "off":
            logger.warning("PULL_MODE is enabled but the sync folders are mounted read-only. "
                           "Remove ':ro' from the volume mounts to allow RomM -> folder sync.")

        STATE.set_phase("fetching", "Fetching saves and states from RomM")
        t0 = perf_counter()
        remote = self.fetch_remote()
        n_saves = sum(len(v) for v in remote["save"].values())
        n_states = sum(len(v) for v in remote["state"].values())
        logger.info(f"RomM has {n_saves:,} saves and {n_states:,} states for this user ({perf_counter() - t0:.1f}s).")

        matched = [g for g in games if g.is_matched]
        unmatched = [g for g in games if not g.is_matched]
        summary["unmatched"] = len(unmatched)
        for g in unmatched:
            STATE.update_game(self.snapshot(g, {}, {}, error=None))

        self._claimed: Dict[str, str] = {}  # file key -> "platform folder" that owns it in this run
        self._evaluated: set = set()         # file keys looked at in this run
        self._auto_deletes: List[PendingAction] = []
        self._local_names: Dict[str, set] = {}  # platform folder -> local game names (incl. unmatched)
        for g in (all_games if all_games is not None else games):
            self._local_names.setdefault(g.platform.lower(), set()).add(g.name)
        self._styles = self.save_styles(all_games if all_games is not None else games)

        if full:  # full sync: duplicate warnings are re-detected from scratch
            with STATE.lock:
                for k in [k for k in STATE.errors if k.startswith("dup:")]:
                    del STATE.errors[k]
        self._queue_syncthing_copies(None if full else {g.platform.lower() for g in games}, summary)
        STATE.set_phase("syncing", f"Comparing {len(matched)} games", total=len(matched))
        report = ProgressReporter("syncing", "Comparing local and RomM files")
        seen_rom_ids = set()
        for i, game in enumerate(matched, 1):
            STATE.tick(game.name)
            report("games", i, len(matched), final=(i == len(matched)))
            STATE.current_game = game.name
            seen_rom_ids.add(game.romm_id)
            try:
                self._reconcile_game(game, remote, pull_mode, force, summary)
            except Exception as e:
                summary["errors"] += 1
                logger.error(f"Sync failed for {game.name}: {e}")
                STATE.update_game(self.snapshot(game, {}, {}, error=str(e)))

        if discover_remote and srv is not None:
            self._discover_remote_only(remote, seen_rom_ids, srv, pull_mode, summary, scope)
        self._run_auto_deletes(summary)

        if full:
            # Full sync: anything still queued that this sync didn't come across any more (file renamed,
            # game re-matched, queued by an older version...) is stale.
            with STATE.lock:
                stale = [a for a in STATE.pending.values() if a.status == "pending" and a.key not in self._evaluated]
                for a in stale:
                    del STATE.pending[a.id]
            if stale:
                logger.info(f"Removed {len(stale)} queued item(s) that no longer apply.")
            self._check_cloud_sync_overlap(matched, remote)
            STATE.grout_devices = grout_devices(self.romm) if self.romm is not None else []

        STATE.save()
        save_hash_cache(prune=full)
        return summary

    def _reconcile_game(self, game: Game, remote, pull_mode, force, summary):
        local = self.local_files(game)
        file_status: Dict[str, str] = {}
        remote_by_type = self._remote_for_rom(remote, game.romm_id, game.romm_row,
                                              getattr(self, "_styles", {}).get(game.platform.lower()))
        self.pair_save_aliases(local, remote_by_type)
        remote_ids = {it["id"] for it in remote["save"].get(game.romm_id, []) + remote["state"].get(game.romm_id, [])}
        from .library_classes import LibraryScanner
        other_local = self._local_names.get(game.platform.lower(), set()) - {game.name}

        names = set(local.keys())
        for ft in ("save", "state"):
            names |= {(ft, n) for n in remote_by_type[ft].keys()}

        for (ft, name) in sorted(names):
            lf = local.get((ft, name))
            rf = remote_by_type[ft].get(name)
            if rf is not None and lf is None:
                owner_name, _ = LibraryScanner.parse_save_filename(name)
                if owner_name in other_local:
                    # e.g. "Fallen.state.auto" attached to the "Fallen Angel" ROM by an older version: that file
                    # belongs to the local game "Fallen", so never download it as part of this game.
                    logger.debug(f"Ignoring RomM file {name} on {game.name}: it belongs to local game {owner_name}")
                    continue
            key = file_key(ft, game.romm_id, name)
            self._evaluated.add(key)

            # Two system folders that point at the same RomM platform (e.g. "md" and "megadrive") and contain
            # the same game would fight over one RomM file. Sync the first, report the second.
            owner = self._claimed.get(key)
            if owner is not None and owner.lower() != game.platform.lower():
                if lf:
                    STATE.record_issue(f"dup:{game.platform}:{key}", game.name, game.platform, name, ft, "duplicate",
                                       f"The same {ft} is also in the '{owner}' folder, and both folders point at the "
                                       f"same RomM platform, so only the '{owner}' copy is synced. Keep the game in "
                                       f"one folder, or point one of the folders at a different platform on the "
                                       f"Platforms page.")
                    file_status[f"{ft}:{name}"] = "error"
                continue
            self._claimed[key] = game.platform
            STATE.clear_error(f"dup:{game.platform}:{key}")
            baseline = STATE.get_baseline(key)
            if lf and rf and baseline and baseline.get("folder", "") != lf.folder \
                    and baseline.get("local_hash") != lf.hash:
                baseline = None   # a file from another core folder than the one last synced: no shared history
            if lf and rf and baseline is None and not force:
                self._fill_hash(rf)
            d = decide(lf, rf, baseline, self.cfg.PUSH_NEW_MODE, pull_mode, force,
                       self.cfg.DELETE_MODE, remote_ids)
            core = core_of_folder(lf.folder) if lf and lf.folder else None
            if not (ft == "state" and rf and self._own_folder(game.platform, name, rf)):
                d = self._check_emulator(d, game.platform, rf, self._convert_for(game.platform, rf, core), core)

            if d.kind is None:
                STATE.drop_pending_for_key(key)
                file_status[f"{ft}:{name}"] = "synced" if (lf and rf) else ("local-only" if lf else "romm-only")
                if lf and rf:
                    summary["in_sync"] += 1
                continue

            if d.kind == "adopt":
                STATE.set_baseline(key, lf.hash, rf.get("updated_at"), rf.get("id"), rf.get("content_hash"), persist=False,
                                   folder=lf.folder)
                STATE.drop_pending_for_key(key)
                file_status[f"{ft}:{name}"] = "synced"
                summary["in_sync"] += 1
                continue

            action = self._build_action(d, game, ft, name, lf, rf)
            if d.auto and d.kind.startswith("delete"):
                self._auto_deletes.append(action)   # run after the loop (mass-delete guard)
                file_status[f"{ft}:{name}"] = "pending"
                continue
            if d.auto:
                STATE.drop_pending_for_key(key)  # e.g. queued by an older "confirm" setting
                ok, msg = self.execute(action)
                file_status[f"{ft}:{name}"] = "synced" if ok else "error"
                if ok:
                    summary["pushed" if action.kind.startswith("push") else "pulled"] += 1
                else:
                    summary["errors"] += 1
            else:
                if STATE.is_dismissed(key, action.kind, action.local_hash, action.romm_updated_at):
                    file_status[f"{ft}:{name}"] = "skipped"
                    continue
                STATE.queue(action, persist=False)  # saved once at the end of the sync
                file_status[f"{ft}:{name}"] = "conflict" if d.kind == "conflict" else "pending"
                summary["conflicts" if d.kind == "conflict" else "queued"] += 1

        STATE.update_game(self.snapshot(game, remote_by_type, file_status))

    @staticmethod
    def _check_emulator(d: Decision, folder: str, rf: Optional[dict], convert: Optional[str] = None,
                        core: Optional[str] = None) -> Decision:
        """A download written by a different emulator than the one this folder is for waits for approval: save
        files from different emulators (mGBA vs VBA-M, two PS1 cores...) often don't load in each other.
        convert: RomM 5.5 can convert it for this folder's emulator (_convert_for), so it is downloaded converted.
        core: the core folder the local file is in; it says more than the setting for the whole system folder."""
        if not (d.auto and d.kind in ("pull_new", "pull_update") and rf):
            return d
        mine, theirs = core or emulator_for(folder), rf.get("emulator")
        if mine and theirs and not same_emulator(mine, theirs):
            if convert:
                return Decision(d.kind, auto=True, convert=convert,
                                reason=f"RomM's copy was written by {theirs}; RomM converts it for {mine}.")
            return Decision(d.kind, auto=False,
                            reason=f"RomM's copy was written by {theirs}, but "
                                   + (f"yours is in {mine}'s folder. " if core else
                                      f"this folder is set to {mine} (Platforms page). ") +
                                   "Saves from different emulators often don't load in each other; check "
                                   "before downloading.")
        return d

    # Saves RomM couldn't convert: {(save id, updated_at)}. They fall back to waiting for approval.
    _unconvertible: set = set()

    def _convert_for(self, folder: str, rf: Optional[dict], core: Optional[str] = None) -> Optional[str]:
        """The emulator to ask RomM (5.5+) to convert RomM's save for: this folder's emulator, when RomM's copy was
        written by a different one. Saves only (states can't be converted); None otherwise."""
        if not rf or rf.get("_api") != "saves":
            return None
        mine, theirs = core or emulator_for(folder), rf.get("emulator")
        if not (mine and theirs) or same_emulator(mine, theirs):
            return None
        if (rf.get("id"), rf.get("updated_at")) in self._unconvertible:
            return None
        try:
            if not self.romm.at_least("5.5.0"):
                return None
        except Exception:  # noqa: BLE001
            return None
        return re.sub(r"_libretro$", "", mine.strip().lower())

    def _check_cloud_sync_overlap(self, games: List[Game], remote) -> None:
        """Games this app syncs whose saves RetroArch Cloud Sync also uploads to RomM: two sync paths for the same
        files can make them bounce back and forth. Listed per folder on the dashboard (STATE.cloud_overlap)."""
        ra = retroarch_devices(self.romm)
        overlap: Dict[str, dict] = {}
        if ra:
            for g in games:
                items = remote["save"].get(g.romm_id, []) + remote["state"].get(g.romm_id, [])
                if any(it.get("origin_device_id") in ra for it in items):
                    o = overlap.setdefault(g.platform, {"count": 0, "games": []})
                    o["count"] += 1
                    if len(o["games"]) < 5:
                        o["games"].append(g.name)
        STATE.cloud_overlap = overlap
        if overlap:
            logger.warning("RetroArch Cloud Sync also syncs saves for: " + ", ".join(
                f"{k} ({v['count']} games)" for k, v in overlap.items()) + ". Pick one sync path per system on "
                "the Platforms page.")

    def _build_action(self, d: Decision, game: Game, ft: str, name: str,
                      lf: Optional[LocalFile], rf: Optional[dict]) -> PendingAction:
        shot = (rf or {}).get("screenshot") or {}
        return PendingAction(
            kind=d.kind, file_type=ft, game=game.name, platform=game.platform, rom_id=game.romm_id,
            file_name=name,
            local_path=str(lf.path) if lf else None,
            local_hash=lf.hash if lf else None,
            local_size=lf.size if lf else None,
            local_mtime=lf.mtime.isoformat() if lf else None,
            local_screenshot=str(lf.screenshot) if lf and lf.screenshot else None,
            romm_id=rf.get("id") if rf else None,
            romm_file_name=rf.get("file_name") if rf else None,
            romm_size=rf.get("file_size_bytes") if rf else None,
            romm_updated_at=rf.get("updated_at") if rf else None,
            romm_hash=rf.get("content_hash") if rf else None,
            romm_screenshot=shot.get("download_path") if isinstance(shot, dict) else None,
            romm_api=rf.get("_api") if rf else None,
            romm_group=[list(x) for x in rf.get("_group", [])] if rf else None,
            reason=d.reason,
            convert_core=d.convert,
        )

    def _discover_remote_only(self, remote, seen_rom_ids, srv, pull_mode, summary, scope: Optional[set] = None):
        """Saves/states on RomM for games that have nothing in the sync folder yet."""
        rows = {r["id"]: r for r in srv.library}
        folders_by_type = {}
        for ft in ("save", "state"):
            root = self.cfg.sync_dir_for(ft)
            folders_by_type[ft] = [p for p in root.iterdir() if p.is_dir()] if root is not None and root.exists() else []
        from .settings import sync_enabled
        for ft in folders_by_type:
            folders_by_type[ft] = [f for f in folders_by_type[ft] if sync_enabled(f.name)]
        for rom_id in sorted(set(remote["save"]) | set(remote["state"])):
            if rom_id in seen_rom_ids or rom_id not in rows or (scope is not None and rom_id not in scope):
                continue
            row = rows[rom_id]
            files = self._remote_for_rom(remote, rom_id, row)
            game_name = row.get("fs_name_no_ext") or Path(row["fs_name"]).stem
            shown = None
            for ft in ("save", "state"):
                folder = next((f for f in folders_by_type[ft] if srv.local_folder_matches_slug(f.name, row["platform_slug"])), None)
                if folder is None:
                    if files[ft]:
                        logger.debug(f"No local folder for platform '{row['platform_slug']}' — can't place {row['name']} {ft}s.")
                    continue
                game = Game(name=game_name, path=folder / game_name, platform=folder.name)
                game.set_romm_data(row)
                shown = shown or game
                style = getattr(self, "_styles", {}).get(folder.name.lower())
                if style and ft == "save":
                    files["save"] = self._remote_for_rom(remote, rom_id, row, style)["save"]
                for name, rf in files[ft].items():
                    if any((d / name).exists() for d in (folder, *core_dirs(folder))):
                        # Already in the sync folder under another ROM (e.g. a copy an older version attached to
                        # "(Disc 1)" while your save syncs with the multi-disc ROM). Never overwrite it from here.
                        logger.debug(f"Skipping {name} from RomM ROM #{rom_id}: that file already exists locally")
                        continue
                    key = file_key(ft, rom_id, name)
                    self._evaluated.add(key)
                    d = decide(None, rf, STATE.get_baseline(key), self.cfg.PUSH_NEW_MODE, pull_mode,
                               delete_mode=self.cfg.DELETE_MODE)
                    core = self._convert_for(folder.name, rf) if d.kind == "pull_new" else None
                    if core:
                        d.convert = core
                    if d.kind is None:
                        continue
                    action = self._build_action(d, game, ft, name, None, rf)
                    if d.auto and d.kind.startswith("delete"):
                        self._auto_deletes.append(action)
                    elif d.auto:
                        ok, _ = self.execute(action)
                        summary["pulled" if ok else "errors"] += 1
                    elif not STATE.is_dismissed(key, action.kind, None, action.romm_updated_at):
                        STATE.queue(action, persist=False)
                        summary["queued"] += 1
            if shown is not None and STATE.games.get(f"{shown.platform}/{shown.name}") is None:
                snap = self.snapshot(shown, files, {}, error=None)
                snap["status"] = "romm-only"
                STATE.update_game(snap)

    DELETE_GUARD = 10  # more automatic deletions than this in one sync -> ask instead

    def _run_auto_deletes(self, summary):
        actions = self._auto_deletes
        self._auto_deletes = []
        if not actions:
            return
        if len(actions) > self.DELETE_GUARD:
            logger.warning(f"{len(actions)} synced files disappeared at once. Not deleting anything automatically; "
                           "they're waiting for your decision.")
            for a in actions:
                a.reason = (f"{len(actions)} files disappeared in one sync, which is unusual, so nothing was deleted "
                            f"automatically. {a.reason}")
                if not STATE.is_dismissed(a.key, a.kind, a.local_hash, a.romm_updated_at):
                    STATE.queue(a, persist=False)
                    summary["queued"] += 1
            return
        for a in actions:
            STATE.drop_pending_for_key(a.key)
            ok, _ = self.execute(a)
            summary["deleted" if ok else "errors"] += 1

    # region execution
    def execute(self, action: PendingAction, choice: Optional[str] = None) -> Tuple[bool, str]:
        """Run an action. For conflicts, choice is 'local' | 'romm' | 'both'."""
        if action.emu:   # a standalone emulator unit (src/emusaves.py)
            from . import emusaves
            return emusaves.execute(action, choice)
        with STATE.sync_lock:
            action.status = "running"
            try:
                if action.kind == "syncthing_copy":
                    msg = self._settle_syncthing_copy(action, choice)
                elif action.kind == "conflict":
                    if choice == "local":
                        self._backup_remote(action)
                        msg = self._push(action)
                    elif choice == "romm":
                        msg = self._pull(action)  # backs up the local copy itself
                    elif choice == "both":
                        copy_name = self._upload_conflict_copy(action)
                        msg = self._pull(action) + f"; your local version was kept on RomM as '{copy_name}'"
                    else:
                        raise ValueError(f"Unknown conflict choice: {choice}")
                elif action.kind in ("push_new", "push_update"):
                    if action.kind == "push_update" and action.romm_id:
                        self._backup_remote(action)
                    msg = self._push(action)
                elif action.kind in ("pull_new", "pull_update"):
                    msg = self._pull(action)
                elif action.kind in ("delete_romm", "delete_local") and choice == "restore":
                    # "Bring it back" instead of deleting: copy the surviving side over again
                    if action.kind == "delete_romm":
                        action.kind = "pull_new"
                        msg = self._pull(action)
                    else:
                        action.kind = "push_new"
                        action.romm_id = None
                        msg = self._push(action)
                elif action.kind == "delete_romm":
                    msg = self._delete_on_romm(action)
                elif action.kind == "delete_local":
                    msg = self._delete_local(action)
                else:
                    raise ValueError(f"Unknown action {action.kind}")
                logger.info(f"✔ {msg}")
                STATE.clear_error(action.key)
                STATE.finish_action(action, "done", msg)
                return True, msg
            except StaleAction as e:
                STATE.clear_error(action.key)
                STATE.finish_action(action, "stale", str(e))
                logger.warning(f"Skipped {action.file_name}: {e}")
                return False, str(e)
            except RommConflict:
                # RomM's copy changed since this device last synced it: the next sync offers it as a conflict.
                msg = ("RomM's copy changed since this app last synced it, so nothing was overwritten. It will be "
                       "offered as a conflict for you to choose.")
                STATE.clear_error(action.key)
                STATE.finish_action(action, "stale", msg)
                logger.warning(f"Skipped {action.file_name}: {msg}")
                if STATE.request_sync_callback:
                    STATE.request_sync_callback()
                return False, msg
            except Exception as e:
                msg = explain_error(e, action)
                STATE.finish_action(action, "failed", msg)
                STATE.record_error(action, msg, detail=str(e))
                logger.error(f"✘ {action.kind} {action.file_name} failed: {msg}")
                return False, msg

    def _check_local_unchanged(self, action: PendingAction) -> Path:
        p = Path(action.local_path)
        if not p.exists():
            raise StaleAction("Local file no longer exists")
        if action.local_hash and md5_file(p) != action.local_hash:
            raise StaleAction("Local file changed after this was queued — it will be re-checked on the next sync")
        return p

    def _check_remote_unchanged(self, action: PendingAction) -> dict:
        item = self.romm.get_asset(action.romm_api or KIND_API[action.file_type], action.romm_id)
        if item is None:
            raise StaleAction("RomM copy no longer exists")
        if action.romm_updated_at and not same_time(item.get("updated_at"), action.romm_updated_at):
            raise StaleAction("RomM copy changed after this was queued — it will be re-checked on the next sync")
        return item

    def _push(self, action: PendingAction) -> str:
        path = self._check_local_unchanged(action)
        # updates go back to the RomM list the file is in; new files go to the list for their type
        kind = (action.romm_api or KIND_API[action.file_type]) if action.romm_id else KIND_API[action.file_type]
        screenshot = Path(action.local_screenshot) if action.local_screenshot else None
        if self.cfg.DRY_RUN:
            return f"[dry run] would upload {path.name}"
        from .romm_client import RommConflict
        local_hash = action.local_hash or md5_file(path)
        folder, romm_id = sub_folder(path, action.platform), action.romm_id
        if folder and romm_id and kind == "states" and action.romm_file_name == path.name \
                and not same_core(core_of_folder(folder), (self.romm.get_asset(kind, romm_id) or {}).get("emulator")):
            romm_id = None   # replacing by id keeps the old core on RomM; uploading by name replaces that too
        extra = dict(content_hash=local_hash, emulator=core_of_folder(folder) or emulator_for(action.platform),
                     overwrite=action.kind == "conflict")   # a conflict resolved as "keep mine" may overwrite
        romm_name = _VERSION_TAG.sub("", action.romm_file_name or "")
        if action.romm_id and romm_name and romm_name != path.name and save_alias(romm_name) == save_alias(path.name) \
                and save_alias(romm_name) is not None:
            extra["upload_name"] = romm_name   # e.g. Grout's "Game.gba.sav": keep the name the handheld knows
        try:
            resp = self.romm.upload(kind, path, action.rom_id, romm_id, screenshot, **extra)
        except RommConflict:
            if not action.romm_id:
                raise
            # RomM 5.5+: a save in a save channel can't be replaced in place. Upload it into the same slot, which RomM
            # files as the channel's next version (without the slot it would land outside the channel, or be
            # refused again when the names match).
            held = self.romm.get_asset(kind, action.romm_id) or {}
            if kind == "saves" and held.get("slot"):
                extra["slot"] = held["slot"]
                if held.get("emulator"):
                    extra["emulator"] = held["emulator"]   # a slot keeps one history per emulator
            logger.info(f"RomM keeps {path.name} in a save channel; uploading this as its next version.")
            resp = self.romm.upload(kind, path, action.rom_id, None, screenshot, **extra)
        STATE.set_baseline(action.key, local_hash, resp.get("updated_at"), resp.get("id"), resp.get("content_hash"),
                           folder=folder)
        verb = "Updated" if action.romm_id else "Uploaded"
        return f"{verb} {action.file_type} {path.name} on RomM"

    def _pull(self, action: PendingAction) -> str:
        item = self._check_remote_unchanged(action)
        mtime = parse_dt(item.get("updated_at"))
        if action.local_path:
            dest = Path(action.local_path)
            if action.kind == "pull_update" and action.local_hash and dest.exists() and md5_file(dest) != action.local_hash:
                raise StaleAction("Local file changed after this was queued — it will be re-checked on the next sync")
            if action.file_type == "state" and item.get("emulator"):
                # a state only loads in the core that wrote it, so it goes to that core's folder if there is one
                placed = self.place(action.platform, "state", action.file_name, item["emulator"])
                if sub_folder(placed, action.platform) and placed != dest:
                    if dest.exists() and mtime:   # the newest copy is the one that syncs: this one, from now on
                        mtime = max(mtime, datetime.fromtimestamp(dest.stat().st_mtime + 1, timezone.utc))
                    dest = placed
        else:
            dest = self.place(action.platform, action.file_type, action.file_name, item.get("emulator"))
        if self.cfg.DRY_RUN:
            return f"[dry run] would download {dest.name}"
        if action.kind == "pull_new" and dest.exists():
            # We expected no local file. Something else owns this name; never overwrite it.
            raise StaleAction(f"{dest.name} already exists in your sync folder, so it wasn't overwritten. "
                              "It will be re-checked on the next sync.")
        content = None
        if action.convert_core:
            content = self.romm.download_converted(item, action.convert_core)
            if content is None:
                self._unconvertible.add((item.get("id"), item.get("updated_at")))
                raise StaleAction(f"RomM couldn't convert it for {action.convert_core}, so nothing was downloaded. "
                                  "It waits for your approval on the next sync.")
        if content is None:
            content = self.romm.download_asset(action.romm_api or KIND_API[action.file_type], item)
        if dest.exists():
            self._backup_local(dest, action.platform)
        self._write_local(dest, content, mtime)

        # RetroArch keeps state thumbnails next to the state as <file>.png
        shot = item.get("screenshot")
        if action.file_type == "state" and isinstance(shot, dict) and shot.get("download_path"):
            try:
                r = self.romm.get_raw(shot["download_path"])
                if r.ok:
                    png = dest.with_name(dest.name + ".png")
                    if png.exists():
                        self._backup_local(png, action.platform)
                    self._write_local(png, r.content, parse_dt(item.get("updated_at")))
            except Exception as e:
                logger.debug(f"Could not fetch screenshot for {dest.name}: {e}")

        new_hash = md5_bytes(content)
        STATE.set_baseline(action.key, new_hash, item.get("updated_at"), item.get("id"), item.get("content_hash"),
                           folder=sub_folder(dest, action.platform))
        self.romm.confirm_downloaded(action.romm_api or KIND_API[action.file_type], item["id"], new_hash)
        return f"Downloaded {action.file_type} {dest.name} from RomM"

    def place(self, platform: str, file_type: str, name: str, emulator: Optional[str] = None) -> Path:
        """Where a RomM file goes in the sync folder. Saves: the system folder (or the core's folder when that system
        keeps its saves in core folders). States: the folder of the core that wrote them, which is created when
        the sync folder has RetroBat's layout (libretro.<core>); without a match, the system folder."""
        root = self.cfg.sync_dir_for(file_type)
        folder = root / platform
        # never let a remote file name escape the platform folder
        if (folder / name).resolve().parent != folder.resolve():
            raise ValueError(f"Refusing unsafe file name {name!r}")
        dirs = core_dirs(folder)
        core = emulator or emulator_for(platform)
        match = next((d for d in dirs if core and same_core(core_of_folder(d.name), core)), None)
        if file_type == "save":
            from .library_classes import LibraryScanner

            def has_saves(d: Path) -> bool:
                return any(LibraryScanner.parse_save_filename(p.name)[1] == "save" for p in d.iterdir() if p.is_file())
            return (match if match and has_saves(match) and not has_saves(folder) else folder) / name
        if match:
            return match / name
        if not core:
            return (dirs[0] if len(dirs) == 1 else folder) / name
        core = re.sub(r"_libretro$", "", core.strip().lower()).replace("-", "_")
        if re.fullmatch(r"[a-z0-9_]+", core) and self._retrobat_layout(root):
            return folder / f"{RETROBAT_PREFIX}{core}" / name
        return folder / name

    def _retrobat_layout(self, root: Path) -> bool:
        """True when any system folder has RetroBat's libretro.<core> folders (looked up once per sync)."""
        known = self.__dict__.setdefault("_rb_layout", {})
        if root not in known:
            known[root] = any(d.name.lower().startswith(RETROBAT_PREFIX)
                              for s in root.iterdir() if s.is_dir() for d in core_dirs(s))
        return known[root]

    def _own_folder(self, platform: str, name: str, rf: dict) -> bool:
        """True if RomM's state would go to the folder of the core that wrote it, away from other cores' states."""
        if not rf.get("emulator"):
            return False
        sub = sub_folder(self.place(platform, "state", name, rf["emulator"]), platform)
        return bool(sub) and same_core(core_of_folder(sub), rf["emulator"])

    _hashed: Dict[tuple, str] = {}   # (list, id, updated_at) -> hash of a RomM file RomM reports none for

    def _fill_hash(self, rf: dict) -> None:
        """RomM before 5.5 has no hash for states. Without sync history the content decides, so read it once."""
        if rf.get("content_hash"):
            return
        k = (rf.get("_api"), rf["id"], rf.get("updated_at"))
        if k not in self._hashed:
            self._hashed[k] = md5_bytes(self.romm.download_asset(rf.get("_api") or "states", rf))
        rf["content_hash"] = self._hashed[k]

    # Syncthing conflict copies
    def _queue_syncthing_copies(self, systems: Optional[set], summary: dict) -> None:
        """Offer the copies Syncthing keeps when two devices changed the same file (Game.sync-conflict-...srm).
        systems: only these system folders (lower case); None = all."""
        from .library_classes import LibraryScanner
        from .settings import sync_enabled
        with STATE.lock:
            for a in [a for a in STATE.pending.values() if a.kind == "syncthing_copy" and a.status == "pending"]:
                if not Path(a.local_path).exists():
                    del STATE.pending[a.id]
        roots = {r for r in (self.cfg.sync_dir_for("save"), self.cfg.sync_dir_for("state")) if r is not None}
        for system in sorted(s for r in roots if r.exists() for s in r.iterdir() if s.is_dir()):
            if (systems is not None and system.name.lower() not in systems) or not sync_enabled(system.name):
                continue
            for folder in (system, *core_dirs(system)):
                for copy in sorted(folder.glob("*.sync-conflict-*")):
                    original = LibraryScanner.conflict_original(copy)
                    game, ftype = LibraryScanner.parse_save_filename(original.name) if original else (None, None)
                    if ftype not in ("save", "state") or not copy.is_file():
                        continue
                    h = cached_md5(copy)
                    if original.exists() and cached_md5(original) == h:
                        logger.debug(f"{copy.name} is identical to {original.name}; nothing to choose.")
                        continue
                    st = copy.stat()
                    shot = original.with_name(original.name + ".png")
                    a = PendingAction(
                        kind="syncthing_copy", file_type=ftype, game=game, platform=system.name, rom_id=0,
                        file_name=copy.name, local_path=str(copy), local_hash=h, local_size=st.st_size,
                        local_mtime=datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
                        local_screenshot=str(shot) if ftype == "state" and shot.exists() else None,
                        reason=f"Two devices changed {original.name}, so Syncthing kept this other copy beside it."
                        if original.exists() else f"Syncthing kept this copy, but {original.name} is gone.")
                    self._evaluated.add(a.key)
                    if not STATE.is_dismissed(a.key, a.kind, h, None):
                        STATE.queue(a, persist=False)
                        summary["queued"] += 1

    def _settle_syncthing_copy(self, action: PendingAction, choice: Optional[str]) -> str:
        """'use': the copy replaces the current file. 'discard': the copy goes. Whatever goes is backed up first."""
        from .library_classes import LibraryScanner
        if choice not in ("use", "discard"):
            raise ValueError(f"Unknown choice: {choice}")
        copy = self._check_local_unchanged(action)
        original = LibraryScanner.conflict_original(copy)
        if original is None:
            raise ValueError(f"{copy.name} isn't a Syncthing conflict copy")
        if self.cfg.DRY_RUN:
            return f"[dry run] would {choice} {copy.name}"
        if choice == "use":
            if original.exists():
                self._backup_local(original, action.platform)
            self._write_local(original, copy.read_bytes(), datetime.now(timezone.utc))
        else:
            self._backup_local(copy, action.platform, original.name)
        copy.unlink()
        return f"Replaced {original.name} with Syncthing's other copy" if choice == "use" \
            else f"Discarded Syncthing's other copy of {original.name}"

    def _expected_local_path(self, action: PendingAction) -> Path:
        return self.place(action.platform, action.file_type, action.file_name)

    def _delete_on_romm(self, action: PendingAction) -> str:
        """The file was deleted from the sync folder: keep RomM's copy in the recycle bin, then delete it on RomM."""
        from . import recycle
        item = self._check_remote_unchanged(action)
        local_path = Path(action.local_path) if action.local_path else self._expected_local_path(action)
        if local_path.exists():
            raise StaleAction(f"{local_path.name} is back in your sync folder, so nothing was deleted.")
        if self.cfg.DRY_RUN:
            return f"[dry run] would move {action.file_name} from RomM to the recycle bin"
        api = action.romm_api or KIND_API[action.file_type]
        content = self.romm.download_asset(api, item)
        shot = None
        if isinstance(item.get("screenshot"), dict) and item["screenshot"].get("download_path"):
            try:
                r = self.romm.get_raw(item["screenshot"]["download_path"])
                shot = r.content if r.ok else None
            except Exception:
                shot = None
        recycle.add(file_name=action.file_name, file_type=action.file_type, game=action.game, platform=action.platform,
                    rom_id=action.rom_id, deleted_from="romm", reason="Deleted from your sync folder",
                    content=content, screenshot=shot, restore_path=str(local_path), file_mode=self.cfg.FILE_MODE)
        group = action.romm_group or [[api, action.romm_id]]
        by_api: Dict[str, list] = {}
        for g_api, g_id in group:
            by_api.setdefault(g_api or api, []).append(g_id)
        for g_api, ids in by_api.items():
            self.romm.delete_assets(g_api, ids)
        with STATE.lock:
            STATE.baselines.pop(action.key, None)
        STATE.save()
        extra = f" ({len(group)} versions)" if len(group) > 1 else ""
        return f"Moved {action.file_type} {action.file_name} from RomM to the recycle bin{extra}"

    def _delete_local(self, action: PendingAction) -> str:
        """The file was deleted on RomM: move the local copy (and its thumbnail) into the recycle bin."""
        from . import recycle
        path = self._check_local_unchanged(action)
        if action.romm_id:
            if self.romm.get_asset(action.romm_api or KIND_API[action.file_type], action.romm_id) is not None:
                raise StaleAction("The file is still on RomM, so nothing was deleted.")
        if self.cfg.DRY_RUN:
            return f"[dry run] would move {path.name} to the recycle bin"
        png = path.with_name(path.name + ".png")
        recycle.add(file_name=path.name, file_type=action.file_type, game=action.game, platform=action.platform,
                    rom_id=action.rom_id, deleted_from="local", reason="Deleted on RomM",
                    content=path.read_bytes(), screenshot=png.read_bytes() if png.exists() else None,
                    restore_path=str(path), file_mode=self.cfg.FILE_MODE)
        path.unlink()
        if png.exists():
            png.unlink()
        # the same content in another core folder would only be uploaded again
        system = path.parent.parent if sub_folder(path, action.platform) else path.parent
        for other in (d / path.name for d in (system, *core_dirs(system))):
            if other.exists() and md5_file(other) == action.local_hash:
                other.unlink()
        with STATE.lock:
            STATE.baselines.pop(action.key, None)
        STATE.save()
        return f"Moved {action.file_type} {path.name} from your sync folder to the recycle bin"

    def _upload_conflict_copy(self, action: PendingAction) -> str:
        path = self._check_local_unchanged(action)
        stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
        stem, dot, ext = path.name.partition(".")
        copy_name = f"{stem} {CONFLICT_MARKER}{stamp}).{ext}" if dot else f"{stem} {CONFLICT_MARKER}{stamp})"
        if not self.cfg.DRY_RUN:
            self.romm.upload(KIND_API[action.file_type], path, action.rom_id, None,
                             Path(action.local_screenshot) if action.local_screenshot else None, upload_name=copy_name)
        return copy_name

    # backups
    def _backup_dir(self, platform: str) -> Path:
        d = data_dir() / "backups" / datetime.now().strftime("%Y-%m-%d") / platform
        self._make_dirs(d, stop_at=data_dir())
        return d

    def _backup_file(self, platform: str, side: str, name: str) -> Path:
        """A free backup name. Two backups of one file within a second must not replace each other."""
        d, t = self._backup_dir(platform), datetime.now()
        while (dst := d / f"{t.strftime('%H%M%S')}-{side}-{name}").exists():
            t += timedelta(seconds=1)
        return dst

    def _backup_local(self, path: Path, platform: str, name: Optional[str] = None):
        dst = self._backup_file(platform, "local", name or path.name)
        shutil.copy2(path, dst)
        self._fix_perms(dst)
        logger.info(f"Backed up local {path.name} → {dst}")

    def _backup_remote(self, action: PendingAction):
        if not action.romm_id or self.cfg.DRY_RUN:
            return
        try:
            content = self.romm.download_asset(action.romm_api or KIND_API[action.file_type], {"id": action.romm_id})
            dst = self._backup_file(action.platform, "romm", action.file_name)
            dst.write_bytes(content)
            self._fix_perms(dst)
            logger.info(f"Backed up RomM copy of {action.file_name} → {dst}")
        except Exception as e:
            # Don't overwrite something we couldn't back up.
            raise RuntimeError(f"Could not back up the RomM copy before overwriting it: {e}")

    def _fix_perms(self, path: Path, is_dir: bool = False):
        """Unraid-friendly ownership and permissions (FILE_MODE, default 0777) so Syncthing, SMB shares and
        your devices can all read and write what this app creates."""
        try:
            os.chmod(path, self.cfg.FILE_MODE)
        except OSError as e:
            logger.debug(f"Couldn't chmod {path}: {e}")
        if self.cfg.PUID is not None and self.cfg.PGID is not None:
            try:
                os.chown(path, self.cfg.PUID, self.cfg.PGID)
            except OSError:
                pass

    def _make_dirs(self, d: Path, stop_at: Optional[Path] = None):
        """mkdir -p, applying permissions to every folder this app creates (not to existing ones)."""
        missing = []
        p = d
        while not p.exists() and p != p.parent and p != stop_at:
            missing.append(p)
            p = p.parent
        d.mkdir(parents=True, exist_ok=True)
        for m in reversed(missing):
            self._fix_perms(m, is_dir=True)

    def _write_local(self, dest: Path, content: bytes, mtime: Optional[datetime]):
        self._make_dirs(dest.parent)
        tmp = dest.with_name(f".{dest.name}.romm_sync.tmp")
        tmp.write_bytes(content)
        if mtime:
            ts = mtime.timestamp()
            os.utime(tmp, (ts, ts))
        self._fix_perms(tmp)
        os.replace(tmp, dest)
    # endregion

    # region GUI snapshot
    def snapshot(self, game: Game, remote_by_type: dict, file_status: dict, error: Optional[str] = None) -> dict:
        row = game.romm_row or {}
        romm_states = list((remote_by_type.get("state") or {}).values())
        romm_saves = list((remote_by_type.get("save") or {}).values())

        # Screenshot priority: newest RomM state screenshot > local RetroArch .png > RomM game screenshot
        screenshot = None
        with_shot = [s for s in romm_states if isinstance(s.get("screenshot"), dict) and s["screenshot"].get("download_path")]
        if with_shot:
            newest = max(with_shot, key=lambda s: parse_dt(s.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc))
            screenshot = {"src": "romm", "path": newest["screenshot"]["download_path"]}
        else:
            local_shots = [s for s in game.local_state_files.values() if s.screenshot]
            if local_shots:
                newest = max(local_shots, key=lambda s: s.modified_at)
                screenshot = {"src": "local", "path": str(newest.screenshot)}
            elif row.get("merged_screenshots"):
                screenshot = {"src": "romm", "path": row["merged_screenshots"][0]}

        cover = None
        if row.get("path_cover_small"):
            cover = {"src": "romm", "path": row["path_cover_small"]}
        elif row.get("url_cover"):
            cover = {"src": "url", "path": row["url_cover"]}

        files = []
        for k, st in sorted(file_status.items()):
            ft, name = k.split(":", 1)
            files.append({"type": ft, "name": name, "status": st})

        statuses = set(file_status.values())
        if error:
            status = "error"
        elif "error" in statuses:
            status = "error"
        elif not game.is_matched:
            status = "unmatched"
        else:
            status = "synced"

        last_times = [parse_dt(s.get("updated_at")) for s in romm_saves + romm_states]
        last_times = [t for t in last_times if t]
        return {
            "name": game.name,
            "platform": game.platform,
            "platform_display_name": row.get("platform_display_name"),
            "platform_slug": row.get("platform_slug") or game.romm_platform,
            "matched": game.is_matched,
            "rom_id": game.romm_id,
            "romm_name": game.romm_name,
            "cover": cover,
            "screenshot": screenshot,
            "local_saves": len(game.local_save_files),
            "local_states": len(game.local_state_files),
            "romm_saves": len(romm_saves),
            "romm_states": len(romm_states),
            "romm_last_updated": max(last_times).isoformat() if last_times else None,
            "files": files,
            "status": status,
            "error": error,
            "checked_at": utcnow_iso(),
        }
    # endregion


class StaleAction(Exception):
    """The situation changed between queueing and approval."""


def cleanup_backups(days: Optional[int] = None):
    if days is None:
        days = int(getattr(get_config(), "BACKUP_RETENTION_DAYS", 30))
    root = data_dir() / "backups"
    if days <= 0 or not root.exists():
        return
    cutoff = datetime.now() - timedelta(days=days)
    for d in root.iterdir():
        try:
            if d.is_dir() and datetime.strptime(d.name, "%Y-%m-%d") < cutoff:
                shutil.rmtree(d)
                logger.info(f"Removed old backups {d}")
        except ValueError:
            continue
