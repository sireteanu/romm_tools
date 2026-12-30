"""RetroArch core folders inside a system folder.

RetroArch can sort states (and saves) by core, so they end up one level deeper than the system folder:
    snes/libretro.snes9x/Game.state     RetroBat's layout for states
    snes/Snes9x/Game.state              RetroArch's "sort into folders by core name"
The core names and folder aliases come from amn-96's romm_syncthing_sync (src/cores.py, MIT). Folders that aren't
a known core (DuckStation's memcards, PPSSPP's SAVEDATA...) are left alone; src/emusaves.py handles those.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

RETROBAT_PREFIX = "libretro."

KNOWN_CORES = {
    "opera", "puae", "mame2003_plus", "mame2003", "fbneo", "stella2014", "atari800", "prosystem", "virtualjaguar",
    "handy", "vice_x64sc", "gearcoleco", "prboom", "gambatte", "mgba", "dosbox-pure", "mednafen_ngp", "melonds",
    "desmume", "mupen64plus_next", "parallel_n64", "fceumm", "nestopia", "mednafen_pcfx", "mednafen_psx_hw",
    "pcsx_rearmed", "picodrive", "genesis_plus_gx", "mednafen_saturn", "yabause", "snes9x", "bsnes", "mednafen_pce",
    "mednafen_vb", "mednafen_wswan", "gpsp", "pokemini", "race", "fake08", "swanstation", "mednafen_pce_fast",
    "melonds_ds", "mednafen_psx", "mednafen_supafaust", "mednafen_snes", "mednafen_supergrafx", "mednafen_lynx",
    "mesen", "mesen_s", "bsnes_hd_beta", "snes9x2002", "snes9x2005", "snes9x2005_plus", "snes9x2010", "gearboy",
    "sameboy", "tgbdual", "vbam", "vba_next", "flycast", "kronos", "blastem", "gearsystem", "potator",
    "genesis_plus_gx_wide", "fmsx", "bluemsx", "fuse", "quicknes", "stella", "geargrafx",
}
# Folder names (in snake case) whose core has another id.
ALIASES = {
    "finalburn_neo": "fbneo", "mame_2003_plus": "mame2003_plus", "mame_2003_0_78": "mame2003",
    "stella_2014": "stella2014", "dosbox_pure": "dosbox-pure", "virtual_jaguar": "virtualjaguar",
    "beetle_pce_fast": "mednafen_pce_fast", "beetle_pce": "mednafen_pce", "beetle_psx": "mednafen_psx",
    "beetle_psx_hw": "mednafen_psx_hw", "beetle_vb": "mednafen_vb", "beetle_wonderswan": "mednafen_wswan",
    "beetle_neopop": "mednafen_ngp", "beetle_saturn": "mednafen_saturn", "beetle_pc_fx": "mednafen_pcfx",
    "beetle_supafaust": "mednafen_supafaust", "beetle_bsnes": "mednafen_snes",
    "beetle_supergrafx": "mednafen_supergrafx", "beetle_lynx": "mednafen_lynx", "snes9x_2002": "snes9x2002",
    "snes9x_2005": "snes9x2005", "snes9x_2005_plus": "snes9x2005_plus", "snes9x_2010": "snes9x2010",
    "fake_08": "fake08", "tgb_dual": "tgbdual", "vba_m": "vbam",
}


def core_of_folder(name: str) -> Optional[str]:
    """The core whose files a folder holds: 'libretro.snes9x', 'Snes9x' -> 'snes9x'. None if it isn't a core folder."""
    low = name.lower()
    retrobat = low.startswith(RETROBAT_PREFIX) and len(low) > len(RETROBAT_PREFIX)
    snake = re.sub(r"[^a-z0-9]+", "_", low[len(RETROBAT_PREFIX):] if retrobat else low).strip("_")
    core = ALIASES.get(snake, snake)
    return core if core and (retrobat or core in KNOWN_CORES) else None


def core_dirs(system_dir: Path) -> List[Path]:
    """The core folders inside a system folder, by name."""
    try:
        return sorted(d for d in system_dir.iterdir() if core_of_folder(d.name) and d.is_dir())
    except OSError:
        return []


def sub_folder(path: Path, system: str) -> str:
    """The core folder a file is in ('libretro.snes9x'), '' when it's directly in the system folder."""
    parent = path.parent
    if parent.name.lower() == system.lower() and parent.parent.name.lower() != system.lower():
        return ""
    return parent.name if core_of_folder(parent.name) else ""


def same_core(a: Optional[str], b: Optional[str]) -> bool:
    """'Snes9x', 'snes9x' and 'snes9x_libretro' are the same; 'mgba' and 'vba-m' are not."""
    def norm(s):
        return re.sub(r"[^a-z0-9]", "", (s or "").lower().replace("libretro", ""))
    return norm(a) == norm(b)
