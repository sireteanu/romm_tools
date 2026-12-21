"""Custom sets: a smaller copy of a system for one place, without storing any game twice.

A set belongs to one ROM folder (a row of the Frontend links grid) and is its own row in the grid,
keyed "<folder key>#set", right under the folder. You map it like any row, usually with the same
name as the full folder in another place:

    RETROBAT/NETWORK/gamecube  ->  the gamecube row      (one link to the whole folder)
    RETROBAT/SDCARD/gamecube   ->  the gamecube#set row  (a real folder of links, one per game)

The set's folder is a real folder holding one link per picked game (file or folder) into the ROM
folder, a link to the ROM folder's media/, and a gamelist.xml cut down to the picked games (when the
ROM folder has one). Copying the folder (robocopy, rsync) copies the real files through the links.

What's picked is stored as the names of entries directly inside the ROM folder ("Game.rvz",
"Game (Disc 1).chd", "Game.m3u", "PS3 Game/"). Folders whose name starts with "+" ("+translations",
"+best") are categories: the games inside them are listed and picked one by one, as
"+best/Game.squashfs", and the set gets a real "+best" folder holding their links. The picker groups the entries of one game (discs,
tracks, an .m3u and the files it lists) so picking a game picks all of them.

The generated gamelist.xml carries MARKER, so a resync can tell it from a file someone put there
and only ever replaces or removes its own.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET

from .gamelists import GAMELIST, MAX_GAMELIST_BYTES, MEDIA_DIRS, clean_path

SUFFIX = "#set"
MARKER = "made by romm_tools for a custom set - it is replaced on every resync"
CUSTOM_SUFFIX = "-custom"

# "(Disc 1)", "[Disk 2 of 3]", "(CD1)", "(Track 02)", "(Side A)" - parts that differ between the
# files of one game
_PART = re.compile(r"\s*[\(\[]\s*(?:dis[ck]|cd|track|side|tape|part)\s*(?:\d{1,2}|[a-d])(?:\s*of\s*\d{1,2})?\s*[\)\]]", re.I)
_EXTS = {".cue", ".bin", ".img", ".iso", ".chd", ".gdi", ".raw", ".ccd", ".sub", ".m3u", ".zip", ".7z",
         ".rvz", ".wbfs", ".cso", ".pbp", ".ecm", ".ape", ".wav", ".mds", ".mdf", ".toc"}


def is_set(key: str) -> bool:
    return key.endswith(SUFFIX)


def base_of(key: str) -> str:
    return key[: -len(SUFFIX)] if is_set(key) else key


def set_key(key: str) -> str:
    return base_of(key) + SUFFIX


def skip_entry(name: str) -> bool:
    n = name.casefold()
    return n.startswith(".") or n == GAMELIST or n in MEDIA_DIRS


def is_category(name: str) -> bool:
    return name.startswith("+")


def safe_entry(entry: str) -> bool:
    """A picked entry: a name inside the folder, or "<category>/<name>"."""
    if not isinstance(entry, str) or not entry or entry.startswith("/") or "\\" in entry or "\n" in entry:
        return False
    parts = entry.split("/")
    if len(parts) > 2 or any(p in ("", ".", "..") for p in parts):
        return False
    return len(parts) == 1 or is_category(parts[0])


def entries(folder: str) -> list:
    """[(name, is_dir, size)] directly inside a ROM folder, skipping media, gamelists and hidden ones;
    the entries of a "+category" folder are listed instead of the folder, as "+category/<name>"."""
    out = []
    for name, is_dir, size in _entries(folder):
        if is_dir and is_category(name):
            out += [(f"{name}/{n}", d, s) for n, d, s in _entries(os.path.join(folder, name))]
        else:
            out.append((name, is_dir, size))
    return out


def _entries(folder: str) -> list:
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if skip_entry(e.name):
                    continue
                try:
                    is_dir = e.is_dir()
                    size = 0 if is_dir else e.stat().st_size
                except OSError:
                    continue
                out.append((e.name, is_dir, size))
    except OSError:
        return []
    out.sort(key=lambda x: x[0].casefold())
    return out


def _title(name: str, is_dir: bool) -> str:
    stem = name
    if not is_dir:
        root, ext = os.path.splitext(name)
        if ext:
            stem = root
    t = _PART.sub("", stem).strip()
    return t or stem


def _m3u_parts(path: str) -> list:
    """First path parts of the files an .m3u lists ("Disc 1.chd", ".hidden/Disc 1.chd" -> ".hidden")."""
    try:
        if os.path.getsize(path) > 64 * 1024:
            return []
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        p = line.strip().replace("\\", "/")
        if not p or p.startswith("#") or p.startswith("/") or ".." in p.split("/"):
            continue
        p = p[2:] if p.startswith("./") else p
        out.append(p.split("/", 1)[0])
    return out


def games(folder: str) -> list:
    """The games in a ROM folder for the picker: [{"title", "entries", "size", "dir"}], each entry
    once. Files of one game (discs, tracks, an .m3u and what it lists) are one game."""
    items = entries(folder)
    names = {n for n, _, _ in items}
    groups: dict = {}
    order = []
    for name, is_dir, size in items:
        cat, _, base = name.rpartition("/")
        key = (cat + "/" + _title(base, is_dir)).casefold()
        if key not in groups:
            groups[key] = {"title": _title(base, is_dir), "category": cat, "entries": [], "size": 0, "dir": is_dir}
            order.append(key)
        g = groups[key]
        g["entries"].append(name)
        g["size"] += size
    # an .m3u pulls in the files it lists, even when they're named differently or hidden
    sizes = {n: s for n, _, s in items}
    for key in order:
        g = groups[key]
        for name in list(g["entries"]):
            if name.lower().endswith(".m3u"):
                cat = g["category"]
                for part in _m3u_parts(os.path.join(folder, name)):
                    part = f"{cat}/{part}" if cat else part
                    if part in g["entries"]:
                        continue
                    if part in names or os.path.lexists(os.path.join(folder, part)):
                        g["entries"].append(part)
                        g["size"] += sizes.get(part, 0)
                        other = groups.get((cat + "/" + _title(part.rpartition("/")[2], False)).casefold())
                        if other is not None and other is not g and part in other["entries"]:
                            other["entries"].remove(part)
                            other["size"] -= sizes.get(part, 0)
    return [groups[k] for k in order if groups[k]["entries"]]


def gamelist_text(folder: str, picked) -> str | None:
    """The ROM folder's gamelist.xml with only the picked games, or None when there is none."""
    path = os.path.join(folder, GAMELIST)
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_GAMELIST_BYTES:
            return None
        tree = ET.parse(path)
    except (OSError, ET.ParseError):
        return None
    keep = {p.casefold() for p in picked}
    root = tree.getroot()
    for el in list(root):
        if el.tag not in ("game", "folder"):
            continue
        rel = clean_path(el.findtext("path") or "").casefold()
        parts = rel.split("/")
        if not rel or not any("/".join(parts[:i]) in keep for i in range(1, min(len(parts), 2) + 1)):
            root.remove(el)
    root.insert(0, ET.Comment(f" {MARKER} "))
    ET.indent(tree, space="\t")
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def is_ours(path: str) -> bool:
    """A gamelist.xml written for a set (it carries MARKER near the top)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return MARKER in f.read(4096)
    except OSError:
        return False


# files that sit in -custom folders but aren't games (covers, notes)
JUNK_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".txt", ".nfo", ".db", ".url", ".pdf", ".md"}
_STOP = {"the", "a", "an", "of", "and", "disney", "pixar"}
_SEQUEL = re.compile(r"^(\d{1,2}|ii|iii|iv|v|vi|vii|viii|ix|x)$")
_BRACKETS = re.compile(r"[\(\[][^\)\]]*[\)\]]")


def _stem(name: str) -> str:
    root, ext = os.path.splitext(name)
    return root if ext and len(ext) <= 5 else name


def _tags(name: str) -> list:
    return [t.casefold() for t in _BRACKETS.findall(_stem(name))]


def norm_title(name: str) -> str:
    """"Legend of Zelda, The - Ocarina (USA) (Rev 1).rvz" -> "the legend of zelda ocarina"."""
    t = _BRACKETS.sub(" ", _stem(name)).casefold()
    t = re.sub(r"^(.*?),\s*(the|a|an)\b(.*)$", r"\2 \1\3", t)
    t = t.replace("&", " and ").replace("+", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def _tokens(name: str) -> set:
    return {t for t in norm_title(name).split() if t not in _STOP}


class Matcher:
    """The entries of a full folder, indexed once for fuzzy_match (a big folder has tens of thousands)."""

    def __init__(self, candidates: list):
        self.candidates = list(candidates)
        self.by_stem, self.by_norm, self.by_compact, self.by_token = {}, {}, {}, {}
        self.tokens = {}
        for m in self.candidates:
            base = m.rpartition("/")[2]                   # a "+category/" in front isn't part of the title
            n = norm_title(base)
            self.by_stem.setdefault(_stem(base).casefold(), []).append(m)
            self.by_norm.setdefault(n, []).append(m)
            self.by_compact.setdefault(n.replace(" ", ""), []).append(m)
            toks = {t for t in n.split() if t not in _STOP}
            self.tokens[m] = toks
            for t in toks:
                self.by_token.setdefault(t, []).append(m)

    def match(self, name: str) -> tuple:
        cat, _, base = name.rpartition("/")

        def tag_score(m):
            a, b = _tags(base), _tags(m)
            return (sum(1 for t in a if t in b) + (1 if os.path.splitext(m)[1].casefold() == os.path.splitext(base)[1].casefold() else 0)
                    + (2 if m.rpartition("/")[0] == cat else 0))

        n = norm_title(base)
        hits = self.by_stem.get(_stem(base).casefold()) or self.by_norm.get(n) or \
            (self.by_compact.get(n.replace(" ", "")) if n else None)
        if hits:
            return "auto", max(hits, key=tag_score)
        a = {t for t in n.split() if t not in _STOP}
        if not a:
            return "none", None
        # candidates sharing a word with the title (very common words are skipped as a way in)
        pool = set()
        for t in a:
            hits = self.by_token.get(t, ())
            if len(hits) <= 3000:
                pool.update(hits)
        best, best_d = None, None
        for m in pool:
            b = self.tokens[m]
            inter = a & b
            if inter != a and inter != b:
                continue
            diff = a ^ b
            if any(_SEQUEL.match(t) for t in diff):        # "Game 2" is never "Game"
                continue
            d = (len(diff), -tag_score(m), m)
            if best_d is None or d < best_d:
                best, best_d = m, d
        return ("review", best) if best else ("none", None)


def fuzzy_match(name: str, candidates) -> tuple:
    """Best entry of the full folder for an entry of a -custom folder that has no exact twin.
    -> ("auto", entry): same title once file type, region tags, "The" and punctuation are ignored;
       ("review", entry): one title's words are all in the other (an edition, a subtitle) - needs a look;
       ("none", None). `candidates`: the full folder's entries, or a Matcher of them."""
    m = candidates if isinstance(candidates, Matcher) else Matcher(candidates)
    return m.match(name)


