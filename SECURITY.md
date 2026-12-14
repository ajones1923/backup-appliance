# Security

## What the Portal Can Do

The portal can **delete backups**, **overwrite live files** (restore), **change your crontab** (schedule) and **unmount the backup drive**. Treat access to it like shell access to your account.

## Defaults

| Protection | Default | Setting |
|---|---|---|
| Listens on | `127.0.0.1` only | `BACKUP_PORTAL_HOST` |
| Port | 8580 | `BACKUP_PORTAL_PORT` |
| Login token | off | `BACKUP_PORTAL_TOKEN` |
| Host names it answers to | `localhost`, this machine's hostname, and its IP addresses | `BACKUP_PORTAL_ALLOWED_HOSTS`: names to **add**, comma-separated (`*` disables the check) |
| Cross-site request protection | always on: every state-changing request needs the `X-Backup-Portal: 1` header, which a page on another site can't add | n/a |
| Schedule input | 5 cron fields of digits and `* / , -` only; no `@macros`, `%` or newlines | n/a |
| SMTP password | never returned by the API; refused when the mail server or user changes | n/a |
| Snapshot paths | confined to the snapshot; symlinks out of it are not followed | n/a |

## Reaching the Portal From Another Computer

**Recommended: an SSH tunnel.** Nothing is exposed on the network:
```bash
ssh -L 8580:localhost:8580 <user>@<spark>      # then open http://localhost:8580
```

**On a LAN or tailnet you trust:** set a token as well. Add to the service (`systemctl --user edit backup-portal`):
```ini
[Service]
Environment=BACKUP_PORTAL_HOST=0.0.0.0
Environment=BACKUP_PORTAL_TOKEN=<output of: openssl rand -hex 24>
```
Then open `http://<spark>:8580/?token=<token>` once per browser; a cookie keeps you signed in for 90 days. Scripts send `Authorization: Bearer <token>`.

Never expose the portal to the internet. It has no rate limiting, no per-user accounts, and no TLS of its own.

## Data at Rest

- **The backup drive isn't encrypted.** It holds everything in your home folder, including `~/.ssh`, API keys in `.env` files, the Copper password and `rclone.conf`. Keep it physically safe, or use LUKS full-disk encryption (and remember the passphrase is then needed for recovery).
- **Copper (offsite)** is encrypted with restic before upload. Google can't read it. Its password is the only key, so store it outside the machine.
- `config.json` may hold an SMTP password: install.sh sets it to mode `600`. Prefer an app-specific password.

## Reporting a Vulnerability

Please report security issues privately through GitHub's **Report a vulnerability** (Security tab of this repository), not as a public issue.
