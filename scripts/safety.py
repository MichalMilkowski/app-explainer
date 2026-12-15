"""Shared safety helpers: secret-like file names, secret patterns in text, path containment.

Used by inventory.py (which files are never read), ops.py and build.py (copy ops), replay.py (checkpoint
folders and output), mine_sessions.py (redacting transcripts) and every script that writes a file
(safe_write: never through a symlink). Standard library only.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import os
import re
import secrets

# File names that are never read, copied or embedded. Matched case-insensitively against the base name and
# the repo-relative path. Databases are included because they usually hold user data, not code.
SECRET_PATTERNS = [
    # environment and config files with credentials
    ".env", ".env.*", "*.env", "*.env.*", ".envrc", ".npmrc", ".pypirc", ".yarnrc.yml", ".netrc", "_netrc",
    ".pgpass", ".my.cnf", ".git-credentials", ".htpasswd", ".boto", ".s3cfg", "rclone.conf", ".aws/*",
    ".docker/config.json", "kubeconfig*", ".kube/*", "*.tfvars", "*.tfstate*", "local.settings.json",
    "appsettings.*.json", "token.json", "auth.json", "*service-account*.json", "*service_account*.json",
    "*credentials*", "*secret*", ".vault-token", "database.yml", "master.key", ".ssh/*", "*.p8", "*.mobileprovision",
    # keys and keystores
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.ppk", "*.gpg", "*.asc", "*.kdbx", "*.ovpn",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    # shell and REPL history, databases and dumps (user data, often credentials)
    "*_history", ".*_history", "*.sqlite", "*.sqlite3", "*.db", "*.db-*", "*.sql.gz", "*dump*.sql",
]
# Templates that only hold placeholders, so they are safe and useful to explain.
SECRET_ALLOW = [".env.example", ".env.sample", ".env.template", "*.env.example"]

# Well-known token formats. A match in the built page or a checkpoint output is treated as a leak.
SECRET_RX = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
    r"|PuTTY-User-Key-File"
    r"|\bAKIA[0-9A-Z]{16}\b"                       # AWS access key id
    r"|(?i:aws_secret_access_key)\s*[=:]\s*['\"]?[A-Za-z0-9/+]{40}"
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}"               # GitHub
    r"|\bgithub_pat_[A-Za-z0-9_]{40,}"
    r"|\bglpat-[\w-]{20,}"                         # GitLab
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"             # Slack
    r"|hooks\.slack\.com/services/[\w/]+"
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"     # OpenAI / Anthropic style
    r"|\b[sr]k_(?:live|test)_[0-9A-Za-z]{16,}"     # Stripe
    r"|\bnpm_[A-Za-z0-9]{36}"                      # npm
    r"|\bpypi-[\w-]{50,}"                          # PyPI
    r"|\bhf_[A-Za-z0-9]{30,}"                      # Hugging Face
    r"|\bSG\.[\w-]{20,}\.[\w-]{40,}"               # SendGrid
    r"|\bAIza[0-9A-Za-z_-]{35}"                    # Google API key
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"  # JWT
    r"|\b[a-z][a-z0-9+.-]*://[^/\s:@'\"<>]+:[^@\s/'\"<>]{3,}@"         # password inside a URL
    r"|(?i:\bbearer)\s+[A-Za-z0-9._~+/-]{20,}=*"  # Authorization: Bearer <token>
    r"|\bAccountKey=[A-Za-z0-9+/]{40,}={0,2}"       # Azure storage connection string
    r"|(?i:\b(?:password|passwd|pwd|secret|api_?key|access_?token|auth_?token)\b)[\"']?\s*[=:]\s*[\"'][^\"'\s]{8,}[\"']"
)                                                   # password = "...", "api_key": "..." (8+ characters)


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


def symlink_part(base, rel):
    """The first part of rel (a file or any folder on the way) that is a symlink, or None."""
    cur = base
    for part in rel.replace("\\", "/").split("/"):
        if not part or part == ".":
            continue
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return os.path.relpath(cur, base)
    return None


def safe_repo_file(root, rel):
    """Path of a repo file that may be read into the walkthrough: inside root, reached without symlinks,
    and neither its name nor any folder on the way secret-like."""
    full = contained_path(root, rel)
    link = symlink_part(root, rel)
    if link:
        raise UnsafePath(f"refusing to read through a symlink: {link}")
    if is_secret_name(rel) or is_secret_name(os.path.relpath(full, os.path.realpath(root))):
        raise UnsafePath(f"refusing to read secret-like file: {rel}")
    return full


def inside(base, path):
    """True when path (resolved) is base or below it."""
    base_r, real = os.path.realpath(base), os.path.realpath(path)
    return os.path.commonpath([real, base_r]) == base_r


def safe_write(path, text, base=None, append=False):
    """Write text to path without following a symlink anywhere on the way.

    A walkthrough/ folder can come with the repo, so any of its files or folders may be a planted symlink
    that points at ~/.bashrc or ~/.claude/settings.json. With base, path must also be inside base, and no
    part between base and path may be a symlink. Parent folders are created as needed.
    """
    full = os.path.abspath(path)
    if os.path.islink(full):
        raise UnsafePath(f"refusing to write through a symlink: {path}")
    if base is not None:
        base_abs = os.path.abspath(base)
        rel = os.path.relpath(full, base_abs)
        link = None if rel.startswith("..") else symlink_part(base_abs, rel)
        if link:
            raise UnsafePath(f"refusing to write through a symlink: {link}")
        if not inside(base_abs, full):
            raise UnsafePath(f"refusing to write outside {base}: {path}")
    os.makedirs(os.path.dirname(full), exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(full, flags, 0o644)
    except OSError as e:
        raise UnsafePath(f"cannot write {path}: {e.strerror}") from None
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return full


def ensure_gitignore(folder, names, base=None):
    """Make sure folder/.gitignore lists each name, so private notes are not committed by accident."""
    path = os.path.join(folder, ".gitignore")
    if os.path.islink(path):
        raise UnsafePath(f"{path} is a symlink: refusing to change it")
    have = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            have = {ln.strip() for ln in f}
    add = [n for n in names if n not in have]
    if add:
        head = "" if have else "# Private working files of the walkthrough (may quote past sessions)\n"
        safe_write(path, head + "".join(n + "\n" for n in add), base=base or folder, append=True)


# ---------------------------------------------------------------- signed replay reports
# A walkthrough/ folder can come with the repo, including a hand-made replay-report.json that claims every
# checkpoint passed. replay.py signs the reports it writes with a key that never leaves this machine, and
# build.py only shows "verified" results that carry a valid signature.

def _key_path():
    base = (os.environ.get("APP_EXPLAINER_KEY_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "app-explainer"))
    return os.path.join(base, "report.key")


def report_key():
    path = _key_path()
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path, encoding="utf-8") as f:
        return f.read().strip().encode()


SIGNED_FIELDS = ("ok", "sources_hash", "checkpoints", "checkpoints_ran")


def report_signature(report):
    blob = json.dumps({k: report.get(k) for k in SIGNED_FIELDS}, sort_keys=True, ensure_ascii=False)
    return hmac.new(report_key(), blob.encode("utf-8"), hashlib.sha256).hexdigest()


def report_is_signed(report):
    sig = report.get("signature")
    return isinstance(sig, str) and hmac.compare_digest(sig, report_signature(report))
