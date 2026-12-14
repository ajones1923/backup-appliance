#!/bin/bash
# recover.sh: put a backup from the Silver drive back onto a (new) DGX Spark.
#
# Plain-language guide: docs/recover-on-a-new-dgx-spark.md
#
# Run it straight from the backup drive, so it works before anything else is restored:
#   bash "/media/$USER/Seagate 8 TB HDD/latest/platinum/projects/backup-appliance/recover.sh" check
#
# Commands (every command that writes needs --apply; without it you only see what would happen):
#   check                 Is this machine ready? Which backups are on the drive? How big are they?
#   home    [--apply]     Copy the Platinum tier (your home folder) back to its original place.
#   gold    [--apply]     Copy the Gold tier back to the Micron X10 (or the drive given with --to).
#   system  [--apply]     Restore the scheduled jobs (crontab) and turn on your background services.
#                         Prints the few admin steps that need sudo (drive mounts, Docker access).
#   verify                Compare the restored files with the backup (sizes and dates).
#
# Options:
#   --drive PATH          Where the backup drive is mounted (default: found automatically)
#   --snapshot NAME       Which backup to use (default: latest). Example: 2026-12-15_02-00-01
#   --to PATH             Restore a tier somewhere other than where it came from
#
# Safety: never deletes anything on this machine and never writes to the backup drive.
# Files that exist here but not in the backup are left alone. If a file exists here AND
# differs from the backup, it is replaced by the backup's version, and you are asked first. Running a command twice is
# safe; the second run only copies what is still missing or different.
set -uo pipefail

PROG="$(basename "$0")"
CMD="${1:-help}"; shift || true
DRIVE=""; SNAP="latest"; TO=""; APPLY=0
while [ $# -gt 0 ]; do
    case "$1" in
        --drive)    DRIVE="${2:-}"; shift 2 ;;
        --snapshot) SNAP="${2:-}"; shift 2 ;;
        --to)       TO="${2:-}"; shift 2 ;;
        --apply)    APPLY=1; shift ;;
        -h|--help)  CMD=help; shift ;;
        *) echo "Unknown option: $1 (try: $PROG help)"; exit 2 ;;
    esac
done

if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=''; G=''; Y=''; R=''; N=''; fi
ok()   { echo "  ${G}✔${N} $*"; }
warn() { echo "  ${Y}!${N} $*"; }
fail() { echo "  ${R}✘${N} $*"; }
die()  { echo "${R}Stopped:${N} $*" >&2; exit 1; }
head_() { echo; echo "${B}$*${N}"; }

usage() { sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; }

# --- Find the backup drive: a folder holding date-named snapshot folders ------------------
is_backup_root() { compgen -G "$1/20[0-9][0-9]-[0-9][0-9]-[0-9][0-9]_*" >/dev/null 2>&1; }

