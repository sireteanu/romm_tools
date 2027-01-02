#!/usr/bin/env python3
"""Claude Code hook (PostToolUse on Write/Edit): checks the file Claude just wrote.

- Python files: pyflakes (the repo's lint, CLAUDE.md "Commands").
- Every text file outside tests' own fixtures: CLAUDE.md "Privacy" - no real home-network addresses or
  e-mail addresses. Docs and examples use placeholders (192.168.1.10, YOUR-SERVER, /path/to/...).

Problems go to stderr with exit code 2, which Claude Code shows to Claude; anything else exits 0.
Reads the hook's JSON on stdin (tool_input.file_path). Standard library only.
"""
import json
import os
import re
import subprocess
import sys

PLACEHOLDER_IPS = {"192.168.1.10", "127.0.0.1", "0.0.0.0"}
PRIVATE_IP = re.compile(r"\b(?:192\.168|10)\.\d{1,3}\.\d{1,3}(?:\.\d{1,3})?\b|\b172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
ALLOWED_EMAILS = {"noreply@anthropic.com"}
TEXT_EXT = {".py", ".md", ".html", ".js", ".css", ".yml", ".yaml", ".json", ".xml", ".txt", ".toml", ".ini",
            ".sh", ".example", ""}


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:  # noqa: BLE001 - not our business if the hook input is odd
        return 0
    path = (data.get("tool_input") or {}).get("file_path") or ""
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    if not path or not os.path.isfile(path):
        return 0
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    if rel.startswith(".."):
        return 0          # outside the repo
    problems = []

    if path.endswith(".py"):
        r = subprocess.run([sys.executable, "-m", "pyflakes", path], capture_output=True, text=True)
        out = (r.stdout + r.stderr).strip()
        if r.returncode != 0 and "No module named pyflakes" not in out and out:
            problems.append("pyflakes:\n" + out)

    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXT or path.endswith(".env.example"):
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            text = ""
        for n, line in enumerate(text.splitlines(), 1):
            ips = [ip for ip in PRIVATE_IP.findall(line) if ip not in PLACEHOLDER_IPS]
            mails = [m for m in EMAIL.findall(line) if m.lower() not in ALLOWED_EMAILS and not m.endswith("@example.com")
                     and "users.noreply.github.com" not in m]
            if ips or mails:
                problems.append(f"privacy, line {n}: {', '.join(ips + mails)} - use a placeholder "
                                "(192.168.1.10, YOUR-SERVER, you@example.com), see CLAUDE.md Privacy")

    if problems:
        print(f"{rel}:\n" + "\n".join(problems), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
