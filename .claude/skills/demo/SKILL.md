---
name: demo
description: Start romm_tools against the mock RomM with invented demo folders, to look at the pages, try a change by hand or take screenshots for the docs. Use for "show me", UI checks and docs screenshots.
argument-hint: "[screenshots]"
---

Everything here is invented data (CLAUDE.md Privacy): the mock RomM (`tests/mock_romm.py`) and demo
folders from `tests/demo_setup.py`. Never point the demo at a real RomM or real save folders.

1. Stop an earlier demo you started (by its process id), then start fresh:
   ```bash
   rm -rf /tmp/demo
   python -m tests.mock_romm --port 8099 &          # fake RomM (--seed, --big N, --fail-uploads: see --help)
   python -m tests.demo_setup /tmp/demo
   mkdir -p /syncdata && ln -sfn /tmp/demo/saves /syncdata/saves && ln -sfn /tmp/demo/states /syncdata/states
   ROMM_URL=http://127.0.0.1:8099 ROMM_AUTH_TYPE=api ROMM_API_TOKEN=x \
   SAVE_SYNC_FOLDER=1 STATE_SYNC_FOLDER=1 DATA_DIR=/tmp/demo/data SYNC_MODE=watch \
   SRC_BASE=/tmp/demo/roms DEST_PATH=/tmp/demo/mapping python romm_tools.py &
   ```
   Wait until `curl -s localhost:8080/api/health` answers. Pages: `http://localhost:8080/` (save sync)
   and `http://localhost:8080/roms/` (ROM folders).
2. Useful mock switches while it runs: `POST /debug/grout_upload?rom_id=..&file_name=..` (a Grout
   handheld's save), `/debug/retroarch_upload`, `/debug/hold/{id}` (RomM 5.5 held save),
   `/debug/pair/approve?user_code=..` (device pairing).
3. Look at the pages with Playwright (Chromium is usually installed: `require('playwright')`), at desktop
   width (1360) and phone width (390), light and dark, and check the browser console for errors.
4. With `$ARGUMENTS` = `screenshots`: save them over the ones in `docs/screenshots/` with the same names
   and sizes as the current files (check with PIL first), dark theme unless the file says `-light`. Look at
   each one before keeping it: no real names, addresses or paths.
5. When done, stop the processes you started (mock, app) by their process ids.
