---
name: test
description: Run romm_tools' tests and lint (pytest + pyflakes) and report what failed. Use after changing code, before a commit, or when asked to check the repo.
argument-hint: "[pytest args, e.g. tests/test_sync_engine.py -k conflict]"
allowed-tools: Bash(python -m pytest *) Bash(python -m pytest) Bash(python -m pyflakes *) Bash(pip install -r requirements.txt -r requirements-dev.txt)
---

Run the checks CLAUDE.md lists, from the repo root:

1. If `python -c "import fastapi, pytest, pyflakes"` fails, install first:
   `pip install -r requirements.txt -r requirements-dev.txt` (add `--break-system-packages` when pip refuses
   outside a venv).
2. Lint: `python -m pyflakes romm_tools.py src tests`
3. Tests: `python -m pytest tests -q $ARGUMENTS` (no arguments = the whole suite; it takes seconds and uses
   temporary folders and the mock RomM only, never a real server).

Report in a few lines: how many passed, and for each failure the test name, the assertion or error, and
the file and line it points at. Don't paste whole tracebacks. If a failure comes from code you just
changed, fix it and run the checks again; if it looks unrelated, say so instead of changing the test.

The tests create real symlinks and use POSIX paths: run them on Linux (or WSL), not plain Windows.
