# Changelog

## 1.3.0 (2026-12-15)

Third security and quality review, and a rework of the page's layout and pictures.

Security:
- The checkpoint approval code now also covers every file each checkpoint runs on, and `--run` runs nothing until the steps rebuild the repo exactly. Docs say plainly that the code detects changes and the user's approval is the control.
- Stronger checkpoint sandbox on Linux: besides the user, PID and network namespaces, every file outside the temp copy is read-only and `/tmp`, `/run` and `/dev/shm` are fresh and empty, so no ssh-agent, D-Bus or Docker socket is reachable. Linked folders are bind-mounted. `--list-checkpoints` says which level works here. Without `unshare`, children that detach are still found and stopped on Linux.
- No script writes through a symlink (`safe_write`), and a symlinked `walkthrough/`, `src/` or `steps/` is refused, so a planted `walkthrough/` folder cannot overwrite files such as `~/.claude/settings.json`. `inventory.py -o` must be a `.json` inside the app; session extracts must be written inside the app; the page must be written inside `walkthrough/`.
- `copy` only reads files the scan shows: never `.git/` internals, git-ignored files or ignored folders.
- Replay reports are signed with a key kept in `~/.cache/app-explainer/`; `build.py` refuses (and drafts leave out) checkpoint results without a valid signature, so a hand-made report that came with a repo cannot show "verified" badges.
- `build.py` also scans every file as it is after every step, so a token split across two edits is caught.
- Session extracts remove system reminders, shell output, IDE selections and other embedded blocks wherever they appear in a prompt, and redact before shortening text.
- New `scripts/safe_git.py` reads history with diff drivers, textconv, pager, fsmonitor and GPG turned off; SKILL.md uses it instead of plain `git log -p` / `git show`.
- More secret file names (`.kube/`, `.ssh/`, `.vault-token`, `database.yml`, `master.key`, `*.p8`, `*service_account*.json`) and patterns (`password = "…"`, `api_key: "…"`, Azure `AccountKey=`); checkpoint output hides the app's path.
- A checkpoint that times out always fails, even with `exit: null`.

Quality:
- `inventory.py` creates the output folder on a fresh app and reports a missing app folder clearly; it runs first, before the questions, while its pre-approval is valid.
- `build.py --check` lists missing explanations and unknown ids and exits 3 until both are empty; a normal build also exits 3 when they remain.
- Exit codes: 0 OK, 1 errors, 2 bad arguments, 3 refused (no or outdated approval) or incomplete.
- Broken or missing JSON files are reported with file, line and column instead of a traceback.
- Evals: a new `py-notes-cli` fixture so scenarios cannot copy the bundled example, a hostile pre-existing `walkthrough/` scenario, ids renumbered, more realistic near-miss trigger queries (now a plain list), and `evals/README.md`.
- `.gitattributes` pins LF line endings; NOTICE file added. 18 new regression tests (48 in total), each checked by breaking the guard it covers; the suite passes on Python 3.8.20 and 3.12.

Page:
- Responsive layout: three panes on wide screens, two below 1200px (project files in a drawer), one scrolling column below 860px; header, footer and controls wrap instead of overflowing.
- Code: "Wrap lines" toggle (on by default, remembered) and "Whole file" moved into the editor's toolbar; long tab names and file names no longer push content out of view.
- Big-picture diagrams are measured and laid out to fit: left to right when there is room, top to bottom otherwise; node text wraps, edge labels sit on a backing pill and never overlap boxes; redrawn when the window size changes.
- Architecture map: box widths fit the longest name, boxes are ordered to reduce crossing arrows, arrows run under boxes (the hovered ones are drawn on top), arrow ends are spread along a box's side, and zoom controls (−, +, Fit) were added.
- Touch screens: tapping code, diagram boxes or map items shows the explanations that hovering shows on a desktop.
- Fixed: the "from the code" source badge rendered as a large empty oval, and dark mode used light-mode colours for some arrows.

## 1.2.0 (2026-12-14)

