# Contributing

Thanks for helping. This project protects people's only copies of their data, so changes are judged first on **"can this lose or damage data?"**, and only then on features.

## Set Up

```bash
make dev        # venv/ with pytest, httpx, ruff
make test       # runs only against temp folders; never touches real drives, crontab or config
make lint       # ruff + shellcheck
pre-commit install   # optional: run ruff, shellcheck and whitespace checks on each commit
```

## Rules for Changes

1. **A dated snapshot folder must always be a finished snapshot.** Write into `.inprogress-*`, then rename. Never let a partial copy get a date name, become `latest`, or be used as `--link-dest`.
2. **Order snapshots by name, never by mtime.**
3. **Never `--delete` from a tier that didn't finish cleanly**, and never across filesystems (`-x`).
4. **Every destructive endpoint** takes the drive lock (`.backup.lock`) and needs the `X-Backup-Portal` header.
5. **Escape every file name** before it goes into HTML (`escapeHtml`). File names come from the data being backed up and are attacker-controlled.
6. **No hardcoded paths, users or hosts.** Everything comes from `config.json` or an environment variable.
7. **Add a test** in `tests/` for every bug fixed and every behavior added, against temp folders (see `tests/conftest.py`).

## Pull Requests

- One topic per PR, with a description of what could go wrong and how you tested it.
- Update `docs/` when behavior or a setting changes, and `CHANGELOG.md` under "Unreleased".
- CI (ruff, shellcheck, pytest on Python 3.10 and 3.12) must pass.
