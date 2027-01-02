---
name: romm-check
description: Check romm_tools against the newest RomM release - API changes that affect save sync, devices, pairing, platforms or the ROM folders config - and plan the updates. Use when asked whether romm_tools works with the latest RomM, or after a RomM release.
---

romm_tools reaches RomM only through `src/romm_client.py`, and the mock RomM (`tests/mock_romm.py`)
copies the RomM behaviour the tests rely on. A RomM change matters when it touches what those two use.

1. **What romm_tools uses.** List the endpoints and fields in `src/romm_client.py` (and the RomM facts
   in the docstrings of `src/mapper/romm.py` and `src/devices.py`), and the RomM version the mock
   claims (`S.version`).
2. **What RomM changed.** Read the releases since the version the mock mirrors, newest first:
   `gh api repos/rommapp/romm/releases --jq '.[] | "\(.tag_name) \(.published_at)\n\(.body)\n"' | head -400`
   (REST works where GraphQL is refused; `WebFetch` on github.com/rommapp/romm/releases also works).
   For anything that touches saves, states, screenshots, devices / sync, pairing / client tokens,
   memory cards, platforms, the export API or config.yml (`filesystem`, `scan`, `exclude`), open the
   pull request and read the actual change (`gh api repos/rommapp/romm/pulls/N/files`).
3. **Report before changing anything** (the owner wants the plan first): per change, what RomM did, what
   it breaks or makes possible in romm_tools, and the fix. Mark each as *needed* (something breaks),
   *worth it* (a new feature to use) or *nothing to do*.
4. **When the owner says go**: newer endpoints only when the server has them (`RommClient.at_least`,
   404/405 tolerated - older RomM versions must keep working); mock the new behaviour in
   `tests/mock_romm.py` behind the version it came in; tests for it; docs and CHANGELOG; then /release.
