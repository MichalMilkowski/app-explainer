#!/usr/bin/env python3
"""List and extract past Claude Code sessions for a project (opt-in source of "why" and "what AI did").

  mine_sessions.py list <app_root>                 table of sessions: id, dates, turns, files edited, first prompt
  mine_sessions.py extract <app_root> ID [ID ...] [-o notes.md] [--max-chars 1500]
                                                   condensed transcript: user prompts, Claude's explanations,
                                                   and which files each turn created or edited

Sessions live in ~/.claude/projects (or $CLAUDE_CONFIG_DIR/projects), one folder per working directory,
named after its path with every non-alphanumeric character replaced by '-'. Only sessions whose recorded
working directory is the app or a folder inside it are used: that encoding also matches sibling projects
(/x/app and /x/app-v2), so the folder name alone is not trusted.

`list` reads this app's sessions to show date, first prompt and files edited, so the user can choose.
Full transcripts are extracted only for the session IDs the user picked. Tool outputs, shell-mode
output, subagent results, conversation summaries and shell command text are never included (they can
hold secrets); only typed prompts, Claude's replies, tool names, file paths and command descriptions.
Blocks the harness embeds inside a prompt (system reminders, shell input and output, IDE selections,
command output) are cut out. Prompts and replies are redacted for well-known token formats before they
are shortened, the extract must be written inside the app, and its folder gets a .gitignore entry so it
is not committed by accident.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from safety import UnsafePath, ensure_gitignore, redact, safe_write  # noqa: E402

FIRST_PROMPT_CHARS = 160   # one line in the session list
DEFAULT_MAX_CHARS = 1500   # per prompt or reply in an extract: about a screen; long pastes are cut
DESCRIPTION_CHARS = 120   # a Bash tool call's description is one short line; longer ones are cut
MIN_ID_CHARS = 8           # session ids are UUIDs; 8 characters (as shown by `list`) are unique in practice
UUID_CHARS = 36            # a full session id
ID_WIDEN_STEP = 4          # when two shown prefixes collide, show this many more characters (one UUID group)


def projects_base():
    return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "projects")


def project_dirs(app_root):
    """Candidate folders: the app's own, and folders whose names start with it (sub-folders or siblings)."""
    base = projects_base()
    enc = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(app_root))
    dirs = [os.path.join(base, enc)] if os.path.isdir(os.path.join(base, enc)) else []
    dirs += sorted(glob.glob(os.path.join(base, glob.escape(enc) + "-*")))
    return dirs


def session_cwd(path):
    for rec in iter_records(path):
        if rec.get("cwd"):
            return rec["cwd"]
    return None


def in_app(path, app_root):
    """True when the session ran in the app folder or inside it."""
    cwd = session_cwd(path)
    if not cwd:
        return False
    root, cwd = os.path.realpath(app_root), os.path.realpath(cwd)
    return cwd == root or cwd.startswith(root.rstrip(os.sep) + os.sep)


def app_sessions(app_root):
    for d in project_dirs(app_root):
        for p in sorted(glob.glob(os.path.join(d, "*.jsonl"))):
            if in_app(p, app_root):
                yield d, p


