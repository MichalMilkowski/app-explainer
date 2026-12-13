"""The rules of the app: adding, finishing, listing and removing tasks."""

from .models import Task
from .storage import JsonStore


class TaskNotFound(Exception):
    pass


class TaskService:
    def __init__(self, store: JsonStore):
        self.store = store

    def add(self, title: str) -> Task:
        title = title.strip()
        if not title:
            raise ValueError("title must not be empty")
        tasks = self.store.load()
        next_id = max((t.id for t in tasks), default=0) + 1
        task = Task(id=next_id, title=title)
        tasks.append(task)
        self.store.save(tasks)
        return task

    def list_tasks(self, pending_only: bool = False) -> list[Task]:
        tasks = self.store.load()
        if pending_only:
            tasks = [t for t in tasks if not t.done]
        return tasks

    def complete(self, task_id: int) -> Task:
        tasks = self.store.load()
        task = self._find(tasks, task_id)
        task.done = True
        self.store.save(tasks)
        return task

    def remove(self, task_id: int) -> Task:
        tasks = self.store.load()
        task = self._find(tasks, task_id)
        tasks.remove(task)
        self.store.save(tasks)
        return task

    @staticmethod
    def _find(tasks: list[Task], task_id: int) -> Task:
        for task in tasks:
            if task.id == task_id:
                return task
        raise TaskNotFound(task_id)
