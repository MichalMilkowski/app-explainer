#!/usr/bin/env python3
"""Scan an app repository and write inventory.json: files, folders, imports, classes, functions, calls.

Usage: inventory.py <app_root> -o <app_root>/walkthrough/src/inventory.json [--include GLOB ...] [--exclude GLOB ...]

The output must be a .json file inside the app (its folder is created if needed), or - for stdout.

Language support: Python is parsed with `ast` (accurate). Other languages (JS/TS, Go, Rust, Java,
Kotlin, C#, Ruby, PHP, C/C++, Swift, shell) use regex heuristics; their edges are marked
"heuristic": true so the walkthrough author can review them. Secret-like files are never read.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from safety import UnsafePath, is_secret_name, match_any, safe_repo_file, safe_write  # noqa: E402,F401

# Files above this size are almost always generated or minified; parsing them adds noise, not insight.
MAX_SOURCE_BYTES = 400_000
GIT_TIMEOUT = 30  # seconds for `git ls-files`; a larger repo than that is out of scope anyway

IGNORE_DIRS = {".git", ".hg", ".svn", "node_modules", "venv", ".venv", "env", "__pycache__",
               "dist", "build", "target", ".next", ".nuxt", "coverage", ".idea", ".vscode",
               ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".gradle", "vendor",
               "walkthrough", ".dart_tool", "Pods", ".terraform"}
GENERATED = ["package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
             "Cargo.lock", "go.sum", "Gemfile.lock", "composer.lock", "*.min.js", "*.map",
             "Pipfile.lock", "*.snap"]
MANIFESTS = ["package.json", "pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt",
             "Cargo.toml", "go.mod", "pom.xml", "build.gradle*", "Gemfile", "composer.json",
             "Dockerfile", "docker-compose*.yml", "Makefile", "tsconfig.json", "*.csproj",
             ".github/workflows/*.yml"]
LANG = {".py": "python", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "ts",
        ".tsx": "ts", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin", ".cs": "csharp",
        ".rb": "ruby", ".php": "php", ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp",
        ".hpp": "cpp", ".swift": "swift", ".sh": "shell", ".bash": "shell", ".vue": "js",
        ".svelte": "js", ".md": "markdown", ".toml": "toml", ".json": "json", ".yml": "yaml",
        ".yaml": "yaml", ".html": "html", ".css": "css", ".scss": "css", ".sql": "sql"}
CODE_LANGS = {"python", "js", "ts", "go", "rust", "java", "kotlin", "csharp", "ruby", "php", "c",
              "cpp", "swift", "shell"}


def is_test(path):
    p = path.lower()
    base = os.path.basename(p)
    return ("/test/" in "/" + p or "/tests/" in "/" + p or "__tests__" in p or base.startswith("test_")
            or re.search(r"[._-](test|spec)\.\w+$", base) is not None or base.endswith("_test.go"))


def git_visible(root):
    """Files git would show for root (tracked plus untracked, minus ignored), or None if not a git repo.

    core.fsmonitor is forced off: a hostile repo's .git/config could otherwise make git run a command.
    """
    try:
        r = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C", root,
                            "ls-files", "-co", "--exclude-standard", "-z"],
                           capture_output=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return {p.decode("utf-8", "surrogateescape") for p in r.stdout.split(b"\0") if p}


def scan(root, include, exclude):
    files, skipped = [], []
    visible = git_visible(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and not d.endswith(".egg-info"))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if visible is not None and rel not in visible:
                skipped.append({"path": rel, "reason": "git-ignored"})
                continue
            if include and not match_any(rel, include):
                continue
            if exclude and match_any(rel, exclude):
                continue
            if os.path.islink(full):
                skipped.append({"path": rel, "reason": "symlink: not followed"})
                continue
            if is_secret_name(rel):
                skipped.append({"path": rel, "reason": "secret-like: never read"})
                continue
            try:
                with open(full, "rb") as f:
                    head = f.read(8192)
            except OSError:
                continue
            binary = b"\0" in head
            entry = {"path": rel, "bytes": os.path.getsize(full), "binary": binary,
                     "lang": LANG.get(os.path.splitext(name)[1].lower(), "other"),
                     "test": is_test(rel), "generated": match_any(rel, GENERATED),
                     "manifest": match_any(rel, MANIFESTS)}
            if not binary:
                with open(full, encoding="utf-8", errors="replace") as f:
                    entry["lines"] = sum(1 for _ in f)
            files.append(entry)
    return files, skipped


# ---------------------------------------------------------------- Python (ast)

def py_module_index(paths):
    """Map dotted module names to file paths, for the repo root and common source roots."""
    index = {}
    for p in paths:
        if not p.endswith(".py"):
            continue
        parts = p[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for start in range(len(parts)):
            name = ".".join(parts[start:])
            if name:
                index.setdefault(name, p)
    return index


def py_resolve(node, path, index):
    targets = []
    if isinstance(node, ast.Import):
        for a in node.names:
            targets.append((a.name, [a.asname or a.name.split(".")[0]]))
    else:
        mod = node.module or ""
        if node.level:
            pkg = path.split("/")[:-1]
            pkg = pkg[: len(pkg) - (node.level - 1)] if node.level > 1 else pkg
            mod = ".".join(pkg + ([mod] if mod else []))
        for a in node.names:
            full = f"{mod}.{a.name}" if mod else a.name
            if full in index:
                targets.append((full, [a.asname or a.name]))
            else:
                targets.append((mod, [a.asname or a.name]))
    out = []
    for mod, names in targets:
        if mod in index and index[mod] != path:
            out.append((index[mod], names))
    return out


def py_symbols(path, text, index):
    tree = ast.parse(text)  # SyntaxError is handled by the caller (falls back to patterns)
    imports, symbols, raw_refs = [], [], []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports += py_resolve(node, path, index)

    def doc(n):
        d = ast.get_docstring(n)
        return d.strip().split("\n")[0] if d else ""

    def refs(n):
        names = set()
        for sub in ast.walk(n):
            if isinstance(sub, ast.Name):
                names.add(sub.id)
            elif isinstance(sub, ast.Attribute):
                names.add(sub.attr)
        return names

    lines = text.split("\n")
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            cid = f"{node.name}"
            symbols.append({"name": cid, "kind": "class", "line": node.lineno,
                            "signature": lines[node.lineno - 1].strip(), "doc": doc(node),
                            "bases": [getattr(b, "id", getattr(b, "attr", "")) for b in node.bases]})
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    mid = f"{node.name}.{item.name}"
                    symbols.append({"name": mid, "kind": "method", "parent": cid, "line": item.lineno,
                                    "signature": lines[item.lineno - 1].strip(), "doc": doc(item)})
                    raw_refs.append((mid, refs(item)))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append({"name": node.name, "kind": "function", "line": node.lineno,
                            "signature": lines[node.lineno - 1].strip(), "doc": doc(node)})
            raw_refs.append((node.name, refs(node)))
    module_refs = set()
    for node in tree.body:
        if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Import, ast.ImportFrom)):
            module_refs |= refs(node)
    if module_refs:
        raw_refs.append(("<module>", module_refs))
    return imports, symbols, raw_refs


# ---------------------------------------------------------------- other languages (regex)

KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "function", "else", "new", "do",
            "try", "with", "sizeof", "typeof", "await", "yield", "elif", "match"}
SYMBOL_RES = {
    "js": [(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(\w+)", "class"),
           (r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)", "function"),
           (r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>", "function"),
           (r"^\s*(?:export\s+)?(?:interface|type|enum)\s+(\w+)", "class"),
           (r"^\s+(?:public\s+|private\s+|protected\s+|static\s+|async\s+|readonly\s+)*(\w+)\s*\([^)]*\)\s*(?::\s*[^{]+)?\{\s*$", "method")],
    "go": [(r"^func\s+\([^)]*?\*?(\w+)\)\s+(\w+)\s*\(", "method"),
           (r"^func\s+(\w+)\s*[\[(]", "function"),
           (r"^type\s+(\w+)\s+(?:struct|interface)", "class")],
    "rust": [(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)", "function"),
             (r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait)\s+(\w+)", "class")],
    "java": [(r"^\s*(?:public|private|protected|abstract|final|static|sealed|data|open|internal|\s)*(?:class|interface|enum|record|object)\s+(\w+)", "class"),
             (r"^\s+(?:public|private|protected|static|final|synchronized|abstract|override|suspend|internal|async|virtual|\s)+[\w<>\[\],.? ]*?\b(\w+)\s*\([^;]*$", "method"),
             (r"^\s*(?:private\s+|public\s+|internal\s+)?fun\s+(?:<[^>]+>\s*)?(\w+)\s*\(", "function")],
    "ruby": [(r"^\s*(?:class|module)\s+([A-Z]\w*)", "class"), (r"^\s*def\s+(?:self\.)?(\w+[?!]?)", "method")],
    "php": [(r"^\s*(?:abstract\s+|final\s+)?(?:class|interface|trait)\s+(\w+)", "class"),
            (r"^\s*(?:public\s+|private\s+|protected\s+|static\s+)*function\s+(\w+)", "function")],
    "c": [(r"^(?:struct|class|enum)\s+(\w+)\s*\{", "class"),
          (r"^[A-Za-z_][\w\s\*&:<>,]*?\b(\w+)\s*\([^;]*\)\s*(?:const\s*)?\{?\s*$", "function")],
    "swift": [(r"^\s*(?:public\s+|private\s+|final\s+)*(?:class|struct|enum|protocol)\s+(\w+)", "class"),
              (r"^\s*(?:public\s+|private\s+|static\s+|override\s+)*func\s+(\w+)", "function")],
    "shell": [(r"^\s*(?:function\s+)?(\w+)\s*\(\)\s*\{", "function"), (r"^\s*function\s+(\w+)", "function")],
}
# fallback for Python files this interpreter cannot parse (e.g. newer syntax than the running Python)
SYMBOL_RES["python"] = [(r"^\s*class\s+(\w+)", "class"), (r"^\s*(?:async\s+)?def\s+(\w+)", "method")]
SYMBOL_RES["ts"] = SYMBOL_RES["js"]
SYMBOL_RES["kotlin"] = SYMBOL_RES["java"]
SYMBOL_RES["csharp"] = SYMBOL_RES["java"]
SYMBOL_RES["cpp"] = SYMBOL_RES["c"]

IMPORT_RES = {
    "js": [r"""import\s+(?:[^'"]*?from\s+)?['"]([^'"]+)['"]""", r"""require\(\s*['"]([^'"]+)['"]\s*\)""",
           r"""import\(\s*['"]([^'"]+)['"]\s*\)""", r"""export\s+[^'"]*?from\s+['"]([^'"]+)['"]"""],
    "go": [r'^\s*(?:import\s+)?(?:\w+\s+)?"([^"]+)"\s*$'],
    "rust": [r"^\s*(?:pub\s+)?mod\s+(\w+)\s*;", r"^\s*(?:pub\s+)?use\s+(crate::[\w:]+)"],
    "java": [r"^\s*import\s+(?:static\s+)?([\w.]+)"],
    "ruby": [r"""require_relative\s+['"]([^'"]+)['"]""", r"""require\s+['"]([^'"]+)['"]"""],
    "php": [r"""(?:require|include)(?:_once)?\s*\(?\s*(?:__DIR__\s*\.\s*)?['"]([^'"]+)['"]""", r"^\s*use\s+([\w\\]+)"],
    "c": [r'^\s*#\s*include\s+"([^"]+)"'],
    "csharp": [],
    "swift": [],
    "shell": [r"""^\s*(?:source|\.)\s+['"]?([^\s'"]+)"""],
}
IMPORT_RES["ts"] = IMPORT_RES["js"]
IMPORT_RES["kotlin"] = IMPORT_RES["java"]
IMPORT_RES["cpp"] = IMPORT_RES["c"]


