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

# "(Disc 1)", "[Disk 2 of 3]", "(CD1)", "(Track 02)", "(Side A)" - parts that differ between the
# files of one game
_PART = re.compile(r"\s*[\(\[]\s*(?:dis[ck]|cd|track|side|tape|part)\s*(?:\d{1,2}|[a-d])(?:\s*of\s*\d{1,2})?\s*[\)\]]", re.I)
_EXTS = {".cue", ".bin", ".img", ".iso", ".chd", ".gdi", ".raw", ".ccd", ".sub", ".m3u", ".zip", ".7z",
         ".rvz", ".wbfs", ".cso", ".pbp", ".ecm", ".ape", ".wav", ".mds", ".mdf", ".toc"}


IMAGE_EXTS = (".vhdx", ".vhd")


def is_image(key: str) -> bool:
    """A disk image row (roms/segaer-retrobat.vhdx): a file, mapped as a link to the image itself.
    RetroBat Folder Switcher mounts it and mirrors its contents into a folder of the mapped name."""
    return (key or "").lower().endswith(IMAGE_EXTS)


def image_link_name(name: str, key: str) -> str:
    """The link's file name: the mapped name plus the image's extension (segaer -> segaer.vhdx)."""
    ext = os.path.splitext(key)[1].lower()
    return name if name.lower().endswith(IMAGE_EXTS) else name + ext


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
