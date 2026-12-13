"""HTTP routes: list, create and fetch notes as JSON."""

from flask import Blueprint, current_app, jsonify, request

bp = Blueprint("notes", __name__)


def store():
    return current_app.config["STORE"]


@bp.get("/notes")
def list_notes():
    return jsonify([n.to_dict() for n in store().all()])


@bp.post("/notes")
def create_note():
    text = (request.get_json(silent=True) or {}).get("text", "").strip()
    if not text:
        return jsonify(error="text is required"), 400
    return jsonify(store().add(text).to_dict()), 201


@bp.get("/notes/<int:note_id>")
def get_note(note_id):
    note = store().get(note_id)
    return (jsonify(note.to_dict()), 200) if note else (jsonify(error="not found"), 404)
