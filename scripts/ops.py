"""Shared helpers: loading walkthrough sources and applying step operations.

A walkthrough source folder (default: <app>/walkthrough/src) contains:
  meta.json           settings (title, app_root, audience, include/exclude, ...)
  outline.json        chapters: [{"n": 1, "title": "...", "goal": "..."}]
  steps/*.json        one JSON array of steps per chapter, applied in file-name order
  architecture.json   explanations for the code-architecture graph (optional)
  inventory.json      written by inventory.py
  replay-report.json  written by replay.py

Operations (each may carry its own "file", otherwise the step's "file" is used):
  create {text}                  new file (fails if it exists)
  append {text}                  add to the end of the file
  insert_after {anchor, text}    anchor must occur exactly once
  insert_before {anchor, text}
  replace {find, text}           find must occur exactly once
  delete {find}
  copy {}                        take the file verbatim from the real repo (lockfiles, assets, boilerplate)
  rename {to}
  delete_file {}
Text fields may be a string (used as-is) or a list of lines (joined with "\n", plus a final "\n").

Every path must be relative to the app, without "..". copy only reads files the scan itself would show
(inside the app, not secret-like, not git-ignored, not under .git/ or another ignored folder, no symlinks).
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from safety import UnsafePath, check_rel_path, safe_repo_file, symlink_part  # noqa: E402

TEXT_KEYS = ("text", "anchor", "find")
OP_KINDS = {"create", "append", "insert_after", "insert_before", "replace", "delete",
            "copy", "rename", "delete_file"}
SOURCES = {"docs", "conversation", "session", "history", "code", "inferred"}
STEP_TYPES = {"overview", "diagram", "concept", "command", "create", "edit", "delete",
              "run", "test", "checkpoint", "recap"}


# src lives at <app>/walkthrough/src: app_root may not point higher, where it would expose sibling projects
MAX_SRC_DEPTH = 2


class OpError(Exception):
    pass


def norm_text(value):
    if isinstance(value, list):
        return "\n".join(value) + "\n"
    return value


def load_json(path):
    """Parse a JSON file; a missing or broken file stops the script with its path, line and column."""
    if os.path.islink(path):
        raise SystemExit(f"{path} is a symlink: walkthrough files must be regular files")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise SystemExit(f"{path}: file not found") from None
    except json.JSONDecodeError as e:
        raise SystemExit(f"{path}:{e.lineno}:{e.colno}: invalid JSON: {e.msg}") from None
    except UnicodeDecodeError:
        raise SystemExit(f"{path}: not UTF-8 text") from None


def load_sources(src_dir):
    """Return (meta, outline, steps) with text fields normalised and step indexes assigned."""
    meta = load_json(os.path.join(src_dir, "meta.json"))
    outline_path = os.path.join(src_dir, "outline.json")
    outline = load_json(outline_path) if os.path.exists(outline_path) else []
    steps = []
    files = sorted(glob.glob(os.path.join(src_dir, "steps", "*.json")))
    if not files:
        raise SystemExit(f"no step files in {src_dir}/steps")
    for path in files:
        chunk = load_json(path)
        if isinstance(chunk, dict):
            chunk = chunk.get("steps", [])
        for step in chunk:
            step["_source_file"] = os.path.basename(path)
            for op in step.get("ops", []) or []:
                for k in TEXT_KEYS:
                    if k in op:
                        op[k] = norm_text(op[k])
            steps.append(step)
    for i, step in enumerate(steps):
        step["index"] = i
        step.setdefault("id", f"s{i + 1:03d}")
    return meta, outline, steps


def app_root(src_dir, meta):
    """The app folder (meta.app_root, relative to src). The walkthrough must live inside the app it describes,
    so meta.json cannot point the scripts at another folder (your home, /etc, another project)."""
    root = os.path.normpath(os.path.join(src_dir, meta.get("app_root", "../..")))
    root_real, src_real = os.path.realpath(root), os.path.realpath(src_dir)
    if root_real in ("/", os.path.realpath(os.path.expanduser("~"))) or re.match(r"^[A-Za-z]:\\?$", root_real):
        raise SystemExit(f"meta.app_root resolves to {root_real}: point it at the app folder, not a root or home")
    depth = len(os.path.relpath(src_real, root_real).split(os.sep))
    if os.path.commonpath([src_real, root_real]) != root_real or depth > MAX_SRC_DEPTH:
        raise SystemExit("meta.app_root must be the app folder that holds the walkthrough (src at most "
                         f"{MAX_SRC_DEPTH} levels below it, as in <app>/walkthrough/src); got {meta.get('app_root')!r}")
    # a symlinked walkthrough/, src/ or steps/ could point the scripts' reads and writes anywhere
    rel = os.path.relpath(os.path.abspath(src_dir), os.path.abspath(root))
    link = symlink_part(os.path.abspath(root), rel) or symlink_part(os.path.abspath(src_dir), "steps")
    if link:
        raise SystemExit(f"{link} is a symlink: the walkthrough folders must be real folders inside the app")
    return root


_COPYABLE = {}


def copyable(repo_root):
    """Paths copy may read: exactly the files the scan shows (see inventory.scan)."""
    key = os.path.realpath(repo_root)
    if key not in _COPYABLE:
        from inventory import scan  # late import: inventory imports nothing from here
        _COPYABLE[key] = {f["path"] for f in scan(repo_root, [], [])[0]}
    return _COPYABLE[key]


def _count(hay, needle):
    return hay.count(needle) if needle else 0


def apply_op(fs, op, default_file, repo_root=None):
    """Apply one op to fs (dict path -> text). Returns the list of paths touched."""
    kind = op.get("op")
    path = op.get("file") or default_file
    if kind not in OP_KINDS:
        raise OpError(f"unknown op {kind!r}")
    if not path:
        raise OpError(f"op {kind} has no file")
    try:
        check_rel_path(path)
        if kind == "rename":
            check_rel_path(op.get("to"))
    except UnsafePath as e:
        raise OpError(f"{kind}: {e}") from None

    if kind == "create":
        if path in fs and not op.get("overwrite"):
            raise OpError(f"create: {path} already exists (use overwrite: true)")
        fs[path] = op.get("text", "")
        return [path]
    if kind == "copy":
        if repo_root is None:
            raise OpError("copy needs the repo root")
        try:
            full = safe_repo_file(repo_root, path)
        except UnsafePath as e:
            raise OpError(f"copy: {e}") from None
        if not os.path.isfile(full):
            raise OpError(f"copy: {path} not found in repo")
        if path.replace("\\", "/") not in copyable(repo_root):
            raise OpError(f"copy: {path} is git-ignored, inside an ignored folder (.git, node_modules, ...) "
                          "or otherwise not part of the scanned app")
        with open(full, encoding="utf-8", errors="surrogateescape") as f:
            fs[path] = f.read()
        return [path]
    if path not in fs:
        raise OpError(f"{kind}: {path} does not exist yet")
    if kind == "delete_file":
        del fs[path]
        return [path]
    if kind == "rename":
        to = op["to"]
        if to in fs:
            raise OpError(f"rename: {to} already exists")
        fs[to] = fs.pop(path)
        return [path, to]

    text = fs[path]
    if kind == "append":
        fs[path] = text + op["text"]
        return [path]

    needle = op.get("anchor") if kind in ("insert_after", "insert_before") else op.get("find")
    n = _count(text, needle)
    if n != 1:
        shown = (needle or "")[:80].replace("\n", "\\n")
        raise OpError(f"{kind} in {path}: text '{shown}' found {n} times (must be exactly 1)")
    i = text.index(needle)
    if kind == "insert_after":
        j = i + len(needle)
        fs[path] = text[:j] + op["text"] + text[j:]
    elif kind == "insert_before":
        fs[path] = text[:i] + op["text"] + text[i:]
    elif kind == "replace":
        fs[path] = text[:i] + op["text"] + text[i + len(needle):]
    elif kind == "delete":
        fs[path] = text[:i] + text[i + len(needle):]
    return [path]


def replay(steps, repo_root=None, on_step=None):
    """Apply all steps. Returns (fs, errors). on_step(i, step, fs, touched) is called after each step."""
    fs, errors = {}, []
    for step in steps:
        touched = []
        for op in step.get("ops", []) or []:
            try:
                touched += apply_op(fs, op, step.get("file"), repo_root)
            except OpError as e:
                errors.append({"step": step["id"], "error": str(e)})
        if on_step:
            on_step(step["index"], step, fs, touched)
    return fs, errors


SENTENCE_END = re.compile(r"[.!?](\s|$)")


def sentence_count(text):
    return len(SENTENCE_END.findall(text.strip())) or (1 if text.strip() else 0)


def sources_hash(meta, steps):
    """Fingerprint of meta + steps. replay.py stores it; build.py refuses a report made for other steps."""
    clean = [{k: v for k, v in st.items() if not k.startswith("_")} for st in steps]
    blob = json.dumps({"meta": meta, "steps": clean}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
