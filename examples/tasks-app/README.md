# tasks

A tiny command-line to-do list that keeps your tasks in a JSON file.

    python -m tasks add "Buy milk"
    python -m tasks list
    python -m tasks done 1

Tasks are stored in `~/.tasks.json`; set `TASKS_FILE` to use another file.