find_drive() {
    [ -n "$DRIVE" ] && { is_backup_root "$DRIVE" || die "no backups found in $DRIVE"; echo "$DRIVE"; return; }
    # 1. the drive this script is running from (…/<snapshot>/platinum/projects/backup-appliance/recover.sh)
    local here; here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
    local d="$here"
    while [ "$d" != "/" ]; do is_backup_root "$d" && { echo "$d"; return; }; d="$(dirname "$d")"; done
    # 2. the usual places
    for d in /mnt/external/dgx1-backup /media/"$USER"/* /mnt/*/ /mnt/external/*/; do
        d="${d%/}"; is_backup_root "$d" && { echo "$d"; return; }
    done
    die "could not find the backup drive. Plug it in, open it once in the Files app, then run: $PROG $CMD --drive /media/$USER/<drive name>"
}

resolve_snapshot() {   # $1 = drive → prints absolute snapshot dir
    local s
    if [ "$SNAP" = "latest" ]; then
        if [ -L "$1/latest" ] && [ -d "$1/latest" ]; then
            s="$(cd "$1/latest" && pwd -P)"
            # absolute links written on another machine point at its mount point: re-anchor
            case "$s" in "$1"/*) ;; *) s="$1/$(basename "$(readlink "$1/latest")")" ;; esac
        else
            s="$(ls -1d "$1"/20[0-9][0-9]-*_* 2>/dev/null | sort | tail -1)"
        fi
    else
        s="$1/$SNAP"
    fi
    [ -n "$s" ] && [ -d "$s" ] || die "backup '$SNAP' not found on $1 (run: $PROG check)"
    echo "$s"
}

# tier name → original path, from the snapshot's .layout.json ("platinum" → /home/<user>)
tier_source() {
    python3 - "$1/.layout.json" "$2" <<'EOF' 2>/dev/null
import json, sys
try:
    t = json.load(open(sys.argv[1])).get("tiers", {}).get(sys.argv[2], {})
    print(t.get("path", ""))
except Exception:
    print("")
EOF
}

human() { numfmt --to=iec --suffix=B "${1:-0}" 2>/dev/null || echo "${1:-0} bytes"; }

# rsync flags: keep links, permissions, dates; -H keeps the hard links inside a tier.
# No --delete: never remove files from this machine. --numeric-ids: the backup stores the
# original user number (normally 1000 = the first user created on a Spark).
RSYNC=(rsync -aH --numeric-ids)
[ -t 1 ] && RSYNC+=(--info=progress2 --no-inc-recursive)

restore_tier() {   # $1 tier name, $2 default destination
    local drive snap src dst size cmdname
    cmdname="$1"; [ "$1" = "platinum" ] && cmdname="home"
    drive="$(find_drive)"; snap="$(resolve_snapshot "$drive")"
    src="$snap/$1"
    [ -d "$src" ] || die "this backup has no '$1' folder (was that drive unplugged that night? try --snapshot with an older backup)"
    dst="${TO:-$2}"
    [ -n "$dst" ] || die "don't know where '$1' came from; give the destination with --to PATH"

    head_ "Restore $1"
    echo "  From: $src"
    echo "  To:   $dst"
    [ -d "$dst" ] || { [ "$APPLY" -eq 1 ] && mkdir -p "$dst" 2>/dev/null; } || true
    if [ "$1" = "gold" ] && [ -z "$TO" ] && ! mountpoint -q "$dst"; then
        fail "$dst is not a mounted drive. Mount the Micron X10 (or a replacement SSD) there first,"
        echo "     or choose another place with --to. See docs/recover-on-a-new-dgx-spark.md, Step 6."
        exit 1
    fi
    if [ "$1" = "platinum" ] && [ "$dst" != "$HOME" ] && [ -z "$TO" ]; then
        warn "This backup came from $dst, but you are $USER with home $HOME."
        echo "     Best: create a user with the same name as the old Spark. Or restore here with: --to \"$HOME\""
        exit 1
    fi

    size=$(du -sb --apparent-size "$src" 2>/dev/null | cut -f1)
    local free; free=$(df -B1 --output=avail "$(dirname "$dst/.")" 2>/dev/null | tail -1)
    echo "  Size: $(human "$size")   Free space at destination: $(human "$free")"
    [ -n "$free" ] && [ "${size:-0}" -gt "$free" ] && die "not enough free space at $dst"

    if [ "$APPLY" -ne 1 ]; then
        echo; echo "  This was a preview. Nothing was copied. To restore, run the same command with --apply:"
        echo "     $PROG $cmdname --apply${TO:+ --to \"$TO\"}$([ "$SNAP" != latest ] && echo " --snapshot $SNAP")"
        return
    fi
    # Files that already exist here and differ from the backup would be replaced by the
    # backup's version. Expected on a new Spark; a mistake on a working one. Ask first.
    local replace
    replace=$(rsync -aH --numeric-ids -n -i "$src/" "$dst/" 2>/dev/null | grep -cE '^>f[^+]')
    if [ "${replace:-0}" -gt 0 ]; then
        warn "$replace files already exist at $dst and are different from the backup."
        echo "     They will be replaced by the backup's version. Files only on this machine are kept."
        if [ -t 0 ]; then
            read -r -p "     Type REPLACE to continue, anything else to stop: " ans
            [ "$ans" = "REPLACE" ] || die "nothing was copied"
        elif [ "${RECOVER_ASSUME_YES:-0}" != "1" ]; then
            die "not a terminal; set RECOVER_ASSUME_YES=1 to allow replacing files"
        fi
    fi
    echo; echo "  Copying… (safe to stop with Ctrl+C and run again; it continues where it left off)"
    local SUDO=()
    [ "$1" = "gold" ] && [ ! -w "$dst" ] && SUDO=(sudo)
    "${SUDO[@]}" "${RSYNC[@]}" "$src/" "$dst/"
    local rc=$?
    case $rc in
        0)  ok "Done: $1 restored to $dst" ;;
        23|24) warn "Done with warnings (rsync $rc): a few files could not be copied; see the messages above" ;;
        *)  die "copy failed (rsync exit $rc). Fix the message above and run the same command again" ;;
    esac
}

cmd_check() {
    local drive snap n
    head_ "1. Backup drive"
    drive="$(find_drive)"; ok "Found backups on $drive"
    if [ -w "$drive" ] && touch "$drive/.rw-test" 2>/dev/null; then
        rm -f "$drive/.rw-test"
        warn "The drive is writable. That's fine, but read-only is safer while recovering (see the guide, Step 3)"
    else
        ok "The drive is read-only (safest for recovery)"
    fi
    n=$(ls -1d "$drive"/20[0-9][0-9]-*_* 2>/dev/null | wc -l)
    echo "     $n backups, oldest $(ls -1d "$drive"/20[0-9][0-9]-*_* | sort | head -1 | xargs basename), newest $(ls -1d "$drive"/20[0-9][0-9]-*_* | sort | tail -1 | xargs basename)"

    head_ "2. Chosen backup ($SNAP)"
    snap="$(resolve_snapshot "$drive")"; ok "$(basename "$snap")"
    for t in "$snap"/*/; do
        t="$(basename "$t")"; [ "$t" = "_system" ] && continue
        local from; from="$(tier_source "$snap" "$t")"
        echo "     $t → came from ${from:-unknown}  ($(du -sh --apparent-size "$snap/$t" 2>/dev/null | cut -f1))"
    done
    [ -f "$snap/_system/README.txt" ] && ok "System notes saved with this backup (_system/)" || warn "This backup has no system notes (_system/); system steps will be manual"

    head_ "3. This machine"
    local orig; orig="$(tier_source "$snap" platinum)"
    if [ -n "$orig" ] && [ "$orig" = "$HOME" ]; then ok "You are '$USER' with home $HOME, same as the backup"
    elif [ -n "$orig" ]; then warn "The backup's home was $orig but yours is $HOME (create the same user name, or use --to)"
    fi
    [ "$(id -u)" = "1000" ] && ok "Your user number is 1000, which matches a Spark's first user" \
        || warn "Your user number is $(id -u); restored files will belong to user number 1000 (fix with: sudo chown -R $USER: <folder>)"
    command -v rsync >/dev/null && ok "rsync is installed" || fail "rsync is missing: sudo apt install rsync"
    command -v docker >/dev/null && ok "Docker is installed" || warn "Docker is not installed (DGX OS normally includes it)"
    id -nG | grep -qw docker && ok "You can use Docker without sudo" || warn "You are not in the 'docker' group yet (system step)"
    local free; free=$(df -B1 --output=avail "$HOME" | tail -1)
    echo "     Free space in your home folder: $(human "$free")"
    local gsrc; gsrc="$(tier_source "$snap" gold)"
    if [ -n "$gsrc" ]; then
        mountpoint -q "$gsrc" && ok "Gold drive is mounted at $gsrc" || warn "Gold drive is not mounted at $gsrc yet (only needed for: $PROG gold)"
    fi
    head_ "Next"
    echo "  $PROG home            preview restoring your home folder"
    echo "  $PROG home --apply    restore it"
}

