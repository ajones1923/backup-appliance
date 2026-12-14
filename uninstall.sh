#!/bin/bash
# uninstall.sh: remove the portal service and the appliance's crontab lines.
# Your backups, config.json and this folder are left exactly as they are.
set -uo pipefail
APPDIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"

if systemctl --user list-unit-files backup-portal.service >/dev/null 2>&1; then
    systemctl --user disable --now backup-portal 2>/dev/null
    rm -f "$HOME/.config/systemd/user/backup-portal.service"
    systemctl --user daemon-reload
    echo "removed the backup-portal service"
fi

if crontab -l 2>/dev/null | grep -qF "$APPDIR/"; then
    crontab -l > "$APPDIR/crontab.before-uninstall.txt"
    crontab -l | grep -vF "$APPDIR/" | crontab -
    echo "removed crontab lines that run $APPDIR/ (previous crontab: crontab.before-uninstall.txt)"
fi

echo "Backups on the drive, config.json and this folder were not touched."
echo "To remove the appliance completely: rm -rf \"$APPDIR\""
