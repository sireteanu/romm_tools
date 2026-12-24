"""Building the frontend folders: one link per mapped folder (replaces rom-mapper.sh).

For every row and frontend with a name:
    <mapping folder>/<frontend>/<name>  ->  <source folder>/<path>              (absolute link)
and, when the frontend links media folders and <source>/media exists:
    <mapping folder>/<frontend>/<media location>/<name without its first part>/media
                                        ->  <source folder>/<path>/media
(the same layout rom-mapper.sh made; media location defaults to MEDIA_FULL). When two rows give
one frontend the same name, the first row gets the link.

A custom set row (sets.py, key "<folder>#set") gets a real folder instead of one link: a link per
picked game, a link to media/, and a generated gamelist.xml (the only files a resync writes).

Unlike the script, a resync changes only what differs: missing links are made, links pointing
somewhere else are corrected, links nobody wants any more are removed, and everything else is left
alone - so frontends never see an empty folder while it runs. Only symlinks are ever removed; a
real file or folder inside the mapping folder is reported and kept.
"""
from __future__ import annotations

import os

from . import sets

MEDIA_DEFAULT = "MEDIA_FULL"
FORBIDDEN_DEST = {"", "/", "/mnt", "/mnt/user", "/mnt/disks", "/mnt/cache", "/config", "/data", "/syncdata",
                  "/syncdata/saves", "/syncdata/states"}


def _owner():
    """(uid, gid) to give new links and folders when the container runs as root with PUID/PGID set
    (romm_tools' save sync runs that way), so they belong to the share's user like the rest of the
    files. None when running as that user already (rom-mapper's own setup) or nothing is set."""
    uid, gid = os.environ.get("PUID", "").strip(), os.environ.get("PGID", "").strip()
    if not (uid.isdigit() and gid.isdigit()) or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return None
    return int(uid), int(gid)


def _makedirs(path: str, owner) -> None:
    """os.makedirs, handing every folder it creates to `owner`."""
    missing = []
    p = path
    while p and not os.path.lexists(p):
        missing.append(p)
        p = os.path.dirname(p)
    os.makedirs(path, exist_ok=True)
    if owner:
        for d in reversed(missing):
            try:
                os.lchown(d, *owner)
            except OSError:
                pass


def _symlink(target: str, link: str, owner) -> None:
    os.symlink(target, link)
    if owner:
        try:
            os.lchown(link, *owner)
        except OSError:
            pass


def check_dest(dest: str, source_paths) -> str | None:
    """Why the mapping folder can't be used, or None."""
    d = os.path.abspath(dest) if dest else ""
    if not dest or d in FORBIDDEN_DEST:
        return f"Refusing to use the mapping folder {dest!r} - pick a dedicated folder."
    for s in source_paths:
        s = os.path.abspath(s)
        if d == s or d.startswith(s + "/"):
            return f"The mapping folder {dest} is inside the source folder {s} - pick another one."
        if s.startswith(d + "/"):
            return f"The source folder {s} is inside the mapping folder {dest} - pick another one."
    return None


def desired_links(mapping: dict, dest: str, resolve) -> tuple:
    """-> ({link path: target}, [notes]). `resolve(folder key)` gives the folder on disk or None."""
    want, _files, notes = desired(mapping, dest, resolve)
    return want, notes