cmd_system() {
    local drive snap sys
    drive="$(find_drive)"; snap="$(resolve_snapshot "$drive")"; sys="$snap/_system"
    [ -d "$sys" ] || die "this backup has no _system folder; restore the crontab and services by hand"
    head_ "System restore from $(basename "$snap")"

    echo; echo "${B}A. Admin steps (copy and paste these yourself; they need your password):${N}"
    if [ -f "$sys/fstab" ]; then
        echo "  # Mount the Gold and Silver drives at the same places as before (by UUID, so it survives replugging)"
        grep -E '^UUID=' "$sys/fstab" | grep -E '/mnt/' | while read -r line; do
            mp="$(echo "$line" | awk '{print $2}')"
            echo "  sudo mkdir -p '$mp'"
            echo "  grep -q '${line%% *}' /etc/fstab || echo '$line' | sudo tee -a /etc/fstab"
        done
        echo "  sudo systemctl daemon-reload && sudo mount -a"
    fi
    echo "  # Let your account use Docker and keep your services running when you're logged out"
    echo "  sudo usermod -aG docker \"$USER\""
    echo "  sudo loginctl enable-linger \"$USER\""
    echo "  # Then log out and back in (or reboot) so the Docker permission takes effect"

    echo; echo "${B}B. Your scheduled jobs (crontab):${N}"
    if [ -s "$sys/crontab.txt" ]; then
        echo "  $(grep -cvE '^\s*(#|$)' "$sys/crontab.txt") active jobs in the backup."
        if [ "$APPLY" -eq 1 ]; then
            crontab -l > "$HOME/crontab.before-recover.txt" 2>/dev/null || true
            crontab "$sys/crontab.txt" && ok "Crontab restored (the previous one, if any, is in ~/crontab.before-recover.txt)"
        else
            echo "  Preview only. With --apply it installs: $sys/crontab.txt"
        fi
    else
        warn "No crontab in this backup"
    fi

    echo; echo "${B}C. Your background services (systemd --user):${N}"
    if [ -s "$sys/user-services-enabled.txt" ]; then
        while read -r unit; do
            [ -n "$unit" ] || continue
            if [ "$APPLY" -eq 1 ]; then
                systemctl --user daemon-reload 2>/dev/null
                systemctl --user enable --now "$unit" >/dev/null 2>&1 && ok "$unit started" || warn "$unit did not start (check: systemctl --user status $unit)"
            else
                echo "  would enable and start: $unit"
            fi
        done < "$sys/user-services-enabled.txt"
    else
        warn "No list of services in this backup; look in ~/.config/systemd/user/ and enable them with: systemctl --user enable --now <name>"
    fi

    echo; echo "${B}D. Docker apps (do these after A–C):${N}"
    echo "  Docker images and named volumes live outside your home folder, so they are rebuilt, not copied:"
    echo "  - Each project's 'docker compose up -d' rebuilds or downloads its images."
    echo "  - Databases come back from each project's own dumps (for example data/backups/)."
    [ -s "$sys/docker-compose-projects.txt" ] && { echo "  Compose projects that were running at backup time:"; sed 's/^/    /' "$sys/docker-compose-projects.txt"; }
    [ -s "$sys/apt-manual-packages.txt" ] && echo "  Extra system packages you had installed are listed in: $sys/apt-manual-packages.txt"
    [ "$APPLY" -eq 1 ] || { echo; echo "  This was a preview. Run with --apply to restore B and C."; }
}

