#!/usr/bin/env python3
"""Replay a walkthrough from an empty folder and check it rebuilds the real app.

Usage: replay.py <src_dir> [--list-checkpoints] [--run --approve CODE] [--only-checkpoint STEP_ID] [--keep]

Checks, in order:
  1. every operation applies cleanly (each anchor/find text occurs exactly once)
  2. the final virtual folder equals the real repo, byte for byte, for every in-scope file
     (files listed in meta.not_built are allowed to be missing: generated files, assets, ...)
  3. with --run: at each step that has a "checkpoint", the folder as it is at that step is written to a
     temp dir and the checkpoint command is run; its output must contain the expected text.
     Checkpoints execute shell commands and the app's own code. --list-checkpoints prints every command and
     setting plus an approval code (a fingerprint of all of it); --run needs --approve CODE, given only after
     the user approved that list, and refuses if anything changed since.
     Commands get a minimal environment (no API keys or tokens), an isolated HOME, and, where `unshare`
     works, their own user/PID/network namespaces (no network, no view of other processes). They can still
     read your files: this is not a full sandbox.
  4. lint: message length, missing details, broken step references, oversized code changes

Writes <src_dir>/replay-report.json (used by build.py to show "verified" badges and real outputs).
Exit code 1 when there is any error.
"""

from __future__ import annotations

import argparse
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
from ops import SOURCES, STEP_TYPES, app_root, load_sources, replay, sentence_count, sources_hash  # noqa: E402
from inventory import scan  # noqa: E402
from safety import UnsafePath, contained_path, redact  # noqa: E402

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


def clean_output(text, tmp):
    """Redact tokens and local paths before the output is saved into the page."""
    text = text.replace(tmp, "<tmp>")
    home = os.path.expanduser("~")
    if home and home != "/":
        text = text.replace(home, "~")
    return redact(text)


def sandbox_prefix(cfg, _cache={}):
    """Command prefix that isolates a checkpoint, and its name.

    With util-linux `unshare` (Linux, no root needed): a new user, PID and (unless meta.checkpoints.network
    is true) network namespace. Commands cannot see or signal other processes (so they cannot read their
    environment through /proc), have no network, and everything they start dies with the namespace.
    They can still read your files: it is not a full sandbox. Elsewhere, or with sandbox "off": no prefix.
    """
    if cfg.get("sandbox", "auto") == "off" or os.name != "posix" or not shutil.which("unshare"):
        return [], "none"
    argv = ["unshare", "--user", "--map-root-user", "--pid", "--fork", "--mount-proc", "--kill-child"]
    if not cfg.get("network"):
        argv.append("--net")
    key = tuple(argv)
    if key not in _cache:
        try:
            ok = subprocess.run(argv + ["true"], capture_output=True, timeout=SANDBOX_PROBE_TIMEOUT).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        _cache[key] = ok
    return (argv, "unshare" + ("" if cfg.get("network") else ", no network")) if _cache[key] else ([], "none")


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


def checkpoint_plan(steps, meta, root):
    """Everything that decides what the checkpoints do. Its fingerprint is the approval code."""
    cfg = meta.get("checkpoints", {}) or {}
    _, sandbox = sandbox_prefix(cfg)
    plan = {
        "sandbox": sandbox,
        "isolate_home": cfg.get("isolate_home", True),
        "inherit_env": bool(cfg.get("inherit_env")),
        "env": cfg.get("env") or {},
        "timeout": cfg.get("timeout", DEFAULT_TIMEOUT),
        "links": [{"name": n, "target": t} for n, t in resolve_links(cfg, root)],
        "checkpoints": [{"step": s["id"], "title": s.get("title", ""), **s["checkpoint"]}
                        for s in steps if isinstance(s.get("checkpoint"), dict)],
    }
    blob = json.dumps(plan, sort_keys=True, ensure_ascii=False)
    return plan, hashlib.sha256(blob.encode("utf-8")).hexdigest()[:APPROVAL_CODE_CHARS]


def list_checkpoints(plan, code):
    cps = plan["checkpoints"]
    print(f"{len(cps)} checkpoint command(s) would run, each in a temp copy of the app.")
    print(f"  sandbox: {plan['sandbox']}"
          + ("" if plan["sandbox"] != "none" else "  (WARNING: commands can see your other processes and the network)"))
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
        print(f"\n[{c['step']}] {c['title']}  ({'; '.join(extras)})")
        for line in str(c.get("cmd", "")).split("\n"):
            print(f"    $ {line}")
    print(f"\napproval code: {code}")
    print("Show this list to the user. Only after they approve it, run: replay.py <src> --run --approve " + code)