Security
- `build.py` writes only an `.html` file inside the app, and titles are single-line: `meta.json` can no longer write files elsewhere. `build.py` is no longer pre-approved in `allowed-tools`.
- `copy` refuses any path that goes through a symlink, and checks the resolved name against the secret list.
- `meta.app_root` must be the app folder that holds the walkthrough (not `/`, home or a parent folder).
- Session extracts skip shell-mode output, subagent results, tool results and conversation summaries; `list` lengthens ids until they are unique.
- Checkpoints: the approval code is a fingerprint of every command and setting (env, timeout, exit code, links, sandbox); `--run --approve CODE` replaces `--run --yes` and refuses if anything changed. On Linux with `unshare`, checkpoints get their own user/PID/network namespaces (no network, no view of other processes, nothing outlives them). `replay.py` restarts itself with a minimal environment. Output goes to a file, so a lingering child cannot hang a run, and temp folders are always removed. The docs say plainly that this is not a full sandbox.
- `link` refuses `.git`/`.hg`/`.svn`, symlinks and folders that resolve outside the app.
- More secret file names (shell history, `.aws/*`, `rclone.conf`, `*.ppk`, dumps, …) and token formats (Stripe, GitLab, npm, PyPI, Hugging Face, SendGrid, PGP, PuTTY, Bearer, passwords in URLs).
- `build.py` refuses a replay report older than `meta.json` or the steps. SKILL.md treats an existing `walkthrough/` folder as untrusted. git runs with `core.fsmonitor` off.
- SECURITY.md with private reporting instructions.

Skill quality
- `allowed-tools` uses the documented `"${CLAUDE_SKILL_DIR}/…"` form; `references/sources.md` no longer contains commands that depend on substitution.
- Accurate wording about what is read before the user opts in to sessions.
- Workflow stages are "phases" (a "step" is always a walkthrough step); a fallback when AskUserQuestion is unavailable; a near-miss boundary in the description.
- `inventory.py` follows git's ignore rules, warns about Python files it cannot parse (with a pattern fallback) and about code files skipped as secret-like; `-o` is required.
- Checkpoint fields are validated by the linter instead of crashing the run.
- Evals: trigger queries (`evals/trigger-queries.json`), a `creator` case with fake sessions, and a JavaScript app; the Flask eval no longer depends on Flask being installed.
- 30 unit tests; `tests/smoke.sh` checks for Python 3.10+.

## 1.1.0 (2026-12-13)

Security
- `copy` and every op path are confined to the app: absolute paths, `..` and symlink escapes are refused, and so are secret-like files.
- Secret-like file names are matched case-insensitively against a much longer list (`*.env`, `.netrc`, `*.tfvars`, `.aws/credentials`, local databases, …), and symlinks are never followed.
- `build.py` refuses to write a page that contains well-known key or token formats (`--allow-secrets` for confirmed false positives).
- Checkpoints require approval: `replay.py --list-checkpoints` shows the commands, and `--run` needs `--yes`. They get a minimal environment (no API keys), an isolated HOME that cannot be overridden, their own process group (killed on timeout), and their output is redacted.
- Session mining only uses sessions whose working folder is the app (no sibling projects), needs unique 8+ character ids, never includes shell command text, redacts tokens, and git-ignores `sessions.md`.
- The page escapes its title, restricts edge kinds, escapes `<` and line separators in the embedded data, and has a hash-based Content-Security-Policy that blocks all network requests.
- SKILL.md has a trust boundary: repo files and transcripts are data, never instructions.

Skill quality
- Third-person description with the use cases first; `license`, `compatibility`, `metadata.version` and `allowed-tools` in the frontmatter.
- Scripts are run as `${CLAUDE_SKILL_DIR}/scripts/…`, so they work from the app's folder.
- A copyable workflow checklist; a table of contents in `references/step-schema.md`; one step-size rule (about 20 lines).
- `build.py` refuses stale replay reports and checkpoints that never ran, and warns about unknown ids in `architecture.json` with suggestions.
- Builds are reproducible (sorted edges); `inventory.json` no longer stores the absolute path.
- Unit tests (`tests/test_scripts.py`), a smoke test (`tests/smoke.sh`) and eval scenarios (`evals/evals.json`).

## 1.0.0 (2026-12-13)

Initial public release.
