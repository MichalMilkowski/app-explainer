# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub's **Report a vulnerability** button on the repository's Security tab (private vulnerability reporting). Don't open a public issue for them.

Include the version (`metadata.version` in SKILL.md or the git tag), what you ran, and a minimal reproduction. A fix is released as a new tag and noted in CHANGELOG.md.

## What the skill promises

See the "Security and privacy" section of README.md. In short: nothing is sent over the network, secret-like files are never read, every path stays inside the app, no script writes through a symlink, checkpoints run only with the user's approval code (which covers the exact files they run on), and past sessions are extracted only when chosen. Checkpoints can read the user's files: on Linux with `unshare` they cannot write outside their temp copy, reach the network or local sockets, or see other processes, but they are not fully sandboxed.

Known limits, by design: the approval code detects changes but is not a secret (Claude can compute it), so the user's approval of the listed commands is the real control; without `unshare` (macOS, some containers) checkpoints are only given a minimal environment and an isolated HOME; a checkpoint can read the report-signing key in `~/.cache/app-explainer/`.

## Supported versions

Only the latest tagged release gets fixes.
