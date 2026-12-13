"""In-memory note storage, kept behind a small class so tests and a future database can replace it."""

from dataclasses import dataclass, asdict


@dataclass
class Note:
    id: int
    text: str

    def to_dict(self):
        return asdict(self)


class NoteStore:
    def __init__(self):
        self._notes = {}
        self._next = 1

    def add(self, text):
        note = Note(self._next, text)
        self._notes[note.id] = note
        self._next += 1
        return note

    def all(self):
        return list(self._notes.values())

    def get(self, note_id):
        return self._notes.get(note_id)
