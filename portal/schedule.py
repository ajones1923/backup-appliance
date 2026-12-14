"""Backup schedule: preset -> cron expression, next-run and human text, and the one
crontab line the portal owns (tagged with _CRON_MARKER). Nothing else in the user's
crontab is ever read for meaning or rewritten."""
import re
import subprocess
from datetime import datetime, timedelta

from fastapi import HTTPException

from .models import ScheduleRequest

_CRON_MARKER = "# backup-portal-scheduler"
_PRESET_CRONS = {
    "every_2h": "0 */2 * * *",
    "every_4h": "0 */4 * * *",
    "every_6h": "0 */6 * * *",
    "every_12h": "0 */12 * * *",
}
# One cron field: digits, *, ranges, steps and lists only. No @macros, %, newlines or words,
# so a schedule can never smuggle a command into the crontab.
_CRON_FIELD_RE = re.compile(r"^[0-9*/,-]{1,40}$")
_DOW_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

def _parse_time_str(time_str: str | None) -> tuple[int, int]:
    if not time_str:
        raise HTTPException(400, "Time is required for this preset (format: HH:MM)")
    parts = time_str.split(":")
    if len(parts) != 2:
        raise HTTPException(400, "Time must be HH:MM format")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        raise HTTPException(400, "Time values must be numeric (HH:MM)")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise HTTPException(400, "Invalid time values")
    return hour, minute

def _preset_to_cron(req: ScheduleRequest) -> str:
    if req.preset == "custom":
        if not req.cron_expression:
            raise HTTPException(400, "Custom preset requires cron_expression")
        parts = req.cron_expression.strip().split()
        if len(parts) != 5 or not all(_CRON_FIELD_RE.match(p) for p in parts):
            raise HTTPException(400, "Cron expression must be 5 fields of digits, *, /, - and , "
                                     "(min hour day-of-month month day-of-week), e.g. 0 2 * * *")
        return " ".join(parts)
    if req.preset in _PRESET_CRONS:
        return _PRESET_CRONS[req.preset]
    if req.preset == "daily":
        hour, minute = _parse_time_str(req.time)
        return f"{minute} {hour} * * *"
    if req.preset == "weekly":
        hour, minute = _parse_time_str(req.time)
        dow = req.day_of_week if req.day_of_week is not None else 0
        if not (0 <= dow <= 6):
            raise HTTPException(400, "day_of_week must be 0-6")
        return f"{minute} {hour} * * {dow}"
    raise HTTPException(400, f"Unknown preset: {req.preset}")

def _match_cron_field(field_expr: str, value: int) -> bool:
    if field_expr == "*":
        return True
    for part in field_expr.split(","):
        if "/" in part:
            base, step = part.split("/", 1)
            step = int(step)
            start = 0 if base == "*" else int(base)
            if step > 0 and value >= start and (value - start) % step == 0:
                return True
        elif "-" in part:
            lo, hi = part.split("-", 1)
            if int(lo) <= value <= int(hi):
                return True
        else:
            if int(part) == value:
                return True
    return False

def _compute_next_run(cron_expr: str) -> str | None:
    """Compute next run time from a 5-field cron expression."""
    try:
        parts = cron_expr.strip().split()
        if len(parts) != 5:
            return None
        min_f, hour_f, dom_f, month_f, dow_f = parts
        now = datetime.now()
        candidate = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(10080):  # scan up to 7 days
            cron_dow = (candidate.weekday() + 1) % 7  # convert Mon=0 to Sun=0
            if (_match_cron_field(min_f, candidate.minute) and
                _match_cron_field(hour_f, candidate.hour) and
                _match_cron_field(dom_f, candidate.day) and
                _match_cron_field(month_f, candidate.month) and
                _match_cron_field(dow_f, cron_dow)):
                return candidate.isoformat()
            candidate += timedelta(minutes=1)
        return None
    except Exception:
        return None

def _humanize_cron(cron_expr: str) -> str:
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        return cron_expr
    minute, hour, dom, month, dow = parts
    if dom == "*" and month == "*" and dow == "*":
        if minute == "0" and hour.startswith("*/"):
            return f"Every {hour.split('/')[1]} hours"
        if hour != "*" and minute != "*" and not hour.startswith("*/"):
            try:
                h, m = int(hour), int(minute)
                ampm = "AM" if h < 12 else "PM"
                h12 = h % 12 or 12
                return f"Daily at {h12}:{m:02d} {ampm}"
            except ValueError:
                pass
    if dom == "*" and month == "*" and dow != "*":
        try:
            d, h, m = int(dow), int(hour), int(minute)
            ampm = "AM" if h < 12 else "PM"
            h12 = h % 12 or 12
            return f"Weekly on {_DOW_NAMES[d]} at {h12}:{m:02d} {ampm}"
        except (ValueError, IndexError):
            pass
    return cron_expr

def _read_crontab() -> list[str]:
    try:
        result = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5)
        if result.returncode != 0:
            return []
        return result.stdout.splitlines()
    except Exception:
        return []

def _write_crontab(lines: list[str]):
    content = "\n".join(lines) + "\n"
    proc = subprocess.run(
        ["crontab", "-"], input=content, capture_output=True, text=True, timeout=5
    )
    if proc.returncode != 0:
        raise HTTPException(500, f"Failed to write crontab: {proc.stderr.strip()}")

def _get_backup_cron_line(lines: list[str]) -> tuple[int | None, str | None]:
    """Find the backup-portal-managed cron line."""
    # Only the line carrying our marker: never touch another tool's backup.sh job.
    for i, line in enumerate(lines):
        if line.rstrip().endswith(_CRON_MARKER):
            return i, line
    return None, None
