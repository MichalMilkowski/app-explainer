"""Application factory: creates the Flask app and registers the routes."""

from flask import Flask

from .routes import bp
from .store import NoteStore


def create_app(store=None):
    app = Flask(__name__)
    app.config["STORE"] = store or NoteStore()
    app.register_blueprint(bp)
    return app
