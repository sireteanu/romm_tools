"""Custom sets: a smaller copy of a system for one place, made of links to the picked games."""
import os

from conftest import fe, save, state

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

    # import: the -custom row's names move to the set, the -custom row stays, unmapped
    prev = c.get("/api/sets/import-custom").get_json()["systems"]
    assert prev == [{"custom": "roms/gamecube-custom", "folder": "roms/gamecube", "has_set": False,
                     "in_mapping": True, "picked": 1, "fuzzy": [], "review": [], "only_custom": [],
                     "different_size": [], "ignored": []}]
    r = c.post("/api/sets/import-custom", json={"folders": ["roms/gamecube"]}).get_json()
    assert r["imported"][0]["games"] == 1
    rows = {x["folder"]: x for x in state(c)["rows"]}
    assert rows["roms/gamecube#set"]["values"] == ["SDCARD/gamecube"]
    assert rows["roms/gamecube#set"]["games"] == ["Metroid Prime.rvz"]
    assert rows["roms/gamecube-custom"]["values"] == [""]
    assert os.path.isdir(os.path.join(env.roms, "gamecube-custom"))           # never deleted

    res = server.run_sync("set")
    assert res["ok"]
    sd = os.path.join(env.dest, "retrobat", "SDCARD", "gamecube")
    assert not os.path.islink(sd)
    assert env.link("retrobat", "SDCARD", "gamecube", "Metroid Prime.rvz") == os.path.join(gc, "Metroid Prime.rvz")

    # someone's own gamelist.xml where the set's goes is left alone
    with open(os.path.join(sd, "gamelist.xml"), "w") as f:
        f.write("<gameList/>")
    res = server.run_sync("kept")
    assert "isn't the set's gamelist" in res["output"]
    assert open(os.path.join(sd, "gamelist.xml")).read() == "<gameList/>"


def test_import_skips_systems_with_games_only_in_custom(env):
    gc_folder(env)
    put(os.path.join(env.roms, "gamecube-custom"), "Metroid Prime.rvz", "different")
    put(os.path.join(env.roms, "gamecube-custom"), "Homebrew.rvz")
    server, c = env.start()
    save(c, {"roms/gamecube-custom": ["SDCARD/gamecube"]}, frontends=[fe("retrobat")])
    prev = c.get("/api/sets/import-custom").get_json()["systems"][0]
    assert prev["only_custom"] == ["Homebrew.rvz"] and prev["different_size"] == ["Metroid Prime.rvz"]
    r = c.post("/api/sets/import-custom", json={"folders": ["roms/gamecube"]}).get_json()
    assert r["imported"] == [] and "only in roms/gamecube-custom" in r["skipped"][0]["reason"]
    assert all(not x["folder"].endswith("#set") for x in state(c)["rows"])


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


def test_fuzzy_matching_of_custom_games(tmp_path):
    full = ["Legend of Zelda, The - Wind Waker (USA).rvz", "Disney-Pixar The Incredibles (USA).rvz",
            "Super Game (USA).rvz", "Super Game 2 (USA).rvz", "Soulcalibur II (USA).rvz", "Hexen - Beyond Heretic (USA).chd"]
    m = sets.fuzzy_match
    assert m("Legend of Zelda, The - Wind Waker (Europe).iso", full) == ("auto", full[0])     # region, file type
    assert m("The Legend of Zelda - Wind Waker.rvz", full) == ("auto", full[0])             # "The" moved
    assert m("Soul Calibur II (USA).rvz", full) == ("auto", full[4])                        # spacing
    assert m("Incredibles, The (USA).rvz", full) == ("review", full[1])                      # extra words
    assert m("Hexen (USA).chd", full) == ("review", full[5])
    assert m("Hexen - Beyond Heretic - Deathkings Edition (USA).chd", full) == ("review", full[5])   # words it lacks
    assert m("Super Game 3 (USA).rvz", full) == ("none", None)                               # a sequel isn't a match
    assert m("Super Game 2 (Japan).rvz", full) == ("auto", full[3])


def test_import_uses_fuzzy_matches_whole_games_and_asks_about_the_rest(env):
    gc = os.path.join(env.roms, "gamecube")
    for n in ("Tales (USA) (Disc 1).rvz", "Tales (USA) (Disc 2).rvz", "Tales (USA).m3u",
              "Disney-Pixar The Incredibles (USA).rvz", "Metroid Prime (USA).rvz"):
        put(gc, n)
    cust = os.path.join(env.roms, "gamecube-custom")
    for n in ("Tales (Europe).m3u", "Incredibles, The (USA).rvz", "Homebrew.rvz", "cover.jpg", "Metroid Prime (USA).rvz"):
        put(cust, n)
    server, c = env.start()
    save(c, {"roms/gamecube-custom": ["SDCARD/gamecube"]}, frontends=[fe("retrobat")])
    prev = c.get("/api/sets/import-custom").get_json()["systems"][0]
    assert prev["fuzzy"] == [{"custom": "Tales (Europe).m3u", "match": "Tales (USA).m3u"}]
    assert prev["review"] == [{"custom": "Incredibles, The (USA).rvz", "match": "Disney-Pixar The Incredibles (USA).rvz"}]
    assert prev["only_custom"] == ["Homebrew.rvz"] and prev["ignored"] == ["cover.jpg"]
    # not accepted yet: skipped
    r = c.post("/api/sets/import-custom", json={"folders": ["roms/gamecube"]}).get_json()
    assert r["imported"] == []
    # accept the suggestion and leave the homebrew out
    r = c.post("/api/sets/import-custom", json={"folders": ["roms/gamecube"],
                                                 "accept": {"roms/gamecube": ["Incredibles, The (USA).rvz"]},
                                                 "leave_out": ["roms/gamecube"]}).get_json()
    assert r["imported"][0]["left_out"] == ["Homebrew.rvz"]
    games = {x["folder"]: x for x in state(c)["rows"]}["roms/gamecube#set"]["games"]
    assert games == ["Disney-Pixar The Incredibles (USA).rvz", "Metroid Prime (USA).rvz", "Tales (USA) (Disc 1).rvz",
                     "Tales (USA) (Disc 2).rvz", "Tales (USA).m3u"]                 # whole game: both discs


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


def test_custom_categories_match_game_by_game(env):
    for base in ("scummvm", "scummvm-custom"):
        put(os.path.join(env.roms, base), "+best/Blade Runner (CD Windows).squashfs")
    put(os.path.join(env.roms, "scummvm"), "+best/Other.squashfs")
    put(os.path.join(env.roms, "scummvm-custom"), "+kids/Blade Runner (CD Windows).squashfs")   # moved category
    server, c = env.start()
    save(c, {"roms/scummvm-custom": ["DRIVE/scummvm"]}, frontends=[fe("retrobat")])
    prev = c.get("/api/sets/import-custom").get_json()["systems"][0]
    assert prev["only_custom"] == [] and prev["picked"] == 1
