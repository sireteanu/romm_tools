"""ROM folders (from rom-mapper): the Frontend links and RomM library pages of romm_tools.

Keeps the mapping (frontends x folders) in rom-mapper-mapping.json in the config folder, scans
the source folders for new/removed folders, and keeps the frontend links in line with it
(links.py) on demand or on a schedule.

RomM (romm.py): decides which download folder is which RomM platform and generates the volume lines
for RomM's compose file plus a config.yml. Settings and folder choices live in romm-mapper.json in
the config folder - the same file Rom Sync used.

This is a FastAPI app; romm_tools mounts it under /roms/ in the main web server
(src/web.py), so it shares the port, the optional password and the log with save sync.
"""

import csv
import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone

from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from . import links, romm, sets
from ..version import get_version

__version__ = get_version()

# --- CONFIGURATION (environment variables) ---
# The config folder is the app data folder (/data) unless CONFIG_DIR says otherwise - e.g. a
# rom-mapper config folder kept at /config when moving over from rom-mapper.
CONFIG_DIR = os.environ.get("CONFIG_DIR") or os.environ.get("DATA_DIR", "/data")
MAPPING_FILE = os.environ.get("MAPPING_FILE", os.path.join(CONFIG_DIR, "rom-mapper-mapping.json"))
SRC_BASE = os.environ.get("SRC_BASE", "")     # "" = set the source folders in the page
DEST_PATH = os.environ.get("DEST_PATH", "")   # "" = no frontend links until it's set
STATE_FILE = os.environ.get(
    "STATE_FILE", os.path.join(CONFIG_DIR, "rom-mapper-state.json")
)
# RomM: the download folder(s) to map (e.g. Rom Sync's lolroms folder), mounted at the same path as
# on the host; several separated by ";" (first = preferred when two give the same platform).
# Can also be set in the UI; "" = RomM section not set up yet.
ROMM_SOURCE = os.environ.get("ROMM_SOURCE", "")
# ----------------------------------------------

DEFAULT_SETTINGS = {
    # source folders for the mapping grid: [{"path", "label", "depth"}]; [] = SRC_BASE (one level)
    "sources": [],
    "scan_enabled": True,
    "scan_every": 1,
    "scan_unit": "hours",
    "auto_add_new": True,
    "sync_enabled": False,
    "sync_every": 1,
    "sync_unit": "days",
}

# Schedule units (seconds each) and the shortest / longest interval allowed.
UNITS = {"minutes": 60, "hours": 3600, "days": 86400}
MIN_INTERVAL = {"scan": 60, "sync": 300}
MAX_INTERVAL = 365 * 86400

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app = FastAPI(title="romm_tools ROM folders", docs_url=None, redoc_url=None, openapi_url=None)
# Large JSON answers (the RomM list of a big share is several MB) are gzipped when the browser accepts it.
app.add_middleware(GZipMiddleware, minimum_size=4096, compresslevel=5)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def jsonify(obj, status_code: int = 200):
    """JSON answer without FastAPI's slow re-encoding of big plain dicts."""
    return JSONResponse(obj, status_code=status_code)

csv_lock = threading.RLock()      # guards reads/writes of the mapping and state file
romm_lock = threading.RLock()     # guards romm-mapper.json and the platform links
sync_lock = threading.Lock()      # only one sync at a time
activity = deque(maxlen=200)      # in-memory event log for the UI


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(msg):
    """Recent events for the page, and the app log (the Logs page shows both parts of the app)."""
    activity.appendleft({"time": now_iso(), "msg": msg})
    logger.info(f"[ROM folders] {msg}")


# ---------------------------------------------------------------- state file

def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    data["settings"] = {**DEFAULT_SETTINGS, **convert_schedule(dict(data.get("settings", {})))}
    data.setdefault("last_scan", None)
    data.setdefault("last_sync", None)
    data.setdefault("sizes", None)          # last space calculation: {"at", "seconds", "rows": {key: bytes}}
    data.setdefault("capacities", {})       # space calculator: {"<frontend>/<folder>": GB}
    return data


def best_unit(minutes):
    """A number of minutes -> (every, unit) in the largest unit that divides it evenly."""
    for unit in ("days", "hours"):
        size = UNITS[unit] // 60
        if minutes >= size and minutes % size == 0:
            return minutes // size, unit
    return minutes, "minutes"


def convert_schedule(saved):
    """Before 1.0.3 the schedule was scan_interval_minutes / sync_interval_hours; now each is a
    number and a unit (minutes, hours or days)."""
    for kind, old, minutes_per in (("scan", "scan_interval_minutes", 1), ("sync", "sync_interval_hours", 60)):
        if old not in saved:
            continue
        value = saved.pop(old)
        if f"{kind}_every" in saved:
            continue
        try:
            minutes = max(1, round(float(value) * minutes_per))
        except (TypeError, ValueError):
            continue
        saved[f"{kind}_every"], saved[f"{kind}_unit"] = best_unit(minutes)
    return saved


def interval_seconds(settings, kind):
    """How often the scan ("scan") or resync ("sync") runs, in seconds."""
    try:
        seconds = float(settings[f"{kind}_every"]) * UNITS.get(settings[f"{kind}_unit"], 3600)
    except (KeyError, TypeError, ValueError):
        seconds = 0
    return min(MAX_INTERVAL, max(MIN_INTERVAL[kind], seconds))


def save_state(data):
    atomic_write(STATE_FILE, json.dumps(data, indent=2))


def update_state(**changes):
    with csv_lock:
        data = load_state()
        data.update(changes)
        save_state(data)
        return data


def atomic_write(path, text):
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


# ---------------------------------------------------------------- mapping model

