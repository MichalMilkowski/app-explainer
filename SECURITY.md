# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub's **Report a vulnerability** button on the repository's Security tab (private vulnerability reporting). Don't open a public issue for them.

Include the version (`metadata.version` in SKILL.md or the git tag), what you ran, and a minimal reproduction. A fix is released as a new tag and noted in CHANGELOG.md.

## What the skill promises

See the "Security and privacy" section of README.md. In short: nothing is sent over the network, secret-like files are never read, every path stays inside the app, checkpoints run only with the user's approval code, and past sessions are extracted only when chosen. Checkpoints run as the user and can read the user's files: they are isolated (on Linux with `unshare`), not fully sandboxed.

## Supported versions

Only the latest tagged release gets fixes.
