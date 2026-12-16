# CLAUDE.md

## Git remotes

- The `origin` remote is the Forgejo instance. Commits, branches and tags always go there.
- GitHub is a public automatic mirror that Forgejo
  updates on every push. Never push, merge or commit directly to GitHub.
- Do not use the `gh` CLI for pull requests or issues in this project: it only works
  with GitHub.
- Never force-push.

## Conventions

- Repository language is English (README, docs, code comments, logs, commit messages).
- User-facing text is translated: English and European Portuguese (pt-PT). Backend: English
  source strings through `_()` with catalogs in `backend/app/i18n.py` (a test checks every
  string has a translation). Firmware: `L("English", "Português")` from `main/lang.h`.
- Commit identity: the GitHub noreply address configured in this repo's local git config.

## Private context

- `CLAUDE.local.md` (git-ignored) holds private details: remote address, LAN hosts and
  ports of the Whisper/Ollama servers. Never copy them into tracked files; tracked files
  use generic examples only.

## Workflow

- `main` always builds and contains only tested work. New work goes on a branch
  (`feat/…`, `fix/…`, `docs/…`) and reaches `main` through a pull request on Forgejo.
- Commit messages: imperative subject ≤ 72 characters, body explaining why.
- Versions follow SemVer; before 1.0 the minor number is the project phase. A finished
  and hardware-tested phase gets an annotated tag `vX.Y.Z`, a `CHANGELOG.md` entry and a
  Forgejo release (firmware binaries attached).
- Bump `PROJECT_VER` in `firmware/CMakeLists.txt` and the FastAPI `version` in
  `backend/app/main.py` together with the tag.
- Track planned work and known problems as Forgejo issues, grouped by milestone (phase).
