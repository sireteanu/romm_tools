"""Core folders, special save names, zip hashes and Syncthing conflict copies, against the mock RomM."""
import hashlib
import io
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import cores
from src import sync_engine as se
from src import sync_files as sf
from src.library_classes import LibraryScanner, LocalLibrary
from src.sync_state import STATE
from tests import mock_romm

GAME = "Neon Drift (Europe)"      # ROM 21 on the mock RomM (gba)
ROW = {"id": 21, "name": "Neon Drift", "fs_name": GAME + ".gba", "fs_name_no_ext": GAME, "platform_slug": "gba",
       "platform_id": 2, "fs_size_bytes": 1}


@pytest.fixture
def sync(romm, tmp_path, monkeypatch):
    """sync() runs one full sync of tmp_path/sync against an empty RomM."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sf, "_hash_cache", {})
    for d in (STATE.baselines, STATE.pending, STATE.dismissed, STATE.errors, STATE.games):
        monkeypatch.setattr(STATE, next(k for k, v in vars(STATE).items() if v is d), {})
    monkeypatch.setattr(STATE, "save", lambda: None)
    monkeypatch.setattr(se, "emulator_for", lambda folder: None)
    monkeypatch.setattr(se.SyncEngine, "_hashed", {})
    mock_romm.S.assets.update(saves=[], states=[])
    root = tmp_path / "sync"
    (root / "gba").mkdir(parents=True)
    cfg = SimpleNamespace(PULL_MODE="auto", PUSH_NEW_MODE="auto", DELETE_MODE="auto", DRY_RUN=False, FILE_MODE=0o777,
                          PUID=None, PGID=None, ROMM_CREDENTIALS=romm, pull_writable=lambda: True,
                          sync_dir_for=lambda ft: root)
    monkeypatch.setattr(se, "get_config", lambda: cfg)
    srv = SimpleNamespace(library=[ROW], get_romm_platform=lambda f: f, local_folder_matches_slug=lambda f, s: f == s)

    def run(full=True):
        lib = LocalLibrary([root])
        lib.build_local_library()
        LibraryScanner.match_to_romm(list(lib.games.values()), srv)
        return se.SyncEngine().reconcile(list(lib.games.values()), srv=srv, discover_remote=full)
    run.root, run.romm = root, romm
    return run


def write(path: Path, content: bytes, t: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (t, t))
    return path


def pending():
    return list(STATE.pending.values())


# region names
def test_core_folder_names():
    c = cores.core_of_folder
    assert c("libretro.snes9x") == c("Snes9x") == "snes9x"
    assert c("libretro.dosbox_pure") == "dosbox-pure" and c("Beetle PCE Fast") == "mednafen_pce_fast"
    assert c("libretro.some_new_core") == "some_new_core"
    for other in ("duckstation", "ppsspp", "memcards", "media", ".stversions", "libretro."):
        assert c(other) is None
    assert cores.sub_folder(Path("/s/mgba/G.srm"), "mgba") == ""
    assert cores.sub_folder(Path("/s/mgba/mGBA/G.srm"), "mgba") == "mGBA"


def test_special_save_names():
    p = LibraryScanner.parse_save_filename
    assert p("Doom (USA).pure.zip") == ("Doom (USA)", "save")
    assert p("Wave Taxi (USA).A1.bin") == ("Wave Taxi (USA)", "save")
    assert p("PSP-ULUS10041.zip") == (None, None) and p("Doom.zip") == (None, None)
    row = {"fs_name": "Doom (USA).zip", "fs_name_no_ext": "Doom (USA)"}
    assert sf.local_name_for_remote({"file_name": "autosave.pure.zip"}, row) == "Doom (USA).pure.zip"
    assert sf.local_name_for_remote({"file_name": "Doom (USA) [2026-10-01_10-00-00].pure.zip"}, row) == "Doom (USA).pure.zip"


def test_events_name_the_system_not_the_core_folder():
    ev = LibraryScanner._parse_watchdog_events(
        [Path("/s/snes/libretro.snes9x/G.state"), Path("/s/snes/G.srm"), Path("/s/psx/duckstation/G.sav")], [Path("/s")])
    assert set(ev) == {("snes", "G")}
# endregion


# region hashes
def test_zip_hash_depends_on_the_files_inside(tmp_path):
    def zipped(date):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr(zipfile.ZipInfo("SAVE.DAT", date), b"x")
        return b.getvalue()
    one, two = zipped((2020, 1, 1, 0, 0, 0)), zipped((2026, 1, 1, 0, 0, 0))
    want = hashlib.md5(b"SAVE.DAT:" + hashlib.md5(b"x").hexdigest().encode()).hexdigest()
    assert one != two and sf.md5_bytes(one) == sf.md5_bytes(two) == want
    (tmp_path / "a").write_bytes(one)
    assert sf.md5_file(tmp_path / "a") == want
    assert sf.md5_bytes(b"PKnot a zip") == hashlib.md5(b"PKnot a zip").hexdigest()


def test_same_size_and_date_is_still_a_change(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "_hash_cache", {})
    f = write(tmp_path / "G.state", b"one", 1_700_000_000)
    first = sf.cached_md5(f)
    import time
    time.sleep(0.02)
    write(f, b"two", 1_700_000_000)
    assert sf.cached_md5(f) != first
# endregion


# region syncing
def test_state_in_a_retrobat_folder_syncs_both_ways(sync):
    f = write(sync.root / "gba/libretro.mgba" / f"{GAME}.state", b"mine", 1_700_000_000)
    assert sync()["pushed"] == 1
    (st,) = sync.romm.list_all("states")
    assert st["emulator"] == "mgba" and sync()["pushed"] == 0
    other = write(sync.root.parent / f"{GAME}.state", b"from another device", 1)
    sync.romm.upload("states", other, 21, st["id"])
    mock_romm.S.assets["states"][0]["updated_at"] = "2099-01-01T00:00:00+00:00"   # not within the same second
    assert sync()["pulled"] == 1 and f.read_bytes() == b"from another device"
    assert not (sync.root / "gba" / f.name).exists()
    s = sync()
    assert (s["pushed"], s["pulled"], s["queued"], s["conflicts"]) == (0, 0, 0, 0)


def test_new_state_goes_to_its_cores_folder(sync):
    write(sync.root / "snes/libretro.snes9x/Other.state", b"x", 1)      # RetroBat's layout, in another system
    src = write(sync.root.parent / f"{GAME}.state1", b"new", 1)
    sync.romm.upload("states", src, 21, emulator="mgba")
    assert sync()["pulled"] == 1
    assert (sync.root / "gba/libretro.mgba" / src.name).read_bytes() == b"new"


def test_without_core_folders_states_stay_flat(sync):
    src = write(sync.root.parent / f"{GAME}.state1", b"new", 1)
    sync.romm.upload("states", src, 21, emulator="mgba")
    sync()
    assert (sync.root / "gba" / src.name).exists()


def test_update_from_another_core_leaves_this_cores_state_alone(sync):
    mine = write(sync.root / "gba/libretro.mgba" / f"{GAME}.state", b"mgba", 4_000_000_000)   # a clock far ahead
    (sync.root / "gba/libretro.gpsp").mkdir()
    sync()
    (st,) = sync.romm.list_all("states")
    sync.romm.delete_assets("states", [st["id"]])
    STATE.baselines.clear()
    src = write(sync.root.parent / mine.name, b"gpsp", 1)
    new = sync.romm.upload("states", src, 21, emulator="gpsp")
    STATE.set_baseline(f"state:21:{mine.name}", sf.md5_file(mine), "2026-01-01T00:00:00Z", 999, folder="libretro.mgba")
    assert sync()["pulled"] == 1, new
    assert mine.read_bytes() == b"mgba"
    assert (sync.root / "gba/libretro.gpsp" / mine.name).read_bytes() == b"gpsp"
    s = sync()                                                          # and it isn't undone by the next sync
    assert s["pushed"] == 0 and s["conflicts"] == 0


def test_newer_state_from_another_core_asks_first(sync):
    write(sync.root / "gba/libretro.mgba" / f"{GAME}.state", b"mgba", 1_700_000_000)
    sync()
    write(sync.root / "gba/libretro.gpsp" / f"{GAME}.state", b"gpsp", 1_700_000_100)
    s = sync()
    assert s["conflicts"] == 1 and s["pushed"] == 0
    (a,) = pending()
    ok, msg = se.SyncEngine().execute(a, "local")
    assert ok, msg
    (st,) = sync.romm.list_all("states")
    assert st["emulator"] == "gpsp" and b"mgba" in _backups()
    assert sync()["conflicts"] == 0


def test_first_sync_with_different_states_asks_even_without_a_romm_hash(sync):
    f = write(sync.root / "gba" / f"{GAME}.state", b"mine", 4_000_000_000)
    src = write(sync.root.parent / f.name, b"theirs", 1)
    sync.romm.upload("states", src, 21)
    assert sync()["conflicts"] == 1 and f.read_bytes() == b"mine"
    f.write_bytes(b"theirs")
    s = sync()
    assert s["conflicts"] == 0 and s["in_sync"] == 1 and not pending()


def test_deleting_on_romm_removes_identical_copies_in_other_folders(sync):
    a = write(sync.root / "gba/libretro.mgba" / f"{GAME}.state", b"same", 1_700_000_100)
    b = write(sync.root / "gba" / f"{GAME}.state", b"same", 1_700_000_000)
    sync()
    sync.romm.delete_assets("states", [sync.romm.list_all("states")[0]["id"]])
    assert sync()["deleted"] == 1 and not a.exists() and not b.exists()
    assert sync()["pushed"] == 0


def test_remote_names_cannot_leave_the_system_folder(sync):
    for bad in ("../x.state", "/etc/x.state", "libretro.mgba/../../x.state"):
        with pytest.raises(ValueError):
            se.SyncEngine().place("gba", "state", bad, "mgba")
    (sync.root / "gba/libretro.mgba").mkdir()
    assert se.SyncEngine().place("gba", "state", "x.state", "../../etc").parent == sync.root / "gba"
# endregion


# region Syncthing conflict copies
def _copy(sync, content=b"other device"):
    cur = write(sync.root / "gba" / f"{GAME}.srm", b"current", 1_700_000_000)
    return cur, write(cur.with_name(f"{GAME}.sync-conflict-20261001-120000-ABCDEFG.srm"), content, 1_600_000_000)


def _backups():
    from src.sync_state import data_dir
    return {p.read_bytes() for p in (data_dir() / "backups").rglob("*") if p.is_file()}


def test_conflict_copy_is_offered_and_can_replace_the_file(sync):
    cur, copy = _copy(sync)
    sync()
    (a,) = pending()
    assert a.kind == "syncthing_copy" and a.game == GAME and len(sync.romm.list_all("saves")) == 1
    ok, msg = se.SyncEngine().execute(a, "use")
    assert ok, msg
    assert cur.read_bytes() == b"other device" and not copy.exists() and b"current" in _backups()
    assert sync()["pushed"] == 1 and not pending()


def test_conflict_copy_can_be_discarded_or_skipped(sync):
    cur, copy = _copy(sync)
    sync()
    (a,) = pending()
    STATE.dismiss(a)
    STATE.pending.clear()
    sync()
    assert not pending() and copy.exists()
    ok, msg = se.SyncEngine().execute(a, "discard")
    assert ok, msg
    assert cur.read_bytes() == b"current" and not copy.exists() and b"other device" in _backups()


def test_identical_conflict_copy_is_not_offered(sync):
    _copy(sync, b"current")
    sync()
    assert not pending()


def test_conflict_copy_removed_elsewhere_is_dropped(sync):
    _, copy = _copy(sync)
    sync()
    copy.unlink()
    sync(full=False)
    assert not pending()


def test_backups_in_the_same_second_are_both_kept(sync):
    f = write(sync.root / "gba/x.srm", b"1", 1)
    eng = se.SyncEngine()
    eng._backup_local(f, "gba")
    f.write_bytes(b"2")
    eng._backup_local(f, "gba")
    assert {b"1", b"2"} <= _backups()
# endregion