def compare_custom(base: str, custom: str) -> dict:
    """A <system>-custom folder against its full folder: what can become a set.
    -> {"picked": [entries of the full folder, whole games], "fuzzy": [{"custom", "match"}] (safe matches
       by title), "review": [{"custom", "match"}] (likely matches to check), "only_custom": [no match],
       "different_size": [same name, other size], "ignored": [covers, notes]}"""
    full_items = entries(base)
    full = {n.casefold(): (n, d, s) for n, d, s in full_items}
    names = Matcher([n for n, _, _ in full_items])
    group_of = {}
    for g in games(base):
        for e in g["entries"]:
            group_of[e] = g["entries"]
    picked, fuzzy, review, only, differ, ignored = [], [], [], [], [], []

    def take(entry):
        for e in group_of.get(entry, [entry]):
            if e not in picked:
                picked.append(e)

    for name, is_dir, size in entries(custom):
        if not is_dir and os.path.splitext(name)[1].casefold() in JUNK_EXTS:
            ignored.append(name)
            continue
        hit = full.get(name.casefold())
        if hit is None and "/" in name:         # a game moved out of (or into) a category
            hit = next((v for k, v in full.items() if k.rpartition("/")[2] == name.rpartition("/")[2].casefold()), None)
        if hit is not None:
            take(hit[0])
            if not is_dir and not hit[1] and hit[2] != size:
                differ.append(name)
            continue
        kind, m = fuzzy_match(name, names)
        if kind == "auto":
            fuzzy.append({"custom": name, "match": m})
            take(m)
        elif kind == "review":
            review.append({"custom": name, "match": m})
        else:
            only.append(name)
    return {"picked": picked, "fuzzy": fuzzy, "review": review, "only_custom": only,
            "different_size": differ, "ignored": ignored, "group_of": group_of}