def resolve_other(lang, path, spec, paths, ctx):
    d = os.path.dirname(path)
    cands = []
    if lang in ("js", "ts"):
        if not spec.startswith("."):
            if spec.startswith("@/") or spec.startswith("~/"):
                spec = "src/" + spec[2:]
                d = ""
            else:
                return []
        base = os.path.normpath(os.path.join(d, spec)).replace(os.sep, "/")
        exts = ["", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte"]
        cands = [base + e for e in exts] + [f"{base}/index{e}" for e in exts[1:]]
    elif lang == "go":
        mod = ctx.get("go_module")
        if mod and spec.startswith(mod):
            sub = spec[len(mod):].strip("/")
            return [p for p in paths if p.endswith(".go") and os.path.dirname(p) == sub and not p.endswith("_test.go")]
        return []
    elif lang == "rust":
        if spec.startswith("crate::"):
            parts = spec[7:].split("::")
            for k in range(len(parts), 0, -1):
                stem = "src/" + "/".join(parts[:k])
                cands += [stem + ".rs", stem + "/mod.rs"]
        else:
            stem = os.path.join(d, spec).replace(os.sep, "/")
            cands = [stem + ".rs", stem + "/mod.rs"]
    elif lang in ("java", "kotlin"):
        tail = "/".join(spec.split(".")).rstrip("/*")
        return [p for p in paths if os.path.splitext(p)[0].endswith(tail)][:1]
    elif lang == "ruby":
        stem = os.path.normpath(os.path.join(d, spec)).replace(os.sep, "/")
        cands = [stem, stem + ".rb", "lib/" + spec + ".rb"]
    elif lang == "php":
        if "\\" in spec:
            tail = spec.replace("\\", "/")
            return [p for p in paths if os.path.splitext(p)[0].endswith(tail)][:1]
        cands = [os.path.normpath(os.path.join(d, spec.lstrip("/"))).replace(os.sep, "/")]
    elif lang in ("c", "cpp"):
        cands = [os.path.normpath(os.path.join(d, spec)).replace(os.sep, "/")]
        cands += [p for p in paths if p.endswith("/" + spec)]
    elif lang == "shell":
        cands = [os.path.normpath(os.path.join(d, spec)).replace(os.sep, "/"), spec]
    pathset = set(paths)
    return [c for c in cands if c in pathset and c != path][:1]


def other_symbols(lang, text):
    res = SYMBOL_RES.get(lang, [])
    lines = text.split("\n")
    symbols, current_class, class_indent = [], None, -1
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "#", "*", "/*")):
            continue
        indent = len(line) - len(line.lstrip())
        if current_class and indent <= class_indent and stripped not in ("}", "};", "end"):
            current_class = None
        for rx, kind in res:
            m = re.match(rx, line)
            if not m:
                continue
            if lang == "go" and kind == "method":
                owner, name = m.group(1), m.group(2)
                symbols.append({"name": f"{owner}.{name}", "kind": "method", "parent": owner, "line": i,
                                "signature": stripped})
                break
            name = m.group(1)
            if name in KEYWORDS:
                continue
            if kind == "class":
                current_class, class_indent = name, indent
                symbols.append({"name": name, "kind": "class", "line": i, "signature": stripped})
            elif kind == "method":
                if not current_class or indent <= class_indent:
                    if lang in ("ruby", "python"):
                        symbols.append({"name": name, "kind": "function", "line": i, "signature": stripped})
                    break
                symbols.append({"name": f"{current_class}.{name}", "kind": "method", "parent": current_class,
                                "line": i, "signature": stripped})
            else:
                if current_class and indent > class_indent:
                    symbols.append({"name": f"{current_class}.{name}", "kind": "method", "parent": current_class,
                                    "line": i, "signature": stripped})
                else:
                    symbols.append({"name": name, "kind": "function", "line": i, "signature": stripped})
            break
    # body = from the symbol's line to the next symbol's line
    starts = sorted(s["line"] for s in symbols)
    raw_refs = []
    for s in symbols:
        if s["kind"] == "class":
            continue
        later = [n for n in starts if n > s["line"]]
        end = later[0] - 1 if later else len(lines)
        body = "\n".join(lines[s["line"] - 1:end])
        raw_refs.append((s["name"], set(re.findall(r"\b([A-Za-z_]\w*)\b", body))))
    return symbols, raw_refs


