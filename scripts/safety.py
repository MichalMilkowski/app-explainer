"""Shared safety helpers: secret-like file names, secret patterns in text, path containment.

Used by inventory.py (which files are never read), ops.py and build.py (copy ops), replay.py (checkpoint
folders and output) and mine_sessions.py (redacting transcripts). Standard library only.
"""

from __future__ import annotations

import fnmatch
import os
import re

# File names that are never read, copied or embedded. Matched case-insensitively against the base name and
# the repo-relative path. Databases are included because they usually hold user data, not code.
SECRET_PATTERNS = [
    ".env", ".env.*", "*.env", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*credentials*", "*secret*", "*service-account*.json",
    ".npmrc", ".pypirc", ".netrc", ".pgpass", ".git-credentials", ".htpasswd", "*.tfvars", "*.tfstate*",
    "kubeconfig*", "*.kdbx", "*.ovpn", ".docker/config.json", "*.sqlite", "*.sqlite3", "*.db",
]
# Templates that only hold placeholders, so they are safe and useful to explain.
SECRET_ALLOW = [".env.example", ".env.sample", ".env.template"]

# Well-known token formats. A match in the built page or a checkpoint output is treated as a leak.
SECRET_RX = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bAKIA[0-9A-Z]{16}\b"                      # AWS access key id
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}"              # GitHub tokens
    r"|\bgithub_pat_[A-Za-z0-9_]{40,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"            # Slack
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"    # OpenAI / Anthropic style
    r"|\bAIza[0-9A-Za-z_-]{35}"                   # Google API key
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"  # JWT
)


def match_any(path, patterns):
    """True when the path or its base name matches any glob, ignoring case."""
    path = path.replace("\\", "/").lower()
    base = os.path.basename(path)
    return any(fnmatch.fnmatch(base, p.lower()) or fnmatch.fnmatch(path, p.lower()) for p in patterns)


def is_secret_name(rel):
    return match_any(rel, SECRET_PATTERNS) and not match_any(rel, SECRET_ALLOW)


def redact(text):
    """Replace every well-known token in text with [REDACTED]."""
    return SECRET_RX.sub("[REDACTED]", text) if text else text


class UnsafePath(ValueError):
    pass


def check_rel_path(rel):
    """Reject absolute paths, drive letters and '..' parts: every walkthrough path is relative to the app."""
    if not isinstance(rel, str) or not rel.strip():
        raise UnsafePath(f"empty or invalid path: {rel!r}")
    norm = rel.replace("\\", "/")
    if norm.startswith("/") or os.path.isabs(rel) or re.match(r"^[A-Za-z]:", norm):
        raise UnsafePath(f"absolute path not allowed: {rel}")
    if ".." in norm.split("/"):
        raise UnsafePath(f"path escapes the app folder: {rel}")
    return rel


def contained_path(base, rel):
    """Join base and rel, resolve symlinks, and make sure the result stays inside base."""
    check_rel_path(rel)
    base_r = os.path.realpath(base)
    full = os.path.realpath(os.path.join(base_r, rel))
    if os.path.commonpath([full, base_r]) != base_r:
        raise UnsafePath(f"path escapes {base} (through a symlink?): {rel}")
    return full


def safe_repo_file(root, rel):
    """Path of a repo file that may be read into the walkthrough: inside root and not secret-like."""
    full = contained_path(root, rel)
    if is_secret_name(rel):
        raise UnsafePath(f"refusing to read secret-like file: {rel}")
    return full


def ensure_gitignore(folder, names):
    """Make sure folder/.gitignore lists each name, so private notes are not committed by accident."""
    path = os.path.join(folder, ".gitignore")
    have = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            have = {ln.strip() for ln in f}
    add = [n for n in names if n not in have]
    if add:
        with open(path, "a", encoding="utf-8") as f:
            if not have:
                f.write("# Private working files of the walkthrough (may quote past sessions)\n")
            f.write("".join(n + "\n" for n in add))
