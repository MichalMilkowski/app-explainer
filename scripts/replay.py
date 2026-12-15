#!/usr/bin/env python3
"""Replay a walkthrough from an empty folder and check it rebuilds the real app.

Usage: replay.py <src_dir> [--list-checkpoints] [--run --approve CODE] [--only-checkpoint STEP_ID] [--keep]

Checks, in order:
  1. every operation applies cleanly (each anchor/find text occurs exactly once)
  2. the final virtual folder equals the real repo, byte for byte, for every in-scope file
     (files listed in meta.not_built are allowed to be missing: generated files, assets, ...)
  3. lint: message length, missing details, broken step references, oversized code changes
  4. with --run, and only when 1-3 found no error: at each step that has a "checkpoint", the folder as it
     is at that step is written to a temp dir and the checkpoint command is run there; its output must
     contain the expected text.
     Checkpoints execute shell commands and the app's own code. --list-checkpoints prints every command and
     setting plus an approval code: a fingerprint of the commands, the settings AND every file each
     checkpoint runs on. --run needs --approve CODE and refuses if any of that changed since the listing.
     The code detects changes; it is not a password. What protects you is that the user sees the list and
     approves the `--run` command.
     Commands get a minimal environment (no API keys or tokens) and an isolated HOME. On Linux with
     `unshare` they also get their own user, PID, mount and network namespaces: no network, no view of
     other processes, every file outside the checkpoint folder read-only, and fresh empty /tmp, /run and
     /dev/shm (so no sockets of the ssh agent, D-Bus or Docker). They can still READ your files: this is
     not a full sandbox.

Writes <src_dir>/replay-report.json (used by build.py to show "verified" badges and real outputs), signed
with a key kept in ~/.cache/app-explainer so a report that came with the repo is not trusted.
Exit codes: 0 OK; 1 errors (see the list); 2 bad arguments; 3 checkpoints refused (no or outdated
approval code, or the walkthrough does not rebuild the repo yet).
"""

from __future__ import annotations

import argparse
import ctypes
import difflib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ops import SOURCES, STEP_TYPES, app_root, load_json, load_sources, replay, sentence_count, sources_hash  # noqa: E402
from inventory import scan  # noqa: E402
from safety import (UnsafePath, contained_path, redact, report_is_signed, report_signature,  # noqa: E402
                    safe_write)

