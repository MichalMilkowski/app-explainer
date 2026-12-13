"""The Task data type and how it is turned into JSON and back."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Task:
    id: int
    title: str
    done: bool = False
    created: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "done": self.done, "created": self.created}

    @classmethod
    def from_dict(cls, data: dict) -> "Task":
        return cls(**data)
