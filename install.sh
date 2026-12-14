#!/bin/bash
# install.sh: set up the backup appliance for the current user (no sudo needed).
#
#   - Python virtual environment with the pinned dependencies (venv/)
#   - config.json from config.example.json, if you don't have one yet
#   - the portal as a systemd user service (backup-portal), on 127.0.0.1:8580
#
# It does NOT touch your crontab or your drives. Afterwards: edit config.json, run
# ./backup.sh --check, then open http://localhost:8580 and set the schedule there.
set -euo pipefail
APPDIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$APPDIR"

need() { command -v "$1" >/dev/null || { echo "Missing: $1 ($2)"; exit 1; }; }
need python3 "sudo apt install python3"
need rsync "sudo apt install rsync"
need flock "util-linux"
need crontab "sudo apt install cron"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
    || { echo "Python 3.10 or newer is required"; exit 1; }
python3 -c 'import venv' 2>/dev/null || { echo "Missing: python3-venv (sudo apt install python3-venv)"; exit 1; }

echo "1/3 Python environment"
[ -d venv ] || python3 -m venv venv
venv/bin/pip install --quiet --upgrade pip
venv/bin/pip install --quiet -r requirements.txt

echo "2/3 Configuration"
if [ -f config.json ]; then
    echo "    keeping your existing config.json"
else
    cp config.example.json config.json
    chmod 600 config.json
    echo "    created config.json from config.example.json: review 'sources' and 'excludes'"
fi

echo "3/3 Portal service"
mkdir -p "$HOME/.config/systemd/user"
sed "s|@APPDIR@|$APPDIR|g" deploy/backup-portal.service > "$HOME/.config/systemd/user/backup-portal.service"
systemctl --user daemon-reload
systemctl --user enable --now backup-portal
sleep 2
if systemctl --user is-active --quiet backup-portal; then
    echo "    running: http://localhost:8580"
else
    echo "    the service did not start; see: journalctl --user -u backup-portal -n 50"
    exit 1
fi

cat <<MSG

Next steps
  1. Edit config.json (what to back up, what to skip): docs/configuration.md
  2. Check it:            ./backup.sh --check
  3. Keep services running after logout (once):  sudo loginctl enable-linger "$USER"
  4. Open the portal, click "Backup Now", then set a schedule under "Schedule".
  5. Recommended crontab lines (add with: crontab -e):
       30 1 * * *  /usr/sbin/logrotate -s \$HOME/.config/logrotate.state $APPDIR/logrotate.conf
       0 4 1 * *   $APPDIR/dr-drill.sh > /dev/null || python3 $APPDIR/notify.py $APPDIR/config.json "DR drill failed" "Run dr-drill.sh"
MSG
