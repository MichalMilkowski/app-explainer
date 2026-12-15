"""Keeps notes in a SQLite database file."""

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    tag TEXT NOT NULL DEFAULT ''
)
"""


@dataclass
class Note:
    id: int
    text: str
    tag: str


def default_path():
    return Path(os.environ.get("NOTES_DB", Path.home() / ".notes.db"))


class NoteStore:
    """Adds, lists, searches and removes notes."""

    def __init__(self, path):
        self.db = sqlite3.connect(str(path))
        self.db.execute(SCHEMA)

    def add(self, text, tag=""):
        text = text.strip()
        if not text:
            raise ValueError("a note needs some text")
        cur = self.db.execute("INSERT INTO notes (text, tag) VALUES (?, ?)", (text, tag))
        self.db.commit()
        return Note(cur.lastrowid, text, tag)

    def list(self, tag=None):
        sql, args = "SELECT id, text, tag FROM notes", ()
        if tag:
            sql, args = sql + " WHERE tag = ?", (tag,)
        return [Note(*row) for row in self.db.execute(sql + " ORDER BY id", args)]

    def search(self, word):
        rows = self.db.execute("SELECT id, text, tag FROM notes WHERE text LIKE ? ORDER BY id", (f"%{word}%",))
        return [Note(*row) for row in rows]

    def remove(self, note_id):
        cur = self.db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        self.db.commit()
        return cur.rowcount == 1
