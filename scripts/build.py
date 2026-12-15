#!/usr/bin/env python3
"""Build the interactive walkthrough page.

Usage: build.py <src_dir> [-o OUTPUT.html] [--check] [--allow-errors] [--allow-secrets]

Reads meta.json, outline.json, steps/*.json, architecture.json and replay-report.json from <src_dir>,
re-scans the app for the code-architecture graph, works out at which step every folder, file, class and
function first appears, and injects everything into assets/viewer.html. The result is one offline HTML
file inside the walkthrough folder (default: <src_dir>/../index.html).

Refuses to build when replay-report.json is missing, failed, not signed by this machine's replay.py, or
older than the steps, or when checkpoints never ran, unless --allow-errors (drafts only; unverified
checkpoint results are then left out). Refuses to write a page containing well-known secret formats
(keys, tokens) in any step or in any file as it is after any step, unless --allow-secrets.
The page carries a Content-Security-Policy that blocks every network request.

--check builds nothing: it reports architecture nodes without an explanation and unknown ids in
architecture.json. Exit codes: 0 OK; 1 refused; 2 bad arguments; 3 explanations missing or unknown ids
(with --check, or after writing the page).
"""

from __future__ import annotations

import argparse
import base64
import difflib
import glob
import hashlib
import html as html_lib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from inventory import build as build_inventory, CODE_LANGS  # noqa: E402
from ops import OpError, app_root, copyable, load_json, load_sources, replay, sources_hash  # noqa: E402
from safety import SECRET_RX, UnsafePath, inside, report_is_signed, safe_repo_file, safe_write  # noqa: E402

TEMPLATE = os.path.join(HERE, "..", "assets", "viewer.html")
MTIME_SLACK = 2  # seconds: file timestamps can be slightly out of order for files written ms apart
EDGE_KINDS = ("imports", "calls", "uses", "inherits")
EXIT_INCOMPLETE = 3
CSP = ("default-src 'none'; script-src '{hash}'; style-src 'unsafe-inline'; img-src data:; "
       "connect-src 'none'; font-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'")
DEF_WORDS = r"(?:def|class|function|func|fn|fun|struct|enum|interface|trait|type|module|const|let|var|sub)"


def introduced_steps(steps, root, inv, leaks):
    """Map node id -> index of the first step where it exists. Also collects secret-like text in any file
    as it is after any step into leaks (a token split across two edits only shows up there)."""
    by_file = {}
    for n in inv["nodes"]:
        if n["kind"] in ("class", "function", "method"):
            by_file.setdefault(n["path"], []).append(n)
    first = {}

    def on_step(i, step, fs, touched):
        for path in touched:
            if path not in fs:
                continue
            first.setdefault(f"file:{path}", i)
            text = fs[path]
            for m in SECRET_RX.finditer(text):
                leaks.add((step.get("id"), path, m.group(0)))
            lines = {ln.strip() for ln in text.split("\n")}
            for n in by_file.get(path, []):
                if n["id"] in first:
                    continue
                name = re.escape(n["name"])
                if (n.get("signature") and n["signature"] in lines) or re.search(
                        rf"\b{DEF_WORDS}\s+(?:\([^)]*\)\s*)?{name}\b", text) or (
                        n["kind"] == "method" and re.search(rf"^\s+(?:async\s+)?{name}\s*\(", text, re.M)):
                    first[n["id"]] = i

    replay(steps, root, on_step)
    for n in inv["nodes"]:
        if n["kind"] == "folder":
            prefix = "" if n["path"] == "." else n["path"] + "/"
            idx = [v for k, v in first.items() if k.startswith("file:" + prefix)]
            if idx:
                first[n["id"]] = min(idx)
    return first