def desired(mapping: dict, dest: str, resolve) -> tuple:
    """-> ({link path: target}, {generated file path: text}, [notes]).
    A name inside another row's name ("TurboGrafx-16/CD" under "TurboGrafx-16") makes the outer
    folder a real folder with one link per entry, so the inner row's folder can sit inside it."""
    want: dict = {}
    files: dict = {}
    notes: list = []
    claims: list = []
    taken: set = set()          # link paths already given to a row
    fes = mapping["frontends"]
    for row in mapping["rows"]:
        key = row["folder"]
        src = resolve(sets.base_of(key))
        image = sets.is_image(key)
        if not src or not (os.path.isfile(src) if image else os.path.isdir(src)):
            continue                                   # missing on disk: its links wait for it
        if image:
            # a disk image: one link to the file, named <name>.vhdx (no media, no custom set)
            for fe, raw in zip(fes, row["values"]):
                name = (raw or "").strip()
                if not name:
                    continue
                link = os.path.join(dest, fe["name"], *sets.image_link_name(name, key).split("/"))
                if link in taken:
                    notes.append(f"{fe['name']}/{name}: already given to another folder - {key} skipped")
                    continue
                taken.add(link)
                want[link] = src
            continue
        is_set = sets.is_set(key)
        picked = [g for g in row.get("games") or [] if os.path.lexists(os.path.join(src, g))] if is_set else []
        text = sets.gamelist_text(src, picked) if is_set else None
        for fe, raw in zip(fes, row["values"]):
            name = (raw or "").strip()
            if not name:
                continue
            link = os.path.join(dest, fe["name"], *name.split("/"))
            if link in taken:
                notes.append(f"{fe['name']}/{name}: already given to another folder - {key} skipped")
            else:
                taken.add(link)
                claims.append((link, key, fe, name, src, is_set, picked, text))
            if fe.get("media_toggle") == "1":
                media = os.path.join(src, "media")
                if os.path.isdir(media):
                    rel = name.split("/", 1)[1] if "/" in name else name
                    loc = fe.get("media_location") or MEDIA_DEFAULT
                    # "/retrobat/MEDIA_FULL": a place under the mapping folder, shared by several frontends
                    base = os.path.join(dest, *loc.strip("/").split("/")) if loc.startswith("/") \
                        else os.path.join(dest, fe["name"], *loc.split("/"))
                    mlink = os.path.join(base, *rel.split("/"), "media")
                    want.setdefault(mlink, media)
    for link, key, fe, name, src, is_set, picked, text in claims:
        inner = [t for t in taken if t.startswith(link + "/")]
        if not is_set and not inner:
            want[link] = src
            continue
        if is_set:
            entries = picked
        else:
            try:
                entries = sorted(os.listdir(src))
            except OSError:
                entries = []
        for g in entries:
            p = os.path.join(link, *g.split("/"))
            if any(p == t or t.startswith(p + "/") or p.startswith(t + "/") for t in inner):
                notes.append(f"{fe['name']}/{name}/{g}: a folder of another row is there - skipped")
                continue
            want[p] = os.path.join(src, *g.split("/"))
        if is_set:
            if os.path.isdir(os.path.join(src, "media")) and os.path.join(link, "media") not in taken:
                want[os.path.join(link, "media")] = os.path.join(src, "media")
            if text is not None:
                files[os.path.join(link, sets.GAMELIST)] = text
            if not picked:
                notes.append(f"{fe['name']}/{name}: the custom set of {sets.base_of(key)} has no games yet")
    return want, files, notes


def _clear_link_parents(path: str, dest: str, want: dict, res: dict) -> None:
    """A folder link where a set now needs a real folder (e.g. the old <system>-custom row's link):
    remove it, so the set's folder can be made. Only links nobody wants are removed."""
    rel = os.path.relpath(os.path.dirname(path), dest)
    if rel in (".", ""):
        return
    p = dest
    for part in rel.split(os.sep):
        p = os.path.join(p, part)
        if os.path.islink(p):
            if p in want:
                return
            os.remove(p)
            res["removed"] += 1
            return
        if not os.path.lexists(p):
            return


def _only_stale_links(folder: str, want: dict, files: dict) -> bool:
    """True when the folder holds nothing but links nobody wants and our own gamelists."""
    for root, dirs, names in os.walk(folder):
        for name in dirs + names:
            p = os.path.join(root, name)
            if os.path.islink(p):
                if p in want:
                    return False
            elif name in names and not (name == sets.GAMELIST and sets.is_ours(p) and p not in files):
                return False
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
    return True


def _remove_tree_of_links(folder: str) -> int:
    """Remove the links, our gamelists and then the folders (checked by _only_stale_links first)."""
    n = 0
    for root, dirs, names in os.walk(folder, topdown=False):
        for name in dirs + names:
            p = os.path.join(root, name)
            if os.path.islink(p) or name in names:
                os.remove(p)
                n += 1
        os.rmdir(root)
    return n