MAX_SENTENCES = 3          # the main message is 1-3 short sentences (references/pedagogy.md)
MAX_MESSAGE_CHARS = 420    # about 3 sentences of 140 characters
MAX_ADDED_LINES = 20       # one idea per step; above this the reader stops reading line by line
OUTPUT_KEEP_CHARS = 6000   # tail of a checkpoint's output kept for the page (enough for a test summary)
OUTPUT_SHOW_CHARS = 800    # tail printed to the terminal when a checkpoint fails
DEFAULT_TIMEOUT = 120      # seconds per checkpoint command
DIFF_LINES = 60            # lines of a repo-vs-walkthrough diff shown per file: enough to find the first mismatch
# Variables checkpoint commands may see: enough to find interpreters and print text, no secrets.
SAFE_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")
LINK_NAME = re.compile(r"[\w.-]+")
VCS_DIRS = {".git", ".hg", ".svn"}  # linking these would let a checkpoint plant hooks in the real repo
APPROVAL_CODE_CHARS = 12   # hex characters of the plan fingerprint the user approves
SANDBOX_PROBE_TIMEOUT = 10  # seconds to check that unshare works here
CLEAN_MARK = "APP_EXPLAINER_CLEAN_ENV"
# kept by the clean re-exec: where the report-signing key lives (a path, not a secret)
KEEP_FOR_REEXEC = ("APP_EXPLAINER_KEY_DIR", "XDG_CACHE_HOME", "HOME")
EXIT_REFUSED = 3
PR_SET_CHILD_SUBREAPER = 36  # Linux prctl option: orphaned grandchildren are re-parented to us
# Runs inside the new namespaces (as the namespace's root, which has no power outside them), before the
# checkpoint command: makes every mount read-only, hides sockets and other users' temp files behind fresh
# tmpfs mounts, then mounts the checkpoint folder (and linked app folders) back, writable.
#   $1 checkpoint folder  $2 app root  $3 command  then pairs: link name, link target
SANDBOX_SETUP = r"""
set -e
T=$1; ROOT=$2; CMD=$3; shift 3
cd "$T"
while [ $# -ge 2 ]; do mkdir -p "app/$1"; mount --bind "$2" "app/$1"; shift 2; done
while read -r _ mp _; do mp=$(printf '%b' "$mp"); mount -o remount,bind,ro "$mp" 2>/dev/null || true; done < /proc/self/mounts
for d in /tmp /var/tmp /run /dev/shm; do if [ -d "$d" ] && [ ! -L "$d" ]; then mount -t tmpfs -o nosuid,nodev tmpfs "$d"; fi; done
mkdir -p "$T"
mount --no-canonicalize --rbind . "$T"
cd "$T"
for m in "$T" "$T"/app/*; do if mountpoint -q "$m" 2>/dev/null; then mount -o remount,bind,rw "$m"; fi; done
if [ -w "$ROOT" ] || { [ -n "$HOST_HOME" ] && [ -w "$HOST_HOME" ]; }; then
  echo "sandbox setup failed: files outside the checkpoint folder are still writable" >&2; exit 125
fi
unset HOST_HOME
cd "$T/app"
exec /bin/sh -c "$CMD"
"""


def compare(fs, root, meta):
    files, _ = scan(root, meta.get("include", []), meta.get("exclude", []))
    not_built = {e["path"] if isinstance(e, dict) else e for e in meta.get("not_built", [])}
    errors = []
    repo = {f["path"]: f for f in files}
    for path, f in sorted(repo.items()):
        if path in not_built:
            continue
        if path not in fs:
            errors.append({"file": path, "error": "in the repo but never built by any step"})
            continue
        if f["binary"]:
            continue
        with open(os.path.join(root, path), encoding="utf-8", errors="surrogateescape") as fh:
            real = fh.read()
        if real != fs[path]:
            diff = list(difflib.unified_diff(real.splitlines(True), fs[path].splitlines(True),
                                             "repo/" + path, "walkthrough/" + path, n=1))
            errors.append({"file": path, "error": "content differs from the repo",
                           "diff": "".join(diff[:DIFF_LINES])})
    for path in sorted(set(fs) - set(repo)):
        errors.append({"file": path, "error": "built by the walkthrough but not in the repo "
                                              "(delete it in a later step or add it to meta.exclude)"})
    return errors