def merge_architecture(inv, arch, first, steps):
    explain_nodes = arch.get("nodes", {})
    explain_edges = arch.get("edges", {})
    nodes = []
    for n in inv["nodes"]:
        n = dict(n)
        e = explain_nodes.get(n["id"])
        if isinstance(e, dict):
            n["explain"], n["role"] = e.get("explain", ""), e.get("role", "")
            n["explain_source"] = "author"
        elif isinstance(e, str):
            n["explain"], n["explain_source"] = e, "author"
        elif n.get("doc"):
            n["explain"], n["explain_source"] = n["doc"], "docstring"
        if n["kind"] == "file":
            n["code"] = n.get("lang") in CODE_LANGS
        n["introduced"] = first.get(n["id"])
        nodes.append(n)
    ids = {n["id"] for n in nodes}
    removed = {(e["from"], e["to"]) for e in arch.get("remove_edges", [])}
    edges = [dict(e) for e in inv["edges"] if (e["from"], e["to"]) not in removed]
    for e in arch.get("add_edges", []):
        edges.append({"heuristic": False, "kind": "uses", **e})
    for e in edges:
        if e.get("kind") not in EDGE_KINDS:  # the viewer uses kind as a CSS class: keep it to known values
            e["kind"] = "uses"
    for e in edges:
        key = f"{e['from']} -> {e['to']}"
        if key in explain_edges:
            e["explain"] = explain_edges[key]
        a, b = first.get(e["from"]), first.get(e["to"])
        e["introduced"] = max(a, b) if a is not None and b is not None else None
    edges = [e for e in edges if e["from"] in ids and e["to"] in ids]
    missing = [n["id"] for n in nodes if n["kind"] in ("file", "class", "function") and not n.get("explain")
               and (n["kind"] != "file" or n.get("code"))]
    return {"nodes": nodes, "edges": edges, "summary": arch.get("summary", {}),
            "missing_explanations": missing, "unknown_ids": unknown_ids(arch, ids, inv)}


def unknown_ids(arch, ids, inv):
    """Ids in architecture.json that match nothing in the scan (usually typos), each with a suggestion."""
    out = []

    def check(where, key, *node_ids):
        for nid in node_ids:
            if nid not in ids:
                hint = difflib.get_close_matches(nid, ids, n=1)
                out.append(f"{where} {key!r}: unknown id {nid!r}" + (f" (did you mean {hint[0]!r}?)" if hint else ""))
                return

    for k in arch.get("nodes", {}):
        check("nodes", k, k)
    for k in arch.get("edges", {}):
        a, _, b = k.partition(" -> ")
        check("edges", k, a, b)
    scanned = {(e["from"], e["to"]) for e in inv["edges"]}
    for e in arch.get("remove_edges", []):
        if (e.get("from"), e.get("to")) not in scanned:
            out.append(f"remove_edges {e.get('from')} -> {e.get('to')}: no such scanned edge")
    for e in arch.get("add_edges", []):
        check("add_edges", f"{e.get('from')} -> {e.get('to')}", e.get("from"), e.get("to"))
    return out


def output_path(out, src):
    """The page must be an .html file in the walkthrough folder (the parent of src): neither meta.json nor
    -o can make build.py overwrite one of the app's own files or write anywhere else."""
    folder = os.path.dirname(os.path.abspath(src))
    if not out.lower().endswith(".html") or not inside(folder, out):
        sys.exit(f"output must be an .html file inside {folder} (got {out})")
    if os.path.islink(out):
        sys.exit(f"output {out} is a symlink: remove it first")
    return os.path.abspath(out)