def apply(want: dict, dest: str, files: dict | None = None) -> dict:
    """Make the mapping folder match `want` (links) and `files` (generated gamelists).
    -> {created, updated, removed, kept, written, problems}"""
    files = files or {}
    res = {"created": 0, "updated": 0, "removed": 0, "kept": 0, "written": 0, "problems": []}
    dest = os.path.abspath(dest)
    owner = _owner()
    _makedirs(dest, owner)
    real_dest = os.path.realpath(dest)

    for path in sorted(set(want) | set(files)):
        try:
            _clear_link_parents(path, dest, want, res)
        except OSError as e:
            res["problems"].append(f"{os.path.relpath(path, dest)}: {e.strerror or e}")

    for link, target in sorted(want.items()):
        parent = os.path.dirname(link)
        # never create folders through a link (that would write into a source folder)
        probe = parent
        while probe != dest and not os.path.lexists(probe):
            probe = os.path.dirname(probe)
        if not os.path.realpath(probe).startswith(real_dest):
            res["problems"].append(f"{os.path.relpath(link, dest)}: its folder is a link to another place - skipped")
            continue
        try:
            _makedirs(parent, owner)
            if os.path.islink(link):
                if os.readlink(link) == target:
                    res["kept"] += 1
                    continue
                os.remove(link)
                _symlink(target, link, owner)
                res["updated"] += 1
            elif os.path.isdir(link) and _only_stale_links(link, want, files):
                n = _remove_tree_of_links(link)      # was a folder of per-entry links; now one link again
                res["removed"] += n
                _symlink(target, link, owner)
                res["created"] += 1
            elif os.path.lexists(link):
                res["problems"].append(f"{os.path.relpath(link, dest)}: a real file or folder is in the way - left alone")
            else:
                _symlink(target, link, owner)
                res["created"] += 1
        except OSError as e:
            res["problems"].append(f"{os.path.relpath(link, dest)}: {e.strerror or e}")

    for path, text in sorted(files.items()):
        parent = os.path.dirname(path)
        if not os.path.realpath(parent if os.path.lexists(parent) else os.path.dirname(parent)).startswith(real_dest):
            res["problems"].append(f"{os.path.relpath(path, dest)}: its folder is a link to another place - skipped")
            continue
        try:
            _makedirs(parent, owner)
            if os.path.islink(path):
                os.remove(path)
            elif os.path.lexists(path):
                with open(path, encoding="utf-8", errors="replace") as f:
                    if f.read() == text:
                        res["kept"] += 1
                        continue
                if not sets.is_ours(path):
                    res["problems"].append(f"{os.path.relpath(path, dest)}: a file that isn't the set's gamelist is in the way - left alone")
                    continue
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
            if owner:
                try:
                    os.lchown(path, *owner)
                except OSError:
                    pass
            res["written"] += 1
        except OSError as e:
            res["problems"].append(f"{os.path.relpath(path, dest)}: {e.strerror or e}")

    # remove links nobody wants any more, then folders left empty (never the mapping folder itself)
    stray = 0
    for root, dirs, names_files in os.walk(dest, topdown=False):
        for name in dirs + names_files:
            p = os.path.join(root, name)
            if os.path.islink(p):
                if p not in want:
                    try:
                        os.remove(p)
                        res["removed"] += 1
                    except OSError as e:
                        res["problems"].append(f"{os.path.relpath(p, dest)}: {e.strerror or e}")
            elif name in names_files:
                if p in files:
                    continue
                if name == sets.GAMELIST and sets.is_ours(p):
                    try:
                        os.remove(p)                 # a set's gamelist nobody wants any more
                        res["removed"] += 1
                    except OSError as e:
                        res["problems"].append(f"{os.path.relpath(p, dest)}: {e.strerror or e}")
                    continue
                stray += 1
        if root != dest:
            try:
                os.rmdir(root)                     # only succeeds when it's empty
            except OSError:
                pass
    if stray:
        res["problems"].append(f"{stray} file(s) in the mapping folder aren't links - left alone")
    return res


def describe(res: dict) -> str:
    out = (f"{res['created']} links created, {res['updated']} corrected, {res['removed']} removed, "
           f"{res['kept']} unchanged")
    if res.get("written"):
        out += f", {res['written']} set gamelist(s) written"
    if res["problems"]:
        out += f"; {len(res['problems'])} problem(s)"
    return out
