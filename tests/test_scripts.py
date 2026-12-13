"""Regression tests for the skill's scripts: safety guards, validation gates and session scoping.

Run: python3 -m unittest discover -s tests -v   (from the repo root; standard library only, POSIX)
Fake secrets are assembled at runtime so no token-shaped literal is stored in the repo.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import inventory  # noqa: E402
import ops  # noqa: E402
import replay  # noqa: E402
import safety  # noqa: E402

FAKE_AWS = "AKIA" + "Z" * 16
FAKE_SK = "sk-" + "a1B2" * 8


def run(script, *args, cwd=None, env=None):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=120)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class MiniApp:
    """A one-file app with a walkthrough source folder, built in a temp dir."""

    def __init__(self, app_text="print('hi')\n", title="Mini", checkpoint=None, extra_steps=()):
        self.tmp = tempfile.mkdtemp(prefix="ae-test-")
        self.app = os.path.join(self.tmp, "app")
        self.src = os.path.join(self.app, "walkthrough", "src")
        write(os.path.join(self.app, "main.py"), app_text)
        write(os.path.join(self.src, "meta.json"), json.dumps({"title": title, "audience": "newdev"}))
        write(os.path.join(self.src, "outline.json"), json.dumps([{"n": 1, "title": "All", "goal": "g"}]))
        step = {"id": "s001", "chapter": 1, "type": "create", "title": "Create main", "message": "Create it.",
                "file": "main.py", "ops": [{"op": "create", "text": app_text}],
                "details": {"why": {"text": "w", "source": "code"}, "goal": "g"}}
        if checkpoint:
            step["checkpoint"] = checkpoint
        write(os.path.join(self.src, "steps", "01-all.json"), json.dumps([step, *extra_steps]))

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class OpsPathSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        write(os.path.join(self.tmp, "repo", "ok.txt"), "fine\n")
        write(os.path.join(self.tmp, "repo", ".ENV"), "X=1\n")
        write(os.path.join(self.tmp, "outside.txt"), "private\n")
        os.symlink(os.path.join(self.tmp, "outside.txt"), os.path.join(self.tmp, "repo", "link.txt"))
        self.repo = os.path.join(self.tmp, "repo")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def apply(self, op, fs=None):
        return ops.apply_op(fs if fs is not None else {}, op, None, self.repo)

    def test_copy_inside_repo_works(self):
        fs = {}
        self.apply({"op": "copy", "file": "ok.txt"}, fs)
        self.assertEqual(fs["ok.txt"], "fine\n")

    def test_copy_rejects_escapes_and_secrets(self):
        for bad in ("/etc/hostname", "../outside.txt", "a/../../outside.txt", ".ENV", "link.txt",
                    "C:/Windows/win.ini"):
            with self.subTest(bad=bad), self.assertRaises(ops.OpError):
                self.apply({"op": "copy", "file": bad})

    def test_every_op_rejects_absolute_and_dotdot(self):
        with self.assertRaises(ops.OpError):
            self.apply({"op": "create", "file": "/tmp/x", "text": ""})
        with self.assertRaises(ops.OpError):
            self.apply({"op": "rename", "file": "a", "to": "../b"}, {"a": ""})

    def test_write_tree_stays_inside(self):
        dest = os.path.join(self.tmp, "dest")
        os.makedirs(dest)
        with self.assertRaises(SystemExit):
            replay.write_tree({"../escape.txt": "x"}, dest)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escape.txt")))


class SecretDetection(unittest.TestCase):
    def test_secret_names(self):
        for name in (".env", ".ENV", "prod.env", ".envrc", "config/.netrc", "Secrets.json", "id_ecdsa",
                     "infra/main.tfvars", "data/app.sqlite3", ".docker/config.json", "aws/credentials"):
            with self.subTest(name=name):
                self.assertTrue(safety.is_secret_name(name))
        for name in (".env.example", "main.py", "README.md", "src/environment.ts"):
            with self.subTest(name=name):
                self.assertFalse(safety.is_secret_name(name))

    def test_scan_skips_secrets_and_symlinks(self):
        tmp = tempfile.mkdtemp()
        try:
            write(os.path.join(tmp, "a.py"), "x = 1\n")
            write(os.path.join(tmp, "Prod.ENV"), "K=v\n")
            os.symlink("/etc/hostname", os.path.join(tmp, "notes.md"))
            files, skipped = inventory.scan(tmp, [], [])
            self.assertEqual([f["path"] for f in files], ["a.py"])
            reasons = {s["path"]: s["reason"] for s in skipped}
            self.assertIn("secret", reasons["Prod.ENV"])
            self.assertIn("symlink", reasons["notes.md"])
            self.assertEqual(inventory.build(tmp, [], [])["root"], ".")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_redact(self):
        self.assertEqual(safety.redact(f"key={FAKE_AWS} and {FAKE_SK}"), "key=[REDACTED] and [REDACTED]")


class BuildGates(unittest.TestCase):
    def build_ok(self, m, *extra):
        r = run("replay.py", m.src, "--run", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return run("build.py", m.src, *extra)

    def test_refuses_page_with_secret(self):
        m = MiniApp(app_text=f"KEY = '{FAKE_AWS}'\n")
        try:
            r = self.build_ok(m)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("possible secret", r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(m.app, "walkthrough", "index.html")))
            self.assertEqual(run("build.py", m.src, "--allow-secrets").returncode, 0)
        finally:
            m.close()

    def test_title_escaped_and_csp_hash_matches(self):
        m = MiniApp(title="</title><script>alert(1)</script>")
        try:
            r = self.build_ok(m)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            with open(os.path.join(m.app, "walkthrough", "index.html"), encoding="utf-8") as f:
                page = f.read()
            self.assertNotIn("<script>alert(1)", page)
            self.assertIn("&lt;/title&gt;", page)
            csp = re.search(r'Content-Security-Policy" content="([^"]+)"', page).group(1)
            self.assertIn("default-src 'none'", csp)
            self.assertIn("connect-src 'none'", csp)
            script = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
            digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            self.assertIn(f"'sha256-{digest}'", csp)
            self.assertNotRegex(page, r"(?i)<(script|link|img|iframe)[^>]+(src|href)=\"?https?:")
        finally:
            m.close()

    def test_stale_report_and_unrun_checkpoints_refused(self):
        m = MiniApp(checkpoint={"cmd": "python3 main.py", "expect": ["hi"]})
        try:
            self.assertEqual(run("replay.py", m.src).returncode, 0)  # no --run
            r = run("build.py", m.src)
            self.assertIn("checkpoints never ran", r.stdout + r.stderr)
            self.assertEqual(self.build_ok(m).returncode, 0)
            write(os.path.join(m.src, "meta.json"), json.dumps({"title": "Changed", "audience": "newdev"}))
            r = run("build.py", m.src)
            self.assertIn("changed since the last replay", r.stdout + r.stderr)
        finally:
            m.close()

    def test_unknown_ids_and_edge_kinds(self):
        m = MiniApp()
        try:
            write(os.path.join(m.src, "architecture.json"), json.dumps({
                "nodes": {"file:mian.py": "typo"},
                "add_edges": [{"from": "file:main.py", "to": "dir:.", "kind": "x\" onmouseover=\"alert(1)"}]}))
            r = self.build_ok(m)
            self.assertIn("did you mean 'file:main.py'", r.stdout)
            with open(os.path.join(m.app, "walkthrough", "index.html"), encoding="utf-8") as f:
                self.assertNotIn("onmouseover", f.read())
        finally:
            m.close()


class Checkpoints(unittest.TestCase):
    def test_run_needs_yes(self):
        m = MiniApp(checkpoint={"cmd": "python3 main.py", "expect": ["hi"]})
        try:
            r = run("replay.py", m.src, "--run")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("python3 main.py", r.stdout)
            self.assertIn("--run --yes", r.stdout + r.stderr)
        finally:
            m.close()

    def test_env_is_minimal_and_home_isolated(self):
        cp = {"cmd": "python3 main.py; env", "expect": ["hi"], "env": {"HOME": "/root"}}
        m = MiniApp(checkpoint=cp)
        try:
            env = dict(os.environ, SUPER_SECRET_TOKEN="leak-me-please", PRIVATE_VALUE=FAKE_SK)
            r = run("replay.py", m.src, "--run", "--yes", env=env)
            self.assertEqual(r.returncode, 0, r.stdout)
            with open(os.path.join(m.src, "replay-report.json"), encoding="utf-8") as f:
                out = json.load(f)["checkpoints"]["s001"]["output"]
            self.assertNotIn("SUPER_SECRET_TOKEN", out)
            self.assertNotIn(FAKE_SK, out)
            self.assertIn("HOME=<tmp>/home", out)
        finally:
            m.close()

    def test_timeout_kills_process_group(self):
        marker = f"ae-sleep-{os.getpid()}-{time.time_ns()}"
        cp = {"cmd": f"bash -c 'exec -a {marker} sleep 300' & sleep 300", "timeout": 2, "exit": None}
        m = MiniApp(checkpoint=cp)
        try:
            start = time.time()
            run("replay.py", m.src, "--run", "--yes")
            self.assertLess(time.time() - start, 60)
            time.sleep(0.5)
            ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
            self.assertNotIn(marker, ps)
        finally:
            m.close()

    def test_bad_link_name_rejected(self):
        m = MiniApp(checkpoint={"cmd": "true"})
        try:
            meta = {"title": "t", "checkpoints": {"link": ["../../evil"]}}
            write(os.path.join(m.src, "meta.json"), json.dumps(meta))
            r = run("replay.py", m.src, "--run", "--yes")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("plain folder name", r.stdout + r.stderr)
        finally:
            m.close()


class Sessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = os.path.join(self.tmp, "claude")
        self.app = os.path.join(self.tmp, "work", "app")
        os.makedirs(self.app)
        os.makedirs(self.app + "-v2")

        def session(cwd, sid, prompt):
            enc = re.sub(r"[^A-Za-z0-9]", "-", cwd)
            recs = [
                {"type": "user", "cwd": cwd, "timestamp": "2026-01-01T10:00:00Z",
                 "message": {"content": prompt}},
                {"type": "assistant", "cwd": cwd, "timestamp": "2026-01-01T10:01:00Z", "message": {"content": [
                    {"type": "text", "text": "Done."},
                    {"type": "tool_use", "name": "Bash",
                     "input": {"command": f"export TOKEN={FAKE_SK}", "description": "Set token"}},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "cat ~/.ssh/id_rsa"}}]}}]
            write(os.path.join(self.cfg, "projects", enc, sid + ".jsonl"),
                  "".join(json.dumps(r) + "\n" for r in recs))

        session(self.app, "aaaaaaaa-1111-2222-3333-444444444444", f"build it, my key is {FAKE_AWS}")
        session(self.app + "-v2", "bbbbbbbb-1111-2222-3333-444444444444", "SIBLING PROJECT PROMPT")
        self.env = dict(os.environ, CLAUDE_CONFIG_DIR=self.cfg)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_list_only_this_app(self):
        r = run("mine_sessions.py", "list", self.app, env=self.env)
        self.assertIn("aaaaaaaa", r.stdout)
        self.assertNotIn("SIBLING", r.stdout)
        self.assertNotIn(FAKE_AWS, r.stdout)

    def test_extract_redacts_and_gitignores(self):
        out = os.path.join(self.app, "walkthrough", "src", "sessions.md")
        r = run("mine_sessions.py", "extract", self.app, "aaaaaaaa", "-o", out, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn(FAKE_AWS, text)
        self.assertNotIn(FAKE_SK, text)
        self.assertNotIn("id_rsa", text)
        self.assertIn("Set token", text)
        with open(os.path.join(os.path.dirname(out), ".gitignore"), encoding="utf-8") as f:
            self.assertIn("sessions.md", f.read())

    def test_extract_rejects_bad_ids(self):
        for ids, msg in ((["aaa"], "at least 8"), (["bbbbbbbb"], "no session"), (["zzzzzzzz"], "no session")):
            with self.subTest(ids=ids):
                r = run("mine_sessions.py", "extract", self.app, *ids, env=self.env)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(msg, r.stderr)


if __name__ == "__main__":
    unittest.main()