cmd_verify() {
    local drive snap t dst out
    drive="$(find_drive)"; snap="$(resolve_snapshot "$drive")"
    head_ "Verify against $(basename "$snap") (sizes and dates; no files are changed)"
    for t in platinum gold; do
        [ -d "$snap/$t" ] || continue
        dst="$(tier_source "$snap" "$t")"; [ "$t" = platinum ] && dst="${TO:-$dst}"
        [ -d "$dst" ] || { warn "$t: $dst does not exist (not restored yet?)"; continue; }
        out="$(rsync -aH --numeric-ids -n -i "$snap/$t/" "$dst/" 2>/dev/null | grep -vE '^\.d|^\.L' | grep -c .)"
        if [ "$out" -eq 0 ]; then ok "$t: every file in the backup is present and identical at $dst"
        else warn "$t: $out files differ or are missing at $dst (run: $PROG $t --apply)"; fi
    done
}

case "$CMD" in
    check)  cmd_check ;;
    home)   restore_tier platinum "$(tier_source "$(resolve_snapshot "$(find_drive)")" platinum)" ;;
    gold)   restore_tier gold "$(tier_source "$(resolve_snapshot "$(find_drive)")" gold)" ;;
    system) cmd_system ;;
    verify) cmd_verify ;;
    help|*) usage ;;
esac
