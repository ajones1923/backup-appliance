#!/bin/bash
# install.sh: set up the backup appliance for the current user. No sudo needed.
#
#   1. checks the tools it needs
#   2. creates venv/ with the pinned Python dependencies
#   3. writes config.json: asks which drive holds the backups and what to protect
#      (or takes the answers from flags; an existing config.json is never overwritten)
#   4. installs the portal as a systemd user service on 127.0.0.1:8580
#
# It never formats, mounts or writes to a drive, and never edits your crontab.
#
# Usage:
#   ./install.sh                                  interactive
#   ./install.sh --backup-dst /mnt/backup \
#                --source platinum=~ --source gold=/mnt/ssd --yes    unattended
#   ./install.sh --no-service                     skip the systemd service (e.g. in a container)
set -euo pipefail
APPDIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$APPDIR" || exit 1

BACKUP_DST=""; SOURCES=(); YES=0; SERVICE=1
while [ $# -gt 0 ]; do
    case "$1" in
        --backup-dst) BACKUP_DST="$2"; shift 2 ;;
        --source)     SOURCES+=("$2"); shift 2 ;;
        --yes|-y)     YES=1; shift ;;
        --no-service) SERVICE=0; shift ;;
        -h|--help)    sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1 (see --help)"; exit 2 ;;
    esac
done

if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=''; G=''; Y=''; R=''; N=''; fi
step() { echo; echo "${B}$*${N}"; }
ok()   { echo "  ${G}✔${N} $*"; }
warn() { echo "  ${Y}!${N} $*"; }
die()  { echo "  ${R}✘ $*${N}" >&2; exit 1; }
ask()  { # ask <prompt> <default> -> answer on stdout
    local a
    if [ "$YES" -eq 1 ] || [ ! -t 0 ]; then echo "$2"; return; fi
    read -r -p "  $1 [${2}]: " a
    echo "${a:-$2}"
}

step "1/4 Checking requirements"
need() { command -v "$1" >/dev/null && ok "$1" || die "$1 is missing: $2"; }
need python3 "sudo apt install python3"
need rsync   "sudo apt install rsync"
need flock   "sudo apt install util-linux"
need crontab "sudo apt install cron"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
    && ok "Python $(python3 -c 'import platform; print(platform.python_version())')" \
    || die "Python 3.10 or newer is required"
python3 -c 'import ensurepip, venv' 2>/dev/null && ok "python3-venv" \
    || die "python3-venv is missing: sudo apt install python3-venv"

step "2/4 Python environment (venv/)"
[ -d venv ] || python3 -m venv venv
venv/bin/pip install --quiet --upgrade pip
venv/bin/pip install --quiet -r requirements.txt
ok "dependencies installed from requirements.txt"

step "3/4 Configuration (config.json)"
if [ -f config.json ]; then
    ok "keeping your existing config.json"
else
    if [ -z "$BACKUP_DST" ]; then
        echo "  Mounted drives (the backup drive should be an ext4 drive of its own):"
        findmnt -rn -o TARGET,FSTYPE,SIZE,AVAIL -t ext4,xfs,btrfs \
            | awk '$1 !~ "^/(boot|snap|var|run)" {printf "    %-40s %-6s size %-6s free %s\n", $1, $2, $3, $4}'
        default_dst=/mnt/external/dgx1-backup
        BACKUP_DST=$(ask "Backup drive mount point" "$default_dst")
    fi
    [ "${#SOURCES[@]}" -gt 0 ] || {
        SOURCES=("platinum=$(ask "Main folder to protect (tier 'platinum')" "$HOME")")
        extra=$(ask "A second drive to protect, as name=path (empty for none)" "")
        [ -n "$extra" ] && SOURCES+=("$extra")
    }
    venv/bin/python - "$BACKUP_DST" "${SOURCES[@]}" <<'PY'
import json, os, sys
cfg = json.load(open("config.example.json"))
cfg["backup_dst"] = sys.argv[1]
srcs = []
for spec in sys.argv[2:]:
    name, _, path = spec.partition("=")
    path = os.path.expanduser(path)
    s = {"name": name, "label": name.title(), "path": path}
    if os.path.ismount(path) and path != os.path.expanduser("~"):
        s["mount"] = path          # skip (don't back up an empty folder) when unplugged
    srcs.append(s)
cfg["sources"] = srcs
cfg["canary_paths"] = [] if not srcs else [srcs[0]["name"]]
with open("config.json", "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
PY
    chmod 600 config.json
    ok "wrote config.json (backup drive: $BACKUP_DST; tiers: ${SOURCES[*]})"
fi
if venv/bin/python tiers.py validate config.json; then ok "config.json is valid"
else die "fix the errors above in config.json, then run ./install.sh again"; fi
CHECK_OUT=$(mktemp)
if ./backup.sh --check >"$CHECK_OUT" 2>&1; then
    sed 's/^/    /' "$CHECK_OUT"
else
    sed 's/^/    /' "$CHECK_OUT"
    warn "the backup drive isn't ready yet (see above); backups will refuse to run until it is"
fi
rm -f "$CHECK_OUT"

step "4/4 Portal service"
if [ "$SERVICE" -eq 0 ] || ! systemctl --user show-environment >/dev/null 2>&1; then
    warn "service not installed (--no-service, or no systemd user session). Start the portal with: venv/bin/python app.py"
else
    mkdir -p "$HOME/.config/systemd/user"
    sed "s|@APPDIR@|$APPDIR|g" deploy/backup-portal.service > "$HOME/.config/systemd/user/backup-portal.service"
    systemctl --user daemon-reload
    systemctl --user enable --now backup-portal >/dev/null 2>&1
    systemctl --user restart backup-portal
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        curl -fs -m 2 http://127.0.0.1:8580/api/health >/dev/null 2>&1 && break
        sleep 1
    done
    if curl -fs -m 2 http://127.0.0.1:8580/api/health >/dev/null 2>&1; then
        ok "portal running: http://localhost:8580"
    else
        die "the portal did not start; see: journalctl --user -u backup-portal -n 50"
    fi
    loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q yes \
        || warn "to keep the portal running after you log out, run once: sudo loginctl enable-linger $USER"
fi

cat <<MSG

${B}Done.${N} Next:
  1. Open http://localhost:8580, click ${B}Backup Now${N} (the first run copies everything).
  2. Set a schedule under ${B}Schedule${N} (e.g. daily at 02:00).
  3. Live databases: exclude their data folders and dump them instead (contrib/README.md).
  4. Recommended monthly restore test (crontab -e):
       0 4 1 * *  $APPDIR/dr-drill.sh >/dev/null || python3 $APPDIR/notify.py $APPDIR/config.json "DR drill failed" "Run dr-drill.sh"
  Docs: docs/installation.md · Recovery: docs/recover-on-a-new-dgx-spark.md
MSG
