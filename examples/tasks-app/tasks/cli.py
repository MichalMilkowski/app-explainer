"""The command line: turns what you type into calls to TaskService."""

import argparse
import sys

from .service import TaskNotFound, TaskService
from .storage import JsonStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tasks", description="A tiny to-do list.")
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="add a task")
    add.add_argument("title")

    ls = sub.add_parser("list", help="show tasks")
    ls.add_argument("--pending", action="store_true", help="hide finished tasks")

    done = sub.add_parser("done", help="mark a task as finished")
    done.add_argument("id", type=int)

    rm = sub.add_parser("rm", help="delete a task")
    rm.add_argument("id", type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    service = TaskService(JsonStore())
    try:
        if args.command == "add":
            task = service.add(args.title)
            print(f"Added #{task.id}: {task.title}")
        elif args.command == "list":
            for task in service.list_tasks(pending_only=args.pending):
                mark = "x" if task.done else " "
                print(f"[{mark}] {task.id}. {task.title}")
        elif args.command == "done":
            task = service.complete(args.id)
            print(f"Finished #{task.id}: {task.title}")
        elif args.command == "rm":
            task = service.remove(args.id)
            print(f"Removed #{task.id}: {task.title}")
    except TaskNotFound as e:
        print(f"No task with id {e.args[0]}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0
