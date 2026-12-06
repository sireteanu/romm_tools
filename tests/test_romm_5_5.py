"""RomM 5.5 (romm_tools 2.2): saves held in a save channel get the next version in their slot, the device list is
read with the login after pairing, arcade platforms follow the user's RomM version, ROM pages skip provider metadata,
and saves from another emulator come down converted. Everything keeps working on RomM 5.4."""
import os
import tempfile
from types import SimpleNamespace

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="romm_sync_test_"))

from src import platforms as pf  # noqa: E402
from src import sync_engine as se  # noqa: E402
from src.sync_state import PendingAction  # noqa: E402
from tests import mock_romm  # noqa: E402


def _engine(romm, tmp_path, monkeypatch, local=None):
    eng = se.SyncEngine.__new__(se.SyncEngine)
    eng.romm = romm
    eng.cfg = SimpleNamespace(DRY_RUN=False, FILE_MODE=0o666, PUID=None, PGID=None,
                              sync_dir_for=lambda ft: tmp_path)
    if local is not None:
        monkeypatch.setattr(eng, "_check_local_unchanged", lambda a: local)
    return eng


# region held saves
def test_push_over_a_held_save_goes_into_its_slot(romm, tmp_path, monkeypatch):
    item = next(i for i in romm.list_all("saves") if i["rom_id"] == 42)
    romm._request("POST", f"/debug/hold/{item['id']}", params={"slot": "autosave"})
    f = tmp_path / item["file_name"]
    f.write_bytes(b"played on the PC")
    eng = _engine(romm, tmp_path, monkeypatch, local=f)
    a = PendingAction(kind="push_update", file_type="save", game="Orbit Golf (USA)", platform="snes", rom_id=42,
                      file_name=f.name, local_path=str(f), romm_id=item["id"], romm_file_name=item["file_name"],
                      romm_api="saves")
    assert "Updated" in eng._push(a)
    new = max(romm.list_all("saves"), key=lambda i: i["id"])
    assert new["id"] != item["id"] and new["slot"] == "autosave" and new["rom_id"] == 42
    assert mock_romm.S.blobs[f"saves:{new['id']}"] == b"played on the PC"
    assert mock_romm.S.blobs[f"saves:{item['id']}"] != b"played on the PC"     # the held one is untouched
# endregion


# region arcade platforms
def test_mapping_gives_way_to_a_platform_of_the_folders_name():
    mapping = {"arcade": ["arcade", "mame", "fba"]}
    # RomM 5.4: "mame" is an alias of arcade - the mapping still decides
    assert pf.resolve("mame", mapping, {"arcade", "snes"}, {"mame": "arcade"}, {}) == ("arcade", "mapping")
    # RomM 5.5 with a "mame" platform and no "arcade" one: the folder goes to mame
    assert pf.resolve("mame", mapping, {"mame", "snes"}, {"mame": "mame"}, {}) == ("mame", "exact")
    # nothing read from RomM yet: the mapping stands
    assert pf.resolve("mame", mapping, set(), {}, {}) == ("arcade", "mapping")


