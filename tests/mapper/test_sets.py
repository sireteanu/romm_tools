"""Custom sets: a smaller copy of a system for one place, made of links to the picked games."""
import os

from conftest import fe, make_dirs, save, state

from src.mapper import sets


def put(base, name, text="x"):
    p = os.path.join(base, *name.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


GAMELIST = """<?xml version="1.0"?>
<gameList>
  <game><path>./Metroid Prime.rvz</path><name>Metroid Prime</name><image>./media/images/Metroid Prime.png</image></game>
  <game><path>./Wind Waker.rvz</path><name>Wind Waker</name></game>
  <game><path>./Tales (Disc 1).chd</path><name>Tales</name></game>
</gameList>
"""


def gc_folder(env):
    gc = os.path.join(env.roms, "gamecube")
    for n in ("Metroid Prime.rvz", "Wind Waker.rvz", "Tales (Disc 1).chd", "Tales (Disc 2).chd",
              "media/images/Metroid Prime.png"):
        put(gc, n)
    put(gc, "gamelist.xml", GAMELIST)
    return gc


def test_games_group_discs_and_m3u_and_skip_media(tmp_path):
    d = str(tmp_path)
    for n in ("A (Disc 1).chd", "A (Disc 2).chd", "D (CD DOS).zip", "D (Floppy DOS).zip", "B.m3u", ".hidden/B1.chd", "C.zip", "media/x.png", "gamelist.xml"):
        put(d, n)
    put(d, "B.m3u", ".hidden/B1.chd\n")
    g = {x["title"]: x["entries"] for x in sets.games(d)}
    assert g == {"A": ["A (Disc 1).chd", "A (Disc 2).chd"], "B": ["B.m3u", ".hidden"], "C": ["C.zip"],
                 "D (CD DOS)": ["D (CD DOS).zip"], "D (Floppy DOS)": ["D (Floppy DOS).zip"]}


def test_a_set_is_a_real_folder_of_links_next_to_the_full_folder(env):
    gc = gc_folder(env)
    server, c = env.start()
    save(c, {"roms/gamecube": ["NETWORK/gamecube"]}, frontends=[fe("retrobat", media=True)])
    r = c.put("/api/set", json={"folder": "roms/gamecube", "games": ["Metroid Prime.rvz", "Tales (Disc 1).chd",
                                                                    "Tales (Disc 2).chd", "../etc", "Nope.rvz"]})
    assert r.status_code == 200 and r.get_json()["games"] == 3
    rows = state(c)["rows"]
    assert [x["folder"] for x in rows] == ["roms/gamecube", "roms/gamecube#set"]   # right under its folder
    save(c, {"roms/gamecube": ["NETWORK/gamecube"], "roms/gamecube#set": ["SDCARD/gamecube"]})
    assert state(c)["rows"][1]["games"] == ["Metroid Prime.rvz", "Tales (Disc 1).chd", "Tales (Disc 2).chd"]
    res = server.run_sync("test")
    assert res["ok"], res
    assert env.link("retrobat", "NETWORK", "gamecube") == gc
    sd = os.path.join(env.dest, "retrobat", "SDCARD", "gamecube")
    assert os.path.isdir(sd) and not os.path.islink(sd)
    assert sorted(os.listdir(sd)) == ["Metroid Prime.rvz", "Tales (Disc 1).chd", "Tales (Disc 2).chd",
                                      "gamelist.xml", "media"]
    assert env.link("retrobat", "SDCARD", "gamecube", "Metroid Prime.rvz") == os.path.join(gc, "Metroid Prime.rvz")
    assert env.link("retrobat", "SDCARD", "gamecube", "media") == os.path.join(gc, "media")
    text = open(os.path.join(sd, "gamelist.xml")).read()
    assert sets.MARKER in text and "Metroid Prime" in text and "Tales" in text and "Wind Waker" not in text
    # media for both rows comes from the one media folder
    assert env.link("retrobat", "MEDIA_FULL", "gamecube", "media") == os.path.join(gc, "media")

    # unpick a game: its link goes, the gamelist follows; a second resync changes nothing
    c.put("/api/set", json={"folder": "roms/gamecube", "games": ["Metroid Prime.rvz"]})
    server.run_sync("again")
    assert sorted(os.listdir(sd)) == ["Metroid Prime.rvz", "gamelist.xml", "media"]
    assert "Tales" not in open(os.path.join(sd, "gamelist.xml")).read()
    assert "0 links created, 0 corrected, 0 removed" in server.run_sync("third")["output"]

    # removing the set removes its links, its gamelist and the empty folder
    assert c.delete("/api/set?folder=roms/gamecube").status_code == 200
    server.run_sync("gone")
    assert not os.path.lexists(sd)
    assert env.link("retrobat", "NETWORK", "gamecube") == gc


def test_a_folder_link_in_the_way_is_replaced_but_a_real_gamelist_is_kept(env):
    gc = gc_folder(env)
    os.makedirs(os.path.join(env.roms, "gamecube-custom"))
    put(os.path.join(env.roms, "gamecube-custom"), "Metroid Prime.rvz")
    server, c = env.start()
    save(c, {"roms/gamecube-custom": ["SDCARD/gamecube"]}, frontends=[fe("retrobat")])
    server.run_sync("old way")
    assert env.link("retrobat", "SDCARD", "gamecube") == os.path.join(env.roms, "gamecube-custom")

    # the name moves from the hand-made copy to a set of the full folder
    c.put("/api/set", json={"folder": "roms/gamecube", "games": ["Metroid Prime.rvz"]})
    save(c, {"roms/gamecube#set": ["SDCARD/gamecube"], "roms/gamecube-custom": [""]})
    res = server.run_sync("set")
    assert res["ok"]
    sd = os.path.join(env.dest, "retrobat", "SDCARD", "gamecube")
    assert not os.path.islink(sd)
    assert env.link("retrobat", "SDCARD", "gamecube", "Metroid Prime.rvz") == os.path.join(gc, "Metroid Prime.rvz")
    assert os.path.isdir(os.path.join(env.roms, "gamecube-custom"))           # never touched

    # someone's own gamelist.xml where the set's goes is left alone
    with open(os.path.join(sd, "gamelist.xml"), "w") as f:
        f.write("<gameList/>")
    res = server.run_sync("kept")
    assert "isn't the set's gamelist" in res["output"]
    assert open(os.path.join(sd, "gamelist.xml")).read() == "<gameList/>"


def test_set_games_survive_a_grid_save_and_bad_names_are_refused(env):
    gc_folder(env)
    server, c = env.start()
    save(c, {"roms/gamecube": ["gc"]}, frontends=[fe("rgs")])
    c.put("/api/set", json={"folder": "roms/gamecube", "games": ["Wind Waker.rvz"]})
    save(c, {"roms/gamecube#set": ["gc-small"]})                       # the grid doesn't send games
    assert state(c)["rows"][1]["games"] == ["Wind Waker.rvz"]
    d = state(c)
    bad = [{"folder": "roms/gamecube#set", "values": ["x"], "games": ["../../etc/passwd"]}]
    r = c.put("/api/mapping", json={"version": d["version"], "frontends": d["frontends"], "rows": bad})
    assert r.status_code == 400
    assert c.get("/api/set?folder=roms/nothing").status_code == 404
    picker = c.get("/api/set?folder=roms/gamecube").get_json()
    assert [g["title"] for g in picker["games"] if g["picked"]] == ["Wind Waker"]
    assert picker["gamelist"] is True


def test_games_inside_plus_folders_are_picked_one_by_one(env):
    sv = os.path.join(env.roms, "scummvm")
    for n in ("+best/Blade Runner (CD Windows).squashfs", "+best/Beneath a Steel Sky (CD DOS).squashfs",
              "+kids/Putt-Putt (DOS).squashfs", "Loose Game.squashfs"):
        put(sv, n)
    put(sv, "gamelist.xml", '<gameList><game><path>./+best/Blade Runner (CD Windows).squashfs</path><name>BR</name></game>'
                            '<game><path>./+kids/Putt-Putt (DOS).squashfs</path><name>PP</name></game></gameList>')
    server, c = env.start()
    save(c, {"roms/scummvm": ["NETWORK/scummvm"]}, frontends=[fe("retrobat")])
    picker = c.get("/api/set?folder=roms/scummvm").get_json()["games"]
    assert [(g["category"], g["title"]) for g in picker] == [
        ("+best", "Beneath a Steel Sky (CD DOS)"), ("+best", "Blade Runner (CD Windows)"), ("+kids", "Putt-Putt (DOS)"),
        ("", "Loose Game")]
    r = c.put("/api/set", json={"folder": "roms/scummvm", "games": ["+best/Blade Runner (CD Windows).squashfs", "../x/y", "+best/../../z"]})
    assert r.get_json()["games"] == 1
    save(c, {"roms/scummvm": ["NETWORK/scummvm"], "roms/scummvm#set": ["DRIVE/scummvm"]})
    assert server.run_sync("t")["ok"]
    best = os.path.join(env.dest, "retrobat", "DRIVE", "scummvm", "+best")
    assert os.path.isdir(best) and not os.path.islink(best)
    assert os.listdir(best) == ["Blade Runner (CD Windows).squashfs"]
    text = open(os.path.join(env.dest, "retrobat", "DRIVE", "scummvm", "gamelist.xml")).read()
    assert "Blade Runner" in text and "Putt-Putt" not in text


def test_space_counts_folders_without_media_and_sets_by_their_picks(env):
    gc = gc_folder(env)
    with open(os.path.join(gc, "Big.rvz"), "w") as f:
        f.write("x" * 1000)
    server, c = env.start()
    c.put("/api/set", json={"folder": "roms/gamecube", "games": ["Big.rvz"]})
    save(c, {"roms/gamecube": ["NETWORK/gamecube"], "roms/gamecube#set": ["SDCARD/gamecube"]},
         frontends=[fe("retrobat")])
    res = server.run_sizes()
    rows = res["rows"]
    full = sum(os.path.getsize(os.path.join(gc, n)) for n in os.listdir(gc) if os.path.isfile(os.path.join(gc, n)))
    assert rows["roms/gamecube"] == full                     # media/ isn't counted
    assert rows["roms/gamecube#set"] == 1000
    d = c.get("/api/sizes").get_json()
    assert d["sizes"]["rows"] == rows and d["running"] is False
    r = c.put("/api/capacities", json={"retrobat/SDCARD": "512", "retrobat/NETWORK": "", "x": "-1"}).get_json()
    assert r["capacities"] == {"retrobat/SDCARD": 512.0}
    assert c.get("/api/sizes").get_json()["capacities"] == {"retrobat/SDCARD": 512.0}


def test_space_sizes_unmapped_folders_and_only_new_ones_on_request(env):
    gc = gc_folder(env)
    make_dirs(env.roms, "snes")
    with open(os.path.join(env.roms, "snes", "a.sfc"), "w") as f:
        f.write("x" * 500)
    server, c = env.start()
    save(c, {"roms/gamecube": ["gamecube"]}, frontends=[fe("rgs")])
    rows = server.run_sizes()["rows"]
    first = rows["roms/snes"]
    assert first >= 500                                      # not mapped, still sized
    # a new set and a changed folder: only the set is new, the folder keeps its old size
    c.put("/api/set", json={"folder": "roms/gamecube", "games": [sorted(os.listdir(gc))[0]]})
    with open(os.path.join(env.roms, "snes", "b.sfc"), "w") as f:
        f.write("x" * 100)
    rows = server.run_sizes(only_new=True)["rows"]
    assert "roms/gamecube#set" in rows and rows["roms/snes"] == first
    assert server.run_sizes()["rows"]["roms/snes"] == first + 100


def test_space_sizes_a_folders_media_on_its_own(env):
    make_dirs(env.roms, "amiga")
    os.makedirs(os.path.join(env.roms, "amiga", "media", "roms"))
    with open(os.path.join(env.roms, "amiga", "a.uae"), "w") as f:
        f.write("x" * 10)
    with open(os.path.join(env.roms, "amiga", "media", "roms", "a.hdf"), "w") as f:
        f.write("x" * 1000)
    server, c = env.start()
    save(c, {"roms/amiga": ["amiga"]}, frontends=[fe("rgs")])
    res = server.run_sizes()
    assert res["media"]["roms/amiga"] == 1000
    assert res["rows"]["roms/amiga"] < 1000
    # sizes from before media was counted: a "new only" run fills in the media
    st = server.load_state()["sizes"]; st.pop("media")
    server.update_state(sizes=st)
    assert server.run_sizes(only_new=True)["media"]["roms/amiga"] == 1000
