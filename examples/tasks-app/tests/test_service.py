import tempfile
import unittest
from pathlib import Path

from tasks.service import TaskNotFound, TaskService
from tasks.storage import JsonStore


class TaskServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = TaskService(JsonStore(Path(self.tmp.name) / "tasks.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_gives_increasing_ids(self):
        first = self.service.add("Buy milk")
        second = self.service.add("Walk dog")
        self.assertEqual((first.id, second.id), (1, 2))

    def test_tasks_survive_a_restart(self):
        self.service.add("Buy milk")
        reopened = TaskService(JsonStore(self.service.store.path))
        self.assertEqual([t.title for t in reopened.list_tasks()], ["Buy milk"])

    def test_complete_and_filter_pending(self):
        self.service.add("Buy milk")
        self.service.add("Walk dog")
        self.service.complete(1)
        self.assertEqual([t.title for t in self.service.list_tasks(pending_only=True)], ["Walk dog"])

    def test_unknown_id_raises(self):
        with self.assertRaises(TaskNotFound):
            self.service.complete(99)

    def test_empty_title_is_rejected(self):
        with self.assertRaises(ValueError):
            self.service.add("   ")
