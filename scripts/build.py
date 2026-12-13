#!/usr/bin/env python3
"""Build the interactive walkthrough page.

Usage: build.py <src_dir> [-o OUTPUT.html] [--allow-errors]

Reads meta.json, outline.json, steps/*.json, architecture.json and replay-report.json from <src_dir>,
re-scans the app for the code-architecture graph, works out at which step every folder, file, class and
function first appears, and injects everything into assets/viewer.html. The result is one offline HTML
file (default: <src_dir>/../index.html).

Refuses to build when replay-report.json is missing or failed, unless --allow-errors (drafts only).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from inventory import build as build_inventory, CODE_LANGS  # noqa: E402
from ops import app_root, load_json, load_sources, replay  # noqa: E402

TEMPLATE = os.path.join(HERE, "..", "assets", "viewer.html")
DEF_WORDS = r"(?:def|class|function|func|fn|fun|struct|enum|interface|trait|type|module|const|let|var|sub)"


def introduced_steps(steps, root, inv):
    """Map node id -> index of the first step where it exists."""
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
        key = f"{e['from']} -> {e['to']}"
        if key in explain_edges:
            e["explain"] = explain_edges[key]
        a, b = first.get(e["from"]), first.get(e["to"])
        e["introduced"] = max(a, b) if a is not None and b is not None else None
    edges = [e for e in edges if e["from"] in ids and e["to"] in ids]
    missing = [n["id"] for n in nodes if n["kind"] in ("file", "class", "function") and not n.get("explain")
               and (n["kind"] != "file" or n.get("code"))]
    return {"nodes": nodes, "edges": edges, "summary": arch.get("summary", {}),
            "missing_explanations": missing}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src_dir")
    ap.add_argument("-o", "--out")
    ap.add_argument("--allow-errors", action="store_true")
    args = ap.parse_args()

    src = args.src_dir
    meta, outline, steps = load_sources(src)
    root = app_root(src, meta)
    report_path = os.path.join(src, "replay-report.json")
    report = load_json(report_path) if os.path.exists(report_path) else None
    if not args.allow_errors:
        if not report:
            sys.exit("no replay-report.json: run replay.py --run first")
        if not report["ok"]:
            sys.exit("replay-report.json shows errors: fix them, or build a draft with --allow-errors")

    # copy ops -> create with the real text, so the viewer can show them
    for s in steps:
        for op in s.get("ops", []) or []:
            if op.get("op") == "copy":
                path = op.get("file") or s.get("file")
                full = os.path.join(root, path)
                try:
                    with open(full, encoding="utf-8") as f:
                        text = f.read()
                except (UnicodeDecodeError, OSError):
                    text = f"(binary or unreadable file: {path})\n"
                op.update({"op": "create", "text": text, "copied": True, "overwrite": True})
        s.pop("_source_file", None)

    inv = build_inventory(root, meta.get("include", []), meta.get("exclude", []))
    with open(os.path.join(src, "inventory.json"), "w", encoding="utf-8") as f:
        json.dump(inv, f, indent=1)
    arch_path = os.path.join(src, "architecture.json")
    arch = load_json(arch_path) if os.path.exists(arch_path) else {}
    first = introduced_steps(steps, root, inv)
    architecture = merge_architecture(inv, arch, first, steps)

    data = {"meta": meta, "chapters": outline, "steps": steps, "arch": architecture,
            "report": report or {"ok": False, "checkpoints": {}, "errors": [], "warnings": []}}
    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    if "/*__DATA__*/" not in html:
        sys.exit("template marker /*__DATA__*/ not found")
    html = html.replace("/*__DATA__*/", payload, 1)
    html = html.replace("<title>Walkthrough</title>",
                        f"<title>{meta.get('title', 'Walkthrough')}</title>".replace("&", "&amp;"), 1)
    out = args.out or os.path.join(src, meta.get("output", "../index.html"))
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"wrote {out} ({len(html) // 1024} KB): {len(steps)} steps, {len(outline)} chapters, "
          f"{len(architecture['nodes'])} architecture nodes, {len(architecture['edges'])} edges")
    if architecture["missing_explanations"]:
        print(f"note: {len(architecture['missing_explanations'])} architecture nodes have no explanation "
              f"(add them to architecture.json): {', '.join(architecture['missing_explanations'][:8])}"
              f"{' ...' if len(architecture['missing_explanations']) > 8 else ''}")


if __name__ == "__main__":
    main()
