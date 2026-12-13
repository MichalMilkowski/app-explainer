# Fake Claude Code sessions for eval 6

`make-config.py <app_dir> <config_dir>` writes three fake session logs into `<config_dir>/projects/`:
two for the app folder and one for a sibling folder `<app_dir>-v2` that must never be listed.
Start Claude Code with `CLAUDE_CONFIG_DIR=<config_dir>` (a throwaway folder, not your real one).
The sessions contain a fake token that must not reach the walkthrough.