def report_is_fresh(report_path, src):
    """The report must be newer than meta.json and every step file (a copied or hand-written one is not)."""
    inputs = [os.path.join(src, "meta.json")] + glob.glob(os.path.join(src, "steps", "*.json"))
    return os.path.getmtime(report_path) + MTIME_SLACK >= max(os.path.getmtime(p) for p in inputs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src_dir")
    ap.add_argument("-o", "--out")
    ap.add_argument("--check", action="store_true",
                    help="build nothing: list missing explanations and unknown ids; exit 3 if there are any")
    ap.add_argument("--allow-errors", action="store_true", help="build a draft despite replay problems")
    ap.add_argument("--allow-secrets", action="store_true", help="build although secret patterns were found")
    args = ap.parse_args()

    src = args.src_dir
    meta, outline, steps = load_sources(src)
    root = app_root(src, meta)
    report_path = os.path.join(src, "replay-report.json")
    report = load_json(report_path) if os.path.exists(report_path) else None
    signed = isinstance(report, dict) and report_is_signed(report)
    if not args.allow_errors and not args.check:
        if not report:
            sys.exit("no replay-report.json: run replay.py --run first")
        if not signed:
            sys.exit("replay-report.json was not written by replay.py on this machine (it may have come with "
                     "the repo): run replay.py --run again")
        if not report.get("ok"):
            sys.exit("replay-report.json shows errors: fix them, or build a draft with --allow-errors")
        if report.get("sources_hash") != sources_hash(meta, steps):
            sys.exit("meta.json or the steps changed since the last replay: run replay.py --run again")
        if not report_is_fresh(report_path, src):
            sys.exit("replay-report.json is older than meta.json or the steps: run replay.py again")
        if any(s.get("checkpoint") for s in steps) and not report.get("checkpoints_ran"):
            sys.exit("checkpoints never ran for these steps: run replay.py --run (after the user approves)")
    if report and not signed:  # a draft: never show results this machine did not produce
        report = dict(report, checkpoints={}, checkpoints_ran=False)

    # copy ops -> create with the real text, so the viewer can show them
    for s in steps:
        for op in s.get("ops", []) or []:
            if op.get("op") == "copy":
                path = op.get("file") or s.get("file")
                try:
                    full = safe_repo_file(root, path)
                    if path not in copyable(root):
                        raise UnsafePath(f"{path} is git-ignored or inside an ignored folder")
                except (UnsafePath, OpError) as e:
                    sys.exit(f"step {s.get('id')}: copy: {e}")
                try:
                    with open(full, encoding="utf-8") as f:
                        text = f.read()
                except (UnicodeDecodeError, OSError):
                    text = f"(binary or unreadable file: {path})\n"
                op.update({"op": "create", "text": text, "copied": True, "overwrite": True})
        s.pop("_source_file", None)

    inv = build_inventory(root, meta.get("include", []), meta.get("exclude", []))
    arch_path = os.path.join(src, "architecture.json")
    arch = load_json(arch_path) if os.path.exists(arch_path) else {}
    leaks = set()
    first = introduced_steps(steps, root, inv, leaks)
    architecture = merge_architecture(inv, arch, first, steps)
    incomplete = report_architecture(architecture)
    if args.check:
        print("architecture.json: " + ("complete" if not incomplete else "incomplete"))
        sys.exit(EXIT_INCOMPLETE if incomplete else 0)
    try:
        safe_write(os.path.join(src, "inventory.json"), json.dumps(inv, indent=1), base=root)
    except UnsafePath as e:
        sys.exit(f"inventory.json: {e}")

    data = {"meta": meta, "chapters": outline, "steps": steps, "arch": architecture,
            "report": report or {"ok": False, "checkpoints": {}, "errors": [], "warnings": []}}
    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    # escape "<" and the JS line separators so nothing in the data can end the <script> block
    payload = (json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
               .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    hits = sorted(set(SECRET_RX.findall(payload)) | {m for _, _, m in leaks})
    if hits and not args.allow_secrets:
        shown = ", ".join(h[:6] + "…" for h in hits[:5])
        where = ", ".join(sorted({f"{p} (step {sid})" for sid, p, _ in leaks}))[:300]
        sys.exit(f"refusing to build: {len(hits)} possible secret(s) in the page ({shown})"
                 + (f" in {where}" if where else "") + ". Put the file in meta.exclude or use placeholders in "
                 "the steps; --allow-secrets only for known false positives")
    if "/*__DATA__*/" not in html:
        sys.exit("template marker /*__DATA__*/ not found")
    html = html.replace("/*__DATA__*/", payload, 1)
    title = html_lib.escape(re.sub(r"\s+", " ", str(meta.get("title", "Walkthrough"))).strip())
    html = html.replace("<title>Walkthrough</title>", f"<title>{title}</title>", 1)
    m = re.search(r"<script>(.*?)</script>", html, re.S)  # the viewer's only executable script
    if not m or "__CSP__" not in html:
        sys.exit("template: main <script> or the __CSP__ marker not found")
    digest = base64.b64encode(hashlib.sha256(m.group(1).encode("utf-8")).digest()).decode()
    html = html.replace("__CSP__", CSP.format(hash="sha256-" + digest), 1)
    out = output_path(args.out or os.path.join(src, meta.get("output", "../index.html")), src)
    try:
        safe_write(out, html, base=os.path.dirname(os.path.abspath(src)))
    except UnsafePath as e:
        sys.exit(f"output: {e}")
    print(f"wrote {out} ({len(html) // 1024} KB): {len(steps)} steps, {len(outline)} chapters, "
          f"{len(architecture['nodes'])} architecture nodes, {len(architecture['edges'])} edges")
    if incomplete:
        sys.exit(EXIT_INCOMPLETE)


def report_architecture(architecture):
    """Print missing explanations and unknown ids; True when there are any."""
    if architecture["missing_explanations"]:
        print(f"note: {len(architecture['missing_explanations'])} architecture nodes have no explanation "
              f"(add them to architecture.json): {', '.join(architecture['missing_explanations'][:8])}"
              f"{' ...' if len(architecture['missing_explanations']) > 8 else ''}")
    for u in architecture["unknown_ids"]:
        print(f"warn  architecture.json: {u}")
    if architecture["unknown_ids"]:
        print(f"note: {len(architecture['unknown_ids'])} unknown id(s) in architecture.json: fix them and build again")
    return bool(architecture["missing_explanations"] or architecture["unknown_ids"])


if __name__ == "__main__":
    main()