def lint(steps, meta):
    errors, warnings = [], []
    ids = [s["id"] for s in steps]
    dup = {i for i in ids if ids.count(i) > 1}
    for d in sorted(dup):
        errors.append({"step": d, "error": "duplicate step id"})
    idset = set(ids)
    audience = meta.get("audience", "beginner")
    for s in steps:
        sid = s["id"]
        if s.get("type") not in STEP_TYPES:
            errors.append({"step": sid, "error": f"type must be one of {sorted(STEP_TYPES)}"})
        msg = s.get("message", "")
        if not s.get("title") or not msg:
            errors.append({"step": sid, "error": "title and message are required"})
        if sentence_count(msg) > MAX_SENTENCES or len(msg) > MAX_MESSAGE_CHARS:
            warnings.append({"step": sid, "warning": f"message too long ({sentence_count(msg)} sentences, "
                                                     f"{len(msg)} chars): keep 1-3 short sentences"})
        added = 0
        for op in s.get("ops", []) or []:
            if op.get("op") != "copy":
                added += (op.get("text") or "").count("\n")
        if added > MAX_ADDED_LINES and not s.get("allow_large"):
            warnings.append({"step": sid, "warning": f"adds {added} lines: split it or set allow_large with a reason"})
        d = s.get("details") or {}
        if s.get("type") in ("create", "edit", "delete", "command") or s.get("ops"):
            for key in ("why", "goal"):
                if not d.get(key):
                    warnings.append({"step": sid, "warning": f"details.{key} is missing"})
        if s.get("decision") and not d.get("alternatives"):
            errors.append({"step": sid, "error": "decision step without details.alternatives"})
        for item in [d.get("why")] + (d.get("alternatives") or []):
            if isinstance(item, dict) and item.get("source") and item["source"] not in SOURCES:
                errors.append({"step": sid, "error": f"unknown source {item['source']!r}"})
        for ref in d.get("used_later") or []:
            target = ref.get("step") if isinstance(ref, dict) else ref
            if target not in idset:
                errors.append({"step": sid, "error": f"used_later points to unknown step {target}"})
        cp = s.get("checkpoint")
        if cp is not None:
            for problem in checkpoint_problems(cp):
                errors.append({"step": sid, "error": f"checkpoint: {problem}"})
        if audience == "creator" and s.get("ops") and not d.get("history"):
            warnings.append({"step": sid, "warning": "creator audience: details.history is empty "
                                                     "(say what the AI did, or 'no session record')"})
    return errors, warnings


def checkpoint_problems(cp):
    if not isinstance(cp, dict):
        return ["must be an object"]
    out = []
    if not isinstance(cp.get("cmd"), str) or not cp["cmd"].strip():
        out.append("cmd must be a non-empty string")
    exp = cp.get("expect", [])
    if not (isinstance(exp, str) or (isinstance(exp, list) and all(isinstance(e, str) for e in exp))):
        out.append("expect must be a string or a list of strings")
    t = cp.get("timeout", 1)
    if isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0:
        out.append("timeout must be a positive number of seconds")
    if "exit" in cp and cp["exit"] is not None and (isinstance(cp["exit"], bool) or not isinstance(cp["exit"], int)):
        out.append("exit must be an integer or null")
    env = cp.get("env", {})
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        out.append("env must map strings to strings")
    return out


def write_tree(fs, dest):
    for path, text in fs.items():
        try:
            full = contained_path(dest, path)
        except UnsafePath as e:
            raise SystemExit(f"refusing to write outside the checkpoint folder: {e}")
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(text)


def checkpoint_env(cfg, cp, home):
    """Minimal environment for a checkpoint: SAFE_ENV only (unless meta opts in), plus the declared env."""
    if cfg.get("inherit_env"):
        env = dict(os.environ)
    else:
        env = {k: v for k, v in os.environ.items() if k in SAFE_ENV}
    env.update({str(k): str(v) for k, v in (cfg.get("env") or {}).items()})
    env.update({str(k): str(v) for k, v in (cp.get("env") or {}).items()})
    if home:  # isolation wins over any HOME set in meta or the step
        env["HOME"] = env["USERPROFILE"] = home
    return env


def clean_output(text, tmp, root=None):
    """Redact tokens and local paths before the output is saved into the page."""
    text = text.replace(os.path.realpath(tmp), "<tmp>").replace(tmp, "<tmp>")
    if root:
        text = text.replace(os.path.realpath(root), "<app>")
    home = os.path.expanduser("~")
    if home and home != "/":
        text = text.replace(home, "~")
    return redact(text)


def _unshare_argv(cfg):
    argv = ["unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork", "--mount-proc", "--kill-child"]
    return argv if cfg.get("network") else argv + ["--net"]


