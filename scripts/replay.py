#!/usr/bin/env python3
"""Replay a walkthrough from an empty folder and check it rebuilds the real app.

Usage: replay.py <src_dir> [--run] [--only-checkpoint STEP_ID] [--keep]

Checks, in order:
  1. every operation applies cleanly (each anchor/find text occurs exactly once)
  2. the final virtual folder equals the real repo, byte for byte, for every in-scope file
     (files listed in meta.not_built are allowed to be missing: generated files, assets, ...)
  3. with --run: at each step that has a "checkpoint", the folder as it is at that step is written to a
     temp dir and the checkpoint command is run; its output must contain the expected text
  4. lint: message length, missing details, broken step references, oversized code changes

Writes <src_dir>/replay-report.json (used by build.py to show "verified" badges and real outputs).
Exit code 1 when there is any error.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ops import SOURCES, STEP_TYPES, app_root, load_sources, replay, sentence_count  # noqa: E402
from inventory import scan  # noqa: E402

MAX_SENTENCES = 3
MAX_MESSAGE_CHARS = 420
MAX_ADDED_LINES = 20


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
        full = os.path.join(dest, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(text)


def run_checkpoint(step, fs, root, meta, keep):
    cp = step["checkpoint"]
    cfg = meta.get("checkpoints", {})
    tmp = tempfile.mkdtemp(prefix=f"walkthrough-{step['id']}-")
    app = os.path.join(tmp, "app")
    os.makedirs(app)
    write_tree(fs, app)
    for name in cfg.get("link", []):  # e.g. node_modules or .venv from the real repo
        src = os.path.join(root, name)
        if os.path.exists(src) and not os.path.exists(os.path.join(app, name)):
            os.symlink(src, os.path.join(app, name))
    env = dict(os.environ)
    if cfg.get("isolate_home", True):
        home = os.path.join(tmp, "home")
        os.makedirs(home)
        env["HOME"] = home
    env.update(cfg.get("env", {}))
    env.update(cp.get("env", {}))
    cmd = cp["cmd"]
    try:
        proc = subprocess.run(cmd, shell=True, cwd=app, env=env, capture_output=True, text=True,
                              timeout=cp.get("timeout", cfg.get("timeout", 120)))
        output = (proc.stdout + proc.stderr).strip()
        code = proc.returncode
    except subprocess.TimeoutExpired as e:
        output, code = f"timed out after {e.timeout}s", -1
    expect = cp.get("expect", [])
    expect = [expect] if isinstance(expect, str) else expect
    missing = [e for e in expect if e not in output]
    want_code = cp.get("exit", 0)
    ok = not missing and (want_code is None or code == want_code)
    if not keep:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"cmd": cmd, "ok": ok, "exit": code, "output": output[-6000:], "missing": missing,
            "dir": tmp if keep else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src_dir")
    ap.add_argument("--run", action="store_true", help="run checkpoint commands")
    ap.add_argument("--only-checkpoint", help="run just this checkpoint step id")
    ap.add_argument("--keep", action="store_true", help="keep checkpoint temp folders")
    args = ap.parse_args()

    meta, outline, steps = load_sources(args.src_dir)
    root = app_root(args.src_dir, meta)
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
                print("    " + res["output"][-800:].replace("\n", "\n    "))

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
    old = {}
    report_path = os.path.join(args.src_dir, "replay-report.json")
    if os.path.exists(report_path) and not args.run:
        with open(report_path, encoding="utf-8") as f:
            old = json.load(f).get("checkpoints", {})
    report = {"ok": not errors, "steps": len(steps), "files_built": len(fs),
              "final_matches_repo": not op_errors and not cmp_errors,
              "checkpoints": checkpoints or old, "checkpoints_ran": bool(args.run),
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
