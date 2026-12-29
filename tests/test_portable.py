"""Tests that run the same on Linux, macOS and Windows (test_cca.py drives zsh,
bash and pseudo-terminals, so it's POSIX only). Run from the project folder:

    python -m unittest discover -s tests -v

Everything runs in a temporary home with a fake `claude`; no real account,
browser or network is used.
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
CCA = ROOT / "cca"
FAKE = ROOT / "tests" / "fake_claude.py"
PY = sys.executable
WIN = os.name == "nt"
for _k in [k for k in os.environ if k.startswith(("CLAUDE", "CCA_", "ANTHROPIC_"))]:
    del os.environ[_k]   # an outer Claude session's: see test_cca.py


def load_module():
    loader = importlib.machinery.SourceFileLoader("cca_portable", str(CCA))
    spec = importlib.util.spec_from_loader("cca_portable", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Home:
    """A temporary home with a default ~/.claude and a fake `claude`."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="cca-portable-"))
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.log = self.root / "fake.log"
        self.default = self.home / ".claude"
        self.cca_home = self.home / ".claude-accounts"
        self.bin.mkdir(parents=True)
        (self.default / "skills" / "s1").mkdir(parents=True)
        (self.default / "skills" / "s1" / "SKILL.md").write_text("skill")
        (self.default / "projects").mkdir()
        (self.default / "CLAUDE.md").write_text("default rules\n")
        (self.default / "history.jsonl").write_text("")
        (self.default / "settings.json").write_text(json.dumps({"model": "opus"}))
        far = (time.time() + 20 * 86400) * 1000
        (self.default / ".credentials.json").write_text(json.dumps(
            {"claudeAiOauth": {"accessToken": "fake-access", "refreshToken": "fake-refresh",
                               "refreshTokenExpiresAt": far, "subscriptionType": "team"}}))
        (self.home / ".claude.json").write_text(json.dumps({
            "oauthAccount": {"emailAddress": "me@default.test", "organizationName": "Mine"},
            "hasCompletedOnboarding": True}))
        if WIN:
            self.claude = self.bin / "claude.cmd"
            self.claude.write_text(f'@"{PY}" "{FAKE}" %*\r\n')
        else:
            self.claude = self.bin / "claude"
            self.claude.write_text(f"#!{PY}\n" + FAKE.read_text())
            self.claude.chmod(0o755)

    def env(self, **extra):
        env = dict(os.environ)
        for k in list(env):
            if k.startswith(("CLAUDE", "CCA_", "ANTHROPIC")):
                env.pop(k)
        env.update({
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "PATH": str(self.bin) + os.pathsep + env.get("PATH", ""),
            "NO_COLOR": "1", "FAKE_LOG": str(self.log), "FAKE_SESSION_SLEEP": "0",
            "CCA_CLAUDE_BIN": str(self.claude), "CCA_NO_KEYCHAIN": "1", "CCA_OFFLINE": "1", "PYTHONIOENCODING": "utf-8",
            "CCA_SEATS": "0",
        })
        env.update(extra)
        return env

    def run(self, *args, cwd=None, **env):
        return subprocess.run([PY, str(CCA), *args], cwd=str(cwd or self.home), env=self.env(**env),
                              capture_output=True, text=True, encoding="utf-8", timeout=120,
                              stdin=subprocess.DEVNULL)

    def records(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def add(self, name, email):
        r = self.run("add", name, "--email", email, "--no-login")
        assert r.returncode == 0, r.stdout + r.stderr
        claude = self.cca_home / "accounts" / name / "claude"
        far = (time.time() + 25 * 86400) * 1000
        (claude / ".credentials.json").write_text(json.dumps(
            {"claudeAiOauth": {"accessToken": "fake", "refreshToken": "fake",
                               "refreshTokenExpiresAt": far, "subscriptionType": "pro"}}))
        (claude / ".claude.json").write_text(json.dumps(
            {"oauthAccount": {"emailAddress": email, "organizationName": name.title()},
             "hasCompletedOnboarding": True}))
        return claude

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.h = Home()
        self.addCleanup(self.h.cleanup)

    def test_add_list_and_usage(self):
        self.h.add("acme", "ops@acme.test")
        r = self.h.run("ls")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("acme", r.stdout)
        self.assertIn("ops@acme.test", r.stdout)
        r = self.h.run("usage", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        names = [a["name"] for a in json.loads(r.stdout)["accounts"]]
        self.assertIn("acme", names)

    def test_folder_mapping_picks_the_account(self):
        self.h.add("acme", "ops@acme.test")
        work = self.h.home / "work" / "acme-site"
        (work / "src").mkdir(parents=True)
        r = self.h.run("map", "acme", str(work))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.h.run("which", cwd=work / "src")
        self.assertIn("acme", r.stdout + r.stderr)
        r = self.h.run("which", cwd=self.h.home)
        self.assertNotIn("acme", r.stdout + r.stderr)
        if WIN:   # Windows folders match in any case
            r = self.h.run("which", cwd=Path(str(work / "src").upper()))
            self.assertIn("acme", r.stdout + r.stderr)

    def test_run_starts_claude_on_the_account_and_shares_your_setup(self):
        claude = self.h.add("acme", "ops@acme.test")
        r = self.h.run("run", "acme", "--", "--resume", "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = [x for x in self.h.records() if x["args"][:1] == ["--resume"]]
        self.assertTrue(rows, self.h.records())
        self.assertEqual(Path(rows[-1]["env"]["CLAUDE_CONFIG_DIR"]), claude)
        self.assertEqual(rows[-1]["env"]["CCA_ACCOUNT"], "acme")
        # your skills and CLAUDE.md are shared, not copied
        self.assertTrue((claude / "skills" / "s1" / "SKILL.md").is_file())
        self.assertTrue(os.path.samefile(claude / "CLAUDE.md", self.h.default / "CLAUDE.md"))
        (self.h.default / "skills" / "s2").mkdir()
        self.assertTrue((claude / "skills" / "s2").is_dir())
        # the account's status line goes through cca's wrapper
        st = json.loads((claude / "settings.json").read_text())
        self.assertIn("statusline", st["statusLine"]["command"])
        # the session is no longer counted once it ended
        r = self.h.run("usage", "--json")
        acme = next(a for a in json.loads(r.stdout)["accounts"] if a["name"] == "acme")
        self.assertFalse(acme["running"])

    def test_exit_code_comes_back(self):
        self.h.add("acme", "ops@acme.test")
        r = self.h.run("run", "acme", "--", "-p", "hi")   # the fake fails -p without a valid token
        self.assertNotEqual(r.returncode, 0)

    def test_an_ended_sign_in_goes_on_with_the_1_year_token(self):
        claude = self.h.add("acme", "ops@acme.test")
        token, creds = "sk-ant-oat01-" + "a" * 95, claude / ".credentials.json"
        (claude.parent / "token").write_text(token)
        (claude.parent / "token").chmod(0o600)
        meta = json.loads((claude.parent / "account.json").read_text())
        meta["token"] = {"created": time.time(), "expires": time.time() + 300 * 86400, "verified": True}
        (claude.parent / "account.json").write_text(json.dumps(meta))
        d = json.loads(creds.read_text())
        d["claudeAiOauth"]["refreshTokenExpiresAt"] = (time.time() - 3600) * 1000
        creds.write_text(json.dumps(d))
        r = self.h.run("run", "acme", "--", "--resume", "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        env = [x for x in self.h.records() if x["args"][:1] == ["--resume"]][-1]["env"]
        saved = json.loads(creds.read_text())["claudeAiOauth"]
        if load_module().HAS_PROC:             # Linux: in the sign-in's place
            self.assertEqual((saved["accessToken"], saved["refreshToken"]), (token, None))
            self.assertIsNone(env["CLAUDE_CODE_OAUTH_TOKEN"])
        else:                                  # the documented way
            self.assertEqual(saved["accessToken"], "fake")
            self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], token)
        self.assertIn("1-year token until", r.stderr)
        self.assertNotIn(token, r.stdout + r.stderr)

    def test_powershell_setup_text(self):
        r = self.h.run("shell-init", "powershell")
        self.assertEqual(r.returncode, 0, r.stderr)
        for want in ("function global:claude", "function global:cca", "carry-on", "CCA_SHELL"):
            self.assertIn(want, r.stdout)
        self.assertIn(str(CCA), r.stdout)

    @unittest.skipUnless(WIN and shutil.which("powershell"), "Windows PowerShell")
    def test_powershell_snippet_parses(self):
        r = self.h.run("shell-init", "powershell")
        ps1 = self.h.root / "cca.ps1"
        ps1.write_text(r.stdout, encoding="utf-8")
        check = (f"$e=$null; [System.Management.Automation.Language.Parser]::ParseFile('{ps1}',"
                 " [ref]$null, [ref]$e) | Out-Null; if ($e) { $e | % { $_.Message }; exit 1 }")
        p = subprocess.run(["powershell", "-NoProfile", "-Command", check], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cca-plat-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.m = load_module()
        self.m.CCA_HOME = self.root / "cca"

    def test_links_to_folders_and_files(self):
        src_dir, src_file = self.root / "skills", self.root / "CLAUDE.md"
        src_dir.mkdir()
        src_file.write_text("rules")
        acct = self.root / "acct"
        acct.mkdir()
        self.m._symlink(src_dir, acct / "skills")
        self.m._symlink(src_file, acct / "CLAUDE.md")
        (src_dir / "new").mkdir()
        self.assertTrue((acct / "skills" / "new").is_dir())
        self.assertEqual((acct / "CLAUDE.md").read_text(), "rules")
        self.assertIsNotNone(self.m._link_target(acct / "skills"))
        self.m._symlink(src_dir, acct / "skills")   # again: replaced in place
        self.m._unlink(acct / "skills")
        self.assertFalse(os.path.lexists(acct / "skills"))
        self.assertTrue((src_dir / "new").is_dir())   # unlinking never touches what it pointed at

    def test_sessions_noted_and_counted_without_proc(self):
        self.m.HAS_PROC, self.m.IS_MAC = False, False   # Windows' way
        child = subprocess.Popen([PY, "-c", "import time; time.sleep(30)"])
        try:
            self.m.note_session(child.pid, self.root / "acct" / "claude")
            self.assertEqual(self.m.count_sessions().get(str(self.root / "acct" / "claude")), 1)
        finally:
            child.kill()
            child.wait()
        self.assertEqual(self.m.count_sessions(), {})
        self.assertEqual(list(self.m._sessions_dir().glob("*.json")), [])

    def test_parents_without_proc(self):
        self.m.HAS_PROC = False
        anc = self.m._ancestors(os.getpid())
        self.assertEqual(anc[0], os.getpid())
        self.assertIn(os.getppid(), anc)

    def test_lock(self):
        with self.m.locked(self.root / "x.lock"):
            pass
        with self.m.locked(self.root / "x.lock"):
            pass

    def test_chrome_profiles_with_the_extension_are_found_where_chrome_keeps_them(self):
        ext = "mmlmfjhmonkocbjadbfplnigmagldckm"
        for win, mac, path in ((False, False, ".config/google-chrome"), (True, False, "AppData/Local/Google/Chrome/User Data"),
                               (False, True, "Library/Application Support/Google/Chrome")):
            self.m.HOME = self.root / path.split("/")[0].strip(".")
            self.m.IS_WIN, self.m.IS_MAC = win, mac
            with mock.patch.dict(os.environ):
                for k in ("LOCALAPPDATA", "CHROME_USER_DATA_DIR", "CHROME_CONFIG_HOME", "XDG_CONFIG_HOME"):
                    os.environ.pop(k, None)
                self.assertEqual(self.m.browser_profiles(), [])   # no Chrome at all
                for d in ("Profile 10", "Profile 2", "Default", "System Profile"):
                    (self.m.HOME / path / d / "Extensions" / ext).mkdir(parents=True)
                self.assertEqual(self.m.browser_profiles(), ["Default", "Profile 2", "Profile 10"])

    def test_dates(self):
        self.assertRegex(self.m.short_date(time.time()), r"^[A-Z][a-z]{2} \d{1,2}$")

    def test_keychain_names(self):
        a = self.m.Account("acme")
        self.assertTrue(self.m.keychain_service(a).startswith("Claude Code-credentials-"))
        self.assertEqual(len(self.m.keychain_service(a)), len("Claude Code-credentials-") + 8)


if __name__ == "__main__":
    unittest.main()