def sandbox_level(cfg, _cache={}):
    """How checkpoints are isolated here: "full", "basic" or "none" (cached per setting).

    full:  `unshare` (util-linux, Linux, no root needed) plus SANDBOX_SETUP: own user, PID, mount and
           (unless meta.checkpoints.network is true) network namespace; all files outside the checkpoint
           folder read-only; fresh /tmp, /run and /dev/shm. Everything started dies with the namespace.
    basic: `unshare` works but mounting does not: namespaces only, your files stay writable.
    none:  no isolation beyond the minimal environment and the isolated HOME.
    """
    if cfg.get("sandbox", "auto") == "off" or os.name != "posix" or not shutil.which("unshare"):
        return "none"
    key = bool(cfg.get("network"))
    if key not in _cache:
        _cache[key] = "none"
        probe = tempfile.mkdtemp(prefix="walkthrough-probe-")
        try:
            os.makedirs(os.path.join(probe, "app"))
            for argv, level in ((_unshare_argv(cfg) + ["/bin/sh", "-c", SANDBOX_SETUP, "sh", probe, "/", "true"], "full"),
                                (_unshare_argv(cfg) + ["true"], "basic")):
                try:
                    r = subprocess.run(argv, capture_output=True, timeout=SANDBOX_PROBE_TIMEOUT,
                                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                                            "HOST_HOME": os.path.expanduser("~")})
                except (OSError, subprocess.TimeoutExpired):
                    continue
                if r.returncode == 0:
                    _cache[key] = level
                    break
        finally:
            shutil.rmtree(probe, ignore_errors=True)
    return _cache[key]


def sandbox_name(cfg):
    level = sandbox_level(cfg)
    net = "" if cfg.get("network") else ", no network"
    return {"full": f"unshare{net}, files outside the checkpoint read-only, sockets hidden",
            "basic": f"unshare{net} (WARNING: could not make your files read-only)",
            "none": "none"}[level]


def resolve_links(cfg, root):
    """meta.checkpoints.link: plain top-level folders of the app (not VCS folders, not symlinks)."""
    out = []
    root_abs = os.path.abspath(root)
    root_real = os.path.realpath(root)
    for name in cfg.get("link", []) or []:
        if (not isinstance(name, str) or not LINK_NAME.fullmatch(name) or name in (".", "..")
                or name.lower() in VCS_DIRS):
            raise SystemExit(f"meta.checkpoints.link: {name!r} must be a plain folder name in the app root "
                             f"(not {', '.join(sorted(VCS_DIRS))})")
        src = os.path.join(root_abs, name)
        if os.path.islink(src):
            raise SystemExit(f"meta.checkpoints.link: {name} is a symlink; link only real folders of the app")
        if not os.path.exists(src):
            continue
        real = os.path.realpath(src)
        if os.path.commonpath([real, root_real]) != root_real:
            raise SystemExit(f"meta.checkpoints.link: {name} resolves outside the app")
        out.append((name, real))
    return out


def tree_fingerprint(fs):
    """Fingerprint of a virtual folder: every path and its exact content."""
    h = hashlib.sha256()
    for path in sorted(fs):
        h.update(path.encode("utf-8", "surrogateescape") + b"\0")
        h.update(fs[path].encode("utf-8", "surrogateescape") + b"\0")
    return h.hexdigest()


def checkpoint_plan(steps, meta, root, snapshots):
    """Everything that decides what the checkpoints do, including the files each one runs on.
    Its fingerprint is the approval code."""
    cfg = meta.get("checkpoints", {}) or {}
    sandbox = sandbox_name(cfg)
    plan = {
        "sandbox": sandbox,
        "isolate_home": cfg.get("isolate_home", True),
        "inherit_env": bool(cfg.get("inherit_env")),
        "env": cfg.get("env") or {},
        "timeout": cfg.get("timeout", DEFAULT_TIMEOUT),
        "links": [{"name": n, "target": t} for n, t in resolve_links(cfg, root)],
        "checkpoints": [{"step": s["id"], "title": s.get("title", ""), **s["checkpoint"],
                         "files": len(snapshots.get(s["id"], {})),
                         "files_fingerprint": tree_fingerprint(snapshots.get(s["id"], {}))}
                        for s in steps if isinstance(s.get("checkpoint"), dict)],
    }
    blob = json.dumps(plan, sort_keys=True, ensure_ascii=False)
    return plan, hashlib.sha256(blob.encode("utf-8")).hexdigest()[:APPROVAL_CODE_CHARS]


