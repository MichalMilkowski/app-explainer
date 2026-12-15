import tempfile
import unittest
from pathlib import Path

from notes.store import NoteStore


class NoteStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = NoteStore(Path(self.tmp.name) / "notes.db")

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_add_and_list_by_tag(self):
        self.store.add("Call the dentist", "home")
        self.store.add("Send the report", "work")
        self.assertEqual([n.text for n in self.store.list("home")], ["Call the dentist"])

    def test_search_and_remove(self):
        note = self.store.add("Buy stamps")
        self.assertEqual(len(self.store.search("stamp")), 1)
        self.assertTrue(self.store.remove(note.id))
        self.assertFalse(self.store.remove(note.id))

    def test_empty_text_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.add("   ")
