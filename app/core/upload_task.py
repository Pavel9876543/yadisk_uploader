from dataclasses import dataclass
from pathlib import Path
from enum import Enum


class TaskStatus(Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class UploadResult:
    uploaded: int = 0
    skipped: int = 0
    failed: tuple[tuple[str, str], ...] = ()


@dataclass
class UploadTask:
    local_path: Path
    yadisk_path: str
    category: str
    label: str = ""
    extensions: tuple[str, ...] | None = None
    status: TaskStatus = TaskStatus.PENDING
    error_message: str | None = None
    result: UploadResult | None = None
    selected_files: tuple[Path, ...] = ()