def list_checkpoints(plan, code):
    cps = plan["checkpoints"]
    print(f"{len(cps)} checkpoint command(s) would run, each in a temp copy of the app as built up to that step.")
    print(f"  sandbox: {plan['sandbox']}"
          + ("" if plan["sandbox"] != "none" else
             "  (WARNING: commands can write your files, see your other processes and use the network)"))
    print(f"  HOME: {'isolated temp folder' if plan['isolate_home'] else 'YOUR REAL HOME'};  environment: "
          f"{'YOUR FULL ENVIRONMENT (API keys included)' if plan['inherit_env'] else 'minimal (' + ', '.join(SAFE_ENV[:3]) + ', ...)'}")
    if plan["env"]:
        print(f"  extra env for all: {json.dumps(plan['env'])}")
    for link in plan["links"]:
        print(f"  linked, WRITABLE by checkpoints: {link['name']} -> {link['target']}")
    for c in cps:
        extras = [f"timeout {c.get('timeout', plan['timeout'])}s",
                  f"exit {'any' if c.get('exit', 0) is None else c.get('exit', 0)}"]
        if c.get("env"):
            extras.append(f"env {json.dumps(c['env'])}")
        extras.append(f"runs on {c['files']} files, fingerprint {c['files_fingerprint'][:APPROVAL_CODE_CHARS]}")
        print(f"\n[{c['step']}] {c['title']}  ({'; '.join(extras)})")
        for line in str(c.get("cmd", "")).split("\n"):
            print(f"    $ {line}")
    print(f"\napproval code: {code}")
    print("The code covers these commands, settings and the exact files they run on; any change gives a new code.")
    print("Show this list to the user. Only after they approve it, run: replay.py <src> --run --approve " + code)


