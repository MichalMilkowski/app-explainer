"""Reads and writes the task list as a JSON file."""

import json
import os
from pathlib import Path

from .models import Task

DEFAULT_PATH = Path.home() / ".tasks.json"


def default_path() -> Path:
    return Path(os.environ.get("TASKS_FILE", DEFAULT_PATH))


class JsonStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else default_path()

    def load(self) -> list[Task]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as f:
            return [Task.from_dict(item) for item in json.load(f)]

    def save(self, tasks: list[Task]) -> None:
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump([t.to_dict() for t in tasks], f, indent=2)
        tmp.replace(self.path)
