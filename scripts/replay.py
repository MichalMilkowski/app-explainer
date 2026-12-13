#!/usr/bin/env python3
"""Replay a walkthrough from an empty folder and check it rebuilds the real app.

Usage: replay.py <src_dir> [--list-checkpoints] [--run --yes] [--only-checkpoint STEP_ID] [--keep]

Checks, in order:
  1. every operation applies cleanly (each anchor/find text occurs exactly once)
  2. the final virtual folder equals the real repo, byte for byte, for every in-scope file
     (files listed in meta.not_built are allowed to be missing: generated files, assets, ...)
  3. with --run: at each step that has a "checkpoint", the folder as it is at that step is written to a
     temp dir and the checkpoint command is run; its output must contain the expected text.
     Checkpoints execute shell commands and the app's own code. Show them first with --list-checkpoints;
     --run refuses to start without --yes (given only after the user approved that exact list).
     Commands get a minimal environment (no API keys or tokens) and an isolated HOME.
  4. lint: message length, missing details, broken step references, oversized code changes

Writes <src_dir>/replay-report.json (used by build.py to show "verified" badges and real outputs).
Exit code 1 when there is any error.
"""

from __future__ import annotations

import argparse
import difflib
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
# Variables checkpoint commands may see: enough to find interpreters and print text, no secrets.
SAFE_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")
LINK_NAME = re.compile(r"[\w.-]+")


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
                           "diff": "".join(diff[:60])})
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
        if audience == "creator" and s.get("ops") and not d.get("history"):
            warnings.append({"step": sid, "warning": "creator audience: details.history is empty "
                                                     "(say what the AI did, or 'no session record')"})
    return errors, warnings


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


def run_checkpoint(step, fs, root, meta, keep):
    cp = step["checkpoint"]
    cfg = meta.get("checkpoints", {})
    tmp = tempfile.mkdtemp(prefix=f"walkthrough-{step['id']}-")
    app = os.path.join(tmp, "app")
    os.makedirs(app)
    write_tree(fs, app)
    for name in cfg.get("link", []):  # e.g. node_modules or .venv: symlinked, so checkpoints can write to them
        if not LINK_NAME.fullmatch(name or "") or name in (".", ".."):
            raise SystemExit(f"meta.checkpoints.link: {name!r} must be a plain folder name in the app root")
        src = os.path.join(root, name)
        if os.path.exists(src) and not os.path.exists(os.path.join(app, name)):
            os.symlink(src, os.path.join(app, name))
    home = None
    if cfg.get("isolate_home", True):
        home = os.path.join(tmp, "home")
        os.makedirs(home)
    env = checkpoint_env(cfg, cp, home)
    cmd = cp["cmd"]
    timeout = cp.get("timeout", cfg.get("timeout", DEFAULT_TIMEOUT))
    posix = os.name == "posix"
    # its own process group, so a timeout also stops servers or children the command started
    proc = subprocess.Popen(cmd, shell=True, cwd=app, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, text=True, errors="replace", start_new_session=posix)
    try:
        out, err = proc.communicate(timeout=timeout)
        output, code = (out + err).strip(), proc.returncode
    except subprocess.TimeoutExpired:
        if posix:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        out, err = proc.communicate()
        output, code = f"{(out + err).strip()}\ntimed out after {timeout}s".strip(), -1
    output = clean_output(output, tmp)
    expect = cp.get("expect", [])
    expect = [expect] if isinstance(expect, str) else expect
    missing = [e for e in expect if e not in output]
    want_code = cp.get("exit", 0)
    ok = not missing and (want_code is None or code == want_code)
    if not keep:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"cmd": cmd, "ok": ok, "exit": code, "output": output[-OUTPUT_KEEP_CHARS:], "missing": missing,
            "dir": tmp if keep else None}


def list_checkpoints(steps, meta):
    cfg = meta.get("checkpoints", {})
    cps = [s for s in steps if s.get("checkpoint")]
    print(f"{len(cps)} checkpoint command(s) would run, each in a temp copy of the app"
          f"{' with HOME isolated' if cfg.get('isolate_home', True) else ' with the REAL HOME'}"
          f"{' and the FULL environment' if cfg.get('inherit_env') else ' and a minimal environment'}:")
    for s in cps:
        print(f"\n[{s['id']}] {s.get('title', '')}")
        for line in str(s["checkpoint"].get("cmd", "")).split("\n"):
            print(f"    $ {line}")
    if cfg.get("link"):
        print(f"\nlinked (writable) from the real repo: {', '.join(cfg['link'])}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src_dir")
    ap.add_argument("--run", action="store_true", help="run checkpoint commands (needs --yes)")
    ap.add_argument("--yes", action="store_true",
                    help="confirm the user approved the commands shown by --list-checkpoints")
    ap.add_argument("--list-checkpoints", action="store_true", help="print every checkpoint command and exit")
    ap.add_argument("--only-checkpoint", help="run just this checkpoint step id")
    ap.add_argument("--keep", action="store_true", help="keep checkpoint temp folders")
    args = ap.parse_args()

    meta, outline, steps = load_sources(args.src_dir)
    root = app_root(args.src_dir, meta)
    if args.list_checkpoints:
        list_checkpoints(steps, meta)
        return
    if args.run and not args.yes:
        list_checkpoints(steps, meta)
        sys.exit("\nrefusing to run: checkpoints execute these commands. Show them to the user, and after "
                 "they approve, run again with --run --yes")
    digest = sources_hash(meta, steps)
    checkpoints = {}

    def on_step(i, step, fs, touched):
        if args.run and step.get("checkpoint"):
            if args.only_checkpoint and step["id"] != args.only_checkpoint:
                return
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