def become_subreaper():
    """Linux: adopt orphaned grandchildren, so a command that detaches (setsid, double fork) can still be
    found and stopped after it ends. Matters only without the PID namespace of the sandbox."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def kill_adopted_children():
    """Kill every process re-parented to us (see become_subreaper)."""
    me = os.getpid()
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        if ppid == me:
            try:
                os.kill(int(pid), signal.SIGKILL)
                os.waitpid(int(pid), 0)
            except (ProcessLookupError, ChildProcessError, PermissionError):
                pass


def run_checkpoint(step, fs, root, meta, keep):
    cp = step["checkpoint"]
    cfg = meta.get("checkpoints", {}) or {}
    tmp = tempfile.mkdtemp(prefix=f"walkthrough-{step['id']}-")
    try:
        app = os.path.join(tmp, "app")
        os.makedirs(app)
        write_tree(fs, app)
        level = sandbox_level(cfg)
        links = [(n, r) for n, r in resolve_links(cfg, root) if not os.path.exists(os.path.join(app, n))]
        home = None
        if cfg.get("isolate_home", True):
            home = os.path.join(tmp, "home")
            os.makedirs(home)
        env = checkpoint_env(cfg, cp, home)
        cmd = cp["cmd"]
        timeout = cp.get("timeout", cfg.get("timeout", DEFAULT_TIMEOUT))
        posix = os.name == "posix"
        if level == "full":  # linked folders are bind-mounted inside the sandbox (SANDBOX_SETUP)
            env["TMPDIR"] = "/tmp"
            env["HOST_HOME"] = os.path.expanduser("~")
            argv = (_unshare_argv(cfg) + ["/bin/sh", "-c", SANDBOX_SETUP, "sh", tmp, os.path.realpath(root), cmd]
                    + [x for pair in links for x in pair])
        else:
            for name, real in links:  # e.g. node_modules or .venv
                os.symlink(real, os.path.join(app, name))
            shell = ["/bin/sh", "-c", cmd] if posix else ["cmd", "/c", cmd]
            argv = (_unshare_argv(cfg) + shell) if level == "basic" else shell
        log_path = os.path.join(tmp, "output.log")
        # output goes to a file, not a pipe: a child that keeps the pipe open cannot make the run hang
        with open(log_path, "w+", encoding="utf-8", errors="replace") as log:
            proc = subprocess.Popen(argv, cwd=app, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=posix)
            try:
                code = proc.wait(timeout=timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                code, timed_out = -1, True
            finally:
                if posix:  # always: also stops servers or background children the command left behind
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                else:
                    proc.kill()
                proc.wait()
                kill_adopted_children()
            log.seek(0)
            output = log.read().strip()
        if timed_out:
            output = f"{output}\ntimed out after {timeout}s".strip()
        output = clean_output(output, tmp, root)
        expect = cp.get("expect", [])
        expect = [expect] if isinstance(expect, str) else expect
        missing = [e for e in expect if e not in output]
        want_code = cp.get("exit", 0)
        ok = not timed_out and not missing and (want_code is None or code == want_code)
        return {"cmd": cmd, "ok": ok, "exit": code, "output": output[-OUTPUT_KEEP_CHARS:], "missing": missing,
                "dir": tmp if keep else None}
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def print_problems(errors, warnings):
    for e in errors:
        where = e.get("step") or e.get("file")
        print(f"ERROR {where}: {e['error']}")
        if e.get("diff"):
            print("  " + e["diff"].replace("\n", "\n  "))
    for w in warnings:
        print(f"warn  {w['step']}: {w['warning']}")


def reexec_with_clean_env():
    """Restart this script with only SAFE_ENV, so not even this process holds secrets a child could read."""
    if os.environ.get(CLEAN_MARK) == "1" or os.name != "posix":
        return
    env = {k: v for k, v in os.environ.items() if k in SAFE_ENV or k in KEEP_FOR_REEXEC}
    env[CLEAN_MARK] = "1"
    sys.stdout.flush()
    os.execve(sys.executable, [sys.executable, "-I", os.path.abspath(__file__), *sys.argv[1:]], env)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src_dir")
    ap.add_argument("--run", action="store_true", help="run checkpoint commands (needs --approve)")
    ap.add_argument("--approve", metavar="CODE",
                    help="the approval code printed by --list-checkpoints, after the user approved that list")
    ap.add_argument("--list-checkpoints", action="store_true",
                    help="print every checkpoint command and setting, plus the approval code, and exit")
    ap.add_argument("--only-checkpoint", help="run just this checkpoint step id")
    ap.add_argument("--keep", action="store_true", help="keep checkpoint temp folders")
    args = ap.parse_args()

    meta, outline, steps = load_sources(args.src_dir)
    root = app_root(args.src_dir, meta)
    if args.run and not (meta.get("checkpoints") or {}).get("inherit_env"):
        reexec_with_clean_env()
    digest = sources_hash(meta, steps)

    # 1. replay everything first, keeping the folder as it is at each checkpoint
    snapshots = {}

    def on_step(i, step, fs, touched):
        if isinstance(step.get("checkpoint"), dict):
            snapshots[step["id"]] = dict(fs)

    print(f"replaying {len(steps)} steps from {args.src_dir} against {root}")
    fs, op_errors = replay(steps, root, on_step)
    cmp_errors = compare(fs, root, meta) if not op_errors else []
    lint_errors, warnings = lint(steps, meta)
    chapter_ids = {c.get("n") for c in outline}
    for s in steps:
        if outline and s.get("chapter") not in chapter_ids:
            lint_errors.append({"step": s["id"], "error": f"chapter {s.get('chapter')} not in outline.json"})
    build_errors = op_errors + cmp_errors + lint_errors

    # 2. checkpoints: only the approved list, and only once the steps rebuild the repo exactly
    checkpoints = {}
    if args.list_checkpoints or args.run:
        plan, code = checkpoint_plan(steps, meta, root, snapshots)
        if args.list_checkpoints:
            list_checkpoints(plan, code)
            if build_errors:
                print(f"\nnote: {len(build_errors)} replay error(s); --run will refuse until replay.py prints OK")
            return
        if args.approve != code:
            list_checkpoints(plan, code)
            print("\nrefusing to run: " + ("no --approve code given" if not args.approve else
                  "the approval code does not match: the checkpoints, their settings or the files they run on "
                  "changed since they were listed") + ". Show the list above to the user and run again only "
                  "after they approve it.", file=sys.stderr)
            sys.exit(EXIT_REFUSED)
        if build_errors:
            print_problems(build_errors, warnings)
            print("\nrefusing to run checkpoints: fix the errors above first (checkpoints run only on steps "
                  "that rebuild the repo exactly)", file=sys.stderr)
            sys.exit(EXIT_REFUSED)
        if sandbox_level(meta.get("checkpoints", {}) or {}) != "full":
            become_subreaper()
        for step in steps:
            if step["id"] not in snapshots or (args.only_checkpoint and step["id"] != args.only_checkpoint):
                continue
            if checkpoint_problems(step["checkpoint"]):
                continue  # reported by lint
            res = run_checkpoint(step, snapshots[step["id"]], root, meta, args.keep)
            checkpoints[step["id"]] = res
            mark = "✓" if res["ok"] else "✗"
            first = res["cmd"].split("\n")
            more = f" (+{len(first) - 1} more lines)" if len(first) > 1 else ""
            print(f"  {mark} checkpoint {step['id']}: {first[0]}{more}  (exit {res['exit']})")
            if not res["ok"]:
                print("    expected:", res["missing"] or f"exit {step['checkpoint'].get('exit', 0)}")
                print("    " + res["output"][-OUTPUT_SHOW_CHARS:].replace("\n", "\n    "))

    cp_errors = [{"step": k, "error": f"checkpoint failed: {v['cmd']}"} for k, v in checkpoints.items() if not v["ok"]]
    errors = build_errors + cp_errors
    old, old_ran = {}, False
    report_path = os.path.join(args.src_dir, "replay-report.json")
    if os.path.exists(report_path) and not args.run:
        try:
            prev = load_json(report_path)
        except SystemExit:
            prev = {}
        # keep results of an earlier --run on these exact steps, if this machine's replay.py signed them
        if isinstance(prev, dict) and prev.get("sources_hash") == digest and report_is_signed(prev):
            old, old_ran = prev.get("checkpoints", {}), bool(prev.get("checkpoints_ran"))
    ran = bool(args.run) and not args.only_checkpoint
    report = {"ok": not errors, "steps": len(steps), "files_built": len(fs),
              "final_matches_repo": not op_errors and not cmp_errors,
              "sources_hash": digest,
              "checkpoints": checkpoints or old, "checkpoints_ran": ran or old_ran,
              "errors": errors, "warnings": warnings}
    report["signature"] = report_signature(report)
    try:
        safe_write(report_path, json.dumps(report, indent=1), base=root)
    except UnsafePath as e:
        sys.exit(f"replay-report.json: {e}")

    print_problems(errors, warnings)
    total_cp = sum(1 for s in steps if s.get("checkpoint"))
    print(f"\n{'OK' if not errors else 'FAILED'}: {len(steps)} steps, {len(fs)} files, "
          f"final state {'matches' if report['final_matches_repo'] else 'does NOT match'} the repo, "
          f"checkpoints {sum(1 for v in checkpoints.values() if v['ok'])}/{total_cp} passed"
          f"{'' if args.run else ' (not run: use --run)'}, {len(warnings)} warnings")
    sys.exit(0 if not errors else 1)


if __name__ == "__main__":
    main()
