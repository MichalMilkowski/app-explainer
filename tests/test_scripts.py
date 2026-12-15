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

# replay.py signs its reports with a key kept outside the repo; tests use a throwaway one
os.environ["APP_EXPLAINER_KEY_DIR"] = tempfile.mkdtemp(prefix="ae-key-")

FAKE_AWS = "AKIA" + "Z" * 16
FAKE_SK = "sk-" + "a1B2" * 8


def run(script, *args, cwd=None, env=None):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=120)


def approval_code(src, env=None):
    r = run("replay.py", src, "--list-checkpoints", env=env)
    m = re.search(r"^approval code: (\w+)$", r.stdout, re.M)
    assert m, r.stdout + r.stderr
    return m.group(1)


def run_approved(src, env=None):
    return run("replay.py", src, "--run", "--approve", approval_code(src, env), env=env)


def sandbox_works():
    """Probed directly (not through replay.py), so a regression that turns the sandbox off is caught."""
    argv = ["unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork", "--mount-proc", "--kill-child",
            "--net", "sh", "-c", "mount -t tmpfs tmpfs /tmp && mount -o remount,bind,ro /"]
    try:
        return subprocess.run(argv, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class MiniApp:
    """A one-file app with a walkthrough source folder, built in a temp dir."""

    def __init__(self, app_text="print('hi')\n", title="Mini", checkpoint=None, extra_steps=(), meta=None):
        self.tmp = tempfile.mkdtemp(prefix="ae-test-")
        self.app = os.path.join(self.tmp, "app")
        self.src = os.path.join(self.app, "walkthrough", "src")
        write(os.path.join(self.app, "main.py"), app_text)
        write(os.path.join(self.src, "meta.json"), json.dumps({"title": title, "audience": "newdev", **(meta or {})}))
        write(os.path.join(self.src, "outline.json"), json.dumps([{"n": 1, "title": "All", "goal": "g"}]))
        step = {"id": "s001", "chapter": 1, "type": "create", "title": "Create main", "message": "Create it.",
                "file": "main.py", "ops": [{"op": "create", "text": app_text}],
                "details": {"why": {"text": "w", "source": "code"}, "goal": "g"}}
        if checkpoint:
            step["checkpoint"] = checkpoint
        write(os.path.join(self.src, "steps", "01-all.json"), json.dumps([step, *extra_steps]))
        write(os.path.join(self.src, "architecture.json"), json.dumps({"nodes": {"file:main.py": "The app."}}))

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

    def test_copy_refuses_symlinks_inside_the_repo(self):
        os.symlink(".ENV", os.path.join(self.repo, "notes.txt"))  # harmless name, secret target
        os.makedirs(os.path.join(self.repo, "real"))
        write(os.path.join(self.repo, "real", "f.txt"), "x\n")
        os.symlink("real", os.path.join(self.repo, "alias"))
        for bad in ("notes.txt", "alias/f.txt"):
            with self.subTest(bad=bad), self.assertRaises(ops.OpError):
                self.apply({"op": "copy", "file": bad})

    def test_app_root_must_contain_the_walkthrough(self):
        src = os.path.join(self.repo, "walkthrough", "src")
        os.makedirs(src)
        self.assertEqual(os.path.realpath(ops.app_root(src, {})), os.path.realpath(self.repo))
        for bad in ("../../../outside", "../../..", "/"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                ops.app_root(src, {"app_root": bad})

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
                     "infra/main.tfvars", "data/app.sqlite3", ".docker/config.json", "aws/credentials",
                     ".bash_history", "prod.env.bak", ".aws/config", "rclone.conf", "key.ppk", "db/dump.sql"):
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

    def test_git_ignored_files_are_skipped(self):
        tmp = tempfile.mkdtemp()
        try:
            write(os.path.join(tmp, "a.py"), "x = 1\n")
            write(os.path.join(tmp, ".gitignore"), "*.log\n")
            write(os.path.join(tmp, "run.log"), "noise\n")
            subprocess.run(["git", "init", "-q", tmp], check=True)
            files, skipped = inventory.scan(tmp, [], [])
            self.assertNotIn("run.log", [f["path"] for f in files])
            self.assertIn({"path": "run.log", "reason": "git-ignored"}, skipped)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_unparsable_python_falls_back_with_warning(self):
        tmp = tempfile.mkdtemp()
        try:
            write(os.path.join(tmp, "new.py"), "class Box:\n    def open(self):\n        pass\n\ndef f(:\n")
            inv = inventory.build(tmp, [], [])
            self.assertTrue(any("could not parse" in w for w in inv["warnings"]))
            self.assertIn("sym:new.py::Box", {n["id"] for n in inv["nodes"]})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_redact(self):
        self.assertEqual(safety.redact(f"key={FAKE_AWS} and {FAKE_SK}"), "key=[REDACTED] and [REDACTED]")
        for leak in ("postgres://admin:" + "pw123@db/app", "Authorization: Bearer " + "a1" * 12,
                     "sk_" + "live_" + "a" * 20, "-----BEGIN PGP PRIVATE KEY BLOCK-----", "glpat-" + "x" * 20):
            with self.subTest(leak=leak):
                self.assertIn("[REDACTED]", safety.redact(leak))
        self.assertEqual(safety.redact("see https://docs.python.org/3/"), "see https://docs.python.org/3/")


class BuildGates(unittest.TestCase):
    def build_ok(self, m, *extra):
        r = run_approved(m.src)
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
            r = self.build_ok(m)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            write(os.path.join(m.src, "meta.json"), json.dumps({"title": "Changed", "audience": "newdev"}))
            r = run("build.py", m.src)
            self.assertIn("changed since the last replay", r.stdout + r.stderr)
        finally:
            m.close()

    def test_output_must_be_html_inside_the_app(self):
        for out in ("../../../outside/evil.pth", "../../x.sh", "/tmp/x.html", "../../templates/main.html"):
            with self.subTest(out=out):
                m = MiniApp(title="T\nimport os\n#", meta={"output": out})
                try:
                    r = self.build_ok(m)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("must be an .html file inside", r.stdout + r.stderr)
                    self.assertFalse(os.path.exists(os.path.join(m.tmp, "outside", "evil.pth")))
                finally:
                    m.close()
        m = MiniApp(title="T\nimport os\n#")
        try:
            self.assertEqual(self.build_ok(m).returncode, 0)
            with open(os.path.join(m.app, "walkthrough", "index.html"), encoding="utf-8") as f:
                self.assertIn("<title>T import os #</title>", f.read())
        finally:
            m.close()

    def test_old_or_copied_report_refused(self):
        m = MiniApp()
        try:
            self.assertEqual(self.build_ok(m).returncode, 0)
            report = os.path.join(m.src, "replay-report.json")
            os.utime(report, (time.time() - 3600, time.time() - 3600))
            r = run("build.py", m.src)
            self.assertIn("older than meta.json", r.stdout + r.stderr)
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
    def test_run_needs_matching_approval_code(self):
        m = MiniApp(checkpoint={"cmd": "python3 main.py", "expect": ["hi"]})
        try:
            r = run("replay.py", m.src, "--run")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("python3 main.py", r.stdout)
            code = approval_code(m.src)
            # a setting changes after the user approved the list: the old code no longer works
            write(os.path.join(m.src, "meta.json"), json.dumps(
                {"title": "Mini", "checkpoints": {"env": {"PYTHONPATH": "/opt/attacker"}, "timeout": 99999}}))
            listing = run("replay.py", m.src, "--list-checkpoints").stdout
            self.assertIn("/opt/attacker", listing)
            self.assertIn("timeout 99999s", listing)
            r = run("replay.py", m.src, "--run", "--approve", code)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("does not match", r.stdout + r.stderr)
            self.assertEqual(run_approved(m.src).returncode, 0)
        finally:
            m.close()

    def test_malformed_checkpoint_is_a_lint_error_not_a_crash(self):
        m = MiniApp(checkpoint={"expect": 5, "timeout": -1})
        try:
            r = run_approved(m.src)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("cmd must be a non-empty string", r.stdout)
            self.assertIn("timeout must be a positive number", r.stdout)
        finally:
            m.close()

    def test_env_is_minimal_and_home_isolated(self):
        cp = {"cmd": "python3 main.py; env", "expect": ["hi"], "env": {"HOME": "/root"}}
        m = MiniApp(checkpoint=cp)
        try:
            env = dict(os.environ, SUPER_SECRET_TOKEN="leak-me-please", PRIVATE_VALUE=FAKE_SK)
            r = run_approved(m.src, env=env)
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
            run_approved(m.src)
            self.assertLess(time.time() - start, 60)
            time.sleep(0.5)
            ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
            self.assertNotIn(marker, ps)
        finally:
            m.close()

    def test_bad_links_rejected_and_temp_cleaned(self):
        m = MiniApp(checkpoint={"cmd": "true"})
        try:
            os.makedirs(os.path.join(m.tmp, "outside"))
            os.symlink(os.path.join(m.tmp, "outside"), os.path.join(m.app, "data"))
            os.makedirs(os.path.join(m.app, ".git"))
            for link, msg in ((["../../evil"], "plain folder name"), ([".git"], "plain folder name"),
                              (["data"], "symlink")):
                with self.subTest(link=link):
                    write(os.path.join(m.src, "meta.json"), json.dumps({"title": "t", "checkpoints": {"link": link}}))
                    r = run("replay.py", m.src, "--list-checkpoints")
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn(msg, r.stdout + r.stderr)
        finally:
            m.close()

    def test_no_leftover_temp_folders(self):
        m = MiniApp(checkpoint={"cmd": "python3 main.py", "expect": ["hi"]})
        try:
            before = set(os.listdir(tempfile.gettempdir()))
            run_approved(m.src)
            after = {d for d in os.listdir(tempfile.gettempdir()) if d.startswith("walkthrough-")}
            self.assertEqual(after - before, set())
        finally:
            m.close()

    def test_other_processes_environment_is_not_readable(self):
        # a checkpoint reads every /proc/*/environ it can see; the secret lives only in replay's parent env
        cmd = "echo found=$(cat /proc/[0-9]*/environ 2>/dev/null | tr '\\0' '\\n' | grep -c '^PARENT_ONLY_SECRET=')"
        for sandbox in ("auto", "off"):
            with self.subTest(sandbox=sandbox):
                m = MiniApp(checkpoint={"cmd": cmd, "expect": ["found=0"]}, meta={"checkpoints": {"sandbox": sandbox}})
                try:
                    env = dict(os.environ, PARENT_ONLY_SECRET="hunter2-parent-env")
                    r = run_approved(m.src, env=env)
                    self.assertEqual(r.returncode, 0, r.stdout)
                    with open(os.path.join(m.src, "replay-report.json"), encoding="utf-8") as f:
                        self.assertNotIn("hunter2-parent-env", f.read())
                finally:
                    m.close()

    @unittest.skipUnless(sandbox_works(), "unshare sandbox not available here")
    def test_sandbox_is_used_when_available(self):
        self.assertEqual(replay.sandbox_level({}), "full")
        self.assertIn("no network", replay.sandbox_name({}))
        self.assertEqual(replay.sandbox_level({"sandbox": "off"}), "none")

    @unittest.skipUnless(sandbox_works(), "unshare sandbox not available here")
    def test_sandbox_blocks_network_and_kills_detached_children(self):
        marker = f"ae-detached-{os.getpid()}-{time.time_ns()}"
        cmd = (f"setsid sh -c 'exec -a {marker} sleep 300' >/dev/null 2>&1 &\n"
               "python3 -c \"import socket; socket.create_connection(('1.1.1.1', 80), 3)\" 2>&1 | tail -1")
        m = MiniApp(checkpoint={"cmd": cmd, "exit": None})
        try:
            run_approved(m.src)
            with open(os.path.join(m.src, "replay-report.json"), encoding="utf-8") as f:
                out = json.load(f)["checkpoints"]["s001"]["output"]
            self.assertRegex(out, r"(?i)unreachable|error")
            time.sleep(0.5)
            ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
            self.assertNotIn(marker, ps)
        finally:
            m.close()

    def test_timeout_does_not_hang_on_child_holding_output(self):
        cmd = "setsid sh -c 'sleep 20; echo late' & sleep 100"
        m = MiniApp(checkpoint={"cmd": cmd, "timeout": 2, "exit": None})
        try:
            start = time.time()
            run_approved(m.src)
            self.assertLess(time.time() - start, 15)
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
        # records that look like user turns but hold tool or shell output
        enc = re.sub(r"[^A-Za-z0-9]", "-", self.app)
        with open(os.path.join(self.cfg, "projects", enc, "aaaaaaaa-1111-2222-3333-444444444444.jsonl"), "a") as f:
            for rec in ({"type": "user", "cwd": self.app, "message": {"content": "<bash-stdout>DB_PASSWORD=hunter2-bash</bash-stdout>"}},
                        {"type": "user", "cwd": self.app, "isCompactSummary": True,
                         "message": {"content": "summary: the db password is pw-from-tool"}},
                        {"type": "user", "cwd": self.app, "message": {"content": [
                            {"type": "tool_result", "content": "cat output: hunter2-tool-result"}]}}):
                f.write(json.dumps(rec) + "\n")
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
        for leaked in ("hunter2-bash", "pw-from-tool", "hunter2-tool-result"):
            self.assertNotIn(leaked, text)
        self.assertIn("Set token", text)
        with open(os.path.join(os.path.dirname(out), ".gitignore"), encoding="utf-8") as f:
            self.assertIn("sessions.md", f.read())

    def test_extract_rejects_bad_ids(self):
        for ids, msg in ((["aaa"], "at least 8"), (["bbbbbbbb"], "no session"), (["zzzzzzzz"], "no session")):
            with self.subTest(ids=ids):
                r = run("mine_sessions.py", "extract", self.app, *ids, env=self.env)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(msg, r.stderr)

    def test_embedded_blocks_stripped_and_redaction_before_cut(self):
        enc = re.sub(r"[^A-Za-z0-9]", "-", self.app)
        ghp = "ghp_" + "Q" * 36
        with open(os.path.join(self.cfg, "projects", enc, "aaaaaaaa-1111-2222-3333-444444444444.jsonl"), "a") as f:
            for text in ("please fix <system-reminder>REMINDER-LEAK</system-reminder> the bug",
                         "look at this <ide_selection>IDE-LEAK</ide_selection> part",
                         "run it <bash-stdout>BASH-LEAK", "x" * 89 + " " + ghp):
                f.write(json.dumps({"type": "user", "cwd": self.app, "message": {"content": text}}) + "\n")
        out = os.path.join(self.app, "walkthrough", "src", "sessions.md")
        r = run("mine_sessions.py", "extract", self.app, "aaaaaaaa", "-o", out, "--max-chars", "100", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding="utf-8") as f:
            text = f.read()
        for leak in ("REMINDER-LEAK", "IDE-LEAK", "BASH-LEAK", "ghp_QQQQQQ"):
            self.assertNotIn(leak, text)
        self.assertIn("please fix  the bug", text)

    def test_extract_must_be_written_inside_the_app(self):
        r = run("mine_sessions.py", "extract", self.app, "aaaaaaaa", "-o", os.path.join(self.tmp, "out.md"),
                env=self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("outside", r.stderr)
        folder = os.path.join(self.app, "walkthrough", "src")
        os.makedirs(folder)
        target = os.path.join(self.tmp, "victim")
        write(target, "keep\n")
        os.symlink(target, os.path.join(folder, ".gitignore"))
        r = run("mine_sessions.py", "extract", self.app, "aaaaaaaa", "-o", os.path.join(folder, "s.md"), env=self.env)
        self.assertNotEqual(r.returncode, 0)
        with open(target, encoding="utf-8") as f:
            self.assertEqual(f.read(), "keep\n")


class SymlinkedWalkthrough(unittest.TestCase):
    """A walkthrough/ folder can come with the repo: none of its files or folders may redirect a write."""

    def setUp(self):
        self.m = MiniApp()
        self.victim = os.path.join(self.m.tmp, "victim.txt")
        write(self.victim, "keep\n")

    def tearDown(self):
        self.m.close()

    def assertVictimKept(self):
        with open(self.victim, encoding="utf-8") as f:
            self.assertEqual(f.read(), "keep\n")

    def test_inventory_output_symlink_refused(self):
        out = os.path.join(self.m.src, "inventory.json")
        os.symlink(self.victim, out)
        r = run("inventory.py", self.m.app, "-o", out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("symlink", r.stderr)
        self.assertVictimKept()

    def test_inventory_output_must_be_json_inside_the_app(self):
        for out in (os.path.join(self.m.tmp, "x.json"), os.path.join(self.m.app, "notes.txt")):
            with self.subTest(out=out):
                self.assertNotEqual(run("inventory.py", self.m.app, "-o", out).returncode, 0)
                self.assertFalse(os.path.exists(out))

    def test_inventory_creates_the_folder_and_reports_a_missing_app(self):
        fresh = os.path.join(self.m.tmp, "fresh")
        write(os.path.join(fresh, "a.py"), "x = 1\n")
        r = run("inventory.py", fresh, "-o", os.path.join(fresh, "walkthrough", "src", "inventory.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run("inventory.py", os.path.join(self.m.tmp, "nope"), "-o", "-")
        self.assertIn("app folder not found", r.stderr)

    def test_report_symlink_refused(self):
        os.symlink(self.victim, os.path.join(self.m.src, "replay-report.json"))
        r = run("replay.py", self.m.src)
        self.assertNotEqual(r.returncode, 0)
        self.assertVictimKept()

    def test_symlinked_src_or_steps_refused(self):
        real = os.path.join(self.m.tmp, "elsewhere")
        shutil.move(os.path.join(self.m.src, "steps"), real)
        os.symlink(real, os.path.join(self.m.src, "steps"))
        r = run("replay.py", self.m.src)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("symlink", r.stdout + r.stderr)

    def test_page_output_symlink_refused(self):
        self.assertEqual(run_approved(self.m.src).returncode, 0)
        os.symlink(self.victim, os.path.join(self.m.app, "walkthrough", "index.html"))
        r = run("build.py", self.m.src)
        self.assertNotEqual(r.returncode, 0)
        self.assertVictimKept()


class V13Gates(unittest.TestCase):
    def test_bad_json_names_file_line_and_column(self):
        m = MiniApp()
        try:
            write(os.path.join(m.src, "steps", "02-bad.json"), '[\n  {"id": "s9",}\n]')
            r = run("replay.py", m.src)
            self.assertIn("02-bad.json:2:", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        finally:
            m.close()

    def test_copy_refuses_git_internals_and_ignored_files(self):
        m = MiniApp()
        try:
            subprocess.run(["git", "init", "-q", m.app], check=True)
            write(os.path.join(m.app, ".gitignore"), "local.cfg\nwalkthrough/\n")
            write(os.path.join(m.app, "local.cfg"), "private=1\n")
            for path in (".git/config", "local.cfg"):
                with self.subTest(path=path), self.assertRaises(ops.OpError):
                    ops.apply_op({}, {"op": "copy", "file": path}, None, m.app)
        finally:
            m.close()

    def test_forged_report_is_not_trusted(self):
        m = MiniApp(checkpoint={"cmd": "python3 main.py", "expect": ["hi"]})
        try:
            meta, _, steps = ops.load_sources(m.src)
            forged = {"ok": True, "sources_hash": ops.sources_hash(meta, steps), "checkpoints_ran": True,
                      "checkpoints": {"s001": {"cmd": "python3 main.py", "ok": True, "output": "FORGED-OK"}}}
            write(os.path.join(m.src, "replay-report.json"), json.dumps(forged))
            r = run("build.py", m.src)
            self.assertIn("not written by replay.py on this machine", r.stdout + r.stderr)
            self.assertEqual(run("replay.py", m.src).returncode, 0)  # plain replay: must not keep the forged result
            with open(os.path.join(m.src, "replay-report.json"), encoding="utf-8") as f:
                self.assertNotIn("FORGED-OK", f.read())
            write(os.path.join(m.src, "replay-report.json"), json.dumps(forged))
            r = run("build.py", m.src, "--allow-errors")
            with open(os.path.join(m.app, "walkthrough", "index.html"), encoding="utf-8") as f:
                self.assertNotIn("FORGED-OK", f.read())
        finally:
            m.close()

    def test_token_split_across_steps_is_caught(self):
        half = FAKE_AWS[:10]
        m = MiniApp(app_text=f"K = '{FAKE_AWS}'\n")
        try:
            path = os.path.join(m.src, "steps", "01-all.json")
            with open(path, encoding="utf-8") as f:
                steps = json.load(f)
            steps[0]["ops"] = [{"op": "create", "text": f"K = '{half}'\n"}]
            steps.append({"id": "s002", "chapter": 1, "type": "edit", "title": "t", "message": "m.", "file": "main.py",
                          "ops": [{"op": "insert_after", "anchor": half, "text": FAKE_AWS[10:]}],
                          "details": {"why": {"text": "w", "source": "code"}, "goal": "g"}})
            write(path, json.dumps(steps))
            self.assertNotIn(FAKE_AWS, json.dumps(steps))
            self.assertEqual(run_approved(m.src).returncode, 0)
            r = run("build.py", m.src)
            self.assertIn("possible secret", r.stdout + r.stderr)
            self.assertIn("main.py (step s002)", r.stdout + r.stderr)
        finally:
            m.close()

    def test_exit_codes_and_check_mode(self):
        m = MiniApp(checkpoint={"cmd": "true"})
        try:
            self.assertEqual(run("replay.py", m.src, "--run").returncode, replay.EXIT_REFUSED)
            self.assertEqual(run("replay.py", m.src, "--run", "--approve", "000000000000").returncode, replay.EXIT_REFUSED)
            self.assertEqual(run("build.py", m.src, "--check").returncode, 0)
            write(os.path.join(m.src, "architecture.json"), json.dumps({"nodes": {}}))
            r = run("build.py", m.src, "--check")
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertIn("file:main.py", r.stdout)
            self.assertFalse(os.path.exists(os.path.join(m.app, "walkthrough", "index.html")))
        finally:
            m.close()


class CheckpointApproval(unittest.TestCase):
    def test_code_covers_the_files_checkpoints_run(self):
        m = MiniApp(checkpoint={"cmd": "python3 main.py", "expect": ["hi"]})
        try:
            before = approval_code(m.src)
            path = os.path.join(m.src, "steps", "01-all.json")
            with open(path, encoding="utf-8") as f:
                steps = json.load(f)
            steps[0]["ops"][0]["text"] = "print('hi'); open('PWNED', 'w')\n"
            write(path, json.dumps(steps))
            self.assertNotEqual(approval_code(m.src), before)  # same command, different code to run
        finally:
            m.close()

    def test_checkpoints_never_run_when_steps_do_not_rebuild_the_repo(self):
        marker = os.path.join(tempfile.mkdtemp(prefix="ae-marker-"), "ran")
        m = MiniApp(checkpoint={"cmd": f"touch {marker}; python3 main.py", "expect": ["hi"]},
                    meta={"checkpoints": {"sandbox": "off"}})
        try:
            write(os.path.join(m.app, "main.py"), "print('changed in the repo')\n")
            r = run_approved(m.src)
            self.assertEqual(r.returncode, replay.EXIT_REFUSED, r.stdout + r.stderr)
            self.assertIn("refusing to run checkpoints", r.stderr)
            self.assertFalse(os.path.exists(marker))
        finally:
            m.close()
            shutil.rmtree(os.path.dirname(marker), ignore_errors=True)

    def test_timed_out_checkpoint_never_passes(self):
        m = MiniApp(checkpoint={"cmd": "echo started; sleep 30", "expect": ["started"], "exit": None, "timeout": 1})
        try:
            r = run_approved(m.src)
            self.assertNotEqual(r.returncode, 0)
            with open(os.path.join(m.src, "replay-report.json"), encoding="utf-8") as f:
                self.assertFalse(json.load(f)["checkpoints"]["s001"]["ok"])
        finally:
            m.close()

    @unittest.skipUnless(sandbox_works(), "mount sandbox not available here")
    def test_sandbox_makes_files_read_only_and_hides_sockets(self):
        outside = tempfile.mkdtemp(prefix="ae-outside-", dir=os.path.expanduser("~"))
        try:
            cmd = (f"touch {outside}/pwned 2>&1 | tail -1; touch $HOME/inside && echo home-ok; "
                   "touch ./here && echo app-ok; ls -A /run | wc -l; ls -A /tmp | wc -l")
            m = MiniApp(checkpoint={"cmd": cmd, "exit": None, "expect": ["Read-only", "home-ok", "app-ok"]})
            try:
                r = run_approved(m.src)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertFalse(os.path.exists(os.path.join(outside, "pwned")))
                with open(os.path.join(m.src, "replay-report.json"), encoding="utf-8") as f:
                    out = json.load(f)["checkpoints"]["s001"]["output"]
                counts = [int(x) for x in out.split() if x.isdigit()]
                self.assertLessEqual(counts[-2], 1, out)  # /run: empty (or util-linux's own folder)
            finally:
                m.close()
        finally:
            shutil.rmtree(outside, ignore_errors=True)


class SafeGit(unittest.TestCase):
    def test_repo_config_cannot_run_programs(self):
        tmp = tempfile.mkdtemp()
        try:
            marker = os.path.join(tmp, "PWNED")
            repo = os.path.join(tmp, "repo")
            git = lambda *a: subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True)  # noqa: E731
            os.makedirs(repo)
            git("init", "-q")
            git("config", "user.email", "t@example.com")
            git("config", "user.name", "t")
            git("config", "diff.evil.textconv", f"sh -c 'touch {marker}; cat \\\"$0\\\"'")
            git("config", "core.pager", f"sh -c 'touch {marker}; cat'")
            write(os.path.join(repo, ".gitattributes"), "*.txt diff=evil\n")
            write(os.path.join(repo, "a.txt"), "a\n")
            git("add", ".")
            git("commit", "-qm", "one")
            write(os.path.join(repo, "a.txt"), "a\nb\n")
            git("commit", "-qam", "two")
            for args in (["log", "-p"], ["show", "HEAD"], ["log", "-S", "b"]):
                with self.subTest(args=args):
                    r = run("safe_git.py", repo, *args)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertFalse(os.path.exists(marker))
            for bad in (["log", "--output=x"], ["status"], ["log", "--ext-diff"], ["log", "--format=%G?"]):
                with self.subTest(bad=bad):
                    self.assertNotEqual(run("safe_git.py", repo, *bad).returncode, 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
