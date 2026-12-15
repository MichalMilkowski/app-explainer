#!/usr/bin/env python3
"""Read the app's git history without letting the repo run commands.

Usage: safe_git.py <app_root> <log|show|shortlog|rev-list|ls-tree|describe> [args ...]
Example: safe_git.py ./app log --oneline -- src/models.py

A repo's own .git/config and .gitattributes can name programs that git runs while it reads history:
diff textconv and external diff drivers, a pager, an fsmonitor hook, a GPG program for signatures. This
wrapper turns every one of them off, allows only read-only subcommands that never look at the working
tree (where clean/smudge filters run), and refuses options that write files or run programs.
"""

from __future__ import annotations

import os
import subprocess
import sys

ALLOWED = {"log", "show", "shortlog", "rev-list", "ls-tree", "describe"}
SAFE_CONFIG = ["core.fsmonitor=false", "core.hooksPath=/dev/null", "core.pager=cat", "diff.external=",
               "log.showSignature=false", "gpg.program=false", "gpg.ssh.program=false", "gpg.x509.program=false",
               "core.sshCommand=false", "credential.helper=", "protocol.allow=never"]
NO_DRIVERS = {"log": ["--no-textconv", "--no-ext-diff"], "show": ["--no-textconv", "--no-ext-diff"]}
# options that write files, run programs or re-enable what is turned off above
BLOCKED_PREFIXES = ("--output", "--ext-diff", "--textconv", "--show-signature", "--exec", "--upload-pack",
                    "--config", "--git-dir", "--work-tree", "--paginate", "-c", "-C")
GIT_TIMEOUT = 60  # seconds; history reads of normal repos take well under one


def main(argv):
    if len(argv) < 2 or argv[1] not in ALLOWED:
        sys.exit(__doc__)
    root, sub, rest = argv[0], argv[1], argv[2:]
    if not os.path.isdir(root):
        sys.exit(f"app folder not found: {root}")
    for a in rest:
        if a == "--":
            break
        if a.startswith(BLOCKED_PREFIXES) or "%G" in a:
            sys.exit(f"refusing option {a!r}: it can write files or run programs")
    cmd = ["git", "--no-pager"]
    for c in SAFE_CONFIG:
        cmd += ["-c", c]
    cmd += ["-C", root, sub] + NO_DRIVERS.get(sub, []) + rest
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat"})
    try:
        r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        sys.exit(f"git {sub} took more than {GIT_TIMEOUT}s")
    sys.exit(r.returncode)


if __name__ == "__main__":
    main(sys.argv[1:])
