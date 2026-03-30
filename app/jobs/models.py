from dataclasses import dataclass, field
import uuid


@dataclass
class Job:
    name: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: str = "pending"
