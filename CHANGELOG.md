# Changelog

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
