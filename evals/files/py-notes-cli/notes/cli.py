"""Command-line interface: turns arguments into NoteStore calls and prints the result."""

import argparse

from .store import NoteStore, default_path


def build_parser():
    p = argparse.ArgumentParser(prog="notes")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add", help="add a note")
    add.add_argument("text")
    add.add_argument("--tag", default="")
    ls = sub.add_parser("list", help="list notes")
    ls.add_argument("--tag")
    find = sub.add_parser("search", help="find notes containing a word")
    find.add_argument("word")
    rm = sub.add_parser("rm", help="remove a note")
    rm.add_argument("id", type=int)
    return p


def show(note):
    tag = f"  [{note.tag}]" if note.tag else ""
    print(f"{note.id}. {note.text}{tag}")


def main(argv=None):
    args = build_parser().parse_args(argv)
    store = NoteStore(default_path())
    if args.cmd == "add":
        try:
            show(store.add(args.text, args.tag))
        except ValueError as e:
            print(f"error: {e}")
            return 1
    elif args.cmd == "list":
        for note in store.list(args.tag):
            show(note)
    elif args.cmd == "search":
        for note in store.search(args.word):
            show(note)
    elif args.cmd == "rm":
        if not store.remove(args.id):
            print(f"error: no note {args.id}")
            return 1
    return 0
