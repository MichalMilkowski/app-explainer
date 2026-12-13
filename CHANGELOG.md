# Changelog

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

## 1.0.0

Initial public release.