def iter_records(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def user_text(msg):
    c = msg.get("content")
    if isinstance(c, list):
        c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    if not isinstance(c, str):
        return ""
    if c.lstrip().startswith(NOT_PROMPT_PREFIXES):
        return c  # is_real_prompt rejects the whole record
    return strip_embedded(c)


# Blocks the harness puts inside user messages. They can hold tool output, shell output or file contents,
# also after the text the user typed, so they are removed wherever they appear.
EMBEDDED_TAG = re.compile(
    r"<(system-reminder|bash-[\w-]+|ide_[\w-]+|ide-[\w-]+|command-[\w-]+|local-command-[\w-]+|task-notification"
    r"|persisted-output|agent-message|tool_use_error|user-memory-input|user-prompt-submit-hook|pasted_content[\w-]*)"
    r"\b[^>]*>.*?(?:</\1>|\Z)", re.S)


def strip_embedded(text):
    return EMBEDDED_TAG.sub("", text)


# User records that are not typed prompts: tool output, shell-mode output, subagent results and reminders.
NOT_PROMPT_PREFIXES = ("<command-", "<local-command", "<system-reminder", "Caveat:", "<bash-input",
                       "<bash-stdout", "<bash-stderr", "<task-notification", "<persisted-output",
                       "<agent-message", "<tool_use_error", "<user-memory-input")
NOT_PROMPT_FLAGS = ("isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly", "toolUseResult")


def is_real_prompt(rec, text):
    """Only what the user typed. Everything else in a user record can hold tool output, so it is skipped."""
    if any(rec.get(flag) for flag in NOT_PROMPT_FLAGS):
        return False
    msg = rec.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list) and any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
        return False
    t = text.strip()
    return bool(t) and not t.startswith(NOT_PROMPT_PREFIXES)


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
            "prompts": turns, "files_edited": sorted(edits), "first_prompt": redact(first_prompt)[:FIRST_PROMPT_CHARS],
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
    for d, p in app_sessions(args.app_root):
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
    width = MIN_ID_CHARS  # grow the shown id until every session's prefix is unique
    while len({x["id"][:width] for x in sessions}) < len(sessions) and width < UUID_CHARS:
        width += ID_WIDEN_STEP
    for n, s in enumerate(sessions, 1):
        print(f"{n:>2}. {s['id'][:width]}  {fmt_date(s['start'])} → {fmt_date(s['end'])}  "
              f"{s['prompts']} prompts, {len(s['files_edited'])} files edited, {s['kb']} KB")
        if s["title"]:
            print(f"    title: {redact(s['title'])}")
        print(f"    first prompt: {s['first_prompt']}")
        if s["files_edited"]:
            shown = ", ".join(os.path.relpath(f, os.path.abspath(args.app_root)) for f in s["files_edited"][:6])
            more = f" (+{len(s['files_edited']) - 6} more)" if len(s["files_edited"]) > 6 else ""
            print(f"    edited: {shown}{more}")


def cmd_extract(args):
    short = [w for w in args.ids if len(w) < MIN_ID_CHARS]
    if short:
        sys.exit(f"ids must have at least {MIN_ID_CHARS} characters (as shown by 'list'): {', '.join(short)}")
    available = {os.path.splitext(os.path.basename(p))[0]: p for _, p in app_sessions(args.app_root)}
    found = {}
    for want in args.ids:
        hits = [sid for sid in available if sid.startswith(want)]
        if len(hits) > 1:
            sys.exit(f"ambiguous id {want}: matches {', '.join(h[:12] for h in hits)}; give more characters")
        if not hits:
            sys.exit(f"no session of this app matches {want}: run 'list' and copy an id")
        found[hits[0]] = available[hits[0]]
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
                    out.append(f"\n## Turn {turn} · {when}\n**User:** {redact(text.strip())[:args.max_chars]}\n")
            elif rec.get("type") == "assistant":
                for item in msg.get("content", []) or []:
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") == "text" and item.get("text", "").strip():
                        out.append(f"**Claude:** {redact(item['text'].strip())[:args.max_chars]}\n")
                    elif item.get("type") == "tool_use":
                        inp = item.get("input") or {}
                        fp = inp.get("file_path") or inp.get("notebook_path")
                        if fp:
                            out.append(f"- `{item['name']}` {os.path.relpath(fp, root)}\n")
                        elif item.get("name") == "Bash":
                            # the description only: command text can hold tokens (export KEY=..., curl -H ...)
                            desc = redact(str(inp.get("description") or "(command not shown)"))[:DESCRIPTION_CHARS]
                            out.append(f"- `Bash` {desc}\n")
    text = "".join(out)
    if args.out == "-":
        print(text)
    else:
        folder = os.path.dirname(os.path.abspath(args.out))
        try:
            safe_write(args.out, text, base=args.app_root)
            ensure_gitignore(folder, [os.path.basename(args.out)], base=args.app_root)
        except UnsafePath as e:
            sys.exit(f"-o: {e} (write the extract inside the app, e.g. <app>/walkthrough/src/sessions.md)")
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
    b.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    args = ap.parse_args()
    {"list": cmd_list, "extract": cmd_extract}[args.cmd](args)


if __name__ == "__main__":
    main()
