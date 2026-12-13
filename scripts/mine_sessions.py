#!/usr/bin/env python3
"""List and extract past Claude Code sessions for a project (opt-in source of "why" and "what AI did").

  mine_sessions.py list <app_root>                 table of sessions: id, dates, turns, files edited, first prompt
  mine_sessions.py extract <app_root> ID [ID ...] [-o notes.md] [--max-chars 1500]
                                                   condensed transcript: user prompts, Claude's explanations,
                                                   and which files each turn created or edited

Sessions live in ~/.claude/projects/<project path with every non-alphanumeric char replaced by '->/.
Nothing is read unless the user picked the session IDs. Tool outputs are not included (they can hold
secrets and are huge); only tool names and file paths are.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime


def project_dirs(app_root):
    base = os.path.expanduser("~/.claude/projects")
    full = os.path.abspath(app_root)
    enc = re.sub(r"[^A-Za-z0-9]", "-", full)
    dirs = [os.path.join(base, enc)] if os.path.isdir(os.path.join(base, enc)) else []
    # also sessions started in sub-folders of the app
    for d in sorted(glob.glob(os.path.join(base, enc + "-*"))):
        dirs.append(d)
    return dirs


def iter_records(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def user_text(msg):
    c = msg.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = [x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text"]
        return "\n".join(parts)
    return ""


def is_real_prompt(rec, text):
    if rec.get("isMeta") or rec.get("isSidechain"):
        return False
    t = text.strip()
    return bool(t) and not t.startswith(("<command-", "<local-command", "<system-reminder", "Caveat:"))


FILE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def summarize(path):
    first_prompt, start, end, turns, edits, title = "", None, None, 0, set(), ""
    for rec in iter_records(path):
        ts = rec.get("timestamp")
        if ts:
            start = start or ts
            end = ts
        if rec.get("type") == "summary" and rec.get("summary"):
            title = rec["summary"]
        if rec.get("type") == "user":
            text = user_text(rec.get("message", {}))
            if is_real_prompt(rec, text):
                turns += 1
                first_prompt = first_prompt or text.strip().replace("\n", " ")
        if rec.get("type") == "assistant":
            for item in rec.get("message", {}).get("content", []) or []:
                if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") in FILE_TOOLS:
                    fp = (item.get("input") or {}).get("file_path") or (item.get("input") or {}).get("notebook_path")
                    if fp:
                        edits.add(fp)
    return {"id": os.path.splitext(os.path.basename(path))[0], "path": path, "start": start, "end": end,
            "prompts": turns, "files_edited": sorted(edits), "first_prompt": first_prompt[:160],
            "title": title, "kb": round(os.path.getsize(path) / 1024)}


def fmt_date(ts):
    if not ts:
        return "?"
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts[:16]


def cmd_list(args):
    sessions = []
    for d in project_dirs(args.app_root):
        for p in glob.glob(os.path.join(d, "*.jsonl")):
            s = summarize(p)
            s["folder"] = os.path.basename(d)
            sessions.append(s)
    sessions.sort(key=lambda s: s["start"] or "")
    if args.json:
        print(json.dumps(sessions, indent=1))
        return
    if not sessions:
        print(f"No Claude Code sessions found for {os.path.abspath(args.app_root)}")
        return
    print(f"{len(sessions)} session(s) for {os.path.abspath(args.app_root)}:\n")
    for n, s in enumerate(sessions, 1):
        print(f"{n:>2}. {s['id'][:8]}  {fmt_date(s['start'])} → {fmt_date(s['end'])}  "
              f"{s['prompts']} prompts, {len(s['files_edited'])} files edited, {s['kb']} KB")
        if s["title"]:
            print(f"    title: {s['title']}")
        print(f"    first prompt: {s['first_prompt']}")
        if s["files_edited"]:
            shown = ", ".join(os.path.relpath(f, os.path.abspath(args.app_root)) for f in s["files_edited"][:6])
            more = f" (+{len(s['files_edited']) - 6} more)" if len(s["files_edited"]) > 6 else ""
            print(f"    edited: {shown}{more}")


def cmd_extract(args):
    found = {}
    for d in project_dirs(args.app_root):
        for p in glob.glob(os.path.join(d, "*.jsonl")):
            sid = os.path.splitext(os.path.basename(p))[0]
            for want in args.ids:
                if sid.startswith(want):
                    found[sid] = p
    missing = [w for w in args.ids if not any(s.startswith(w) for s in found)]
    if missing:
        print(f"not found: {', '.join(missing)}", file=sys.stderr)
    root = os.path.abspath(args.app_root)
    out = []
    for sid, p in sorted(found.items(), key=lambda kv: summarize(kv[1])["start"] or ""):
        info = summarize(p)
        out.append(f"# Session {sid[:8]} ({fmt_date(info['start'])} → {fmt_date(info['end'])})\n")
        turn = 0
        for rec in iter_records(p):
            if rec.get("isSidechain"):
                continue
            when = fmt_date(rec.get("timestamp"))
            msg = rec.get("message", {})
            if rec.get("type") == "user":
                text = user_text(msg)
                if is_real_prompt(rec, text):
                    turn += 1
                    out.append(f"\n## Turn {turn} · {when}\n**User:** {text.strip()[:args.max_chars]}\n")
            elif rec.get("type") == "assistant":
                for item in msg.get("content", []) or []:
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") == "text" and item.get("text", "").strip():
                        out.append(f"**Claude:** {item['text'].strip()[:args.max_chars]}\n")
                    elif item.get("type") == "tool_use":
                        inp = item.get("input") or {}
                        fp = inp.get("file_path") or inp.get("notebook_path")
                        if fp:
                            out.append(f"- `{item['name']}` {os.path.relpath(fp, root)}\n")
                        elif item.get("name") == "Bash":
                            out.append(f"- `Bash` {str(inp.get('description') or inp.get('command', ''))[:120]}\n")
    text = "".join(out)
    if args.out == "-":
        print(text)
    else:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {len(text)} chars from {len(found)} session(s) -> {args.out}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("list")
    a.add_argument("app_root")
    a.add_argument("--json", action="store_true")
    b = sub.add_parser("extract")
    b.add_argument("app_root")
    b.add_argument("ids", nargs="+")
    b.add_argument("-o", "--out", default="-")
    b.add_argument("--max-chars", type=int, default=1500)
    args = ap.parse_args()
    {"list": cmd_list, "extract": cmd_extract}[args.cmd](args)


if __name__ == "__main__":
    main()
