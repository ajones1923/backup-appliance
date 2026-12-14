"""Request bodies and job records used by the portal."""
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel


class RestoreRequest(BaseModel):
    confirm: bool = False
    tiers: list[str] | None = None  # None = every tier in the snapshot

class NoteRequest(BaseModel):
    note: str

class ExcludeRequest(BaseModel):
    patterns: list[str]

class OffsiteConfig(BaseModel):
    host: str
    path: str
    port: int = 22

class SelectiveRestoreRequest(BaseModel):
    paths: list[str]
    confirm: bool = False

class PinRequest(BaseModel):
    pinned: bool

class ScheduleRequest(BaseModel):
    preset: str  # "every_2h"|"every_4h"|"every_6h"|"every_12h"|"daily"|"weekly"|"custom"
    cron_expression: str | None = None
    time: str | None = None       # "HH:MM" for daily/weekly
    day_of_week: int | None = None  # 0=Sun..6=Sat for weekly
    enabled: bool = True

@dataclass
class ProgressPoint:
    timestamp: float
    bytes_transferred: int
    percent: int
    speed: str
    eta: str
    files_transferred: int
    files_remaining: int
    files_total: int

@dataclass
class RunningJob:
    process: subprocess.Popen
    job_type: str  # "backup" | "restore" | "offsite_sync"
    started_at: datetime
    snapshot: str | None = None
    output_lines: list[str] = field(default_factory=list)
    progress: ProgressPoint | None = None
    progress_history: list[dict] = field(default_factory=list)
    phase: str = "initializing"  # initializing, scanning, transferring, finalizing, pruning, done
    disk_progress_history: list[dict] = field(default_factory=list)
    last_disk_size: int = 0
    last_disk_speed: float = 0.0
    last_disk_check: float = 0.0
    disk_size_at_start: int = 0


@dataclass
class ExternalJob:
    """A backup started outside the portal (cron), detected from its rsync process."""
    pid: int
    snapshot_name: str
    snapshot_path: Path
    detected_at: datetime
    source_size: int  # estimated total size of source
    size_history: list[dict] = field(default_factory=list)
    last_size: int = 0
    last_speed: float = 0.0  # bytes/sec
