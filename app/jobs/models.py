from dataclasses import dataclass, field
from datetime import datetime, timezone
import uuid
from typing import Optional


@dataclass
class Job:
    name: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    target_count: int = 1
    session_type: str = "both"
    max_attempts: int = 6
    completed_count: int = 0
    partial_count: int = 0
    failed_count: int = 0
    attempts_count: int = 0
    failed_attempts_count: int = 0
    status: str = "pending"  # pending | running | paused | done | stopped
    stop_reason: Optional[str] = None  # no_proxy | no_balance | no_number | manual | etc.
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