def run_checkpoint(step, fs, root, meta, keep):
    cp = step["checkpoint"]
    cfg = meta.get("checkpoints", {}) or {}
    tmp = tempfile.mkdtemp(prefix=f"walkthrough-{step['id']}-")
    try:
        app = os.path.join(tmp, "app")
        os.makedirs(app)
        write_tree(fs, app)
        for name, real in resolve_links(cfg, root):  # e.g. node_modules or .venv
            if not os.path.exists(os.path.join(app, name)):
                os.symlink(real, os.path.join(app, name))
        home = None
        if cfg.get("isolate_home", True):
            home = os.path.join(tmp, "home")
            os.makedirs(home)
        env = checkpoint_env(cfg, cp, home)
        cmd = cp["cmd"]
        timeout = cp.get("timeout", cfg.get("timeout", DEFAULT_TIMEOUT))
        prefix, _ = sandbox_prefix(cfg)
        posix = os.name == "posix"
        argv = prefix + (["/bin/sh", "-c", cmd] if posix else ["cmd", "/c", cmd])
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
            log.seek(0)
            output = log.read().strip()
        if timed_out:
            output = f"{output}\ntimed out after {timeout}s".strip()
        output = clean_output(output, tmp)
        expect = cp.get("expect", [])
        expect = [expect] if isinstance(expect, str) else expect
        missing = [e for e in expect if e not in output]
        want_code = cp.get("exit", 0)
        ok = not missing and (want_code is None or code == want_code)
        return {"cmd": cmd, "ok": ok, "exit": code, "output": output[-OUTPUT_KEEP_CHARS:], "missing": missing,
                "dir": tmp if keep else None}
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def reexec_with_clean_env():
    """Restart this script with only SAFE_ENV, so not even this process holds secrets a child could read."""
    if os.environ.get(CLEAN_MARK) == "1" or os.name != "posix":
        return
    env = {k: v for k, v in os.environ.items() if k in SAFE_ENV}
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
    if args.list_checkpoints or args.run:
        plan, code = checkpoint_plan(steps, meta, root)
        if args.list_checkpoints:
            list_checkpoints(plan, code)
            return
        if args.approve != code:
            list_checkpoints(plan, code)
            sys.exit("\nrefusing to run: " + ("no --approve code given" if not args.approve else
                     "the approval code does not match: the checkpoints or their settings changed since they "
                     "were listed") + ". Show the list above to the user and run again only after they approve it.")
        if not (meta.get("checkpoints") or {}).get("inherit_env"):
            reexec_with_clean_env()
    digest = sources_hash(meta, steps)
    checkpoints = {}

    def on_step(i, step, fs, touched):
        if args.run and step.get("checkpoint"):
            if args.only_checkpoint and step["id"] != args.only_checkpoint:
                return
            if checkpoint_problems(step["checkpoint"]):
                return  # reported by lint
            res = run_checkpoint(step, dict(fs), root, meta, args.keep)
            checkpoints[step["id"]] = res
            mark = "✓" if res["ok"] else "✗"
            first = res['cmd'].split(chr(10))
            more = f" (+{len(first) - 1} more lines)" if len(first) > 1 else ""
            print(f"  {mark} checkpoint {step['id']}: {first[0]}{more}  (exit {res['exit']})")
            if not res["ok"]:
                print("    expected:", res["missing"] or f"exit {step['checkpoint'].get('exit', 0)}")
                print("    " + res["output"][-OUTPUT_SHOW_CHARS:].replace("\n", "\n    "))

    print(f"replaying {len(steps)} steps from {args.src_dir} against {root}")
    fs, op_errors = replay(steps, root, on_step)
    cmp_errors = compare(fs, root, meta) if not op_errors else []
    lint_errors, warnings = lint(steps, meta)
    cp_errors = [{"step": k, "error": f"checkpoint failed: {v['cmd']}"} for k, v in checkpoints.items() if not v["ok"]]
    chapter_ids = {c.get("n") for c in outline}
    for s in steps:
        if outline and s.get("chapter") not in chapter_ids:
            lint_errors.append({"step": s["id"], "error": f"chapter {s.get('chapter')} not in outline.json"})

    errors = op_errors + cmp_errors + lint_errors + cp_errors
    old, old_ran = {}, False
    report_path = os.path.join(args.src_dir, "replay-report.json")
    if os.path.exists(report_path) and not args.run:
        with open(report_path, encoding="utf-8") as f:
            prev = json.load(f)
        if prev.get("sources_hash") == digest:  # results of an earlier --run on these exact steps
            old, old_ran = prev.get("checkpoints", {}), bool(prev.get("checkpoints_ran"))
    ran = bool(args.run) and not args.only_checkpoint
    report = {"ok": not errors, "steps": len(steps), "files_built": len(fs),
              "final_matches_repo": not op_errors and not cmp_errors,
              "sources_hash": digest,
              "checkpoints": checkpoints or old, "checkpoints_ran": ran or old_ran,
              "errors": errors, "warnings": warnings}
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)

    for e in errors:
        where = e.get("step") or e.get("file")
        print(f"ERROR {where}: {e['error']}")
        if e.get("diff"):
            print("  " + e["diff"].replace("\n", "\n  "))
    for w in warnings:
        print(f"warn  {w['step']}: {w['warning']}")
    total_cp = sum(1 for s in steps if s.get("checkpoint"))
    print(f"\n{'OK' if not errors else 'FAILED'}: {len(steps)} steps, {len(fs)} files, "
          f"final state {'matches' if report['final_matches_repo'] else 'does NOT match'} the repo, "
          f"checkpoints {sum(1 for v in checkpoints.values() if v['ok'])}/{total_cp} passed"
          f"{'' if args.run else ' (not run: use --run)'}, {len(warnings)} warnings")
    sys.exit(0 if not errors else 1)


if __name__ == "__main__":
    main()
