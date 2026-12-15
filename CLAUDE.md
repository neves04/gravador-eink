# CLAUDE.md

## Git remotes

- The `origin` remote is the Forgejo instance
  (`ssh://git@git.lab.veaminhafotopah.online:30143/neves/gravador-eink.git`).
  Commits, branches and tags always go there.
- GitHub (`github.com/neves04/gravador-eink`) is an automatic mirror that Forgejo
  updates on every push. Never push, merge or commit directly to GitHub.
- Do not use the `gh` CLI for pull requests or issues in this project: it only works
  with GitHub.
- Never force-push.

## Conventions

- Repository language is English (README, docs, code comments, logs, commit messages).
  On-device UI text stays in European Portuguese (pt-PT).
- Commit identity: the GitHub noreply address configured in this repo's local git config.
