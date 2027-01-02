---
name: release
description: Get a change ready to release and push it to main (every push to main is a release). Only when the owner asks to release or push.
disable-model-invocation: true
argument-hint: "[minor|major]"
---

Every push to `main` is released by `.github/workflows/release.yml`: tests, then `VERSION` (if that tag
doesn't exist yet) or the next patch, a git tag, a GitHub release whose text is that version's
`## [x.y.z]` section of CHANGELOG.md, and the image `ghcr.io/sireteanu/romm_tools`. Go through this list:

1. **Which version the push gets.** Look at the latest tag (`git describe --tags --abbrev=0` after
   `git fetch --tags`) and `VERSION`. A normal push is the next patch. Raise `VERSION` only for a minor or
   major (`$ARGUMENTS`), and only after the owner said yes to that number.
2. **CHANGELOG.md**: a `## [x.y.z] - YYYY-MM-DD` section for exactly that version, under `## [Unreleased]`,
   with New / Improved / Fixed / Changed in plain words for someone who runs the app (what they'll notice,
   not the code). Say what a user must do, if anything (a setting, a first sync that uploads more...).
3. **Docs in the same commit** as the code: README, docs/save-sync.md, docs/rom-folders.md,
   docs/user-guide.md, NOTICE.md when an area is added or credits change. Keep amn-96's credit.
4. **Privacy**: no real addresses, names, shares or paths in the diff or the commit message
   (`git diff --cached` + the message; placeholders only). Screenshots only from the mock.
5. **Checks**: run /test (pyflakes + pytest). Don't push with a failure.
6. **Commit** with a short plain title and the attribution lines from the session's instructions. A push
   that must not be released (dev tooling, docs typo) gets `[skip release]` in the message.
7. **Push** to `main` (it asks first), then follow the run: 
   `gh api "repos/sireteanu/romm_tools/actions/runs?head_sha=$(git rev-parse HEAD)" --jq '.workflow_runs[] | "\(.name): \(.status) \(.conclusion)"'`
   (the GraphQL `gh run`/`gh release` commands may be refused; use `gh api` REST). When the Release run
   succeeds, give the owner the release link (`repos/sireteanu/romm_tools/releases/tags/vX.Y.Z`).