def test_old_arcade_default_is_dropped_from_a_saved_mapping(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    pf.save_mapping({"arcade": ["arcade", "mame", "fba"], "snes": ["sfc"]})
    assert pf.upgrade_mapping() is True
    assert pf.load_mapping(pf.ui_mapping_file())["arcade"] == ["arcade"]
    assert pf.upgrade_mapping() is False
    pf.save_mapping({"arcade": ["arcade", "mame", "fba", "my-arcade"]})    # changed by the user: left alone
    assert pf.upgrade_mapping() is False
    assert "mame" not in pf.load_mapping(pf.default_mapping_file())["arcade"]


def test_prerelease_catalog_tries_its_own_tag(monkeypatch):
    asked = []

    def fake_get(url):
        asked.append(url)
        return None
    monkeypatch.setattr(pf, "_get", fake_get)
    try:
        pf.fetch_catalog("5.5.0-beta.3")
    except RuntimeError:
        pass
    refs = [u.split("/")[5] for u in asked]
    assert refs == ["5.5.0-beta.3", "5.5.0", "master"]


def test_romm_folders_versions_follow_the_romm_version(monkeypatch):
    from src.mapper import romm as mr
    monkeypatch.setattr(pf, "_catalog_cache", {"platforms": {"arcade": "Arcade", "cps1": "CPS1"}, "aliases": {}})
    assert pf.romm_has_platform("naomi") is False and pf.romm_has_platform("cps1") is True
    monkeypatch.setattr(pf, "_catalog_cache", {"platforms": {"arcade": "Arcade"},
                                               "server_platforms": {"arcade": "Arcade", "naomi": "Naomi"},
                                               "aliases": {}})
    assert pf.romm_has_platform("naomi") is True and pf.romm_has_platform("cps1") is False
    assert mr._romm_has("naomi") is True and mr._romm_has("cps2") is False
    monkeypatch.setattr(pf, "_catalog_cache", {"aliases": {}})
    assert pf.romm_has_platform("naomi") is None
# endregion


# region ROM pages
def test_rom_pages_skip_provider_metadata(romm, monkeypatch):
    seen = []
    real = romm._get_rom_page

    def spy(params):
        seen.append(params)
        return real(params)
    monkeypatch.setattr(romm, "_get_rom_page", spy)
    romm.get_full_library()
    assert seen and all(p["with_provider_metadata"] == "false" for p in seen)
# endregion


# region save conversion
def _pull_from_vba(romm, tmp_path, monkeypatch, version):
    mock_romm.S.version = version
    romm._version = None
    monkeypatch.setattr(se, "emulator_for", lambda folder: "mgba" if folder == "gba" else None)
    item = mock_romm.S.add_asset("saves", 21, "Neon Drift (Europe).srm", b"vba save")
    item["emulator"] = "vba-m"
    item["_api"] = "saves"
    eng = _engine(romm, tmp_path, monkeypatch)
    eng._unconvertible = set()
    d = se.SyncEngine._check_emulator(se.Decision("pull_new", auto=True), "gba", item,
                                      eng._convert_for("gba", item))
    return eng, item, d


def test_save_from_another_emulator_comes_down_converted_on_romm_5_5(romm, tmp_path, monkeypatch):
    eng, item, d = _pull_from_vba(romm, tmp_path, monkeypatch, "5.5.0-mock")
    assert d.auto and d.convert == "mgba" and "converts" in d.reason
    (tmp_path / "gba").mkdir()
    a = eng._build_action(d, SimpleNamespace(name="Neon Drift (Europe)", platform="gba", romm_id=21), "save",
                          "Neon Drift (Europe).srm", None, item)
    assert a.convert_core == "mgba"
    assert "Downloaded" in eng._pull(a)
    assert (tmp_path / "gba" / "Neon Drift (Europe).srm").read_bytes() == b"[mgba]vba save"


def test_conversion_refused_falls_back_to_approval(romm, tmp_path, monkeypatch):
    eng, item, d = _pull_from_vba(romm, tmp_path, monkeypatch, "5.5.0-mock")
    mock_romm.S.unconvertible.add(item["id"])
    (tmp_path / "gba").mkdir()
    a = eng._build_action(d, SimpleNamespace(name="Neon Drift (Europe)", platform="gba", romm_id=21), "save",
                          "Neon Drift (Europe).srm", None, item)
    try:
        eng._pull(a)
        raise AssertionError("expected StaleAction")
    except se.StaleAction as e:
        assert "couldn't convert" in str(e)
    assert not (tmp_path / "gba" / "Neon Drift (Europe).srm").exists()
    again = se.SyncEngine._check_emulator(se.Decision("pull_new", auto=True), "gba", item,
                                          eng._convert_for("gba", item))
    assert not again.auto and again.convert is None


def test_no_conversion_on_romm_5_4(romm, tmp_path, monkeypatch):
    eng, item, d = _pull_from_vba(romm, tmp_path, monkeypatch, "5.4.1")
    assert not d.auto and d.convert is None
    assert romm.download_converted(item, "mgba") is None
    state = dict(item, _api="states")
    mock_romm.S.version = "5.5.0-mock"
    romm._version = None
    assert eng._convert_for("gba", state) is None              # states are never converted
# endregion