# ---------------------------------------------------------------- graph

def build(root, include, exclude):
    files, skipped = scan(root, include, exclude)
    warnings = [f"{s['path']}: code file skipped as {s['reason']}; tell the user it will not be covered"
                for s in skipped if LANG.get(os.path.splitext(s["path"])[1].lower()) in CODE_LANGS
                and "secret" in s["reason"]]
    paths = [f["path"] for f in files]
    index = py_module_index(paths)
    ctx = {}
    if "go.mod" in paths:
        with open(safe_repo_file(root, "go.mod"), encoding="utf-8", errors="replace") as f:
            m = re.search(r"^module\s+(\S+)", f.read(), re.M)
        ctx["go_module"] = m.group(1) if m else None

    nodes, edges = [], []
    folders = set()
    for p in paths:
        parts = p.split("/")[:-1]
        for k in range(len(parts) + 1):
            folders.add("/".join(parts[:k]) or ".")
    for d in sorted(folders):
        parent = None if d == "." else ("/".join(d.split("/")[:-1]) or ".")
        nodes.append({"id": f"dir:{d}", "kind": "folder", "name": d if d != "." else "(project root)",
                      "path": d, "parent": f"dir:{parent}" if parent else None})

    per_file = {}
    for f in files:
        p = f["path"]
        nodes.append({"id": f"file:{p}", "kind": "file", "name": os.path.basename(p), "path": p,
                      "parent": f"dir:{os.path.dirname(p) or '.'}", "lang": f["lang"], "test": f["test"],
                      "lines": f.get("lines")})
        if f["binary"] or f["lang"] not in CODE_LANGS or f["bytes"] > MAX_SOURCE_BYTES:
            continue
        with open(os.path.join(root, p), encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        if f["lang"] == "python":
            try:
                imports, symbols, raw_refs = py_symbols(p, text, index)
                heuristic = False
            except SyntaxError as e:
                warnings.append(f"{p}: Python {sys.version_info[0]}.{sys.version_info[1]} could not parse it "
                                f"({e.msg}, line {e.lineno}); symbols found by pattern matching, imports missing")
                imports = []
                symbols, raw_refs = other_symbols("python", text)
                heuristic = True
        else:
            imports = []
            for rx in IMPORT_RES.get(f["lang"], []):
                for spec in re.findall(rx, text, re.M):
                    for target in resolve_other(f["lang"], p, spec, paths, ctx):
                        imports.append((target, []))
            symbols, raw_refs = other_symbols(f["lang"], text)
            heuristic = True
        per_file[p] = {"imports": imports, "symbols": symbols, "refs": raw_refs, "heuristic": heuristic,
                       "lang": f["lang"]}
        for s in symbols:
            parent = f"sym:{p}::{s['parent']}" if s.get("parent") else f"file:{p}"
            nodes.append({"id": f"sym:{p}::{s['name']}", "kind": s["kind"], "name": s["name"].split(".")[-1],
                          "qualname": s["name"], "path": p, "parent": parent, "line": s["line"],
                          "signature": s.get("signature", ""), "doc": s.get("doc", ""), "test": f["test"]})

    seen = set()

    def add_edge(a, b, kind, heuristic):
        key = (a, b, kind)
        if a != b and key not in seen:
            seen.add(key)
            edges.append({"from": a, "to": b, "kind": kind, "heuristic": heuristic})

    for p, info in per_file.items():
        for target, _names in info["imports"]:
            add_edge(f"file:{p}", f"file:{target}", "imports", info["heuristic"])
        # symbol-level edges: references to symbols defined in this file or in imported files
        visible = {}
        for target in dict.fromkeys([p] + [t for t, _ in info["imports"]]):
            for s in per_file.get(target, {}).get("symbols", []):
                short = s["name"].split(".")[-1]
                if s["kind"] in ("class", "function") or target == p:
                    visible.setdefault(short, []).append((target, s))
        # methods of classes in imported files, reachable as obj.method(): linked only when the name is unambiguous
        mvisible = {}
        for target in dict.fromkeys(t for t, _ in info["imports"]):
            for s in per_file.get(target, {}).get("symbols", []):
                short = s["name"].split(".")[-1]
                if s["kind"] == "method" and not short.startswith("__"):
                    mvisible.setdefault(short, []).append((target, s))
        for owner, names in info["refs"]:
            src = f"file:{p}" if owner == "<module>" else f"sym:{p}::{owner}"
            for name in sorted(names):
                if name not in visible and len(mvisible.get(name, [])) == 1:
                    target, ts = mvisible[name][0]
                    add_edge(src, f"sym:{target}::{ts['name']}", "calls", True)
        for s in info["symbols"]:
            if s["kind"] == "class":
                for base in s.get("bases", []):
                    for target, ts in visible.get(base, []):
                        if ts["kind"] == "class":
                            add_edge(f"sym:{p}::{s['name']}", f"sym:{target}::{ts['name']}", "inherits",
                                     info["heuristic"])
        for owner, names in info["refs"]:
            src = f"file:{p}" if owner == "<module>" else f"sym:{p}::{owner}"
            for name in sorted(names):
                for target, ts in visible.get(name, []):
                    if ts["name"] == owner:
                        continue
                    if target == p and ts["kind"] == "method":
                        # same-file method: only link methods of the same class
                        if "." not in owner or owner.split(".")[0] != ts["name"].split(".")[0]:
                            continue
                    kind = "uses" if ts["kind"] == "class" else "calls"
                    add_edge(src, f"sym:{target}::{ts['name']}", kind, info["heuristic"])

    entry = [f["path"] for f in files if os.path.basename(f["path"]) in (
        "__main__.py", "main.py", "app.py", "manage.py", "index.js", "index.ts", "main.go", "main.rs",
        "server.js", "server.ts", "cli.py", "Program.cs", "main.ts", "main.tsx", "App.tsx", "App.jsx")]
    langs = {}
    for f in files:
        langs[f["lang"]] = langs.get(f["lang"], 0) + (f.get("lines") or 0)
    # "root" is never the absolute path: inventory.json sits in the repo and may be committed
    return {"root": ".", "files": files, "skipped": skipped, "nodes": nodes,
            "edges": edges, "entry_points": entry, "languages": langs, "warnings": warnings,
            "manifests": [f["path"] for f in files if f["manifest"]],
            "notes": "Python edges come from ast and are reliable. Edges marked heuristic come from "
                     "regex scanning: review them and fix them in architecture.json."}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("-o", "--out", required=True, help="output file, or - for stdout (large)")
    ap.add_argument("--include", nargs="*", default=[])
    ap.add_argument("--exclude", nargs="*", default=[])
    args = ap.parse_args()
    if not os.path.isdir(args.root):
        sys.exit(f"app folder not found: {args.root}")
    if args.out != "-" and not args.out.lower().endswith(".json"):
        sys.exit(f"-o must be a .json file inside the app (got {args.out})")
    inv = build(args.root, args.include, args.exclude)
    data = json.dumps(inv, indent=1)
    if args.out == "-":
        print(data)
    else:
        try:
            safe_write(args.out, data, base=args.root)
        except UnsafePath as e:
            sys.exit(f"-o: {e}")
        code = [f for f in inv["files"] if f["lang"] in CODE_LANGS]
        print(f"{len(inv['files'])} files ({len(code)} code), "
              f"{sum(1 for n in inv['nodes'] if n['kind'] in ('class', 'function', 'method'))} symbols, "
              f"{len(inv['edges'])} edges, {len(inv['skipped'])} skipped (secret-like, symlink or git-ignored) "
              f"-> {args.out}", file=sys.stderr)
        for w in inv["warnings"]:
            print(f"warn  {w}", file=sys.stderr)


if __name__ == "__main__":
    main()