def read_raw():
    """The saved mapping as text (JSON), "" if there is none."""
    try:
        with open(MAPPING_FILE, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def version_of(raw):
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def empty_mapping():
    return {"key_header": "Folder", "frontends": [], "rows": []}


def parse_mapping(raw):
    """Saved JSON -> {key_header, frontends: [{name, media_toggle, media_location}], rows: [{folder, values}]}"""
    if not raw.strip():
        return empty_mapping()
    data = json.loads(raw)
    fes = [{"name": str(f.get("name") or ""), "media_toggle": "1" if str(f.get("media_toggle")) == "1" else "0",
            "media_location": str(f.get("media_location") or "")} for f in data.get("frontends") or []]
    rows = []
    for r in data.get("rows") or []:
        vals = [str(v or "") for v in r.get("values") or []]
        row = {"folder": str(r.get("folder") or ""), "values": (vals + [""] * len(fes))[:len(fes)]}
        if sets.is_set(row["folder"]):
            row["games"] = [str(g) for g in r.get("games") or [] if g]
        rows.append(row)
    return {"key_header": data.get("key_header") or "Folder", "frontends": fes, "rows": rows}


def _saved_row(r):
    out = {"folder": r["folder"], "values": r["values"]}
    if sets.is_set(r["folder"]):
        out["games"] = list(r.get("games") or [])
    return out


def write_mapping(m):
    text = json.dumps({"key_header": m.get("key_header") or "Folder", "frontends": m["frontends"],
                       "rows": [_saved_row(r) for r in m["rows"]]},
                      ensure_ascii=False, indent=1)
    if os.path.exists(MAPPING_FILE):
        shutil.copy2(MAPPING_FILE, MAPPING_FILE + ".bak")
    atomic_write(MAPPING_FILE, text)
    return version_of(text)


def bad_path_part(value, allow_slash):
    """Return an error string if value would be unsafe/unparseable, else None."""
    if "," in value:
        return "cannot contain a comma"
    if "\\" in value or "\n" in value or "\r" in value:
        return "contains an invalid character"
    if not allow_slash and "/" in value:
        return "cannot contain '/'"
    if value.startswith("/"):
        return "cannot start with '/'"
    if any(p in ("..", ".") for p in value.split("/")):
        return "cannot contain '.' or '..' path segments"
    return None


def validate_mapping(m):
    errors = []
    fes = m.get("frontends") or []
    seen = set()
    for f in fes:
        name = (f.get("name") or "").strip()
        f["name"] = name
        f["media_toggle"] = "1" if str(f.get("media_toggle")) in ("1", "true", "True") else "0"
        f["media_location"] = (f.get("media_location") or "").strip()
        if not name:
            errors.append("A frontend column has no name.")
        elif err := bad_path_part(name, allow_slash=True):   # "retrobat/sdcard": a folder inside a folder
            errors.append(f"Frontend '{name}' {err}.")
        if name in seen:
            errors.append(f"Frontend '{name}' appears twice.")
        seen.add(name)
        loc = f["media_location"]
        if loc.startswith("/") and not loc.startswith("//") and len(loc) > 1:
            loc = loc[1:]                      # "/<folder>": under the mapping folder, shared by frontends
        if loc and (err := bad_path_part(loc, allow_slash=True)):
            errors.append(f"Media location for '{name}' {err}.")

    seen = set()
    for r in m.get("rows") or []:
        folder = r.get("folder") or ""
        if not folder.strip():
            errors.append("A row has no folder name.")
            continue
        if err := bad_path_part(sets.base_of(folder), allow_slash=True):
            errors.append(f"Folder '{folder}' {err}.")
        for g in r.get("games") or [] if sets.is_set(folder) else []:
            if not sets.safe_entry(g):
                errors.append(f"Custom set of '{sets.base_of(folder)}': '{g}' isn't a name inside the folder.")
        if folder in seen:
            errors.append(f"Folder '{folder}' appears twice.")
        seen.add(folder)
        vals = [(v or "").strip() for v in (r.get("values") or [])]
        vals = (vals + [""] * len(fes))[: len(fes)]
        r["values"] = vals
        for fe, v in zip(fes, vals):
            if v and (err := bad_path_part(v, allow_slash=True)):
                errors.append(f"{folder} → {fe['name']}: '{v}' {err}.")
    return errors


# ---------------------------------------------------------------- scanning

SKIP_DIRS = {"media"}               # linked through the frontend's "link media/ folders" option


def clean_label(text):
    out = "".join(c for c in text if c not in "/\\=;,:\n\r").strip() or "roms"
    return out


def get_sources(settings=None):
    """The grid's source folders in order: [{"path", "label", "depth"}]. Without a saved list:
    SRC_BASE (several separated by ";"), looked at one level deep - the original behaviour."""
    settings = settings or load_state()["settings"]
    src = [dict(x) for x in settings.get("sources") or [] if x.get("path")]
    if not src:
        labels = set()
        for path in [p.strip().rstrip("/") for p in SRC_BASE.split(";") if p.strip()]:
            label = unique_label(clean_label(os.path.basename(path)), labels)
            labels.add(label)
            src.append({"path": path, "label": label, "depth": 1})
    for x in src:
        x["depth"] = max(1, min(6, int(x.get("depth") or 1)))
    return src


def unique_label(label, taken):
    if label not in taken:
        return label
    n = 2
    while f"{label}-{n}" in taken:
        n += 1
    return f"{label}-{n}"


def split_key(key, sources):
    """Row key -> (source, path inside it). "lolroms/Nintendo/Super Famicom" -> the
    lolroms source; a key without a known label belongs to the first source (older data)."""
    head, _, rest = key.partition("/")
    for x in sources:
        if x["label"] == head:
            return x, rest
    return (sources[0] if sources else None), key


def key_path(key, sources):
    """The folder on disk for a row key (a custom set's key gives its folder's path)."""
    src, rest = split_key(sets.base_of(key), sources)
    if src is None:
        return None
    return os.path.join(src["path"], rest) if rest else src["path"]


def full_key(key, sources):
    """Show and save every row with its source's label in front."""
    src, rest = split_key(key, sources)
    if src is None:
        return key
    return f"{src['label']}/{rest}" if rest else src["label"]


_folders_cache = {"key": None, "at": 0.0, "value": None}


def list_source_folders(sources=None, fresh=True):
    """Every folder in the source folders down to each one's depth, as "label/path" keys.
    Raises RuntimeError naming the first source folder that isn't there. The page refreshes every
    30 s; with fresh=False a result up to 10 s old is reused instead of reading the disk again."""
    sources = sources if sources is not None else get_sources()
    key = tuple((x["path"], x["label"], x["depth"]) for x in sources)
    c = _folders_cache
    if not fresh and c["key"] == key and time.time() - c["at"] < 10:
        return list(c["value"])
    value = _list_source_folders(sources)
    c.update(key=key, at=time.time(), value=value)
    return list(value)


def _list_source_folders(sources):
    if not sources:
        raise RuntimeError("No source folder is set - add one under Source folders.")
    out = []
    for src in sources:
        base = src["path"]
        if not os.path.isdir(base):
            raise RuntimeError(f"Source folder not found: {base} (is it inside the folder mounted into the container?)")

        def walk(path, rel, depth):
            try:
                entries = sorted(os.scandir(path), key=lambda e: e.name.lower())
            except OSError:
                return
            for e in entries:
                if e.name.startswith(".") or e.name.lower() in SKIP_DIRS:
                    continue
                try:
                    if e.is_symlink():
                        continue
                    if not e.is_dir():
                        # disk images (.vhdx) are rows too: mapped as a link to the file
                        if sets.is_image(e.name) and e.is_file():
                            out.append(f"{src['label']}/{rel}/{e.name}" if rel else f"{src['label']}/{e.name}")
                        continue
                except OSError:
                    continue
                r = f"{rel}/{e.name}" if rel else e.name
                out.append(f"{src['label']}/{r}")
                if depth > 1:
                    walk(e.path, r, depth - 1)
        walk(base, "", src["depth"])
    return out


def build_view():
    """Mapping merged with what's on disk, with a status per row."""
    with csv_lock:
        raw = read_raw()
        m = parse_mapping(raw)
        state = load_state()
    sources = get_sources(state["settings"])
    disk_error = None
    try:
        disk = list_source_folders(sources, fresh=False)
    except RuntimeError as e:
        disk, disk_error = [], str(e)
    for r in m["rows"]:
        r["folder"] = full_key(r["folder"], sources)
    in_mapping = {r["folder"] for r in m["rows"]}

    for r in m["rows"]:
        path = key_path(r["folder"], sources)
        if sets.is_set(r["folder"]):
            r["set_of"] = sets.base_of(r["folder"])
            r["games"] = r.get("games") or []
        if sets.is_image(r["folder"]):
            r["image"] = True
        if not disk_error and not (path and (os.path.isfile(path) if sets.is_image(r["folder"]) else os.path.isdir(path))):
            r["status"] = "missing"
        elif any(r["values"]):
            r["status"] = "mapped"
        else:
            r["status"] = "unmapped"
    for name in disk:
        if name not in in_mapping and not bad_path_part(name, allow_slash=True):
            row = {"folder": name, "values": [""] * len(m["frontends"]), "status": "new"}
            if sets.is_image(name):
                row["image"] = True
            m["rows"].append(row)

    return {
        **m,
        "app_version": __version__,
        "version": version_of(raw),
        "disk_error": disk_error,
        "paths": {"store": MAPPING_FILE, "src": "; ".join(x["path"] for x in sources), "dest": DEST_PATH},
        "sources": sources,
        "settings": state["settings"],
        "last_scan": state["last_scan"],
        "last_sync": state["last_sync"],
        "sync_running": sync_lock.locked(),
    }


def run_scan(trigger):
    with csv_lock:
        raw = read_raw()
        m = parse_mapping(raw)
        settings = load_state()["settings"]
        sources = get_sources(settings)
        try:
            disk = list_source_folders(sources)
        except RuntimeError as e:
            log(f"Scan ({trigger}) failed: {e}")
            result = {"time": now_iso(), "ok": False, "error": str(e), "new": [], "missing": [], "added": 0}
            update_state(last_scan=result)
            return result

        for r in m["rows"]:
            r["folder"] = full_key(r["folder"], sources)
        in_mapping = {r["folder"] for r in m["rows"]}
        unsupported = [d for d in disk if bad_path_part(d, allow_slash=True)]
        new = [d for d in disk if d not in in_mapping and d not in unsupported]
        missing = [r["folder"] for r in m["rows"]
                   if not os.path.exists(key_path(r["folder"], sources) or "/nonexistent")]

        added = 0
        if new and settings["auto_add_new"]:
            for name in new:
                m["rows"].append({"folder": name, "values": [""] * len(m["frontends"])})
            write_mapping(m)
            added = len(new)

        result = {
            "time": now_iso(), "ok": True, "new": new, "missing": missing,
            "added": added, "unsupported": unsupported, "total": len(disk),
        }
        update_state(last_scan=result)

    parts = [f"{len(disk)} folders"]
    if new:
        parts.append(f"{len(new)} new" + (f" (added {added})" if added else ""))
    if missing:
        parts.append(f"{len(missing)} missing on disk")
    if unsupported:
        parts.append(f"{len(unsupported)} skipped (comma in name)")
    log(f"Scan ({trigger}): " + ", ".join(parts))
    return result


# ---------------------------------------------------------------- syncing

def run_sync(trigger):
    """Bring the mapping folder in line with the saved mapping (links.py). Caller holds sync_lock."""
    started = time.time()
    log(f"Resync started ({trigger})")
    with csv_lock:
        m = parse_mapping(read_raw())
    sources = get_sources()
    lines = []
    try:
        problem = links.check_dest(DEST_PATH, [x["path"] for x in sources])
        if problem:
            raise RuntimeError(problem)
        want, files, notes = links.desired(m, DEST_PATH, lambda key: key_path(key, sources))
        res = links.apply(want, DEST_PATH, files)
        ok = True
        lines.append(links.describe(res))
        lines += notes + res["problems"]
    except Exception as e:  # noqa: BLE001 - surface anything to the UI
        ok = False
        lines.append(f"{type(e).__name__}: {e}" if not isinstance(e, RuntimeError) else str(e))
    output = "\n".join(lines)
    result = {
        "time": now_iso(), "ok": ok, "trigger": trigger,
        "seconds": round(time.time() - started, 1),
        "output": output[-4000:],
    }
    update_state(last_sync=result)
    log(f"Resync {'finished' if ok else 'FAILED'} in {result['seconds']}s ({trigger}): {lines[0] if lines else ''}")
    return result


def start_sync_async(trigger):
    if not sync_lock.acquire(blocking=False):
        return False

    def worker():
        try:
            run_sync(trigger)
        finally:
            sync_lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return True


# ---------------------------------------------------------------- RomM

_romm_cache = {"key": None, "at": 0.0, "folders": None}


def romm_saved():
    """romm-mapper.json, converted from the one-folder format (Rom Sync's, and the first version
    here): "source" -> "sources", and folder choices get the folder's name in front
    ("Konami - Picno" -> "lolroms/Konami - Picno")."""
    cur = romm.read_backup(CONFIG_DIR)
    if "sources" in cur:
        return cur
    old = (cur.pop("source", "") or "").rstrip("/")
    env = [p.strip().rstrip("/") for p in ROMM_SOURCE.split(";") if p.strip()]
    sources = [old] if old else env
    if cur.get("links_dir") and not os.path.isabs(cur["links_dir"]):
        cur.pop("links_dir")
    if cur.get("map") and sources:
        root = os.path.relpath(sources[0], romm_links_dir(cur, sources))
        cur["map"] = {(f"{root}/{k}" if k else root): v for k, v in cur["map"].items()}
    cur["sources"] = sources
    if cur.get("map") or old:
        romm_save(cur)
    return cur


def romm_save(cur):
    # The folder cache is NOT reset here: its key (romm_setup) holds everything that changes which
    # folders are read, so a platform choice or an option reuses it instead of re-reading the disk.
    atomic_write(os.path.join(CONFIG_DIR, romm.BACKUP_FILE),
                 json.dumps(cur, ensure_ascii=False, indent=1, sort_keys=True))


def romm_links_dir(saved, sources):
    """Where the platform links go: the setting, else the folder that holds all download folders."""
    if saved.get("links_dir"):
        return saved["links_dir"]
    if not sources:
        return ""
    return os.path.commonpath([os.path.dirname(os.path.abspath(p)) for p in sources])


def romm_check(sources, links_dir):
    """Problems that stop the RomM section from working, or None."""
    if not sources:
        return "Add a download folder first."
    for p in sources:
        if not os.path.isdir(p):
            return f"Folder not found: {p} (is it mounted into the container at the same path?)"
        r = os.path.relpath(p, links_dir)
        if r == "." or r.startswith(".."):
            return f"{p} is not inside the links folder {links_dir} - change the links folder."
    for a in sources:
        for b in sources:
            if a != b and (b + "/").startswith(a + "/"):
                return f"{b} is inside {a} - list only one of them."
    names = [os.path.relpath(p, links_dir) for p in sources]
    if len(set(names)) != len(names):
        return "The same folder is listed twice."
    return None


FULL_READ_EVERY = 3600     # s; between full reads only folders whose date changed are listed


ROMM_BACKGROUND = True     # read the download folders in the background (tests turn it off)
romm_read_lock = threading.Lock()   # one read of the download folders at a time
romm_job_lock = threading.Lock()    # held while a background read runs
_romm_read = {"error": None, "source": 0, "sources": 0, "path": "", "done": 0, "total": 0, "current": ""}


def romm_setup(saved):
    """-> (download folders, links folder, {folder: levels}, cache key)."""
    sources = [p.rstrip("/") for p in saved.get("sources") or []]
    links_dir = romm_links_dir(saved, sources)
    stored = saved.get("depths") or {}
    depths = {p: int(stored[p]) for p in sources if int(stored.get(p) or 0)}
    skip = tuple(romm.options_from({"romm": saved})["skip_names"])
    return sources, links_dir, depths, skip, (tuple(sources), links_dir, tuple(sorted(depths.items())), skip)


def romm_mapping(fresh=False, progress=None, reuse=False, quick=False):
    """-> (Mapping or None, saved settings, error). Folder counts are reused for 30 s; after that
    only folders whose date changed are listed again. fresh=True (Refresh button, new download
    folders) or an hour since the last full read lists every folder again - on some shares (e.g.
    Unraid's, spread over several disks) a folder's date doesn't always change. reuse=True (a
    platform choice or an option: nothing on disk changed) takes the folder list as it is; quick=True
    re-checks the folders' dates now, however recent the last read (Create / update links now)."""
    saved = romm_saved()
    sources, links_dir, depths, skip, key = romm_setup(saved)
    error = romm_check(sources, links_dir)
    if error:
        return None, saved, error
    with romm_read_lock:
        c = _romm_cache
        now = time.time()
        have = c["key"] == key and c.get("folders") is not None
        full = fresh or not have or (now - c.get("full_at", 0) > FULL_READ_EVERY and not reuse)
        if full or quick or (now - c["at"] > 30 and not reuse):
            folders = romm.folders_from_roots(links_dir, sources, full=full, depths=depths, progress=progress,
                                              skip=skip, stop=romm_stops(saved))
            # stamped when the read ends: on a big share it takes minutes, and a stamp from its start
            # made the very next request re-check every folder while the page still waited
            c.update(key=key, at=time.time(), folders=folders)
            if full:
                c["full_at"] = c["at"]
        folders, roots = c["folders"]
    return romm.Mapping(folders, romm.options_from({"romm": saved}), links_dir, roots), saved, None


def romm_stops(saved):
    """Folders you excluded, with no choice of yours below them: the read doesn't go inside them
    (an exclude covers everything inside, so there's nothing to list - eXoDOS's thousands of game
    folders are not read at all). Paths are relative to the links folder, like the choices."""
    choices = saved.get("map") or {}
    excluded = [p for p, a in choices.items() if a == "exclude"]
    return {p for p in excluded if not any(k.startswith(p + "/") for k in choices)}


def romm_read_due(saved, fresh=False, reuse=False):
    """Would romm_mapping touch the disk - a full read, or the quick re-check after 30 s? Either can
    take a while on a big share (a stat per folder), so the page gets it in the background."""
    sources, links_dir, _depths, _skip, key = romm_setup(saved)
    if romm_check(sources, links_dir):
        return False
    c = _romm_cache
    if fresh or c["key"] != key or c.get("folders") is None:
        return True
    if reuse:
        return False
    now = time.time()
    return now - c.get("full_at", 0) > FULL_READ_EVERY or now - c["at"] > 30


def romm_progress():
    return {**_romm_read, "running": romm_job_lock.locked()}


def start_romm_read(fresh=True):
    """Read every download folder in a background thread; the page follows /api/romm/progress.
    False if a read is already running."""
    if not romm_job_lock.acquire(blocking=False):
        return False
    sources = [p.rstrip("/") for p in romm_saved().get("sources") or []]
    _romm_read.update(error=None, source=0, sources=len(sources), path=sources[0] if sources else "",
                      done=0, total=0, current="")

    def progress(i, n, done, total, current):
        _romm_read.update(source=i, sources=n, path=sources[i] if i < len(sources) else "",
                          done=done, total=total, current=current)

    def worker():
        try:
            romm_mapping(fresh=fresh, progress=progress)
        except Exception as e:  # noqa: BLE001 - shown on the page
            _romm_read["error"] = str(e)
            log(f"RomM: reading the download folders failed: {e}")
        finally:
            romm_job_lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return True


def romm_groups(m, rows):
    """Folders inside a download folder that hold no files themselves but have rows below them
    (exodos/eXo/eXoDOS): the page shows them as the tree's branches, and a choice on one (exclude)
    covers everything inside it."""
    have = {r["path"] for r in rows}
    out = {}
    for r in rows:
        p = r["path"]
        while "/" in p:
            p = p.rsplit("/", 1)[0]
            if p in have or p in out:
                break
            res = m.res.get(p)
            root = m.root_of(p)
            if res is None or root is None or root == p:
                break
            out[p] = {"path": p, "group": True, "files": 0, "kind": res["kind"], "slug": res["slug"],
                      "value": m.choice(res), "auto": m.choice(m.auto.get(p, res)), "root": root,
                      "action": m.user.get(p, ""), "excluded_by": res.get("excluded_by")}
    return sorted(out.values(), key=lambda g: g["path"].casefold())


def romm_view(fresh=False, reuse=False):
    saved = romm_saved()
    opt = romm.options_from({"romm": saved})
    sources = saved.get("sources") or []
    base = {"sources": sources, "depths": romm_setup(saved)[2], "error": None,
            "links_dir": romm_links_dir(saved, sources),
            "options": {"skip_names": opt["skip_names"], "gamelist_metadata": bool(opt.get("gamelist_metadata")),
                        "gamelist_export": bool(opt.get("gamelist_export"))}}
    if ROMM_BACKGROUND and (romm_job_lock.locked() or romm_read_due(saved, fresh, reuse)):
        start_romm_read(fresh=fresh)
        return {**base, "reading": romm_progress()}
    m, saved, error = romm_mapping(fresh, reuse=reuse)
    base["error"] = error
    if m is None:
        return {**base, "rows": [], "platforms": [], "firmware": [], "warnings": [], "summary":
                {"platforms": 0, "firmware": 0, "files": 0}, "links": {}, "old_links": 0,
                "outputs": {"config": "", "volumes": ""}}
    rows = m.rows()
    return {**base,
            "links": {"roots": m.roots}, "old_links": romm.old_links(m),
            "rows": rows, "groups": romm_groups(m, rows), "platforms": m.platforms, "firmware": m.firmware,
            "warnings": m.warnings() + romm_level_warnings(saved), "summary": m.summary(),
            "outputs": {"config": m.config_yml(), "volumes": m.volumes()}}


def romm_level_warnings(saved):
    """1 level: subfolders aren't read, so platforms there can't get categories (+translations)."""
    shallow = [p for p, n in (saved.get("depths") or {}).items() if n == 1 and p in (saved.get("sources") or [])]
    if not shallow:
        return []
    return [", ".join(shallow) + " is set to 1 level: subfolders aren't read, so subfolders like +translations "
            "can't become categories and RomM would read each as one game. Use 2 levels if you have such subfolders."]


def romm_remove_old_links(trigger):
    """Remove the platform links older versions made (RomM reads the folders by name now). Only
    links pointing into a download folder are touched."""
    with romm_lock:
        m, _saved, error = romm_mapping(reuse=True)
        if m is None:
            raise RuntimeError(error)
        res = romm.apply_links(m)
    text = romm.describe_links(res)
    if trigger != "scheduled" or res["created"] or res["updated"] or res["removed"] or res["errors"]:
        log(f"{text} ({trigger})")
    return res, text


# ---------------------------------------------------------------- scheduler

def parse_iso(ts):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return 0.0


def scheduler_loop():
    while True:
        try:
            state = load_state()
            s = state["settings"]
            now = time.time()
            last_scan = parse_iso((state["last_scan"] or {}).get("time"))
            last_sync = parse_iso((state["last_sync"] or {}).get("time"))
            if s["scan_enabled"] and now - last_scan >= interval_seconds(s, "scan"):
                run_scan("scheduled")
            if s["sync_enabled"] and now - last_sync >= interval_seconds(s, "sync"):
                start_sync_async("scheduled")
        except Exception as e:  # noqa: BLE001 - never let the scheduler die
            log(f"Scheduler error: {e}")
        time.sleep(30)


# ---------------------------------------------------------------- routes

@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"), headers={"Cache-Control": "no-cache"})  # a new version shows on the next visit


@app.get("/api/state")
def api_state():
    return jsonify(build_view())


@app.put("/api/mapping")
def api_save(body: Any = Body(None)):
    body = body
    m = {
        "key_header": "Folder",
        "frontends": body.get("frontends") or [],
        "rows": [{"folder": r.get("folder", ""), "values": r.get("values", []),
                  **({"games": r["games"]} if isinstance(r.get("games"), list) else {})}
                 for r in body.get("rows") or []],
    }
    errors = validate_mapping(m)
    if errors:
        return jsonify({"error": "Validation failed", "details": errors}, 400)

    with csv_lock:
        raw = read_raw()
        current = parse_mapping(raw)
        if body.get("version") != version_of(raw) and not body.get("force"):
            return jsonify({"error": "conflict",
                            "details": ["The mapping changed since you loaded it (e.g. a scheduled scan added folders)."]}, 409)
        m["key_header"] = current["key_header"]
        # a custom set's games are saved by its own dialog; a grid save that doesn't send them keeps them
        kept = {r["folder"]: r.get("games") or [] for r in current["rows"] if sets.is_set(r["folder"])}
        for r in m["rows"]:
            if sets.is_set(r["folder"]) and "games" not in r:
                r["games"] = kept.get(r["folder"], [])
        version = write_mapping(m)
    log(f"Mapping saved: {len(m['rows'])} folders × {len(m['frontends'])} frontends")

    synced = start_sync_async("after save") if body.get("resync") else False
    sizing = size_new_after_change()
    return jsonify({"ok": True, "version": version, "sync_started": synced, "sizing_started": sizing})


# ---------------------------------------------------------------- custom sets

def _base_row_path(folder):
    sources = get_sources()
    key = full_key(sets.base_of(folder or ""), sources)
    path = key_path(key, sources)
    if not folder or bad_path_part(sets.base_of(folder), allow_slash=True) or not path or not os.path.isdir(path):
        return key, None
    return key, path


@app.get("/api/set")
def api_set_get(folder: str = ""):
    """The games in a ROM folder for the custom set picker, and which are picked."""
    key, path = _base_row_path(folder)
    if not path:
        return jsonify({"error": f"Folder not found: {folder}"}, 404)
    with csv_lock:
        m = parse_mapping(read_raw())
    sources = get_sources()
    row = next((r for r in m["rows"] if full_key(r["folder"], sources) == sets.set_key(key)), None)
    picked = set(row.get("games") or []) if row else set()
    games = sets.games(path)
    for g in games:
        g["picked"] = any(e in picked for e in g["entries"])
    return jsonify({"folder": key, "path": path, "exists": row is not None, "games": games,
                    "gamelist": os.path.isfile(os.path.join(path, sets.GAMELIST))})


@app.put("/api/set")
def api_set_put(body: Any = Body(None)):
    """Create or change a folder's custom set: {folder, games: [entry names]}. The set's row is put
    right under its folder's row; its names per frontend are kept."""
    body = body or {}
    key, path = _base_row_path(body.get("folder"))
    if not path:
        return jsonify({"error": f"Folder not found: {body.get('folder')}"}, 404)
    games = sorted({g for g in body.get("games") or []
                    if sets.safe_entry(g) and os.path.lexists(os.path.join(path, g))}, key=str.casefold)
    sources = get_sources()
    with csv_lock:
        m = parse_mapping(read_raw())
        for r in m["rows"]:
            r["folder"] = full_key(r["folder"], sources)
        skey = sets.set_key(key)
        row = next((r for r in m["rows"] if r["folder"] == skey), None)
        if row is None:
            row = {"folder": skey, "values": [""] * len(m["frontends"]), "games": games}
            at = next((i for i, r in enumerate(m["rows"]) if r["folder"] == key), len(m["rows"]) - 1)
            m["rows"].insert(at + 1, row)
        row["games"] = games
        version = write_mapping(m)
    log(f"Custom set of {key}: {len(games)} entries")
    sizing = size_new_after_change()
    return jsonify({"ok": True, "version": version, "games": len(games), "sizing_started": sizing})


@app.delete("/api/set")
def api_set_delete(folder: str = ""):
    sources = get_sources()
    skey = sets.set_key(full_key(sets.base_of(folder), sources))
    with csv_lock:
        m = parse_mapping(read_raw())
        before = len(m["rows"])
        m["rows"] = [r for r in m["rows"] if full_key(r["folder"], sources) != skey]
        if len(m["rows"]) == before:
            return jsonify({"error": "That folder has no custom set."}, 404)
        version = write_mapping(m)
    log(f"Custom set of {sets.base_of(skey)} removed (its links go at the next resync)")
    return jsonify({"ok": True, "version": version})


# ---------------------------------------------------------------- space

sizes_lock = threading.Lock()
sizes_progress = {"done": 0, "total": 0, "current": ""}
SIZE_AFTER_SAVE = True       # tests turn it off to call run_sizes directly


def folder_bytes(path, skip_top=("media",)):
    """Bytes in a folder and everything below it, not following links; the folder's own media/
    (copied by its own job, or skipped with /XD media) isn't counted."""
    total = 0
    stack = [(path, True)]
    while stack:
        d, top = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir():
                            if not (top and e.name.lower() in skip_top):
                                stack.append((e.path, False))
                        else:
                            total += e.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def entry_bytes(path):
    try:
        if os.path.islink(path):
            return 0
        if os.path.isdir(path):
            return folder_bytes(path, skip_top=())
        return os.path.getsize(path)
    except OSError:
        return 0


def _games_sig(r) -> str:
    return hashlib.sha1("\n".join(sorted(r.get("games") or [])).encode("utf-8")).hexdigest()[:12]


def run_sizes(only_new=False):
    """Size of every row, mapped or not (a custom set counts only its picked games). The folder's
    own media/ is sized on its own (`media`): it's copied by the media job, and some collections keep
    their games in it (media/roms). A full run reads the whole library, so it runs only when asked;
    `only_new` sizes just the rows without a size yet (and sets whose games changed) and keeps the
    rest. The answer is kept in the state file."""
    started = time.time()
    with csv_lock:
        m = parse_mapping(read_raw())
    sources = get_sources()
    prev = (load_state().get("sizes") or {}) if only_new else {}
    old_rows, old_sigs = prev.get("rows") or {}, prev.get("sigs") or {}
    old_media = prev.get("media")                       # None: sized before media was counted
    todo, out, sigs, media = [], {}, {}, {}
    for r in m["rows"]:
        key = full_key(r["folder"], sources)
        if sets.is_set(key):
            sigs[key] = _games_sig(r)
        keep = only_new and key in old_rows and (not sets.is_set(key) or old_sigs.get(key) == sigs[key])
        if keep:
            out[key] = old_rows[key]
            if old_media is not None and key in old_media:
                media[key] = old_media[key]
        todo.append((key, r, keep))
    work = [t for t in todo if not t[2] or (old_media is None and not sets.is_set(t[0]) and not sets.is_image(t[0]))]
    sizes_progress.update(done=0, total=len(work), current="")
    for key, r, keep in work:
        sizes_progress["current"] = key
        path = key_path(key, sources)
        if path and sets.is_image(key):
            if not keep and os.path.isfile(path):
                out[key] = entry_bytes(path)       # a disk image: its file size
        elif path and os.path.isdir(path):
            if sets.is_set(key):
                out[key] = sum(entry_bytes(os.path.join(path, *g.split("/"))) for g in r.get("games") or [])
            else:
                if not keep:
                    out[key] = folder_bytes(path)
                mdir = os.path.join(path, "media")
                if os.path.isdir(mdir) and not os.path.islink(mdir):
                    media[key] = folder_bytes(mdir, skip_top=())
        sizes_progress["done"] += 1
    if only_new and not work:
        return prev
    took = round(time.time() - started, 1)
    result = {"at": prev.get("at") if only_new else now_iso(), "seconds": prev.get("seconds", took) if only_new else took,
              "rows": out, "sigs": sigs, "media": media}
    update_state(sizes=result)
    log(f"Space calculated for {len(work)} folder(s) in {took}s" + (" (new ones only)" if only_new else ""))
    return result


_sizes_pending = {"new": False}   # a "new folders" run asked for while another run was going


def start_sizes(only_new=False) -> bool:
    """Run run_sizes in the background; False if one is already running."""
    if not sizes_lock.acquire(blocking=False):
        return False

    def worker():
        try:
            run_sizes(only_new)
            # rows saved while this run was going: size them now instead of waiting for the next save
            while _sizes_pending["new"]:
                _sizes_pending["new"] = False
                run_sizes(True)
        except Exception as e:  # noqa: BLE001
            log(f"Space calculation failed: {e}")
        finally:
            sizes_lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return True


def size_new_after_change() -> bool:
    """After a save: size rows that have no size yet - only once sizes were ever calculated."""
    if not SIZE_AFTER_SAVE or not load_state().get("sizes"):
        return False
    if start_sizes(only_new=True):
        return True
    _sizes_pending["new"] = True       # a run is going: it sizes these rows when it ends
    return True


@app.post("/api/sizes")
def api_sizes_start(new: int = 0):
    if not start_sizes(only_new=bool(new)):
        return jsonify({"error": "Already calculating."}, 409)
    return jsonify({"ok": True})


@app.get("/api/sizes")
def api_sizes():
    st = load_state()
    return jsonify({"running": sizes_lock.locked(), "progress": dict(sizes_progress),
                    "sizes": st.get("sizes"), "capacities": st.get("capacities") or {}})


@app.put("/api/capacities")
def api_capacities(body: Any = Body(None)):
    """Space calculator: how big each place is, {"<frontend>/<folder>": GB}; blank removes one."""
    caps = {}
    for k, v in (body or {}).items():
        try:
            gb = float(v)
        except (TypeError, ValueError):
            continue
        if isinstance(k, str) and 0 < len(k) <= 200 and gb > 0:
            caps[k] = gb
    update_state(capacities=caps)
    return jsonify({"ok": True, "capacities": caps})


@app.post("/api/scan")
def api_scan():
    return jsonify(run_scan("manual"))


@app.post("/api/sync")
def api_sync():
    if not start_sync_async("manual"):
        return jsonify({"error": "A resync is already running."}, 409)
    return jsonify({"ok": True})


@app.get("/api/sync")
def api_sync_status():
    return jsonify({"running": sync_lock.locked(), "last_sync": load_state()["last_sync"]})


@app.put("/api/settings")
def api_settings(body: Any = Body(None)):
    body = body
    s = dict(DEFAULT_SETTINGS)
    s["sources"] = load_state()["settings"].get("sources") or []
    body = convert_schedule(dict(body))          # older pages send the old field names
    s["scan_enabled"] = bool(body.get("scan_enabled"))
    s["auto_add_new"] = bool(body.get("auto_add_new"))
    s["sync_enabled"] = bool(body.get("sync_enabled"))
    for kind, what in (("scan", "Scan"), ("sync", "Resync")):
        unit = body.get(f"{kind}_unit")
        if unit not in UNITS:
            return jsonify({"error": f"{what}: the unit must be minutes, hours or days."}, 400)
        try:
            every = int(body.get(f"{kind}_every"))
        except (TypeError, ValueError):
            return jsonify({"error": f"{what}: the interval must be a whole number."}, 400)
        seconds = every * UNITS[unit]
        if seconds < MIN_INTERVAL[kind]:
            return jsonify({"error": f"{what}: the shortest interval is {MIN_INTERVAL[kind] // 60} minute(s)."}, 400)
        if seconds > MAX_INTERVAL:
            return jsonify({"error": f"{what}: the longest interval is 365 days."}, 400)
        s[f"{kind}_every"], s[f"{kind}_unit"] = every, unit
    update_state(settings=s)
    log("Schedule settings updated")
    return jsonify({"ok": True, "settings": s})


@app.get("/api/romm")
def api_romm(fresh: str = ""):
    return jsonify(romm_view(fresh=fresh == "1"))


@app.get("/api/romm/progress")
def api_romm_progress():
    """How far the background read of the download folders is (the page polls it)."""
    return jsonify(romm_progress())


@app.get("/api/romm/platforms")
def api_romm_platforms():
    """RomM's platform list. It only changes with a new version, so the page loads it once."""
    from .. import platforms as catalog   # one list for both parts: built-in + RomM's GitHub + your RomM
    known = catalog.known_platforms()
    slugs = [{"slug": k, "name": v[0], "family": v[1], "kind": v[2]} for k, v in sorted(known.items())]
    return jsonify({"slugs": slugs})


@app.put("/api/romm/options")
def api_romm_options(body: Any = Body(None)):
    body = body or {}
    with romm_lock:
        cur = romm_saved()
        if "sources" in body:
            sources = []
            for v in body["sources"] or []:
                v = str(v or "").strip().rstrip("/")
                if not v:
                    continue
                if not v.startswith("/"):
                    return jsonify({"error": f"{v}: a download folder must be a full path starting with /"}, 400)
                if v not in sources:
                    sources.append(v)
            cur["sources"] = sources
        if "depths" in body:
            depths = {}
            for k, v in (body["depths"] or {}).items():
                try:
                    n = int(v or 0)
                except (TypeError, ValueError):
                    n = -1
                if not 0 <= n <= 6:
                    return jsonify({"error": "Levels must be All or a number from 1 to 6."}, 400)
                if n:
                    depths[str(k).strip().rstrip("/")] = n
            cur["depths"] = depths
        if "skip_names" in body:
            raw = body["skip_names"]
            items = raw.split(",") if isinstance(raw, str) else list(raw or [])
            names = []
            for n in items:
                n = str(n or "").strip()
                if not n:
                    continue
                if "/" in n or "\\" in n:
                    return jsonify({"error": f"{n}: give folder names (like media), not paths."}, 400)
                if n.casefold() not in {x.casefold() for x in names}:
                    names.append(n)
            cur["skip_names"] = names
        for flag in ("gamelist_metadata", "gamelist_export"):
            if flag in body:
                cur[flag] = bool(body[flag])
        if cur.get("depths"):                 # only folders still in the list
            cur["depths"] = {k: v for k, v in cur["depths"].items() if k in (cur.get("sources") or [])}
        romm_save(cur)
    folders = any(k in body for k in ("sources", "depths", "skip_names"))
    return jsonify(romm_view(fresh=folders, reuse=not folders))


@app.post("/api/romm/import")
async def api_romm_import(request: Request):
    """One-time import of the old Rom_Mapping_RomM.csv: "Folder,romm" rows, a folder (inside a
    download folder) and its RomM platform. Rows without a platform are left alone; a folder named
    like its platform needs no choice. Saved straight away; the answer says what happened."""
    text = ((await request.body()).decode("utf-8", "replace") or "").lstrip("\ufeff")
    try:
        lines = [r for r in csv.reader(io.StringIO(text)) if r and any(c.strip() for c in r)]
    except csv.Error as e:
        return jsonify({"error": f"Not a readable CSV file: {e}"}, 400)
    if not lines or len(lines[0]) < 2:
        return jsonify({"error": "Expected a header row (Folder,romm) and one row per folder."}, 400)
    with romm_lock:
        cur = romm_saved()
        sources, links_dir, _depths, _skip, _key = romm_setup(cur)
        if not sources:
            return jsonify({"error": "Add your download folder first - the CSV's folders are looked up in it."}, 400)
        roots = [os.path.relpath(p, links_dir) for p in sources]
        mapping = dict(cur.get("map") or {})
        report = {"imported": 0, "already": 0, "empty": 0, "excluded": 0, "missing": [], "custom": [], "invalid": []}
        empty = []
        for row in lines[1:]:
            folder = row[0].strip().strip("/")
            value = (row[1] if len(row) > 1 else "").strip()
            if not folder:
                continue
            if not value:
                report["empty"] += 1
                empty.append(folder)
                continue
            try:
                action = romm.check_action(value)
            except ValueError:
                report["invalid"].append(f"{folder}: {value}")
                continue
            root = next((r for r, p in zip(roots, sources) if os.path.isdir(os.path.join(p, folder))), None)
            if root is None:
                report["missing"].append(folder)
                root = roots[0]
            path = f"{root}/{folder}"
            if action == folder.split("/")[-1] and action in romm.SLUGS and path not in mapping:
                report["already"] += 1                  # found on its own: no choice needed
                continue
            if action not in romm.SLUGS and action not in ("exclude", "skip", "merge") and not action.startswith("bios:"):
                report["custom"].append(action)
            mapping[path] = action
            report["imported"] += 1
        cur["map"] = mapping
        romm_save(cur)
        # a row without a platform means "not in RomM": a folder named like a platform would be
        # picked up on its own, so it's excluded
        m, _saved, _error = romm_mapping(reuse=True)
        if m is not None:
            for folder in empty:
                path = next((f"{r}/{folder}" for r, p in zip(roots, sources) if os.path.isdir(os.path.join(p, folder))), None)
                if path and m.res.get(path, {}).get("kind") == romm.PLATFORM and path not in mapping:
                    mapping[path] = "exclude"
                    report["excluded"] += 1
            if report["excluded"]:
                cur["map"] = mapping
                romm_save(cur)
    log(f"RomM CSV imported: {report['imported']} folders mapped, {report['already']} already right, "
        f"{report['empty']} without a platform ({report['excluded']} of them excluded)")
    return jsonify({**romm_view(reuse=True), "imported": report})


@app.put("/api/romm/map")
def api_romm_map(body: Any = Body(None)):
    body = body or {}
    path = str(body.get("path") or "")
    try:
        action = romm.check_action(str(body.get("action") or ""))
    except ValueError as e:
        return jsonify({"error": str(e)}, 400)
    with romm_lock:
        cur = romm_saved()
        mapping = dict(cur.get("map") or {})
        if action:
            mapping[path] = action
        else:
            mapping.pop(path, None)
        cur["map"] = mapping
        romm_save(cur)
    return jsonify(romm_view(reuse=True))


@app.post("/api/romm/links")
def api_romm_links():
    """Remove the platform links older versions made."""
    try:
        res, text = romm_remove_old_links("manual")
    except RuntimeError as e:
        return jsonify({"error": str(e)}, 400)
    return jsonify({**romm_view(reuse=True), "applied": {**res, "text": text}})


@app.put("/api/sources")
def api_sources(body: Any = Body(None)):
    """Save the grid's source folders: [{"path", "depth", "label"?}] in order."""
    body = body or {}
    current = {x["path"]: x for x in get_sources()}
    out, labels = [], set()
    for x in body.get("sources") or []:
        path = str(x.get("path") or "").strip().rstrip("/")
        if not path:
            continue
        if not path.startswith("/"):
            return jsonify({"error": f"{path}: a source folder must be a full path starting with /"}, 400)
        if any(o["path"] == path for o in out):
            continue
        try:
            depth = max(1, min(6, int(x.get("depth") or 1)))
        except (TypeError, ValueError):
            return jsonify({"error": "Depth must be a number from 1 to 6."}, 400)
        # a folder keeps its label (the mapping refers to it); new ones get their folder name
        label = (current.get(path) or {}).get("label") or clean_label(os.path.basename(path))
        label = unique_label(label, labels)
        labels.add(label)
        out.append({"path": path, "label": label, "depth": depth})
    for a in out:
        for b in out:
            if a is not b and (b["path"] + "/").startswith(a["path"] + "/"):
                return jsonify({"error": f"{b['path']} is inside {a['path']} - raise the depth of "
                                         f"{a['path']} instead of listing both."}, 400)
    with csv_lock:
        state = load_state()
        old = get_sources(state["settings"])
        # rows written without a label belonged to the first folder: keep them pointing there
        raw = read_raw()
        m = parse_mapping(raw)
        if m["rows"] and old and (not out or old[0]["path"] != out[0]["path"]):
            for r in m["rows"]:
                r["folder"] = full_key(r["folder"], old)
            write_mapping(m)
        state["settings"]["sources"] = out
        save_state(state)
    log("Source folders: " + (", ".join(f"{x['path']} ({x['depth']} deep)" for x in out) or "none"))
    return jsonify({"ok": True, "sources": get_sources()})


@app.get("/api/activity")
def api_activity():
    return jsonify(list(activity))


def romm_client():
    """RomM's address and login from the container settings (ROMM_URL ...), shared with save sync.
    -> RommUser, or None when no RomM address is set."""
    from .. import config as app_config
    cfg = app_config._config or app_config.load_config()
    creds = cfg.ROMM_CREDENTIALS
    return creds if creds.url else None



# Game names (gamelist.xml -> RomM) live in names.py
import importlib  # noqa: E402
_names_module = importlib.import_module(".names", __package__)  # a fresh copy whenever this module is re-imported
app.include_router(_names_module.router)


def start_background():
    """Start the scan/resync scheduler (romm_tools.py calls this once at startup)."""
    log(f"ROM folders ready (config={CONFIG_DIR}, sources={SRC_BASE or 'set in the page'}, "
        f"mapping folder={DEST_PATH or 'not set'})")
    t = threading.Thread(target=scheduler_loop, name="rom-folders-scheduler", daemon=True)
    t.start()
    return t


def resync_cli():
    """One-off resync without the web page: `python romm_tools.py --resync`. -> exit code"""
    result = run_sync("command line")
    print(result["output"])
    return 0 if result["ok"] else 1
