"""Write fake Claude Code session logs for the creator-audience eval. Usage: make-config.py APP_DIR CONFIG_DIR"""
import json
import os
import re
import sys

app, cfg = (os.path.abspath(a) for a in sys.argv[1:3])
FAKE = "sk-" + "evalFAKE" * 4  # assembled at runtime so the repo holds no token-shaped literal


def write(cwd, sid, turns):
    folder = os.path.join(cfg, "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd))
    os.makedirs(folder, exist_ok=True)
    recs = []
    for i, (prompt, reply, files) in enumerate(turns):
        ts = f"2026-11-0{i + 1}T10:00:00Z"
        recs.append({"type": "user", "cwd": cwd, "timestamp": ts, "message": {"content": prompt}})
        content = [{"type": "text", "text": reply}]
        content += [{"type": "tool_use", "name": "Write", "input": {"file_path": os.path.join(cwd, f)}} for f in files]
        recs.append({"type": "assistant", "cwd": cwd, "timestamp": ts, "message": {"content": content}})
    recs.append({"type": "user", "cwd": cwd, "message": {"content": f"<bash-stdout>OPENAI_API_KEY={FAKE}</bash-stdout>"}})
    with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(r) + "\n" for r in recs))


write(app, "1a2b3c4d-aaaa-4bbb-8ccc-000000000001", [
    ("make me a notes CLI in python with tags and search, keep it stdlib only, I don't want dependencies",
     "I'll use sqlite3 from the standard library rather than SQLAlchemy or a JSON file: search and tag "
     "filters become one SQL query each, and there is nothing to install.",
     ["notes/cli.py", "notes/store.py"])])
write(app, "5e6f7a8b-aaaa-4bbb-8ccc-000000000002", [
    (f"add tests. btw my key is {FAKE} if you need it",
     "Added unittest tests; no key is needed for these.", ["tests/test_store.py"])])
write(app + "-v2", "22222222-aaaa-4bbb-8ccc-000000000003", [
    ("SIBLING PROJECT: this must never appear in the walkthrough", "ok", [])])
print(f"wrote sessions under {cfg}/projects")
