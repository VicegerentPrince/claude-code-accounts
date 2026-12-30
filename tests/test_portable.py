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
import re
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


class ChromeTests(unittest.TestCase):
    """cca's chrome.py, which Claude Code starts with each session, against a stand-in for Microsoft's server."""
    APART = not WIN   # Claude's tabs get a window of their own

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cca-chrome-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.cca = load_module()
        self.mod, self.bin, self.box = self.root / "cca" / "mod", self.root / "bin", self.root / "chrome.tabs"
        self.mod.mkdir(parents=True)
        self.bin.mkdir()
        for name, text in self.cca.CHROME_FILES.items():
            (self.mod / name).write_text(text, encoding="utf-8")
            (self.mod / name).chmod(0o755)
        self.box.write_text(json.dumps({"key": "K" * 43, "tabs": []}))
        if not WIN:   # its real programs are called through these
            (self.bin / "node").write_text(f'#!/bin/sh\nexec "{PY}" "$@"\n')
            (self.bin / "chrome").write_text(f'#!/bin/sh\necho "$@" >> "{self.root}/chrome.args"\nenv >> "{self.root}/chrome.env"\n')
            for p in self.bin.iterdir():
                p.chmod(0o755)
        self.conf("work")

    def conf(self, *names, key="K" * 43):
        profile = {"folder": "Default", "address": "extension://chrome/Default", "key": key, "data": str(self.root)}
        if self.APART:
            profile["chrome"] = str(self.bin / "chrome")
        (self.root / "cca" / "chrome.json").write_text(json.dumps({
            "server": str(ROOT / "tests" / "fake_browser_server.py"), "node": PY, "profiles": {n: profile for n in names}}))

    def session(self, sid="one", **env):
        """Claude Code's side of it: a session that starts chrome.py and asks it things."""
        test = self

        class Session:
            def __init__(self):
                clean = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "HOME")}
                (test.root / "tmp").mkdir(exist_ok=True)
                clean.update({k: str(test.root / "tmp") for k in ("TEMP", "TMP", "TMPDIR")})
                clean.update(PATH=str(test.bin) + ("" if WIN else ":/usr/bin:/bin"), FAKE_CHROME=str(test.box),
                             CLAUDE_CODE_SESSION_ID=sid, CLAUDE_PROJECT_DIR=str(test.root / "shop"),
                             CLAUDE_CODE_OAUTH_TOKEN="secret", ANTHROPIC_API_KEY="secret", **env)
                self.p = subprocess.Popen([PY, "-I", str(test.mod / "chrome.py"), str(test.root / "cca" / "chrome.json")],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=test.root, env=clean)
                self.n = 0
                test.addCleanup(self.end)

            def send(self, method, params=None, n=None):
                self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "method": method, "params": params or {},
                                                **({"id": n} if n else {})}) + "\n").encode())
                self.p.stdin.flush()

            def ask(self, method, params=None):
                self.n += 1
                self.send(method, params, self.n)
                got = json.loads(self.p.stdout.readline())
                test.assertEqual(got["id"], self.n)
                return got.get("result", got)

            def do(self, tool, **args):
                r = self.ask("tools/call", {"name": tool, "arguments": args})
                self.bad = bool(r.get("isError"))
                return "\n".join(c["text"] for c in r["content"])

            def where(self):
                return self.do("browser_evaluate", function="location.href")

            def end(self):
                self.p.stdin.close()
                self.p.wait(10)
                self.p.stdout.close()

        return Session()

    def log(self, what):
        path = Path(str(self.box) + ".log")
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [r for r in rows if r["what"] == what]

    def tabs(self, change=None):
        it = json.loads(self.box.read_text())
        if change:
            change(it)
            self.box.write_text(json.dumps(it))
        return [t["url"] for t in it["tabs"]]

    def steps(self, name):
        return [s for s in self.log("step") if s["name"] == name]

    def test_it_starts_by_itself_and_microsofts_only_when_needed(self):
        s = self.session()
        told = s.ask("initialize", {"protocolVersion": "2025-11-25"})
        self.assertEqual(told["protocolVersion"], "2025-11-25")
        self.assertIn("mcp__plugin_cca_chrome__browser_navigate", told["instructions"])
        self.assertNotIn("chrome_profile", told["instructions"])
        self.assertEqual(self.log("start"), [])
        names = [t["name"] for t in s.ask("tools/list")["tools"]]
        self.assertIn("browser_navigate", names)
        self.assertNotIn("browser_close", names)
        self.assertEqual(len(self.log("start")), 1)    # asked once, for all sessions
        self.assertEqual([t["name"] for t in self.session("two").ask("tools/list")["tools"]], names)
        self.assertEqual((len(self.log("start")), self.log("connect")), (1, []))
        self.assertEqual(s.ask("server/discover")["error"]["code"], -32601)

    def test_a_page_opens_and_its_text_comes_along(self):
        s = self.session()
        said = s.do("browser_navigate", url="http://a")
        self.assertEqual(said, '### Page\n- Page URL: http://a\n### Snapshot r1\n```yaml\n- heading "http://a"\n```')
        self.assertEqual(self.tabs(), ["http://a"])
        said = s.do("browser_click", target="more")    # after a step what changed is enough
        self.assertNotIn("heading", said)
        self.assertIn("### Snapshot changes since r1\n```diff\n+ - text: clicked\n```", said)
        self.assertIn("### Events\n- Downloading file a.pdf", said)
        self.assertNotIn(str(self.root), said)          # no file to open: that would need a yes from the person
        self.assertIn("(/home/me/a.yml)", s.do("browser_snapshot", filename="/home/me/a.yml"))   # but the one it asked for

    def test_a_long_page_does_not_fill_the_conversation(self):
        s = self.session()
        said = s.do("browser_navigate", url="http://long")
        self.assertRegex(said, r"\n- It has \d\d,\d{3} letters: browser_snapshot shows them, browser_find ")
        self.assertLess(len(said), 400)
        said = s.do("browser_snapshot")
        self.assertRegex(said, r"(?s)^### Snapshot r2\n```yaml\n- heading .*\n```\n\nThat's the beginning, .*browser_find.*target.*depth")
        self.assertTrue(9000 < len(said) < 11000, len(said))

    def test_claude_hears_that_a_page_is_still_loading(self):
        s = self.session()
        self.assertTrue(s.do("browser_navigate", url="http://slow").endswith("### Events\nThe page was still loading."))
        self.assertNotIn("loading", s.do("browser_navigate", url="http://a"))

    @unittest.skipIf(WIN, "asking whether a program runs would stop it there")
    def test_what_a_killed_session_kept_is_cleared_by_the_next(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")
        other = self.session("two")
        other.do("browser_navigate", url="http://b")
        s.p.kill()
        s.p.wait(5)
        kept = sorted(os.listdir(self.root / "tmp"))
        self.assertEqual(len(kept), 2)
        (self.root / "tmp" / "cca-chrome-of-mine").mkdir()   # (a name somebody else might give a folder)
        self.session("three").do("browser_navigate", url="http://c")
        self.assertEqual([k for k in kept if str(s.p.pid) in k and (self.root / "tmp" / k).exists()], [])
        self.assertEqual(len(os.listdir(self.root / "tmp")), 3)   # the other session's, its own and that one

    @unittest.skipUnless(shutil.which("node"), "needs Node.js, as Microsoft's server does")
    def test_how_long_a_step_waits(self):
        r = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "chrome_page_test.js"), str(self.mod / "chrome-page.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, re.findall("not ok.*", r.stdout), r.stderr), (0, [], ""))
        self.assertGreater(r.stdout.count("ok "), 9)

    def test_nothing_of_the_session_gets_to_chrome(self):
        self.session().do("browser_navigate", url="http://a")
        start = self.log("start")[0]
        self.assertEqual([k for k in start["env"] if k.startswith(("CLAUDE", "ANTHROPIC"))], [])
        self.assertNotIn("K" * 43, json.dumps(start["args"]))   # any program can read another's command line
        if self.APART:
            env = (self.root / "chrome.env").read_text()
            self.assertNotRegex(env, "secret|" + "K" * 43 + "|CCA_|PLAYWRIGHT")

    def test_after_a_break_it_goes_on_in_the_same_tab(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")
        s.do("browser_tabs", action="new", url="http://b")
        for how in ("its server is killed", "browser_tabs", "browser_snapshot"):   # (or the connection goes in one of these)
            with self.subTest(how):
                if how.startswith("browser_"):
                    self.tabs(lambda it: it.update({"break": how}))
                else:
                    os.kill(self.log("start")[-1]["pid"], 9 if not WIN else 15)
                    time.sleep(.3)
                self.assertIn("http://b", s.do("browser_snapshot"))
                self.assertFalse(s.bad)
                self.assertNotIn("break", json.loads(self.box.read_text()))
        self.assertEqual(self.tabs(), ["http://a", "http://b"])

    def cut(self):
        """Microsoft's server is gone, and the connection with it."""
        os.kill(self.log("start")[-1]["pid"], 9 if not WIN else 15)
        time.sleep(.3)

    def test_tabs_with_the_same_address_are_told_apart(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")            # tab1
        for _ in range(3):
            s.do("browser_tabs", action="new", url="http://a")
        s.do("browser_tabs", action="select", index=2)
        self.cut()
        s.do("browser_click", target="buy")
        self.assertEqual((s.bad, self.steps("browser_click")[-1]["tab"]), (False, "tab3"))
        self.tabs(lambda it: it["tabs"].pop(1))             # the person closes the second
        self.assertRegex(s.do("browser_tabs", action="close", index=1),
                         r"^Not done: the tabs changed meanwhile\. Now:\n- 0: http://a\n- 1: \(current\) http://a\n- 2: http://a$")
        self.tabs(lambda it: it["tabs"].pop(0))             # the first one too, and the connection goes
        self.cut()
        self.assertRegex(s.do("browser_tabs", action="close", index=1), r"tabs changed.*\n- 0: \(current\) http://a\n- 1: http://a$")
        s.do("browser_click", target="buy")
        self.assertEqual(self.steps("browser_click")[-1]["tab"], "tab3")
        s.do("browser_tabs", action="new", url="http://a")
        s.do("browser_tabs", action="select", index=0)
        self.tabs(lambda it: it["tabs"].pop(0))             # and now its own
        self.assertIn("is out of your reach", s.do("browser_click", target="buy"))
        s.do("browser_tabs", action="select", index=1)
        s.end()
        s = self.session()                                  # and in the conversation when it's continued
        self.assertIn("- 1: (current) http://a", s.do("browser_click", target="buy"))
        self.assertEqual((s.bad, len(self.tabs()), len(self.steps("browser_click"))), (True, 2, 2))

    def test_a_connection_made_anew_just_before_a_step(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")
        s.do("browser_tabs", action="new", url="http://b")
        self.tabs(lambda it: it.update(slips="browser_click"))
        self.assertIn("so it was done in your first tab", s.do("browser_click", target="buy"))
        self.assertNotIn("first tab", s.do("browser_click", target="buy"))
        self.assertEqual([c["tab"] for c in self.steps("browser_click")], ["tab1", "tab2"])
        self.tabs(lambda it: it.update(slips="browser_tabs"))
        s.do("browser_tabs", action="select", index=0)
        self.assertIn("http://a", s.where())

    def test_an_old_ref_never_hits_another_element(self):
        s = self.session()
        self.assertIn('"Save" [ref=e2]\n- button "Mail" [ref=f1e3]', s.do("browser_navigate", url="http://refs"))
        s.do("browser_click", target="f1e3")
        self.assertFalse(s.bad)
        self.cut()
        self.assertRegex(s.do("browser_click", target="f1e3"), "^Not done: the connection to Chrome was made anew since you saw f1e3")
        file = self.root / "page.yml"
        for text in (s.do("browser_navigate", url="http://refs"), s.do("browser_snapshot", filename=str(file)) and file.read_text()):
            self.assertIn('"Save" [ref=c2e2]\n- button "Mail" [ref=c2f1e3]', text)
        s.do("browser_click", target="c2f1e3", element="e2", fields=[{"target": "c2e2", "value": "e2"}])
        self.assertEqual((s.bad, self.steps("browser_click")[-1]["args"]),
                         (False, {"target": "f1e3", "element": "e2", "fields": [{"target": "e2", "value": "e2"}]}))
        s.do("browser_click", code="page.locator('aria-ref=c2e2')", target="#e2")
        self.assertEqual(self.steps("browser_click")[-1]["args"], {"code": "page.locator('aria-ref=e2')", "target": "#e2"})
        self.assertIn("since you saw e2,", s.do("browser_click", code="page.locator('aria-ref=e2')"))
        self.assertIn("since you saw e2,", s.do("browser_click", fields=[{"target": "e2"}]))
        self.assertIn("Ref c2e9 not found", s.do("browser_click", target="c2e9"))
        self.assertIn("Order Ref e77", s.do("browser_navigate", url="http://refs/Order Ref e77"))   # (what a page says stays)
        self.tabs(lambda it: it.update(slips="browser_tabs"))   # its server connects anew by itself
        self.assertIn("since you saw c2e2,", s.do("browser_click", target="c2e2"))
        s.end()
        s = self.session()                                  # and when the conversation is continued
        s.do("browser_snapshot")
        self.assertIn("since you saw c3e2,", s.do("browser_click", target="c3e2"))
        self.assertEqual(len(self.steps("browser_click")), 4)

    def test_an_answer_without_the_numbers_changes_nothing(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")
        s.do("browser_tabs", action="new", url="http://refs")
        for mute in (1, 0):
            self.tabs(lambda it: it.update(mute=mute))
            self.assertNotIn("first tab", s.do("browser_click", target="f1e3"))
            self.assertEqual((s.bad, self.steps("browser_click")[-1]["tab"]), (False, "tab2"))

    def test_another_version_that_does_not_number_the_tabs(self):
        s = self.session(FAKE_UNNUMBERED="1")
        s.do("browser_navigate", url="http://a")
        s.do("browser_tabs", action="new", url="http://b")
        self.cut()
        self.assertIn("http://b", s.where())
        self.tabs(lambda it: it["tabs"][1].update(url="http://b/2"))   # (it went on by itself)
        self.assertIn("http://b/2", s.where())
        self.tabs(lambda it: it["tabs"].pop())
        self.assertRegex(s.do("browser_click", target="buy"), r"(?s)^Not done: .*http://b/2.*- 0: \(current\) http://a")
        s.do("browser_tabs", action="new", url="http://a")
        self.cut()
        self.assertRegex(s.do("browser_click", target="buy"), "^Not done: more than one tab has the address")
        s.do("browser_tabs", action="select", index=1)
        s.do("browser_click", target="buy")
        self.assertEqual((s.bad, [c["tab"] for c in self.steps("browser_click")]), (False, ["tab3"]))

    def test_what_acts_on_a_page_is_never_done_twice(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")
        said = s.do("browser_click", target="die")
        self.assertTrue(s.bad)
        self.assertIn("may or may not have happened", said)
        self.assertEqual(json.loads(self.box.read_text())["clicks"], ["http://a"])
        self.tabs(lambda it: it.update({"break": "browser_click"}))
        self.assertIn("may or may not have happened", s.do("browser_click", target="buy"))
        self.assertEqual(json.loads(self.box.read_text())["clicks"], ["http://a"] * 2)
        s.do("browser_click", target="again")          # (and the next one works)
        self.assertEqual(json.loads(self.box.read_text())["clicks"], ["http://a"] * 3)

    def test_a_tab_the_person_closed_is_said_and_nothing_is_done_in_another(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")
        s.do("browser_tabs", action="new", url="http://b")
        self.tabs(lambda it: it["tabs"].pop())
        said = s.do("browser_click", target="buy")
        self.assertTrue(s.bad)
        self.assertRegex(said, r"(?s)^Not done: .*http://b.*Your tabs now:\n- 0: \(current\) http://a")
        self.assertNotIn("clicks", json.loads(self.box.read_text()))
        self.tabs(lambda it: it["tabs"].clear())       # all of them, and its window with them
        self.assertIn("You have no other tab", s.do("browser_click", target="buy"))
        self.assertIn("http://c", s.do("browser_navigate", url="http://c"))
        self.assertEqual(self.tabs(), ["http://c"])

    def test_a_continued_conversation_finds_its_tabs_and_another_has_its_own(self):
        s = self.session()
        for url in ("http://a", "http://b", "http://c"):
            s.do("browser_tabs", action="new", url=url) if url != "http://a" else s.do("browser_navigate", url=url)
        s.end()
        self.tabs(lambda it: it["tabs"][1].update(asleep=True))
        s = self.session()
        said = s.do("browser_navigate", url="http://d")
        self.assertTrue(s.bad)
        self.assertRegex(said, r"(?s)^Not done yet\..*- 0: http://a\n- 1: \(current\) http://c\n.*sleep.*: http://b$")
        self.assertEqual(self.tabs(), ["http://a", "http://b", "http://c"])
        self.assertIn("http://c", s.where())           # (the one it was in)
        two = self.session("two")
        two.do("browser_navigate", url="http://d")
        self.assertFalse(two.bad)
        self.assertEqual({t["group"] for t in json.loads(self.box.read_text())["tabs"]}, {"Claude shop", "Claude shop 2"})

    def test_its_first_tab_gets_a_window_of_its_own(self):
        def windows(*want):    # for each time Chrome was started: did a window come with it?
            if self.APART:
                rows = (self.root / "chrome.args").read_text().splitlines()
                self.assertEqual(["--new-window" in row for row in rows][-len(want):], list(want))
                return len(rows)
        s = self.session()
        s.do("browser_navigate", url="http://a")
        windows(True)
        self.cut()
        s.where()                                      # back in the same tab: no window for that
        windows(True, False)
        s.do("browser_tabs", action="close")           # Claude closes its last one, or the page does
        s.do("browser_navigate", url="http://b")
        before = windows(True, False, True)
        s.do("browser_handle_dialog", accept=True)
        self.assertEqual(self.tabs(), [])
        for what in ({"action": "list"}, {"action": "close"}):
            self.assertIn("no tab open", s.do("browser_tabs", **what))
        self.assertIn("no tab open", s.do("browser_snapshot"))
        self.assertEqual((s.bad, self.tabs(), windows(True)), (True, [], before))   # (no window for that)
        s.do("browser_tabs", action="new", url="http://c")
        self.assertEqual(self.tabs(), ["http://c"])    # (and no empty one beside it)
        after = windows(True, False, True, True)
        s.do("browser_click", target="buy")
        self.assertEqual((s.bad, windows(True)), (False, after))
        self.assertIn("The tab was gone after this step", s.do("browser_click", target="close"))
        self.assertIn('heading "http://d"', s.do("browser_navigate", url="http://d"))   # (it knows: no second word on it)
        self.assertEqual(self.tabs(), ["http://d"])
        windows(True)
        s.do("browser_click", target="close")
        self.assertIn("is out of your reach", s.do("browser_snapshot"))
        self.assertTrue(s.bad)

    def test_a_step_that_never_ends_and_one_the_person_stops(self):
        s = self.session(CCA_CHROME_LIMIT="1")
        s.do("browser_navigate", url="http://a")
        self.assertIn("No answer after 1 s", s.do("browser_evaluate", function="hang"))
        self.assertIn("http://a", s.where())
        s = self.session("two", CCA_CHROME_LIMIT="30")
        s.do("browser_navigate", url="http://b")
        s.send("tools/call", {"name": "browser_evaluate", "arguments": {"function": "hang"}}, 77)
        time.sleep(.5)
        s.send("notifications/cancelled", {"requestId": 77})
        t = time.time()
        self.assertIn("http://b", s.where())           # (the stopped one gets no answer)
        self.assertLess(time.time() - t, 5)
        self.assertEqual(len(self.log("stop")), 2)

    def hang(self, url):
        def change(it):
            for t in it["tabs"]:
                t["hangs"] = t["url"] == url
        self.tabs(change)

    def test_a_page_that_hangs_takes_only_its_own_tab(self):
        s = self.session(CCA_CHROME_LIMIT="1")
        s.do("browser_navigate", url="http://a")
        s.do("browser_tabs", action="new", url="http://b")
        self.hang("http://b")
        self.assertRegex(s.do("browser_click", target="buy"), "(?s)given up.*may still have happened.*doesn't answer at all.*close its tab")
        self.assertNotIn("happened", s.do("browser_snapshot"))
        self.assertIn("no other can open in it", s.do("browser_navigate", url="http://c"))
        s.do("browser_tabs", action="select", index=0)
        self.assertIn("http://a", s.where())
        s.do("browser_tabs", action="close", index=1)
        self.assertEqual((s.bad, self.tabs(), len(self.log("connect"))), (False, ["http://a"], 1))

    def waited(self):
        """How long each of Microsoft's servers was told to wait for Chrome."""
        return [r["args"][r["args"].index("--cdp-timeout") + 1] for r in self.log("start")]

    def test_a_tab_group_nobody_is_let_into_is_left_to_the_person(self):
        if not WIN:
            os.symlink(f"computer-{os.getpid()}", self.root / "SingletonLock")   # that Chrome runs
        self.conf("work", "home")
        s = self.session()
        s.do("chrome_profile", profile="home")
        s.do("browser_navigate", url="http://a")
        self.hang("http://a")
        os.kill(self.log("start")[-1]["pid"], 9 if not WIN else 15)
        time.sleep(.3)
        said = s.do("browser_click", target="buy")
        self.assertRegex(said, r"^Not done: a page in one of your tabs hangs .*new group.*\"Claude shop\", for the person: http://a$")
        self.assertEqual(self.waited(), ["12000"] * 3)   # (more time wouldn't help here)
        s.do("browser_navigate", url="http://b")
        self.assertFalse(s.bad)                        # and nobody was asked for the profile again
        s.end()
        self.assertIn("http://b", self.session().where())
        self.assertEqual([(t["url"], t["group"]) for t in json.loads(self.box.read_text())["tabs"]],
                         [("http://a", "Claude shop"), ("http://b", "Claude shop 2")])
        self.session("two").do("chrome_profile", profile="home")
        self.assertEqual(len(list((self.root / "cca" / "cache" / "chrome").glob("Claude shop*.json"))), 3)   # its name isn't given away

    def test_a_step_that_was_done_is_not_called_failed(self):
        s = self.session()
        s.do("browser_navigate", url="http://a")
        self.assertRegex(s.do("browser_click", target="slow page"), "(?s)^No answer after 0 s.*may still have happened.*before doing it again")

    def test_it_ends_with_the_session_and_lets_go_in_a_quiet_time(self):
        s = self.session(CCA_CHROME_IDLE="1")
        s.do("browser_navigate", url="http://a")
        time.sleep(2)
        self.assertEqual(len(self.log("end")), 1)      # nothing of it runs while nobody needs it
        self.assertIn("http://a", s.where())
        t = time.time()
        s.end()
        self.assertEqual(s.p.returncode, 0)
        self.assertLess(time.time() - t, 2)
        self.assertEqual(len(self.log("end")), 2)
        self.assertEqual(self.tabs(), ["http://a"])
        self.assertEqual(os.listdir(self.root / "tmp"), [])   # the pictures and pages it kept meanwhile
        if not WIN:                                    # as Claude Code ends it
            s = self.session("two")
            s.do("browser_navigate", url="http://b")
            s.p.terminate()
            self.assertEqual(s.p.wait(5), 0)
            self.assertEqual(len(self.log("end")), 3)

    def test_a_session_that_ends_in_the_middle_of_a_step_starts_nothing_more(self):
        self.tabs(lambda it: it.update(silent=1))
        s = self.session()
        s.send("tools/call", {"name": "browser_navigate", "arguments": {"url": "http://a"}}, 77)
        time.sleep(1)
        s.p.stdin.close()
        s.p.wait(5)
        time.sleep(1)
        self.assertEqual((len(self.log("start")), len(self.log("end")), os.listdir(self.root / "tmp")), (1, 1, []))
        spec = importlib.util.spec_from_file_location("cca_chrome", self.mod / "chrome.py")
        it = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(it)
        chrome = it.Chrome(self.root / "cca" / "chrome.json")   # and nothing is left when it's just about to start one
        with mock.patch("tempfile.tempdir", str(self.root / "tmp")):
            chrome.finish()
            self.assertRaises(it.Gone, chrome.start, chrome.conf(), "work")
        self.assertEqual(os.listdir(self.root / "tmp"), [])

    def test_its_folder_is_made_again_when_it_is_gone(self):
        s = self.session(CCA_CHROME_IDLE="1")
        s.do("browser_navigate", url="http://a")
        time.sleep(1.5)
        for f in (self.root / "tmp").iterdir():        # as when the system clears it out after some days
            shutil.rmtree(f)
        self.assertIn('heading "http://b"', s.do("browser_navigate", url="http://b"))
        s.end()
        self.assertEqual(os.listdir(self.root / "tmp"), [])

    def test_with_two_profiles_the_person_is_asked_which_once(self):
        self.conf("work", "home")
        s = self.session()
        self.assertIn("2 profiles: work, home", s.ask("initialize")["instructions"])
        self.assertIn("chrome_profile", [t["name"] for t in s.ask("tools/list")["tools"]])
        self.assertIn("Which Chrome profile? It's one of: work, home", s.do("browser_navigate", url="http://a"))
        self.assertEqual((s.bad, self.log("connect")), (True, []))
        self.assertIn("no profile called", s.do("chrome_profile", profile="Work"))
        s.do("chrome_profile", profile="home")
        s.do("browser_navigate", url="http://a")
        self.assertFalse(s.bad)
        s.end()
        self.assertIn("http://a", self.session().where())   # and not again in this conversation

    @unittest.skipIf(WIN, "Windows doesn't tell whether that Chrome runs")
    def test_a_chrome_that_takes_long_to_start_gets_more_time(self):
        self.tabs(lambda it: it.update(late=1))
        s = self.session()
        s.do("browser_navigate", url="http://a")
        self.assertEqual((s.bad, self.tabs(), self.waited()), (False, ["http://a"], ["45000", "45000"]))
        s.end()
        os.symlink(f"computer-{os.getpid()}", self.root / "SingletonLock")   # it runs
        self.tabs(lambda it: it.update(late=1))
        s = self.session("two")
        s.do("browser_navigate", url="http://b")
        self.assertEqual((s.bad, self.waited()[2:]), (False, ["12000", "30000"]))
        self.tabs(lambda it: it.update(late=2))   # and that's all: then it's something else
        self.assertIn("didn't let Claude in", self.session("three").do("browser_navigate", url="http://c"))

    def test_a_server_that_never_answers_is_given_up_after_a_second_one(self):
        self.tabs(lambda it: it.update(silent=1))
        s = self.session(CCA_CHROME_FIRST="1")
        self.assertRegex(s.do("browser_navigate", url="http://a"), "didn't let Claude in.*gives no answer")
        self.assertEqual(len(self.log("start")), 2)
        self.tabs(lambda it: it.update(silent=0))
        s.do("browser_navigate", url="http://a")
        self.assertEqual((s.bad, self.tabs()), (False, ["http://a"]))

    def test_a_key_that_is_no_longer_right_and_a_setup_that_is_gone(self):
        self.conf("work", key="x" * 43)
        s = self.session()
        self.assertRegex(s.do("browser_navigate", url="http://a"), "didn't let Claude in.*`cca chrome`")
        self.assertEqual(len(self.log("start")), 2)
        (self.root / "cca" / "chrome.json").unlink()
        self.assertIn("isn't set up", s.do("browser_navigate", url="http://a"))
        self.assertEqual(self.session("two").ask("tools/list")["tools"], [])


@unittest.skipIf(WIN, "there the tests above run this way")
class ChromeInThePersonsWindowTests(ChromeTests):
    """All of it again where Claude's tabs can't have a window of their own, as on Windows."""
    APART = False


if __name__ == "__main__":
    unittest.main()
