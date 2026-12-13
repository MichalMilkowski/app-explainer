# app-explainer

A [Claude Code](https://claude.com/claude-code) skill that turns an existing app into an **interactive, offline HTML walkthrough** that rebuilds the app from an empty folder in small click-Next steps.

Each step shows a short message, the code change in an editor view (added/removed lines), and a details panel explaining *why* it was done, its *goal*, *where it's used later*, *alternatives not chosen* and *new concepts*. The page also has:

- **Architecture tab**: folders, files, classes, functions and their dependencies, with explanations on hover
- **Hover-to-explain** on every earlier line of code (shows the step that wrote it)
- **Glossary tab** collecting every concept
- **Checkpoints** that are actually executed during verification

Three audiences are supported: `beginner`, `newdev` (experienced dev new to this codebase) and `creator` (someone who built the app with an AI and wants to understand what it built, optionally using past Claude Code sessions).

## Demo

See [`examples/tasks-app/`](examples/tasks-app/): a small to-do CLI with a complete walkthrough (63 steps, 4 checkpoints). Open `examples/tasks-app/walkthrough/index.html` in a browser.

## Install

Copy or clone this folder into your Claude Code skills directory:

```bash
git clone https://github.com/MichalMilkowski/app-explainer ~/.claude/skills/app-explainer
```

Then ask Claude Code something like *"explain how this app was built, step by step"* or *"make a from-scratch walkthrough of this repo"*.

## How it works

Claude writes **data only** (JSON steps and explanations); the page is a fixed template (`assets/viewer.html`) and Python scripts (standard library only) do the checking and building:

| Script | Does |
|---|---|
| `scripts/inventory.py` | Scans files, imports, classes, functions and calls (Python via `ast`, other languages heuristically). Skips secret-like files. |
| `scripts/mine_sessions.py` | Lists and condenses past Claude Code sessions for the app (only with user opt-in). |
| `scripts/replay.py` | Applies every step to an empty folder, checks the result equals the repo byte for byte, runs checkpoints, lints. |
| `scripts/build.py` | Merges architecture explanations and writes the final HTML. Refuses to build if replay failed. |

Full workflow: [`SKILL.md`](SKILL.md). Formats and writing rules: [`references/`](references/).

## Requirements

- Claude Code
- Python 3 (no third-party packages)

## License

[Apache License 2.0](LICENSE)
