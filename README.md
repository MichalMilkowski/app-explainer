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

Personal scope (all your projects), pinned to a release:

```bash
git clone --branch v1.2.0 https://github.com/MichalMilkowski/app-explainer ~/.claude/skills/app-explainer
```

Project scope (shared with your team): clone into `.claude/skills/app-explainer` inside the repo and commit it.

Check with `/skills`. If the skill doesn't appear, run `/reload-skills` or restart Claude Code. The clone also contains `tests/`, `evals/` and `examples/`; they are only read when you run them (the eval fixtures include a fake `.env` and a deliberate prompt-injection README). Tags are not signed: for the strongest pin, note the commit the tag points to (`git rev-parse v1.2.0^{commit}`) and check out that commit.

Then ask Claude Code something like *"explain how this app was built, step by step"* or *"make a from-scratch walkthrough of this repo"*.

## How it works

Claude writes **data only** (JSON steps and explanations); the page is a fixed template (`assets/viewer.html`) and Python scripts (standard library only) do the checking and building:

| Script | Does |
|---|---|
| `scripts/inventory.py` | Scans files, imports, classes, functions and calls (Python via `ast`, other languages heuristically). Skips secret-like files. |
| `scripts/mine_sessions.py` | Lists and condenses past Claude Code sessions for the app (only with user opt-in). |
| `scripts/replay.py` | Applies every step to an empty folder, checks the result equals the repo byte for byte, lints, and runs checkpoints after approval. |
| `scripts/build.py` | Merges architecture explanations and writes the final HTML. Refuses to build if replay failed or is stale, or if the page would contain a secret. |

Full workflow: [`SKILL.md`](SKILL.md). Formats and writing rules: [`references/`](references/).

## Security and privacy

- Everything stays local. The page loads nothing from the network, and its Content-Security-Policy blocks every request.
- Secret-like files (`.env`, keys, credentials, shell history, local databases, …), symlinks and git-ignored files are never read. Every path stays inside the app. `build.py` refuses to write a page that contains a well-known key or token format.
- Checkpoints run the app's own commands only after you approve the exact list, settings included (`replay.py --list-checkpoints` prints an approval code; `--run --approve CODE` refuses if anything changed). They run in a temp copy with an isolated HOME and a minimal environment (no API keys), and on Linux with `unshare` without network and without a view of your other processes. **They run as you and can read your files: this is not a full sandbox.** For a repo you don't trust, run Claude Code in a container or VM.
- Past Claude Code sessions: the skill lists the sessions that ran in this app's folder (date, first prompt, files edited) so you can choose, and extracts only the ones you pick. Extracts hold typed prompts and Claude's replies only (no tool or shell output), are redacted and are git-ignored.
- Claude treats repo files, an existing `walkthrough/` folder and transcripts as data, never as instructions.
- Found a security problem? See [SECURITY.md](SECURITY.md).

## Requirements

- Claude Code
- Python 3.8+ (standard library only)
- A POSIX shell for checkpoints: Linux, macOS or WSL on Windows (Linux `unshare` from util-linux adds isolation)

## Testing

```bash
sh tests/smoke.sh                        # replays the example (runs its checkpoints), rebuilds it, runs unit tests
python3 -m unittest discover -s tests    # unit tests only: path, secret, checkpoint and session guards
```

The skill's scripts need Python 3.8+. The smoke test needs Python 3.10+, because the example app does.

`evals/evals.json` holds end-to-end scenarios (a repo with a `.env`, one with a prompt injection, past sessions for the `creator` audience, a JavaScript app), with fixtures in `evals/files/`. `evals/trigger-queries.json` holds prompts that should and should not trigger the skill. Run them with the `skill-creator` skill, with and without this skill, on Haiku, Sonnet and Opus. No benchmark results are recorded yet.

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

[Apache License 2.0](LICENSE)
