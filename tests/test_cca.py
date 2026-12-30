"""Tests for cca. Run from the project folder:

    python3 -m unittest discover -s tests -v

Everything runs in a temporary HOME with a fake `claude` (tests/fake_claude.py)
and stub browsers, so nothing touches your real ~/.claude, opens a window or
uses the network.
"""
import os
import sys
import unittest

if os.name == "nt":   # this suite drives zsh, bash and pseudo-terminals; test_portable covers Windows
    raise unittest.SkipTest("POSIX-only suite (tests/test_portable.py runs on Windows)")

import contextlib
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import pty
import re
import select
import shutil
import signal
import stat
import struct
import subprocess
import tempfile
import termios
import threading
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
CCA = Path(os.environ.get("CCA_UNDER_TEST") or ROOT / "cca")
# Run from inside a Claude session, the suite inherits that session's variables, and what cca installs trusts
# them: made-up limits once landed in the real account the session was on. Every test sets its own.
for _k in [k for k in os.environ if k.startswith(("CLAUDE", "CCA_", "ANTHROPIC_"))]:
    del os.environ[_k]
FAKE = ROOT / "tests" / "fake_claude.py"
PY = sys.executable
TOKEN = "sk-ant-oat01-" + "Ab3_dE-fG7hIjK9lMnOp2qRsTuV4wXyZ0aBcDeF5gHiJkL6mNoPqR8sTuVwX1yZaBcDeFgHiJ_kLmN-oPqRsTuVwXyZAA"


def load_module():
    loader = importlib.machinery.SourceFileLoader("cca_mod", str(CCA))
    spec = importlib.util.spec_from_loader("cca_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


cca = load_module()


# ------------------------------------------------------------ helpers

def diff_stream(frames, width, color_rows=()):
    """Draw frames like Claude's UI: only changed cells, CHA jumps."""
    out, old = [], []
    for lines in frames:
        rows = []
        for line in lines:
            rows.extend([line[i:i + width] for i in range(0, len(line), width)] or [""])
        if old:
            out.append(f"\x1b[{len(old)}A\r")
        rows = rows + [""] * (len(old) - len(rows))
        for i, row in enumerate(rows):
            prev = old[i] if i < len(old) else ""
            w = max(len(row), len(prev))
            a, b = prev.ljust(w), row.ljust(w)
            j = 0
            while j < w:
                if a[j] == b[j]:
                    j += 1
                    continue
                k = j
                while k < w and a[k] != b[k]:
                    k += 1
                chunk = b[j:k]
                if i in color_rows:
                    chunk = f"\x1b[33m{chunk}\x1b[39m"
                out.append(f"\x1b[{j + 1}G{chunk}")
                j = k
            out.append("\x1b[1B\r" if i + 1 < len(old) else "\r\n")
        old = rows
    return "".join(out)


def success_frames(token, width):
    decoy = "".join(ch if i % 3 == 0 else "x" for i, ch in enumerate(token))
    f1 = ["* waiting", "Browser didn't open? Use the URL below", "https://claude.ai/oauth/authorize?x", "", "",
          decoy, "", "Paste code here if prompted"]
    f2 = ["", "Long-lived authentication token created", "", "Your OAuth token (valid for 1 year):", "",
          token, "", "Store this token securely. You won't be able to see it again."]
    return [f1, f2]


# Stand-in for Chrome. Logs how it was started. With STUB_LINGER it stays up
# like a browser window; with STUB_TITLE it also acts like real Chrome: a
# SingletonLock naming its pid, files open in the profile, and a command line
# that no longer shows --user-data-dir.
CHROME_STUB = r"""#!/bin/bash
printf "chrome %s\n" "$*" >> "$STUB_LOG"
[ -n "${STUB_LINGER-}" ] || exit 0
udd=
for a in "$@"; do case "$a" in --user-data-dir=*) udd=${a#--user-data-dir=} ;; esac; done
if [ -n "${STUB_TITLE-}" ] && [ -n "$udd" ]; then
  mkdir -p "$udd/Default"
  ln -sfn "${HOSTNAME:-$(uname -n)}-$$" "$udd/SingletonLock"
  exec 3>>"$udd/Default/History"
  exec -a /opt/google/chrome/chrome /usr/bin/python3 -c '
import os, signal, sys, time
def bye(*_):
    open(os.environ["STUB_LOG"], "a").write("chrome got TERM\n")
    sys.exit(0)
signal.signal(signal.SIGTERM, bye)
time.sleep(float(os.environ["STUB_LINGER"]))'
fi
trap 'echo "chrome got TERM" >> "$STUB_LOG"; exit 0' TERM
sleep "$STUB_LINGER" & wait $!
"""


class Sandbox:
    """A temporary HOME with a default ~/.claude, a fake claude and stub browsers."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="cca-test-"))
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.log = self.root / "fake.log"
        self.stub_log = self.root / "stub.log"
        self.default = self.home / ".claude"
        self.cca_home = self.home / ".claude-accounts"
        self.bin.mkdir(parents=True)
        (self.default / "skills" / "s1").mkdir(parents=True)
        (self.default / "skills" / "s1" / "SKILL.md").write_text("skill")
        (self.default / "plugins").mkdir()
        (self.default / "plugins" / "installed_plugins.json").write_text("{}")
        (self.default / "projects").mkdir()
        (self.default / "agents").mkdir()
        (self.default / "agents" / "a.md").write_text("agent")
        (self.default / "CLAUDE.md").write_text("default rules\n")
        (self.default / "history.jsonl").write_text("")
        self.write_default_settings({"model": "opus", "theme": "dark", "attribution": {"commit": ""},
                                     "statusLine": {"type": "command", "command": "~/.claude/statusline.sh",
                                                    "padding": 0}})
        far = (time.time() + 20 * 86400) * 1000
        (self.default / ".credentials.json").write_text(json.dumps(
            {"claudeAiOauth": {"accessToken": "default-access-SECRET", "refreshToken": "default-refresh-SECRET",
                               "refreshTokenExpiresAt": far, "subscriptionType": "team"}}))
        (self.home / ".claude.json").write_text(json.dumps({
            "oauthAccount": {"emailAddress": "me@default.test", "organizationName": "Mine"},
            "userID": "user-123", "hasCompletedOnboarding": True, "migrationVersion": 15, "numStartups": 9,
            "cachedGrowthBookFeatures": {"x": 1}, "installMethod": "native",
            "projects": {"/work/p": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"], "lastCost": 1.5}},
        }))
        fake = self.bin / "claude"
        fake.write_text(f"#!{PY}\n" + FAKE.read_text())
        fake.chmod(0o755)
        (self.bin / "cca").symlink_to(CCA)
        chrome = self.bin / "google-chrome"
        chrome.write_text(CHROME_STUB)
        chrome.chmod(0o755)
        xdg = self.bin / "xdg-open"
        xdg.write_text('#!/bin/bash\nprintf "xdg-open %s BROWSER=%s\\n" "$*" "${BROWSER-unset}" >> "$STUB_LOG"\n')
        xdg.chmod(0o755)

    def write_default_settings(self, obj):
        (self.default / "settings.json").write_text(json.dumps(obj))

    def env(self, **extra):
        env = {
            "HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "TERM": "xterm-256color",
            "LANG": "C.UTF-8", "NO_COLOR": "1", "FAKE_LOG": str(self.log), "STUB_LOG": str(self.stub_log),
            "FAKE_TOKEN": TOKEN, "FAKE_VALID_TOKEN": TOKEN, "CCA_CHROME": "google-chrome",
            "CCA_ZSHRC": str(self.home / ".zshrc"), "CCA_NO_KEYCHAIN": "1", "CCA_OFFLINE": "1",
            "CCA_SEATS": "0",   # SeatTests turn seats on
            "CCA_HIDDEN": "0",  # this computer's own Claude sessions, when the tests can't look into them
        }
        env.update({k: v for k, v in extra.items() if v is not None})
        return env

    def run(self, *args, cwd=None, input=None, **env):
        return subprocess.run([PY, str(CCA), *args], cwd=cwd or self.home,
                              env=self.env(**env), input=input, capture_output=True, text=True, timeout=60)

    def records(self, kind=None):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [r for r in rows if kind is None or r["kind"] == kind]

    def stub_lines(self):
        return self.stub_log.read_text().splitlines() if self.stub_log.exists() else []

    def acct(self, name):
        return self.cca_home / "accounts" / name

    def add(self, name="acme", email="ops@acme.test", login=True, **env):
        r = self.run("add", name, "--email", email, "--no-login")
        assert r.returncode == 0, r.stderr
        if login:
            r = self.run("login", name, **env)
            assert r.returncode == 0, r.stderr
        return r

    def cleanup(self):
        # stop anything a test started (lingering stub browsers, fake sessions)
        if not os.path.isdir("/proc/self"):
            subprocess.run(["pkill", "-9", "-f", str(self.root)], capture_output=True)
            shutil.rmtree(self.root, ignore_errors=True)
            return
        for p in os.listdir("/proc"):
            if not p.isdigit():
                continue
            try:
                blob = Path(f"/proc/{p}/cmdline").read_bytes() + Path(f"/proc/{p}/environ").read_bytes()
            except OSError:
                continue
            if str(self.root).encode() in blob:
                try:
                    os.kill(int(p), signal.SIGKILL)
                except ProcessLookupError:
                    pass
        shutil.rmtree(self.root, ignore_errors=True)


def run_pty(argv, env, cwd, steps=(), cols=120, rows=40, timeout=60):
    """Run argv in a pseudo-terminal, answering prompts: steps are
    (text to wait for, text to type)."""
    pid, fd = pty.fork()
    if pid == 0:
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.chdir(cwd)
            os.execve(argv[0], argv, env)
        finally:
            os._exit(127)
    out, pos, pending = b"", 0, list(steps)
    deadline = time.time() + timeout
    while time.time() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if fd in ready:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            out += data
        if pending:
            want = pending[0][0].encode()
            at = out.find(want, pos)
            if at >= 0:
                time.sleep(0.15)
                os.write(fd, pending[0][1].encode())
                pos = at + len(want)
                pending.pop(0)
    else:
        os.kill(pid, signal.SIGKILL)
    _, status = os.waitpid(pid, 0)
    os.close(fd)
    return os.waitstatus_to_exitcode(status), out.decode(errors="replace")


# ------------------------------------------------------------ unit tests

class ScreenTests(unittest.TestCase):
    def test_reads_token_drawn_over_a_line_sharing_cells(self):
        width = 140
        s = cca.Screen(width, 30)
        s.feed(diff_stream(success_frames(TOKEN, width), width, color_rows={5}))
        self.assertEqual(cca.extract_token(s), (TOKEN, "1 year"))

    def test_plain_text_reading_would_lose_characters(self):
        # proves the screen model matters: the raw stream lacks the skipped cells
        raw = diff_stream(success_frames(TOKEN, 140), 140)
        plain = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", raw)
        self.assertNotIn(TOKEN, plain)
        self.assertNotIn("Your OAuth token", plain)  # even the heading is split up

    def test_reads_token_wrapped_on_a_narrow_terminal(self):
        width = 50
        s = cca.Screen(width, 30)
        s.feed(diff_stream(success_frames(TOKEN, width), width, color_rows={5, 6, 7}))
        self.assertEqual(cca.extract_token(s)[0], TOKEN)

    def test_reads_token_after_scrolling(self):
        s = cca.Screen(140, 8)  # shorter than the frames: lines scroll off the top
        s.feed("noise\r\n" * 20 + "Your OAuth token (valid for 1 year):\r\n\r\n" + TOKEN
               + "\r\n\r\nStore this token securely.\r\n")
        self.assertEqual(cca.extract_token(s)[0], TOKEN)

    def test_no_token_without_the_end_line(self):
        s = cca.Screen(140, 20)
        s.feed("Your OAuth token (valid for 1 year):\r\n\r\n" + TOKEN + "\r\nsomething else\r\n")
        self.assertIsNone(cca.extract_token(s)[0])

    def test_no_heading_no_token(self):
        s = cca.Screen(140, 20)
        s.feed("Here it is:\r\n" + TOKEN + "\r\nStore this token securely.\r\n")
        self.assertEqual(cca.extract_token(s), (None, None))

    def test_cursor_save_restore_and_erase(self):
        s = cca.Screen(40, 5)
        s.feed("hello world\x1b7\r\nsecond\x1b8!\x1b[2;1H\x1b[2KX")
        self.assertEqual(s.lines()[:2], ["hello world!", "X"])

    def test_alternate_screen_contents_are_kept(self):
        s = cca.Screen(140, 10)
        s.feed("\x1b[?1049hYour OAuth token (valid for 30 days):\r\n" + TOKEN
               + "\r\nStore this token\r\n\x1b[?1049lmain screen")
        self.assertEqual(cca.extract_token(s), (TOKEN, "30 days"))


class PureTests(unittest.TestCase):
    def test_merge_roundtrip(self):
        base = {"a": 1, "b": {"c": 2, "d": [1]}, "e": "x"}
        cur = {"a": 1, "b": {"c": 3, "d": [1, 2], "n": True}, "f": 5}
        patch = cca.merge_diff(base, cur)
        self.assertEqual(cca.merge_apply(base, patch), cur)
        self.assertEqual(cca.merge_diff(cur, cur), {})

    def test_parse_validity(self):
        y = 365 * 86400
        self.assertEqual(cca.parse_validity("1 year"), y)
        self.assertEqual(cca.parse_validity("365 days"), y)
        self.assertEqual(cca.parse_validity("30d"), 30 * 86400)
        self.assertEqual(cca.parse_validity("weird"), y)
        self.assertEqual(cca.parse_validity(None), y)

    def test_route_for_longest_and_boundaries(self):
        routes = [{"path": "/w/acme", "account": "acme"}, {"path": "/w/acme/inner", "account": "default"},
                  {"path": "/w", "account": "other"}]
        with tempfile.TemporaryDirectory() as t:
            real = os.path.realpath(t)
            routes = [{"path": real + r["path"], "account": r["account"]} for r in routes]
            for sub in ("w/acme/x", "w/acme/inner/y", "w/acmex", "elsewhere"):
                os.makedirs(os.path.join(real, sub), exist_ok=True)

            def acct(p):
                r = cca.route_for(os.path.join(real, p), routes)
                return r["account"] if r else None

            self.assertEqual(acct("w/acme/x"), "acme")
            self.assertEqual(acct("w/acme"), "acme")
            self.assertEqual(acct("w/acme/inner/y"), "default")
            self.assertEqual(acct("w/acmex"), "other")  # not inside /w/acme
            self.assertIsNone(acct("elsewhere"))


# ------------------------------------------------------- whole-tool tests

class CliTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_add_builds_an_isolated_account_that_shares_your_setup(self):
        sb = self.sb
        r = sb.run("add", "acme", "--email", "ops@acme.test", "--no-login")
        self.assertEqual(r.returncode, 0, r.stderr)
        a = sb.acct("acme")
        cfg = a / "claude"
        self.assertEqual(stat.S_IMODE(sb.cca_home.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(a.stat().st_mode), 0o700)
        for name in ("CLAUDE.md", "skills", "plugins", "agents", "projects", "history.jsonl"):
            self.assertTrue((cfg / name).is_symlink(), name)
            self.assertEqual(os.readlink(cfg / name), str(sb.default / name))
        for name in ("file-history", "paste-cache", "plans", "tasks", "session-env"):
            self.assertTrue((sb.default / name).is_dir(), f"{name} made in ~/.claude")
            self.assertTrue((cfg / name).is_symlink(), name)
        self.assertFalse((cfg / ".credentials.json").exists())
        settings = json.loads((cfg / "settings.json").read_text())
        self.assertFalse((cfg / "settings.json").is_symlink())
        self.assertEqual(settings["model"], "opus")
        self.assertEqual(settings["attribution"], {"commit": ""})
        self.assertEqual(settings["statusLine"]["command"], str(sb.cca_home / "bin" / "statusline"))
        self.assertEqual((a / "statusline.cmd").read_text(), "~/.claude/statusline.sh")
        seeded = json.loads((cfg / ".claude.json").read_text())
        self.assertTrue(seeded["hasCompletedOnboarding"])
        self.assertEqual(seeded["migrationVersion"], 15)
        self.assertEqual(seeded["projects"], {"/work/p": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"]}})
        for k in ("oauthAccount", "userID", "numStartups", "cachedGrowthBookFeatures"):
            self.assertNotIn(k, seeded)
        prefs = json.loads((a / "browser" / "Default" / "Preferences").read_text())
        self.assertEqual(prefs["session"]["restore_on_startup"], 1)
        self.assertTrue(os.access(sb.cca_home / "bin" / "browser", os.X_OK))

    def test_rejects_bad_and_reserved_names(self):
        for bad in ("Acme", "a b", "default", "ls", "-x"):
            r = self.sb.run("add", bad, "--no-login")
            self.assertNotEqual(r.returncode, 0, bad)

    def test_refuses_to_start_without_a_sign_in(self):
        self.sb.add(login=False)
        r = self.sb.run("acme")
        self.assertEqual(r.returncode, 1)
        self.assertIn("cca login acme", r.stderr)
        self.assertEqual(self.sb.records("session"), [])

    def test_login_opens_the_accounts_own_browser_profile(self):
        sb = self.sb
        r = sb.add()
        self.assertIn("signed in as ops@acme.test", r.stderr)
        login = sb.records("login")[0]
        self.assertEqual(login["env"]["CLAUDE_CONFIG_DIR"], str(sb.acct("acme") / "claude"))
        self.assertIn("--email", login["args"])
        chrome = [l for l in sb.stub_lines() if l.startswith("chrome")]
        self.assertEqual(len(chrome), 1, sb.stub_lines())
        self.assertIn(f"--user-data-dir={sb.acct('acme') / 'browser'}", chrome[0])
        self.assertIn("https://claude.com/cai/oauth/authorize", chrome[0])
        meta = json.loads((sb.acct("acme") / "account.json").read_text())
        self.assertEqual(meta["email"], "ops@acme.test")
        self.assertEqual(meta["org"], "Fake Org")
        # the default account's sign-in is untouched
        d = json.loads((sb.default / ".credentials.json").read_text())
        self.assertEqual(d["claudeAiOauth"]["refreshToken"], "default-refresh-SECRET")

    def test_session_gets_only_its_own_account(self):
        sb = self.sb
        sb.add()
        r = sb.run("acme", "-c", "--model", "x", ANTHROPIC_API_KEY="sk-leak", CLAUDECODE="1",
                   CLAUDE_CODE_SESSION_ID="parent", KEEP_ME="yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = sb.records("session")[-1]
        self.assertEqual(s["args"], ["-c", "--model", "x"])
        self.assertEqual(s["env"]["CLAUDE_CONFIG_DIR"], str(sb.acct("acme") / "claude"))
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        self.assertEqual(s["env"]["BROWSER"], str(sb.cca_home / "bin" / "browser"))
        self.assertIsNone(s["env"]["CLAUDE_CODE_OAUTH_TOKEN"])
        self.assertIsNone(s["env"]["ANTHROPIC_API_KEY"])
        self.assertIsNone(s["env"]["CLAUDECODE"])
        self.assertIsNone(s["env"]["CLAUDE_CODE_SESSION_ID"])
        self.assertEqual(s["env"]["KEEP_ME"], "yes")
        self.assertIn("acme", r.stderr)
        self.assertIn("ops@acme.test", r.stderr)

    def _save_token(self, expires_in_days=365):
        a = self.sb.acct("acme")
        (a / "token").write_text(TOKEN + "\n")
        (a / "token").chmod(0o600)
        meta = json.loads((a / "account.json").read_text())
        meta["token"] = {"created": time.time(), "expires": time.time() + expires_in_days * 86400,
                         "verified": True, "valid_for": "1 year"}
        (a / "account.json").write_text(json.dumps(meta))

    def _end_signin(self):
        p = self.sb.acct("acme") / "claude" / ".credentials.json"
        c = json.loads(p.read_text())
        c["claudeAiOauth"]["refreshTokenExpiresAt"] = (time.time() - 3600) * 1000
        p.write_text(json.dumps(c))

    def test_an_account_with_no_sign_in_saved_gets_its_token_through_the_environment(self):
        # nothing there says whose it is or on which plan, so Claude Code reads the token itself
        sb = self.sb
        sb.add()
        self._save_token()
        (sb.acct("acme") / "claude" / ".credentials.json").unlink()
        r = sb.run("acme")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = sb.records("session")[-1]
        self.assertEqual(s["env"]["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN)
        self.assertIn("1-year token until", r.stderr)
        self.assertIn("Need them? cca login acme", r.stderr)
        self.assertNotIn(TOKEN, r.stderr + r.stdout)
        self.assertFalse((sb.acct("acme") / "claude" / ".credentials.json").exists())

    def test_sign_in_wins_while_it_lasts_and_token_can_be_forced(self):
        sb = self.sb
        sb.add()
        self._save_token()
        sb.run("acme")
        self.assertIsNone(sb.records("session")[-1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"])
        r = sb.run("acme", "--token", "-c")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = sb.records("session")[-1]
        self.assertEqual(s["env"]["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN)
        self.assertEqual(s["args"], ["-c"])
        self.assertIn("You chose the token", r.stderr)

    def test_ended_token_and_sign_in_refuse_clearly(self):
        sb = self.sb
        sb.add()
        self._save_token(expires_in_days=-1)
        self._end_signin()
        r = sb.run("acme")
        self.assertEqual(r.returncode, 1)
        self.assertIn("sign-in ended", r.stderr)

    def test_without_a_token_it_warns_a_week_before_the_sign_in_ends(self):
        self.sb.add(FAKE_LOGIN_DAYS="6")
        r = self.sb.run("acme")
        self.assertIn("sign-in ends in 6 days", r.stderr)
        self.assertIn("it has no 1-year token", r.stderr)
        self.sb.run("login", "acme", FAKE_LOGIN_DAYS="2")   # Anthropic may end it any time in its last 3 days
        self.assertIn("sign-in ends any time now, by", self.sb.run("acme").stderr)

    def test_with_a_token_there_is_nothing_to_warn_about(self):
        self.sb.add(FAKE_LOGIN_DAYS="6")
        self._save_token()
        r = self.sb.run("acme")
        self.assertNotIn("! ", r.stderr)
        self.assertNotIn("cca login", r.stderr)

    def test_a_cancelled_sign_in_is_not_called_a_success(self):
        # `claude auth login` exits 0 on Ctrl-C too, and the account was signed in before
        sb = self.sb
        sb.add()
        before = (sb.acct("acme") / "claude" / ".credentials.json").read_text()
        r = sb.run("login", "acme", FAKE_LOGIN_CANCEL="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Sign-in didn't finish. 'acme' keeps the sign-in it had.", r.stderr)
        self.assertNotIn("is signed in as", r.stderr)
        self.assertEqual((sb.acct("acme") / "claude" / ".credentials.json").read_text(), before)

    def test_signing_in_as_the_wrong_person_gives_the_sign_in_before_it_back(self):
        sb = self.sb
        sb.add()
        cfg = sb.acct("acme") / "claude"
        before = json.loads((cfg / ".credentials.json").read_text())
        r = sb.run("login", "acme", FAKE_LOGIN_EMAIL="someone.else@other.test", FAKE_LOGIN_DAYS="9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("which has the one before it again", r.stderr)
        self.assertEqual(json.loads((cfg / ".credentials.json").read_text()), before)
        self.assertEqual(json.loads((cfg / ".claude.json").read_text())["oauthAccount"]["emailAddress"], "ops@acme.test")
        self.assertEqual(sb.run("acme").returncode, 0)

    def test_wrong_email_is_not_kept(self):
        sb = self.sb
        sb.run("add", "acme", "--email", "ops@acme.test", "--no-login")
        r = sb.run("login", "acme", FAKE_LOGIN_EMAIL="someone.else@other.test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not ops@acme.test", r.stderr)
        creds = sb.acct("acme") / "claude" / ".credentials.json"
        self.assertFalse(creds.exists() and "claudeAiOauth" in json.loads(creds.read_text()))

    def test_signing_in_as_your_default_account_is_flagged(self):
        sb = self.sb
        sb.run("add", "acme", "--no-login")
        r = sb.run("login", "acme", FAKE_LOGIN_EMAIL="me@default.test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("your default account", r.stderr)

    def test_every_session_starts_at_the_effort_you_set(self):
        sb = self.sb
        sb.add()

        def starts(*args, **env):
            r = sb.run(*args, **env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return sb.records("session")[-1]["args"]
        self.assertEqual(starts("acme"), [])
        self.assertIn("Claude Code's own effort level", sb.run("effort").stderr)
        self.assertEqual(sb.run("effort", "max").returncode, 0)
        self.assertIn("starts at max effort", sb.run("effort").stderr)
        self.assertEqual(starts("acme"), ["--effort", "max"])
        self.assertEqual(starts("acme", "-c"), ["--effort", "max", "-c"])
        self.assertEqual(starts("acme", "fix the login page"), ["--effort", "max", "fix the login page"])
        self.assertEqual(starts("run", "--auto", "--", "-r"), ["--effort", "max", "-r"])   # your default account too
        self.assertIsNone(sb.records("session")[-1]["env"]["CCA_ACCOUNT"])
        # one you name wins, and what isn't a conversation someone types in stays as it is
        for args in ["--effort", "low"], ["--effort=low"], ["mcp", "list"], ["--version"]:
            self.assertEqual(starts("acme", *args), args)
        self.assertEqual(starts("acme", CLAUDE_CODE_EFFORT_LEVEL="high"), [])
        r = sb.run("effort", "huge")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("low|medium|high|xhigh|max", r.stderr)
        self.assertIn("Sessions start at max effort", sb.run("doctor").stderr)
        sb.run("effort", "--off")
        self.assertEqual(starts("acme"), [])

    def test_claude_codes_question_about_another_account_can_be_off(self):
        sb = self.sb
        sb.add()
        var = "CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG"

        def has(*args):
            self.assertEqual(sb.run(*args).returncode, 0)
            return sb.records("session")[-1]["env"][var]
        self.assertIsNone(has("acme"))   # it's Claude Code's own, so it stays until you say so
        self.assertIn("Claude Code asks before", sb.run("question").stderr)
        self.assertIn("no longer asks", sb.run("question", "--off").stderr)
        self.assertEqual((has("acme"), has("run", "--auto")), ("1", "1"))   # your default account too
        self.assertIn("doesn't ask before", sb.run("question").stderr)
        self.assertIn("doesn't ask before", sb.run("doctor").stderr)
        self.assertIn("asks again", sb.run("question", "--on").stderr)
        self.assertIsNone(has("acme"))
        self.assertNotEqual(sb.run("question", "maybe").returncode, 0)

    def test_why_a_turn_failed_is_read_from_the_conversation(self):
        # the mod hears that a turn failed; Claude Code notes why in the conversation, a moment later
        sb, sid = self.sb, "0f0e7a3c-1111-2222-3333-444455556666"
        sb.add("acme", "dev@acme.test")
        acme = sb.acct("acme") / "claude"
        talk = sb.default / "projects" / "-work-p" / f"{sid}.jsonl"
        talk.parent.mkdir(parents=True, exist_ok=True)

        def line(uid, error, status, text, ago=3600):
            at = time.strftime("%Y-%m-%dT%H:%M:%S.123Z", time.gmtime(time.time() - ago))
            row = {"timestamp": at, "type": "assistant", "uuid": uid, "error": error, "isApiErrorMessage": True, "apiErrorStatus": status}
            row["message"] = {"content": [{"type": "text", "text": text}]}
            return json.dumps(row, separators=(",", ":")) + "\n"

        def why(uid, session=sid):
            r = sb.run("keep", "--failed", uid, CLAUDE_CONFIG_DIR=str(acme), CLAUDE_CODE_SESSION_ID=session, CLAUDE_PID="1")
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)
        long_ = json.dumps({"type": "user", "message": {"content": "x" * 400000}}) + "\n"
        talk.write_text(line("u1", "authentication_failed", 401, "Please run /login") + long_ + line(
            "u2", "rate_limit", 429, "You've hit your 5-hour limit") + '{"type":"user","message":{"content":"half a li')
        limit = {"error": "rate_limit", "status": 429, "text": "You've hit your 5-hour limit"}
        self.assertEqual(why("u2"), limit)
        self.assertEqual(why("another"), {})   # not an earlier turn's reason
        self.assertEqual(why("u2", session="../../x"), {})
        with open(talk, "a") as f:
            f.write("\n" + line("u3", "rate_limit", 429, "You've hit your 5-hour limit", ago=2))
        self.assertEqual(why("another"), limit)   # its line under another id
        later = threading.Timer(0.8, lambda: talk.write_text(line("u4", "authentication_failed", 403, "API Error: 403")))
        later.start()
        self.assertEqual(why("u4"), {"error": "authentication_failed", "status": 403, "text": "API Error: 403"})
        later.join()

    def test_a_conversation_from_another_account_is_named_when_its_reopened(self):
        # with Claude Code's question off, cca says whose the conversation was
        sb, sid = self.sb, "0f0e7a3c-1111-2222-3333-444455556666"
        for n, org in ("acme", "org-a"), ("globex", "org-g"), ("sister", "org-a"):
            sb.add(n, f"dev@{n}.test")
            p = sb.acct(n) / "claude" / ".claude.json"
            g = json.loads(p.read_text())
            g["oauthAccount"]["organizationUuid"] = org
            p.write_text(json.dumps(g))
        talk = sb.default / "projects" / "-work-p" / f"{sid}.jsonl"
        talk.parent.mkdir(parents=True, exist_ok=True)

        def wrote(*orgs):   # as Claude Code notes it: whose it was at first, then each other one it went to
            rows = [{"type": "session-owner", "organizationUuid": orgs[0]}] + [
                {"type": "attachment", "attachment": {"type": "credential_org", "organizationUuid": o}} for o in orgs[1:]]
            rows.append({"type": "user", "message": {"content": '"type":"credential_org","organizationUuid":"org-x"'}})
            talk.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))

        was = []

        def moved(name, off="1", **env):
            r = sb.run("keep", "--session", "--opened", sid, CLAUDE_CONFIG_DIR=str(sb.acct(name) / "claude"),
                       CLAUDE_CODE_SESSION_ID=sid, CLAUDE_PID="1", CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG=off, **env)
            was[:] = [json.loads(r.stdout).get("was")]   # where the mod sends someone back whom Anthropic refuses
            return json.loads(r.stdout).get("moved")
        wrote("org-a")
        self.assertEqual(moved("globex"), "This conversation was on 'acme' until now. Your next message sends it to "
                                          "'globex'. To go on on 'acme': /account-switch acme")
        self.assertEqual(was, ["acme"])
        self.assertIsNone(moved("acme"))
        self.assertEqual(was, [None])
        self.assertIsNone(moved("sister"))   # the same organisation
        self.assertIsNone(moved("globex", off="0"))   # Claude Code asks about it itself
        self.assertIsNone(moved("globex", CCA_CARRIED=sid))   # someone has just moved it here
        wrote("org-a", "org-g")
        self.assertIsNone(moved("globex"))
        self.assertIn("was on 'globex' until now", moved("acme"))
        wrote("org-a", "org-gone")
        self.assertIn("This conversation was on another account until now.", moved("acme"))
        self.assertEqual(was, [None])   # (nowhere cca can send them)
        talk.write_text("")
        self.assertIsNone(moved("acme"))

    def test_settings_follow_yours_and_keep_the_accounts_own_changes(self):
        sb = self.sb
        sb.add()
        acc = sb.acct("acme") / "claude" / "settings.json"
        s = json.loads(acc.read_text())
        s["model"] = "sonnet"  # a session ran /model in this account
        acc.write_text(json.dumps(s))
        sb.write_default_settings({"model": "opus", "theme": "light", "attribution": {"commit": ""},
                                   "newKey": 1, "statusLine": {"type": "command",
                                                               "command": "~/.claude/statusline.sh"}})
        r = sb.run("acme")
        self.assertIn("keeps its own settings for: model", r.stderr)
        s = json.loads(acc.read_text())
        self.assertEqual((s["model"], s["theme"], s["newKey"]), ("sonnet", "light", 1))
        r = sb.run("doctor")
        self.assertIn("acme: settings of its own (model). To drop them: `cca reset-settings acme`", r.stderr)
        r = sb.run("reset-settings", "acme")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(acc.read_text())["model"], "opus")

    def test_untouched_account_settings_are_left_alone_between_launches(self):
        sb = self.sb
        sb.add()
        acc = sb.acct("acme") / "claude" / "settings.json"
        before = acc.stat().st_mtime_ns
        time.sleep(0.01)
        sb.run("acme")
        self.assertEqual(acc.stat().st_mtime_ns, before)

    def test_a_symlinked_settings_file_is_replaced_so_yours_stays_safe(self):
        sb = self.sb
        sb.add()
        acc = sb.acct("acme") / "claude" / "settings.json"
        acc.unlink()
        acc.symlink_to(sb.default / "settings.json")
        mine = (sb.default / "settings.json").read_text()
        sb.run("acme")
        self.assertFalse(acc.is_symlink())
        self.assertEqual(json.loads(acc.read_text())["model"], "opus")
        self.assertEqual((sb.default / "settings.json").read_text(), mine)

    def test_shares_new_folders_and_reports_conflicts(self):
        sb = self.sb
        sb.add()
        cfg = sb.acct("acme") / "claude"
        (cfg / "commands").mkdir()
        (cfg / "commands" / "c.md").write_text("cmd")
        (cfg / "agents").unlink()
        (cfg / "agents").mkdir()
        (cfg / "agents" / "mine.md").write_text("x")
        r = sb.run("acme")
        self.assertTrue((cfg / "commands").is_symlink())
        self.assertEqual((sb.default / "commands" / "c.md").read_text(), "cmd")
        self.assertIn("has its own", r.stderr)
        self.assertFalse((cfg / "agents").is_symlink())

    def test_folder_mapping_drives_plain_claude(self):
        sb = self.sb
        sb.add()
        proj = sb.root / "work" / "acme-site"
        inner = proj / "vendor"
        inner.mkdir(parents=True)
        self.assertEqual(sb.run("map", "acme", str(proj)).returncode, 0)
        r = sb.run("run", "--auto", "--", "-c", cwd=inner)
        self.assertEqual(r.returncode, 0, r.stderr)
        s = sb.records("session")[-1]
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        self.assertEqual(s["args"], ["-c"])
        # outside any mapping: exactly like plain claude, env untouched
        r = sb.run("run", "--auto", "--", "-x", cwd=sb.root, ANTHROPIC_API_KEY="kept")
        s = sb.records("session")[-1]
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertEqual(s["env"]["ANTHROPIC_API_KEY"], "kept")
        self.assertEqual(r.stderr, "")
        # an explicit CLAUDE_CONFIG_DIR always wins
        sb.run("run", "--auto", cwd=inner, CLAUDE_CONFIG_DIR="/somewhere")
        self.assertEqual(sb.records("session")[-1]["env"]["CLAUDE_CONFIG_DIR"], "/somewhere")
        # a deeper mapping to default carves out a sub-folder
        sb.run("map", "default", str(inner))
        sb.run("run", "--auto", cwd=inner)
        self.assertIsNone(sb.records("session")[-1]["env"]["CLAUDE_CONFIG_DIR"])
        self.assertEqual(sb.run("which", str(inner)).stdout.strip(), "default")
        self.assertEqual(sb.run("which", str(proj)).stdout.strip(), "acme")
        self.assertEqual(sb.run("unmap", str(inner)).returncode, 0)
        self.assertEqual(sb.run("which", str(inner)).stdout.strip(), "acme")

    def test_mapping_to_a_removed_account_fails_closed(self):
        sb = self.sb
        sb.add()
        proj = sb.root / "p"
        proj.mkdir()
        sb.run("map", "acme", str(proj))
        shutil.rmtree(sb.acct("acme"))
        r = sb.run("run", "--auto", cwd=proj)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no longer exists", r.stderr)
        self.assertEqual(sb.records("session"), [])

    def test_zsh_function_routes_plain_claude(self):
        if not shutil.which("zsh"):
            self.skipTest("zsh not installed")
        sb = self.sb
        sb.add()
        proj = sb.root / "proj"
        proj.mkdir()
        sb.run("map", "acme", str(proj))
        self.assertEqual(sb.run("setup-shell").returncode, 0)
        snippet = sb.cca_home / "shell" / "cca.zsh"
        script = f"source {snippet}; cd {proj} && claude --hello; CLAUDE_CONFIG_DIR=/x claude --again"
        r = subprocess.run(["zsh", "-f", "-c", script], env=sb.env(), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        first, second = sb.records("session")[-2:]
        self.assertEqual((first["args"], first["env"]["CCA_ACCOUNT"]), (["--hello"], "acme"))
        self.assertEqual((second["args"], second["env"]["CLAUDE_CONFIG_DIR"]), (["--again"], "/x"))

    def test_setup_shell_edits_zshrc_once_and_can_undo(self):
        sb = self.sb
        rc = sb.home / ".zshrc"
        rc.write_text("export A=1\n# must stay last\nsource highlighting.zsh\n")
        self.assertEqual(sb.run("setup-shell").returncode, 0)
        lines = rc.read_text().splitlines()
        at = next(i for i, l in enumerate(lines) if "cca: pick" in l)
        self.assertLess(at, lines.index("# must stay last"))
        self.assertTrue((sb.home / ".zshrc.before-cca").exists())
        sb.run("setup-shell")
        self.assertEqual(rc.read_text().count("cca: pick"), 1)
        sb.run("setup-shell", "--remove")
        self.assertNotIn("cca: pick", rc.read_text())

    def test_browser_helper_routes_only_claude_pages(self):
        sb = self.sb
        sb.add(login=False)
        helper = str(sb.cca_home / "bin" / "browser")
        env = sb.env(CCA_ACCOUNT_DIR=str(sb.acct("acme")), BROWSER=helper)
        subprocess.run([helper, "https://claude.ai/settings/usage"], env=env, timeout=30)
        subprocess.run([helper, "https://Platform.Claude.com/oauth/authorize?x=1"], env=env, timeout=30)
        subprocess.run([helper, "http://localhost:3000/"], env=env, timeout=30)
        subprocess.run([helper, "https://evil.example/?u=https://claude.ai"], env=env, timeout=30)
        time.sleep(0.3)  # setsid -f returns before the stub logs
        lines = sb.stub_lines()
        chrome = [l for l in lines if l.startswith("chrome")]
        xdg = [l for l in lines if l.startswith("xdg-open")]
        self.assertEqual(len(chrome), 2, lines)
        self.assertTrue(all(f"--user-data-dir={sb.acct('acme') / 'browser'}" in l for l in chrome))
        self.assertEqual(len(xdg), 2, lines)
        self.assertTrue(all(l.endswith("BROWSER=unset") for l in xdg), xdg)

    def test_statusline_wrapper_labels_and_keeps_usage_separate(self):
        sb = self.sb
        sb.add(login=False)
        a = sb.acct("acme")
        (a / "statusline.cmd").write_text('cat > "$XDG_CACHE_HOME/got.json"; printf "line1\\nline2"')
        r = subprocess.run([str(sb.cca_home / "bin" / "statusline")], input='{"session_id":"s"}',
                           env=sb.env(CCA_ACCOUNT="acme", CCA_ACCOUNT_DIR=str(a)),
                           capture_output=True, text=True, timeout=30)
        self.assertIn("◆ acme", r.stdout)
        self.assertTrue(r.stdout.rstrip("\n").endswith("line1\nline2"), r.stdout)
        self.assertEqual((a / "cache" / "got.json").read_text(), '{"session_id":"s"}')

    def test_ls_shows_accounts_without_secrets(self):
        sb = self.sb
        sb.add()
        self._save_token()
        r = sb.run("ls")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("ops@acme.test", out)
        self.assertIn("me@default.test", out)
        for secret in (TOKEN, "SECRET"):
            self.assertNotIn(secret, out + r.stderr)

    def test_running_sessions_are_counted(self):
        sb = self.sb
        sb.add()
        p = subprocess.Popen([PY, str(CCA), "acme"], env=sb.env(FAKE_SESSION_SLEEP="20"),
                             cwd=sb.home, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 10
            while time.time() < deadline and not sb.records("session"):
                time.sleep(0.1)
            out = sb.run("ls").stdout
            row = next(l for l in out.splitlines() if " acme " in f" {l} ")
            self.assertIn(" 1 ", f" {row} ")
            r = sb.run("rm", "acme", "--yes")
            self.assertEqual(r.returncode, 1)
            self.assertIn("running", r.stderr)
        finally:
            p.kill()
            p.wait()

    def test_rm_deletes_the_account_and_its_mappings(self):
        sb = self.sb
        sb.add()
        proj = sb.root / "p"
        proj.mkdir()
        sb.run("map", "acme", str(proj))
        r = sb.run("rm", "acme", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(sb.acct("acme").exists())
        self.assertEqual(sb.run("which", str(proj)).stdout.strip(), "default")
        self.assertTrue((sb.default / "CLAUDE.md").exists())

    def test_doctor_flags_problems(self):
        sb = self.sb
        sb.add()
        sb.write_default_settings({"apiKeyHelper": "/bin/echo"})
        r = sb.run("doctor")
        self.assertEqual(r.returncode, 1)
        self.assertIn("apiKeyHelper", r.stderr)
        self.assertIn("no 1-year token", r.stderr)

    def test_login_closes_the_browser_it_opened(self):
        sb = self.sb
        sb.run("add", "acme", "--email", "ops@acme.test", "--no-login")
        r = sb.run("login", "acme", STUB_LINGER="30", FAKE_LOGIN_DELAY="0.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("chrome got TERM", sb.stub_lines())
        self.assertIn("Closed acme's browser window", r.stderr)

    def test_login_closes_a_chrome_that_hides_its_command_line(self):
        sb = self.sb
        sb.run("add", "acme", "--email", "ops@acme.test", "--no-login")
        r = sb.run("login", "acme", STUB_LINGER="30", STUB_TITLE="1", FAKE_LOGIN_DELAY="0.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("chrome got TERM", sb.stub_lines())
        self.assertIn("Closed acme's browser window", r.stderr)

    def test_a_browser_you_already_had_open_is_left_open(self):
        sb = self.sb
        sb.run("add", "acme", "--email", "ops@acme.test", "--no-login")
        env = sb.env(STUB_LINGER="30", STUB_TITLE="1")
        mine = subprocess.Popen([str(sb.bin / "google-chrome"), f"--user-data-dir={sb.acct('acme') / 'browser'}"],
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        self.addCleanup(lambda: (mine.kill(), mine.wait()))
        deadline = time.time() + 10
        while time.time() < deadline and not (sb.acct("acme") / "browser" / "SingletonLock").is_symlink():
            time.sleep(0.05)
        time.sleep(0.3)
        r = sb.run("login", "acme", STUB_LINGER="30", STUB_TITLE="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("chrome got TERM", sb.stub_lines())
        self.assertNotIn("Closed acme's browser window", r.stderr)

    def test_a_stale_browser_lock_is_ignored(self):
        sb = self.sb
        sb.run("add", "acme", "--email", "ops@acme.test", "--no-login")
        # a crashed browser's lock, whose pid now belongs to some other process
        other = subprocess.Popen(["sleep", "30"])
        try:
            lock = sb.acct("acme") / "browser" / "SingletonLock"
            lock.symlink_to(f"somehost-{other.pid}")
            r = sb.run("login", "acme")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = sb.run("rm", "acme", "--yes")  # closes the account's browser unconditionally
            self.assertEqual(r.returncode, 0, r.stderr)
            time.sleep(0.2)
            self.assertIsNone(other.poll(), "cca killed a process that wasn't the browser")
        finally:
            other.kill()
            other.wait()

    # --- the 1-year token, through a real pseudo-terminal

    def _token_run(self, steps=(), cols=120, **env):
        sb = self.sb
        return run_pty([PY, str(CCA), "token", "acme"], sb.env(**env), str(sb.home),
                       steps=steps, cols=cols)

    def test_token_is_read_off_the_screen_checked_and_saved(self):
        sb = self.sb
        sb.add()
        code, out = self._token_run()
        self.assertEqual(code, 0, out)
        tok = sb.acct("acme") / "token"
        self.assertEqual(tok.read_text().strip(), TOKEN)
        self.assertEqual(stat.S_IMODE(tok.stat().st_mode), 0o600)
        meta = json.loads((sb.acct("acme") / "account.json").read_text())
        self.assertTrue(meta["token"]["verified"])
        self.assertAlmostEqual(meta["token"]["expires"] - meta["token"]["created"], 365 * 86400, delta=5)
        check = sb.records("print")[-1]
        self.assertIn("cca-check-", check["env"]["CLAUDE_CONFIG_DIR"] or "")
        self.assertIsNone(check["env"]["BROWSER"])
        self.assertIn("--no-session-persistence", check["args"])
        st = sb.records("setup-token")[-1]
        self.assertEqual(st["env"]["CLAUDE_CONFIG_DIR"], str(sb.acct("acme") / "claude"))
        self.assertTrue(any("--user-data-dir=" in l for l in sb.stub_lines()))

    def test_token_on_a_narrow_terminal(self):
        self.sb.add()
        code, out = self._token_run(cols=60)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.sb.acct("acme") / "token").read_text().strip(), TOKEN)

    def test_token_paste_when_the_screen_cant_be_read(self):
        self.sb.add()
        code, out = self._token_run(steps=[("Paste the token here", TOKEN + "\n")], FAKE_SETUP_MODE="garbled")
        self.assertEqual(code, 0, out)
        self.assertIn("couldn't read the token", out)
        self.assertEqual((self.sb.acct("acme") / "token").read_text().strip(), TOKEN)

    def test_pasting_something_that_isnt_a_token(self):
        self.sb.add()
        code, out = self.sb_token_paste("not a token!\n")
        self.assertEqual(code, 1, out)
        self.assertIn("doesn't look like a token", out)
        self.assertFalse((self.sb.acct("acme") / "token").exists())
        self.assertEqual(self.sb.records("print"), [])  # never sent anywhere

    def sb_token_paste(self, typed):
        sb = self.sb
        return run_pty([PY, str(CCA), "token", "acme", "--paste"], sb.env(), str(sb.home),
                       steps=[("Paste the token here", typed)])

    def test_a_token_that_fails_the_check_is_not_saved(self):
        self.sb.add()
        code, out = self._token_run(steps=[("Save it anyway?", "n\n")], FAKE_VALID_TOKEN="something-else")
        self.assertEqual(code, 1, out)
        self.assertIn("didn't work", out)
        self.assertFalse((self.sb.acct("acme") / "token").exists())

    def test_organisation_policy_refusal(self):
        self.sb.add()
        code, out = self._token_run(FAKE_SETUP_MODE="refuse")
        self.assertEqual(code, 1, out)
        self.assertIn("doesn't allow 1-year tokens", out)
        self.assertFalse((self.sb.acct("acme") / "token").exists())

    def test_add_runs_sign_in_then_token_in_one_go(self):
        sb = self.sb
        code, out = run_pty([PY, str(CCA), "add", "acme", "--email", "ops@acme.test"],
                            sb.env(), str(sb.home), steps=[("Make a 1-year token now?", "y\n")])
        self.assertEqual(code, 0, out)
        self.assertIn("signed in as ops@acme.test", out)
        self.assertEqual((sb.acct("acme") / "token").read_text().strip(), TOKEN)
        self.assertIn("Ready.", out)
        self.assertIn("claude.ai/settings/claude-code", out)

    def test_add_without_the_token_when_you_say_no(self):
        sb = self.sb
        code, out = run_pty([PY, str(CCA), "add", "acme", "--email", "ops@acme.test"],
                            sb.env(), str(sb.home), steps=[("Make a 1-year token now?", "n\n")])
        self.assertEqual(code, 0, out)
        self.assertFalse((sb.acct("acme") / "token").exists())
        self.assertEqual(sb.records("setup-token"), [])


class SwitchTests(unittest.TestCase):
    """Choosing the account: @name, this terminal, the folder, the picker."""

    def setUp(self):
        self.sb = Sandbox()
        self.sb.add("acme", "ops@acme.test")
        self.sb.add("globex", "dev@globex.test")
        self.mapped = self.sb.root / "acme-site"
        self.free = self.sb.root / "free"
        self.mapped.mkdir()
        self.free.mkdir()
        self.sb.run("map", "acme", str(self.mapped))

    def tearDown(self):
        self.sb.cleanup()

    def plain(self, *args, cwd=None, **env):
        """What plain `claude` does through the shell function."""
        before = len(self.sb.records("session"))
        r = self.sb.run("run", "--auto", "--", *args, cwd=cwd or self.free, **env)
        sessions = self.sb.records("session")
        return r, (sessions[-1] if len(sessions) > before else None)

    def test_the_folder_decides_by_default(self):
        r, s = self.plain(cwd=self.mapped)
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        self.assertIn("folder", r.stderr)
        r, s = self.plain()
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertEqual(r.stderr, "")

    def test_at_name_wins_for_one_session(self):
        r, s = self.plain("@globex", "-c", cwd=self.mapped)
        self.assertEqual((s["env"]["CCA_ACCOUNT"], s["args"]), ("globex", ["-c"]))
        r, s = self.plain("@default", cwd=self.mapped)
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertEqual(s["args"], [])

    def test_memory_base_is_the_shared_folder(self):
        # An account's projects folder is a link to ~/.claude/projects, so its
        # memory resolves outside the memory folder Claude Code allows itself:
        # cca points the memory base at ~/.claude, with no link on the way.
        r, s = self.plain("@acme")
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        self.assertEqual(s["env"]["CLAUDE_CODE_REMOTE_MEMORY_DIR"],
                         str((self.sb.default / "projects").resolve().parent))
        # never carried into the default account, or kept when the link is gone
        r, s = self.plain("@default", CLAUDE_CODE_REMOTE_MEMORY_DIR="/x", CCA_ACCOUNT="acme")
        self.assertIsNone(s["env"]["CLAUDE_CODE_REMOTE_MEMORY_DIR"])
        link = self.sb.acct("acme") / "claude" / "projects"
        link.unlink()
        (link / "own-project").mkdir(parents=True)  # its own projects, so cca leaves it unshared
        r, s = self.plain("@acme", CLAUDE_CODE_REMOTE_MEMORY_DIR="/x")
        self.assertIsNone(s["env"]["CLAUDE_CODE_REMOTE_MEMORY_DIR"])

    def test_at_default_from_inside_an_account_session(self):
        r, s = self.plain("@default", "--model", "x", cwd=self.mapped,
                          CLAUDE_CONFIG_DIR=str(self.sb.acct("acme") / "claude"), CCA_ACCOUNT="acme",
                          CLAUDE_CODE_OAUTH_TOKEN="acme-token", CLAUDECODE="1")
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertIsNone(s["env"]["CCA_ACCOUNT"])
        self.assertIsNone(s["env"]["CLAUDE_CODE_OAUTH_TOKEN"])

    def test_a_mistyped_at_name_is_refused_with_the_way_out(self):
        r, s = self.plain("@acmee")
        self.assertEqual(r.returncode, 1)
        self.assertIsNone(s)
        self.assertIn("command claude @acmee", r.stderr)
        self.assertIn("@acme", r.stderr)

    def test_prompts_that_start_with_at_pass_through(self):
        (self.free / "notes.md").write_text("x")
        r, s = self.plain("@notes.md")
        self.assertEqual(s["args"], ["@notes.md"])
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        r, s = self.plain("@src/x.ts fix this")
        self.assertEqual(s["args"], ["@src/x.ts fix this"])

    def test_this_terminals_choice(self):
        r, s = self.plain(cwd=self.mapped, CCA_USE="globex")
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "globex")
        self.assertIn("not 'acme'", r.stderr)  # says it overrides the folder
        self.assertIsNone(s["env"]["CCA_USE"])  # never passed on
        r, s = self.plain(CCA_USE="acme")
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        r, s = self.plain(cwd=self.mapped, CCA_USE="default")
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertIsNone(s["env"]["CCA_USE"])
        r, s = self.plain(cwd=self.mapped, CCA_USE="")
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        r, s = self.plain("@acme", CCA_USE="globex")
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")

    def test_a_removed_account_as_this_terminals_choice_fails_closed(self):
        r, s = self.plain(cwd=self.mapped, CCA_USE="gone")
        self.assertEqual(r.returncode, 1)
        self.assertIsNone(s)
        self.assertIn("'gone', which no longer exists", r.stderr)
        self.assertIn("cca use --off", r.stderr)
        self.assertFalse((self.sb.cca_home / "accounts" / "gone").exists())

    def test_inside_a_claude_session_it_stays_put(self):
        r, s = self.plain("--print-ish", "hi", cwd=self.mapped, CLAUDECODE="1", CCA_USE="globex", CCA_SHELL="77")
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertIsNone(s["env"]["CCA_USE"])
        self.assertIsNone(s["env"]["CCA_SHELL"])  # a nested session can't close the terminal's
        self.assertEqual(s["args"], ["--print-ish", "hi"])

    def test_which_says_why(self):
        r = self.sb.run("which", cwd=self.mapped)
        self.assertEqual(r.stdout.strip(), "acme")
        self.assertIn("folder", r.stderr)
        r = self.sb.run("which", cwd=self.mapped, CCA_USE="globex")
        self.assertEqual(r.stdout.strip(), "globex")
        self.assertIn("this terminal", r.stderr)
        r = self.sb.run("which", cwd=self.free)
        self.assertEqual(r.stdout.strip(), "default")
        r = self.sb.run("which", cwd=self.mapped, CLAUDECODE="1")
        self.assertEqual(r.stdout.strip(), "default")
        self.assertIn("inside a Claude session", r.stderr)
        r = self.sb.run("which", cwd=self.free, CLAUDE_CONFIG_DIR=str(self.sb.acct("globex") / "claude"))
        self.assertEqual(r.stdout.strip(), "globex")
        self.assertIn("CLAUDE_CONFIG_DIR", r.stderr)

    def test_ls_marks_the_account_used_here(self):
        out = self.sb.run("ls", cwd=self.mapped, CCA_USE="globex").stdout
        row = next(l for l in out.splitlines() if " globex " in f" {l} ")
        self.assertTrue(row.lstrip().startswith("●"), out)
        self.assertIn("this terminal", out)

    def test_cca_use_needs_the_shell_function(self):
        r = self.sb.run("use", "acme")
        self.assertEqual(r.returncode, 1)
        self.assertIn("cca setup-shell", r.stderr)
        self.assertEqual(self.sb.run("use", "--check", "acme").returncode, 0)
        self.assertEqual(self.sb.run("use", "--check", "nope").returncode, 1)

    def test_zsh_terminal_choice_is_never_exported(self):
        if not shutil.which("zsh"):
            self.skipTest("zsh not installed")
        sb = self.sb
        self.assertEqual(sb.run("setup-shell").returncode, 0)
        snippet = sb.cca_home / "shell" / "cca.zsh"
        script = f"""
source {snippet}
cd {self.mapped}
cca use globex || exit 9
claude --one
printenv CCA_USE >/dev/null && echo EXPORTED
command claude --two
claude @acme --three
cca use nope && exit 8
print -r -- "still=$CCA_USE"
cca use --off
claude --four
cd {self.free}
claude --five
"""
        r = subprocess.run(["zsh", "-f", "-c", script], env=sb.env(), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("EXPORTED", r.stdout)
        self.assertIn("still=globex", r.stdout)
        one, two, three, four, five = sb.records("session")[-5:]
        self.assertEqual((one["args"], one["env"]["CCA_ACCOUNT"]), (["--one"], "globex"))
        self.assertIsNone(one["env"]["CCA_USE"])
        self.assertEqual(two["args"], ["--two"])
        self.assertIsNone(two["env"]["CLAUDE_CONFIG_DIR"])
        self.assertIsNone(two["env"]["CCA_USE"])
        self.assertEqual((three["args"], three["env"]["CCA_ACCOUNT"]), (["--three"], "acme"))
        self.assertEqual((four["args"], four["env"]["CCA_ACCOUNT"]), (["--four"], "acme"))
        self.assertEqual(five["args"], ["--five"])
        self.assertIsNone(five["env"]["CLAUDE_CONFIG_DIR"])

    def test_bash_snippet_works_the_same(self):
        sb = self.sb
        sb.run("which")  # any command writes the snippets
        snippet = sb.cca_home / "shell" / "cca.bash"
        script = f"""
source {snippet}
cd {self.mapped}
cca use globex || exit 9
claude --one
printenv CCA_USE >/dev/null && echo EXPORTED
claude @acme --two
cca use --off
claude --three
"""
        r = subprocess.run(["bash", "--norc", "-c", script], env=sb.env(), capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("EXPORTED", r.stdout)
        one, two, three = sb.records("session")[-3:]
        self.assertEqual(one["env"]["CCA_ACCOUNT"], "globex")
        self.assertEqual(two["env"]["CCA_ACCOUNT"], "acme")
        self.assertEqual(three["env"]["CCA_ACCOUNT"], "acme")  # the folder's account again

    # --- the picker, through a real pseudo-terminal

    def pick(self, steps, *args, cwd=None):
        sb = self.sb
        argv = [PY, str(CCA), *args]
        # wide, so long temp paths (macOS: /private/var/folders/…) aren't cut short
        return run_pty(argv, sb.env(), str(cwd or self.free), steps=steps, timeout=30, cols=220)

    def test_picker_arrow_down_and_enter(self):
        # rows: default, acme, globex; this folder uses default, so it starts there
        code, out = self.pick([("quit", "\x1b[B"), ("quit", "\r")])
        self.assertEqual(code, 0, out)
        s = self.sb.records("session")[-1]
        self.assertEqual((s["env"]["CCA_ACCOUNT"], s["args"]), ("acme", []))

    def test_picker_starts_on_the_account_used_here(self):
        code, out = self.pick([("quit", "\r")], cwd=self.mapped)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sb.records("session")[-1]["env"]["CCA_ACCOUNT"], "acme")

    def test_picker_continue_the_last_chat_on_another_account(self):
        code, out = self.pick([("quit", "3"), ("quit", "c")], "@", "--model", "x", cwd=self.mapped)
        self.assertEqual(code, 0, out)
        s = self.sb.records("session")[-1]
        self.assertEqual((s["env"]["CCA_ACCOUNT"], s["args"]), ("globex", ["--continue", "--model", "x"]))

    def test_picker_resume_picks_an_older_chat(self):
        code, out = self.pick([("quit", "1"), ("quit", "r")])
        self.assertEqual(code, 0, out)
        s = self.sb.records("session")[-1]
        self.assertEqual((s["env"]["CCA_ACCOUNT"], s["args"]), ("acme", ["--resume"]))

    def test_options_alone_ask_for_the_account_first(self):
        # `cca -r`: which account, then Claude's own list of conversations
        for args, key, starts in (("-r",), "\r", ["-r"]), (("-r",), "r", ["-r"]), (("-c",), "\r", ["-c"]), (
                ("--model", "x"), "c", ["--continue", "--model", "x"]), (("--", "--resume=abc"), "\r", ["--resume=abc"]):
            code, out = self.pick([("quit", "1"), ("quit", key)], *args)
            self.assertEqual(code, 0, out)
            s = self.sb.records("session")[-1]
            self.assertEqual((s["env"]["CCA_ACCOUNT"], s["args"]), ("acme", starts))
            shown = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)   # and it says what Enter does then
            title, enter = {"-r": ("Resume a chat in", "resume a chat   m"), "-c": ("Continue the last chat in", "continue last chat   m"),
                            "--resume=abc": ("Resume a chat in", "resume a chat   m")}.get(args[-1], ("Start Claude in", "start   c"))
            self.assertIn(f"{title} ", shown)
            self.assertIn(f"enter {enter}", shown)
        r = self.sb.run("-r")   # nobody there to choose: it says how to name the account instead
        self.assertIn("Choosing an account needs a terminal. Start one directly: cca <name>", r.stderr)
        self.assertNotIn("Did you mean", r.stderr)

    def test_picker_sign_in_then_back_to_the_list(self):
        logins = len(self.sb.records("login"))
        code, out = self.pick([("quit", "1"), ("quit", "l"), ("Make a 1-year token now?", "n\n"),
                               ("quit", "q")])
        self.assertEqual(code, 130, out)
        self.assertEqual(len(self.sb.records("login")), logins + 1)
        self.assertEqual(self.sb.records("login")[-1]["env"]["CCA_ACCOUNT"], "acme")
        self.assertIn("signed in as ops@acme.test", out)
        self.assertEqual(self.sb.records("session"), [])

    def test_picker_l_on_your_default_account_explains(self):
        code, out = self.pick([("quit", "l"), ("/login", "q")])   # (the cursor starts on it)
        self.assertEqual(code, 130, out)

    def test_picker_remembers_the_folder(self):
        code, out = self.pick([("quit", "3"), ("quit", "m"), ("now uses 'globex'", "q")])
        self.assertEqual(code, 130, out)
        self.assertEqual(self.sb.records("session"), [])
        self.assertEqual(self.sb.run("which", cwd=self.free).stdout.strip(), "globex")

    def test_picker_asks_before_replacing_a_mapping(self):
        code, out = self.pick([("quit", "3"), ("quit", "m"), ("Switch it to 'globex'? y/n", "n"),
                               ("Left it as it was", "\x1b")], cwd=self.mapped)
        self.assertEqual(code, 130, out)
        self.assertEqual(self.sb.run("which", cwd=self.mapped).stdout.strip(), "acme")

    def test_picker_escape_starts_nothing(self):
        code, out = self.pick([("quit", "\x1b")])
        self.assertEqual(code, 130, out)
        self.assertEqual(self.sb.records("session"), [])
        self.assertIn("\x1b[?25h", out)  # the cursor is back

    def test_offers_to_sign_in_when_an_account_cant_start(self):
        sb = self.sb
        p = sb.acct("acme") / "claude" / ".credentials.json"
        c = json.loads(p.read_text())
        c["claudeAiOauth"]["refreshTokenExpiresAt"] = (time.time() - 3600) * 1000
        p.write_text(json.dumps(c))
        code, out = run_pty([PY, str(CCA), "acme", "-c"], sb.env(), str(self.free),
                            steps=[("Sign in to 'acme' now?", "y\n"), ("Make a 1-year token now?", "n\n")],
                            timeout=30)
        self.assertEqual(code, 0, out)
        s = sb.records("session")[-1]
        self.assertEqual((s["env"]["CCA_ACCOUNT"], s["args"]), ("acme", ["-c"]))
        self.assertEqual(len(sb.records("login")), 3)  # two in setUp, one here

    # --- the global account

    def test_global_account_for_folders_without_a_mapping(self):
        sb = self.sb
        r = sb.run("global", "globex")
        self.assertEqual(r.returncode, 0, r.stderr)
        r, s = self.plain()
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "globex")
        self.assertIn("your global account, set with cca global", r.stderr)
        r, s = self.plain(cwd=self.mapped)          # a mapped folder keeps its account
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        r, s = self.plain(CCA_USE="default")        # this terminal's choice still wins
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertIn("Global account: 'globex'", sb.run("global").stderr)
        self.assertIn("every folder without a mapping", sb.run("ls").stdout)
        self.assertEqual(sb.run("global", "--off").returncode, 0)
        r, s = self.plain()
        self.assertIsNone(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertIn("no global account", sb.run("global").stderr)
        self.assertEqual(sb.run("global", "nope").returncode, 1)


# ------------------------------------------- inside a session: /account-*

USAGE = {"five_hour": {"used": 97, "resets_at": 0}, "seven_day": {"used": 40, "resets_at": 0}}


class UsageTests(unittest.TestCase):
    """Plan limits, read from what each account's status line saved."""

    def setUp(self):
        self.m = load_module()
        self.tmp = Path(tempfile.mkdtemp(prefix="cca-usage-"))
        self.acct = self.m.Account("x")
        self.acct.dir = self.tmp

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def usage(self, data, now=1000.0):
        f = self.tmp / "cache" / "summit" / "claude-usage.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(data if isinstance(data, str) else json.dumps(data))
        return self.m.plan_usage(self.acct, now=now)

    def test_windows_left_and_reset(self):
        u = self.usage({"five_hour": {"used": 91, "resets_at": 2000}, "seven_day": {"used": 5, "resets_at": 9000},
                        "updated": 900})
        self.assertEqual(u["five_hour"], {"left": 9, "resets": 2000})
        self.assertEqual(u["seven_day"], {"left": 95, "resets": 9000})
        self.assertEqual(u["updated"], 900)
        # a window whose reset time has passed is full again
        u = self.usage({"five_hour": {"used": 91, "resets_at": 500}, "seven_day": None, "updated": 400})
        self.assertEqual(u["five_hour"], {"left": 100, "resets": None})
        self.assertIsNone(u["seven_day"])  # this plan has no weekly limit

    def test_an_ended_window_is_full_and_nothing_seen_is_none(self):
        u = self.usage({"five_hour": None, "seven_day": {"used": 10, "resets_at": 5000},
                        "ended": {"five_hour": 800}, "updated": 900})
        self.assertEqual(u["five_hour"], {"left": 100, "resets": None})
        self.assertIsNone(self.usage({"five_hour": None, "seven_day": None, "updated": 900}))
        self.assertIsNone(self.usage("{broken"))
        self.assertIsNone(self.usage({"five_hour": {"used": -1}}))

    def wrapper(self, update):
        return subprocess.run(["bash", "-c", self.m.STATUSLINE_SH], input=json.dumps(update), text=True,
                              capture_output=True, env={**os.environ, "CCA_ACCOUNT_DIR": str(self.acct.dir),
                                                        "CCA_ACCOUNT": "x"})

    def test_limits_come_from_the_wrapper_and_keep_the_time_they_changed(self):
        # cca's status-line wrapper keeps the limits Claude Code sends; no status line of your own needed
        self.acct.dir.mkdir(parents=True, exist_ok=True)
        (self.acct.dir / "statusline.cmd").write_text("")
        limits = {"five_hour": {"used_percentage": 12.6, "resets_at": 4000},
                  "seven_day": {"used_percentage": 40, "resets_at": 9000}}
        r = self.wrapper({"session_id": "s", "model": {"id": "m"}, "rate_limits": limits, "cost": {"x": {"y": 1}}})
        self.assertIn("◆ x", r.stdout)
        saved = self.acct.dir / "cache" / "cca" / "limits.json"
        self.assertEqual(json.loads(saved.read_text()), limits)   # only the limits: no session details
        self.assertEqual(oct(saved.stat().st_mode & 0o777), "0o600")
        u = self.m.plan_usage(self.acct, now=1000)
        self.assertEqual(u["five_hour"], {"left": 88, "resets": 4000})
        self.assertEqual(u["seven_day"], {"left": 60, "resets": 9000})
        self.assertEqual(u["source"], "status line")
        # Claude Code redraws with the figures it last had: they aren't news, so their time stays
        os.utime(saved, (500, 500))
        self.wrapper({"session_id": "s", "rate_limits": limits})
        self.wrapper({"session_id": "s"})   # an update without limits leaves them alone
        self.assertEqual(saved.stat().st_mtime, 500)
        self.assertEqual(self.m.plan_usage(self.acct, now=1000)["updated"], 500)
        # new figures are news
        limits["seven_day"]["used_percentage"] = 41
        self.wrapper({"session_id": "s", "rate_limits": limits})
        self.assertGreater(saved.stat().st_mtime, 500)
        self.assertEqual(self.m.plan_usage(self.acct, now=1000)["seven_day"]["left"], 59)

    def test_a_status_lines_own_file_is_only_the_last_resort(self):
        # its "updated" is a redraw's time, so the wrapper's figures and live ones come first
        self.acct.dir.mkdir(parents=True, exist_ok=True)
        lim = self.acct.dir / "cache" / "cca" / "limits.json"
        lim.parent.mkdir(parents=True)
        lim.write_text(json.dumps({"seven_day": {"used_percentage": 40, "resets_at": 9000}}))
        os.utime(lim, (800, 800))
        self.assertEqual(self.usage({"five_hour": None, "seven_day": {"used": 5, "resets_at": 9000},
                                     "updated": 900})["seven_day"], {"left": 60, "resets": 9000})
        lim.unlink()
        self.assertEqual(self.m.plan_usage(self.acct, now=1000)["seven_day"], {"left": 95, "resets": 9000})

    def test_the_newer_of_live_and_status_line_figures_wins(self):
        d = self.acct.dir / "cache" / "cca"
        d.mkdir(parents=True)
        (d / "limits.json").write_text(json.dumps({"seven_day": {"used_percentage": 40, "resets_at": 9000}}))
        os.utime(d / "limits.json", (800, 800))
        live = {"five_hour": None, "seven_day": {"used": 100, "resets_at": 9000}, "updated": 900,
                "checked": 950, "error": "couldn't reach Anthropic", "retry": 1100}
        (d / "usage.json").write_text(json.dumps(live))
        u = self.m.plan_usage(self.acct, now=1000)
        self.assertEqual((u["seven_day"]["left"], u["source"], u["updated"]), (0, "live", 900))
        self.assertEqual(u["error"], "couldn't reach Anthropic")
        self.assertIn("couldn't check now: couldn't reach Anthropic", self.m.usage_details(u))
        os.utime(d / "limits.json", (990, 990))   # a reply since then
        u = self.m.plan_usage(self.acct, now=1000)
        self.assertEqual((u["seven_day"]["left"], u["source"]), (60, "status line"))
        # Anthropic saying a plan has neither limit isn't "not seen"
        (d / "usage.json").write_text(json.dumps({"five_hour": None, "seven_day": None, "updated": 999}))
        u = self.m.plan_usage(self.acct, now=1000)
        self.assertEqual(self.m.usage_text(u), "no 5-hour or weekly limit")
        self.assertEqual(self.m.usage_rank(u), 100)

    def test_cca_1_0s_status_file_becomes_just_its_limits(self):
        d = self.acct.dir / "cache" / "cca"
        d.mkdir(parents=True)
        (d / "status.json").write_text(json.dumps({"session_name": "private", "cwd": "/work",
                                                   "rate_limits": {"seven_day": {"used_percentage": 30}}}))
        os.utime(d / "status.json", (700, 700))
        u = self.m.plan_usage(self.acct, now=1000)
        self.assertEqual((u["seven_day"]["left"], u["updated"]), (70, 700))
        self.assertFalse((d / "status.json").exists())
        self.assertEqual(json.loads((d / "limits.json").read_text()), {"seven_day": {"used_percentage": 30}})

    def test_iso_times(self):
        self.assertEqual(self.m._iso_ts("2026-12-14T08:00:00.342713+00:00"), 1797235200)
        self.assertEqual(self.m._iso_ts("2026-12-14T13:00:00+05:00"), 1797235200)
        self.assertEqual(self.m._iso_ts("2026-12-14T08:00:00Z"), 1797235200)
        self.assertIsNone(self.m._iso_ts(None))
        self.assertIsNone(self.m._iso_ts("soon"))

    def test_text_names_both_windows_and_the_age(self):
        u = {"five_hour": {"left": 9, "resets": None}, "seven_day": {"left": 95, "resets": None},
             "updated": time.time() - 3 * 3600}
        self.assertEqual(self.m.usage_text(u), "5h 9% · week 95% left (3 h ago)")
        self.assertEqual(self.m.usage_text(None), "limits not seen yet")
        self.assertEqual(self.m.usage_rank(u), 9)


@unittest.skipUnless(sys.platform.startswith("linux"), "elsewhere the token goes through the environment")
class TakeoverTests(unittest.TestCase):
    """The 1-year token takes a sign-in's place before it ends, so nobody is asked for a code."""

    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def account(self, name="acme", days=2.0, token=TOKEN, verified=True, **meta):
        """An account `days` before its sign-in ends (0: Anthropic has ended it), with a 1-year token."""
        self.sb.add(name, f"ops@{name}.test", FAKE_LOGIN_DAYS=str(days or 1))
        a = self.sb.acct(name)
        if not days:
            self.end(name)
        if token:
            (a / "token").write_text(token + "\n")
            (a / "token").chmod(0o600)
            m = json.loads((a / "account.json").read_text())
            m["token"] = {"created": time.time(), "expires": time.time() + 300 * 86400, "verified": verified,
                          "valid_for": "1 year", **meta}
            (a / "account.json").write_text(json.dumps(m))
        return a

    def creds(self, name="acme"):
        return json.loads((self.sb.acct(name) / "claude" / ".credentials.json").read_text())

    def signin(self, name="acme"):
        return self.creds(name)["claudeAiOauth"]

    def edit(self, change, name="acme"):
        d = self.creds(name)
        change(d)
        (self.sb.acct(name) / "claude" / ".credentials.json").write_text(json.dumps(d))

    def end(self, name="acme"):
        """What Claude Code leaves of a sign-in Anthropic has ended."""
        self.edit(lambda d: d["claudeAiOauth"].update(accessToken="", refreshToken="", expiresAt=0,
                                                      loginEnded="time_limit"), name)

    def token(self, name="acme"):
        return json.loads((self.sb.acct(name) / "account.json").read_text())["token"]

    def run_(self, *args, **env):
        return self.sb.run(*args, **{"CCA_OFFLINE": "0", **env})

    def asked(self):
        return self.sb.records("print")

    def keep(self, how, name="acme", **env):
        """What cca's mod runs in a session on the account."""
        r = self.run_("keep", how, CLAUDE_CONFIG_DIR=str(self.sb.acct(name) / "claude"),
                      CLAUDE_CODE_SESSION_ID="11111111-2222-4333-8444-555555555555", CLAUDE_PID="1", **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def ending(self):
        """What an open session says when someone types: accounts that stop soon."""
        due = self.keep("--session").get("due", False)
        note = self.keep("--ending").get("note", "")
        self.assertEqual(due, bool(note))
        self.assertNotIn("due", self.keep("--session"))   # said once, in one session
        self.assertEqual(self.keep("--ending"), {})
        return note

    def test_an_account_that_stops_soon_is_named_once_each_time(self):
        self.account("acme", days=20, token=None)
        self.account("globex", days=8, token=None)
        told = self.sb.home / ".claude-accounts" / "cache" / "told.json"

        def passes(days):   # the end stays where it is and comes closer, and so does what cca noted about it
            self.edit(lambda d: d["claudeAiOauth"].update(
                refreshTokenExpiresAt=d["claudeAiOauth"]["refreshTokenExpiresAt"] - int(days * 86400 * 1000)), "globex")
            if told.exists():
                noted = json.loads(told.read_text())
                noted["globex"][0] -= int(days * 86400)
                told.write_text(json.dumps(noted))
        self.assertEqual(self.ending(), "")
        passes(1.5)   # 6.5 days to go
        note = self.ending()
        self.assertIn("'globex' stops in ", note)
        self.assertIn("its sign-in ends, and no 1-year token follows it. One sign-in settles it for a year: "
                      "/account-login globex", note)
        passes(1)
        self.assertEqual(self.ending(), "")
        for days in 3, 1.6, 0.8:   # again with 3 days, 1 day and 3 hours to go
            passes(days)
            self.assertIn("'globex' stops ", self.ending(), days)
        self.edit(lambda d: d["claudeAiOauth"].update(refreshTokenExpiresAt=int((time.time() + 28 * 86400) * 1000)), "globex")
        self.assertEqual(self.ending(), "")   # renewed: nothing to say, and next month it starts over
        passes(22)
        self.assertIn("'globex' stops ", self.ending())

    def test_a_token_ending_its_year_is_named_and_one_behind_a_sign_in_is_enough(self):
        self.account("acme", days=20, token=None)
        self.account("globex", days=2, expires=time.time() + 200 * 86400)   # its token takes over: nobody has to do a thing
        self.assertEqual(self.ending(), "")
        self.account("initech", days=0, expires=time.time() + 20 * 86400)
        self.assertIn("'initech' stops in 20 days", self.ending())
        self.assertNotIn("sign-in ends", self.ending() or "")

    def test_the_token_takes_over_before_the_sign_in_ends(self):
        a = self.account(verified=False)
        self.edit(lambda d: d.update(mcpOAuth={"server": {"accessToken": "mcp-SECRET"}}))
        was = self.signin()
        r = self.run_("acme", CLAUDE_CODE_PLUGIN_DIRS="/some/mod")
        self.assertEqual(r.returncode, 0, r.stderr)
        o = self.signin()
        self.assertEqual(o, {"accessToken": TOKEN, "refreshToken": None, "expiresAt": o["expiresAt"],
                             "scopes": ["user:inference"], "subscriptionType": "max",
                             "subscriptionTypeSource": "sign_in", "rateLimitTier": "default_claude_max_5x",
                             "accountUuid": was["accountUuid"], "organizationUuid": was["organizationUuid"]})
        self.assertAlmostEqual(o["expiresAt"] / 1000, self.token()["expires"], delta=1)
        self.assertEqual(self.creds()["mcpOAuth"], {"server": {"accessToken": "mcp-SECRET"}})
        f = a / "claude" / ".credentials.json"
        self.assertEqual((oct(f.stat().st_mode & 0o777), "\n" in f.read_text()), ("0o600", False))
        self.assertEqual([p.name for p in (a / "claude").glob("*.lock*")] + [p.name for p in a.glob("claude.lock")], [])
        # the session runs on it as its sign-in: nothing in the environment, nothing to warn about
        self.assertIsNone(self.sb.records("session")[-1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"])
        self.assertIn("so its 1-year token takes over", r.stderr)
        self.assertIn("1-year token until", r.stderr)
        self.assertNotIn("! ", r.stderr)
        self.assertNotIn(TOKEN, r.stdout + r.stderr)
        # it was asked about once, in the very shape it was saved in, without this session's mods
        self.assertEqual([x["signin"] for x in self.asked()], [o])
        self.assertEqual(self.asked()[0]["env"]["CLAUDE_CODE_PLUGIN_DIRS"], None)
        self.assertNotIn(str(a), self.asked()[0]["env"]["CLAUDE_CONFIG_DIR"])
        self.assertTrue(self.token()["verified"])
        self.assertNotIn("takes over", self.run_("acme").stderr)
        self.assertEqual(len(self.asked()), 1)   # and never again

    def test_a_sign_in_with_time_left_stays(self):
        self.account(days=4)
        before = self.creds()
        self.assertIn("sign-in until", self.run_("acme").stderr)
        self.assertEqual((self.creds(), self.asked()), (before, []))

    def test_a_token_anthropic_refuses_never_replaces_a_sign_in(self):
        self.account()
        before = self.creds()
        r = self.run_("acme", FAKE_VALID_TOKEN="another")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.creds(), before)
        self.assertIn("Anthropic no longer takes its 1-year token", r.stderr)
        self.assertEqual(len(self.asked()), 3)   # twice, and once the documented way; then not at every start
        self.run_("acme", FAKE_VALID_TOKEN="another")
        self.assertEqual(len(self.asked()), 3)
        self.assertIn("no longer accepted", self.run_("ls", CCA_OFFLINE="1").stdout)

    def test_a_refused_token_gets_another_chance_before_anyone_is_asked_for_a_code(self):
        self.account(days=0, refused=time.time() - 9000, checked=time.time() - 9000)
        self.assertEqual(self.run_("acme").returncode, 0)
        self.assertEqual(self.signin()["accessToken"], TOKEN)
        self.assertNotIn("refused", self.token())

    def test_with_no_answer_the_sign_in_stays_until_the_next_try(self):
        self.account()
        before = self.creds()
        self.assertEqual(self.run_("acme", FAKE_ANSWER="offline").returncode, 0)
        self.assertEqual((self.creds(), len(self.asked())), (before, 1))
        self.assertAlmostEqual(self.token()["retry"], time.time() + 900, delta=60)
        self.run_("acme")
        self.assertEqual((self.creds(), len(self.asked())), (before, 1))   # not at every start
        a = self.sb.acct("acme") / "account.json"
        m = json.loads(a.read_text())
        m["token"]["retry"] = time.time() - 1
        a.write_text(json.dumps(m))
        self.run_("acme")
        self.assertEqual(self.signin()["accessToken"], TOKEN)
        self.assertNotIn("retry", self.token())

    def test_a_sign_in_that_has_ended_goes_straight_on_a_token_that_worked_before(self):
        self.account(days=0)
        r = self.run_("acme", CCA_OFFLINE="1")   # no need to ask anyone
        self.assertEqual((r.returncode, self.asked()), (0, []), r.stderr)
        self.assertEqual((self.signin()["accessToken"], self.signin()["accountUuid"]), (TOKEN, "fake-account"))
        self.assertNotIn("loginEnded", self.signin())

    def test_a_token_at_its_weekly_limit_still_counts(self):
        self.account(verified=False)
        self.run_("acme", FAKE_ANSWER="limit")
        self.assertEqual(self.signin()["accessToken"], TOKEN)

    def test_any_command_looks_after_every_account(self):
        self.account()
        self.account("globex")
        self.account("initech", days=20)
        far = self.creds("initech")
        self.run_("which")
        end = time.time() + 20
        while time.time() < end and not all("since" in self.token(n) for n in ("acme", "globex")):
            time.sleep(0.1)
        self.assertEqual([self.signin(n)["accessToken"] for n in ("acme", "globex")], [TOKEN, TOKEN])
        self.assertEqual(self.creds("initech"), far)

    def test_a_sign_in_made_meanwhile_is_never_overwritten(self):
        a = self.account()
        m = load_module()
        m.CCA_HOME = self.sb.cca_home

        def signs_in_meanwhile(acct, timeout=75):
            self.edit(lambda d: d["claudeAiOauth"].update(accessToken="new", refreshToken="new",
                                                          refreshTokenExpiresAt=(time.time() + 28 * 86400) * 1000))
            return True, None, "ok"
        m.check_token = signs_in_meanwhile
        self.assertFalse(m.take_over(m.Account("acme")))
        self.assertEqual(self.signin()["refreshToken"], "new")
        self.assertEqual([p.name for p in a.rglob("*.lock") if p.is_dir()], [])

    def test_a_sign_in_being_renewed_is_left_alone(self):
        a = self.account()
        before = self.creds()
        m = load_module()
        m.CCA_HOME = self.sb.cca_home
        (a / "claude" / ".oauth_refresh.lock").mkdir()   # a session renewing it
        held = m.signin_held
        m.signin_held = lambda acct, wait=15: held(acct, 0.2)
        m.check_token = lambda acct, timeout=75: (True, None, "ok")
        self.assertFalse(m.take_over(m.Account("acme")))
        self.assertEqual(self.creds(), before)
        self.assertAlmostEqual(self.token()["retry"], time.time() + 60, delta=30)
        self.assertTrue((a / "claude" / ".oauth_refresh.lock").is_dir())

    def test_a_new_token_replaces_the_one_the_account_runs_on(self):
        self.account(days=0, token="sk-ant-oat01-" + "o" * 60)
        self.run_("acme", CCA_OFFLINE="1")
        self.assertTrue(self.signin()["accessToken"].endswith("ooo"))
        code, out = run_pty([PY, str(CCA), "token", "acme"], self.sb.env(CCA_OFFLINE="0"), str(self.sb.home))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.signin()["accessToken"], TOKEN)

    def test_a_sign_in_brings_an_account_back_from_its_token(self):
        self.account()
        self.run_("acme")
        r = self.run_("login", "acme", FAKE_LOGIN_CANCEL="1")
        self.assertIn("Sign-in didn't finish. 'acme' goes on with its 1-year token.", r.stderr)
        self.assertEqual(self.signin()["accessToken"], TOKEN)
        r = self.run_("login", "acme")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.signin()["refreshToken"], "fake-refresh-SECRET")
        self.assertNotIn("since", self.token())
        self.assertIn("sign-in until", self.run_("acme").stderr)

    def login(self, *args, valid=TOKEN, steps=(), **env):
        code, out = run_pty([PY, str(CCA), "login", "acme", *args],
                            self.sb.env(CCA_OFFLINE="0", FAKE_VALID_TOKEN=valid, **env), str(self.sb.home), steps=steps)
        self.assertEqual(code, 0, out)
        return out

    def test_one_code_renews_the_month_and_the_year(self):
        old = "sk-ant-oat01-" + "o" * 95
        both, month = f"{TOKEN},{old}", 30 * 86400
        a = self.account(days=20, token=old, created=time.time() - month, expires=time.time() + 365 * 86400 - month)
        out = self.login(valid=both)
        self.assertIn("Its 1-year token still works (until ", out)
        self.assertIn("Now the year, with the same code", out)
        self.assertNotIn("Make a 1-year token now?", out)   # its owner agreed to one before
        self.assertEqual((a / "token").read_text().strip(), TOKEN)
        self.assertGreater(self.token()["expires"], time.time() + 364 * 86400)
        self.assertEqual(self.signin()["refreshToken"], "fake-refresh-SECRET")   # the month first, the year after it
        out = self.login(valid=both)
        self.assertIn("Its 1-year token is new as well (until ", out)   # made this week: it stays
        self.assertEqual(len(self.sb.records("setup-token")), 1)

    def test_a_sign_in_on_an_account_that_runs_on_its_token_renews_both_too(self):
        old = "sk-ant-oat01-" + "o" * 95
        a = self.account(days=0, token=old, created=time.time() - 200 * 86400)
        self.run_("ls", FAKE_VALID_TOKEN=old)
        for _ in range(50):
            if self.signin()["accessToken"] == old:
                break
            time.sleep(0.1)
        out = self.login(valid=f"{TOKEN},{old}")
        self.assertIn("This sign-in lasts until", out)
        self.assertEqual((a / "token").read_text().strip(), TOKEN)
        self.assertEqual(self.signin()["refreshToken"], "fake-refresh-SECRET")
        self.assertNotIn("since", self.token())

    def test_a_new_token_that_doesnt_come_leaves_the_old_one(self):
        old = "sk-ant-oat01-" + "o" * 95
        a = self.account(days=20, token=old, created=time.time() - 30 * 86400)
        out = self.login(valid=old, steps=[("Enter to skip): ", "\n")], FAKE_SETUP_MODE="garbled")
        self.assertIn("No new token: 'acme' keeps the one it has, until ", out)
        out = self.login(valid=old, steps=[("Save it anyway?", "n\n")])   # Anthropic doesn't take the new one
        self.assertEqual((a / "token").read_text().strip(), old)
        self.assertNotIn("refused", self.token())
        self.login("--no-token", valid=old)   # only the month
        self.assertEqual((a / "token").read_text().strip(), old)

    def test_a_token_its_owner_revoked_is_asked_about_after_a_sign_in(self):
        a = self.account(days=20, token="sk-ant-oat01-" + "o" * 95, created=time.time() - 30 * 86400)
        out = self.login(steps=[("Make a 1-year token now?", "y\n")])
        self.assertIn("Anthropic no longer takes 'acme''s 1-year token.", out)
        self.assertNotIn("still works", out)
        self.assertEqual((a / "token").read_text().strip(), TOKEN)
        self.assertNotIn("refused", self.token())
        self.assertEqual(self.signin()["refreshToken"], "fake-refresh-SECRET")   # on its new sign-in, not the token

    def test_a_token_is_used_only_for_the_person_who_made_it(self):
        self.account(days=20)

        def row():
            return next(l for l in self.run_("ls", CCA_OFFLINE="1").stdout.splitlines() if " acme " in l)
        token = "until " + time.strftime("%b", time.localtime(self.token()["expires"]))
        self.assertIn(token, row())
        r = self.run_("login", "acme", "--email", "new@acme.test", FAKE_LOGIN_CANCEL="1")
        self.assertIn("Try again with: cca login acme --email new@acme.test", r.stderr)
        self.assertIn(token, row())   # nobody signed in, so nothing changed
        self.run_("login", "acme", "--email", "new@acme.test")
        self.assertIn("new@acme.test", row())
        self.assertNotIn(token, row())
        self.edit(lambda d: d["claudeAiOauth"].update(refreshTokenExpiresAt=(time.time() + 86400) * 1000))
        self.run_("ls")
        time.sleep(1)
        self.assertEqual(self.signin()["refreshToken"], "fake-refresh-SECRET")   # not the other person's token
        self.assertEqual(self.asked(), [])
        self.run_("login", "acme", "--email", "ops@acme.test")   # the one who made it is back
        self.assertIn(token, row())

    def test_a_changed_address_is_still_the_same_person(self):
        self.account(days=20)
        self.run_("login", "acme", FAKE_LOGIN_UUID="u-1")
        self.run_("login", "acme", "--email", "renamed@acme.test", FAKE_LOGIN_UUID="u-1")
        m = load_module()
        m.CCA_HOME = self.sb.cca_home
        self.assertIsNotNone(m.token_info(m.Account("acme")))
        self.assertIsNone(m.someone_else(m.Account("acme")))

    def test_a_login_typed_in_a_session_is_noticed_once(self):
        self.account(days=20, created=time.time() - 30 * 86400)
        self.assertNotIn("news", self.keep("--session"))

        def slash_login(days, email="ops@acme.test"):
            self.edit(lambda d: d["claudeAiOauth"].update(refreshToken=f"r{days}",
                                                          refreshTokenExpiresAt=(time.time() + days * 86400) * 1000))
            g = self.sb.acct("acme") / "claude" / ".claude.json"
            g.write_text(json.dumps({**json.loads(g.read_text()), "oauthAccount": {"emailAddress": email}}))
        slash_login(28)
        news = self.keep("--session")["news"]
        self.assertIn("'acme' is signed in again, until", news)
        self.assertIn("Its 1-year token is still the one from", news)
        self.assertIn("cca token acme", news)
        self.assertNotIn("news", self.keep("--session"))
        slash_login(29)
        self.assertIn("Anthropic no longer takes its 1-year token.", self.keep("--session", FAKE_VALID_TOKEN="x")["news"])
        # as somebody else: the account's token never takes that sign-in's place
        slash_login(30, "else@other.test")
        self.assertIn("'acme' is signed in as else@other.test now, but it's ops@acme.test's account",
                      self.keep("--session")["news"])
        slash_login(2, "else@other.test")
        self.run_("ls")
        time.sleep(1)
        self.assertEqual(self.signin()["refreshToken"], "r2")

    def test_a_login_typed_on_the_token_is_noticed_the_first_time_too(self):
        """An account that was moved to its token before cca kept track of sign-ins."""
        for email, says in (("ops@acme.test", "'acme' is signed in again, until"),
                            ("else@other.test", "'acme' is signed in as else@other.test now, but it's ops@acme.test's")):
            with self.subTest(email=email):
                a = self.account(created=time.time() - 30 * 86400)
                self.run_("acme")
                self.assertIsNone(self.signin()["refreshToken"])
                m = json.loads((a / "account.json").read_text())
                for k in ("signin_ends", "uuid"):
                    m.pop(k, None)
                self.assertIn("since", m["token"])
                m["token"].pop("of", None)
                (a / "account.json").write_text(json.dumps(m))
                self.assertNotIn("news", self.keep("--session"))
                self.edit(lambda d: d["claudeAiOauth"].update(refreshToken="r", expiresAt=(time.time() + 3600) * 1000,
                                                              refreshTokenExpiresAt=(time.time() + 28 * 86400) * 1000))
                g = a / "claude" / ".claude.json"
                g.write_text(json.dumps({**json.loads(g.read_text()), "oauthAccount": {"emailAddress": email}}))
                self.assertIn(says, self.keep("--session").get("news", ""))
                self.assertNotIn("news", self.keep("--session"))
                self.assertNotIn("since", self.token())
                self.assertEqual(self.run_("rm", "acme", "--yes").returncode, 0)

    # --- a Claude Code that changes how it keeps a sign-in

    def update_claude(self):
        """As if Claude Code had updated itself."""
        self.age = getattr(self, "age", 0) + 60
        os.utime(self.sb.bin / "claude", (time.time() - self.age,) * 2)

    def test_a_claude_code_that_ignores_a_saved_token_gets_it_the_documented_way(self):
        self.account(days=0)
        self.run_("acme")
        self.assertIsNone(self.sb.records("session")[-1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"])
        self.update_claude()
        r = self.run_("acme", FAKE_IGNORES_SAVED_TOKEN="1")
        self.assertEqual(self.sb.records("session")[-1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN, r.stderr)
        n = len(self.sb.records("auth-status"))
        self.run_("acme", FAKE_IGNORES_SAVED_TOKEN="1")
        self.assertEqual(len(self.sb.records("auth-status")), n)   # asked once per version
        self.assertEqual(self.sb.records("session")[-1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN)
        self.update_claude()   # and the next one takes it again
        self.run_("acme")
        self.assertIsNone(self.sb.records("session")[-1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"])

    def test_a_token_isnt_blamed_for_how_it_was_saved(self):
        self.account(days=0)
        self.run_("ls")
        for _ in range(50):
            if self.signin()["accessToken"] == TOKEN:
                break
            time.sleep(0.1)
        out = self.keep("--rescue", FAKE_IGNORES_SAVED_TOKEN="1")
        self.assertIn("/exit, then claude @acme -c goes on with it", out["note"])
        self.assertNotIn("again", out)
        self.assertNotIn("refused", self.token())
        self.run_("acme", FAKE_IGNORES_SAVED_TOKEN="1")
        self.assertEqual(self.sb.records("session")[-1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN)

    # --- the browser, which a token has no Claude in Chrome for

    def test_a_token_session_hears_about_playwright_cli_when_its_there(self):
        self.account(days=0)
        self.run_("acme")
        self.assertNotIn("playwright-cli", self.keep("--session")["tell"])
        self.assertIsNone(self.sb.records("session")[-1]["env"]["PLAYWRIGHT_CLI_SESSION"])
        tool = self.sb.bin / "playwright-cli"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
        self.assertIn("`playwright-cli attach --extension=chrome`", self.keep("--session")["tell"])
        self.run_("acme", PLAYWRIGHT_CLI_SESSION="claude-1")   # (started from another session)
        s = self.sb.records("session")[-1]
        self.assertEqual(s["env"]["PLAYWRIGHT_CLI_SESSION"], f"claude-{s['pid']}")
        self.assertEqual(s["env"]["PLAYWRIGHT_MCP_IDLE_TIMEOUT"], "1800000")
        self.assertEqual(s["env"]["PLAYWRIGHT_MCP_CDP_TIMEOUT"], "100000")   # time to click Allow
        self.run_("acme", PLAYWRIGHT_CLI_SESSION="mine", PLAYWRIGHT_MCP_IDLE_TIMEOUT="0",
                  PLAYWRIGHT_MCP_CDP_TIMEOUT="5")   # yours win
        s = self.sb.records("session")[-1]["env"]
        self.assertEqual((s["PLAYWRIGHT_CLI_SESSION"], s["PLAYWRIGHT_MCP_IDLE_TIMEOUT"], s["PLAYWRIGHT_MCP_CDP_TIMEOUT"]),
                         ("mine", "0", "5"))

    def test_a_token_session_is_sent_to_the_chrome_profile_with_the_extension(self):
        self.account(days=0)
        self.run_("acme")
        tool = self.sb.bin / "playwright-cli"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
        chrome = self.sb.home / ".config" / "google-chrome"

        def add(profile, extension="mmlmfjhmonkocbjadbfplnigmagldckm"):
            (chrome / profile / "Extensions" / extension / "0.7.0_0").mkdir(parents=True)

        def told():
            return self.keep("--session")["tell"]
        add("Default", "jambeljnbnfbkcpnoiaedcabbgmnnlcd")   # another extension, with a similar name
        add("Guest Profile")                                 # not one playwright-cli can join
        self.assertIn("`playwright-cli attach --extension=chrome`", told())
        self.assertIn("Playwright Extension is missing", told())
        (chrome / "Local State").write_text(json.dumps({"profile": {"info_cache": {
            "Default": {"name": "Jane"}, "Profile 3": {"name": "Globex", "user_name": "jane@globex.test"}}}}))
        add("Profile 3")
        one = told()
        self.assertIn('`playwright-cli attach --extension=chrome --profile-dir-name="Profile 3"`', one)
        self.assertNotIn("missing", one)
        self.assertNotIn("Default", one)
        self.assertIn("`playwright-cli detach --close-tabs`", one)
        add("Profile 12")
        two = told()                                         # it can't know which: Claude asks
        self.assertIn('--profile-dir-name="<folder>"`', two)
        self.assertIn("in 2 Chrome profiles: Profile 3, Profile 12. Ask the user which one", two)
        for text in (one, two):                              # whose profiles they are stays out of it
            self.assertNotRegex(text, "(?i)jane|globex")
        shutil.rmtree(chrome)
        add("Default")
        self.assertIn("`playwright-cli attach --extension=chrome`", told())
        self.assertNotIn("missing", told())
        self.assertNotIn("--profile-dir-name", told())

    def test_everything_says_it_runs_on_the_token(self):
        self.account()
        self.run_("acme")
        row = next(l for l in self.run_("ls", CCA_OFFLINE="1").stdout.splitlines() if " acme " in l)
        self.assertIn("on its 1-year token", row)
        r = self.run_("doctor", CCA_OFFLINE="1")
        self.assertIn("✓ On its 1-year token: acme.", r.stderr)
        self.assertRegex(r.stderr, r"The next account to need a sign-in is acme, on \w+ \d+ \d{4}")
        self.assertIn("All good.", r.stderr)
        # with `cca chrome`, Claude works in Chrome on a token too
        self.assertIn("Claude in Chrome, ", r.stderr)
        facts = lambda: next(r["facts"] for r in json.loads(self.run_("slash", "complete", CCA_OFFLINE="1").stdout)["rows"]
                             if r["name"] == "acme")
        self.assertIn("Chrome and connectors need a sign-in", facts())
        (self.sb.cca_home / "chrome.json").write_text(json.dumps({"server": "/x/cli.js", "node": "/x/node", "profiles": {
            "me": {"folder": "Default", "address": "extension://chrome/Default", "key": "k"}}}))
        self.assertNotIn("Claude in Chrome", self.run_("doctor", CCA_OFFLINE="1").stderr)
        self.assertIn("Connectors need a sign-in", facts())
        m = load_module()
        m.CCA_HOME = self.sb.cca_home
        self.assertEqual(m.account_state(m.Account("acme")), ("1-year token · 300 days left", "32"))
        row = next(r for r in m.account_rows() if r["name"] == "acme")
        self.assertTrue(any(f.startswith("on its 1-year token until") for f in row["facts"]), row)
        self.assertNotIn("needs", row)
        # old figures: why, except where it needs a sign-in, which its line says already
        acct, u = m.Account("acme"), {"updated": time.time() - 7200, "error": "no answer (cca login acme)"}
        li, ti = m.login_info(acct), m.token_info(acct)
        self.assertIn("limits as of 2 h ago, couldn't check now: no answer (cca login acme)",
                      m.account_facts(acct, li, ti, u, [], 0))
        li = {**li, "token": False, "expires": time.time() - 86400}
        self.assertIn("limits as of 2 h ago", m.account_facts(acct, li, None, u, [], 0))

    # --- its limits: a token can't ask for them, so they come with the answer to one word

    def test_its_limits_come_with_one_word_and_only_when_someone_looks(self):
        self.account()
        self.run_("acme")
        n = len(self.asked())
        self.run_("usage", "--json")   # a desktop card asks every few minutes
        self.run_("slash", "complete")   # every session does as it starts
        time.sleep(1)
        self.assertEqual(len(self.asked()), n)
        row = next(l for l in self.run_("usage").stdout.splitlines() if " acme " in l)
        self.assertIn("5h 94% · week 71% left", row)
        self.assertEqual(len(self.asked()), n + 1)
        rec = self.sb.acct("acme") / "cache" / "cca" / "usage.json"
        d = json.loads(rec.read_text())
        self.assertEqual((d["seven_day"], d["error"]), ({"used": 29, "resets_at": 4071427200}, None))
        d.update(checked=time.time() - 300, updated=time.time() - 300)
        rec.write_text(json.dumps(d))
        self.run_("usage")
        self.assertEqual(len(self.asked()), n + 1)   # fresh enough for a quarter of an hour
        d.update(checked=time.time() - 1200, updated=time.time() - 1200)
        rec.write_text(json.dumps(d))
        row = next(l for l in self.run_("usage", FAKE_ANSWER="limit").stdout.splitlines() if " acme " in l)
        self.assertIn("5h 94% · week 0% left", row)   # at a limit Anthropic names only that one
        d = json.loads(rec.read_text())
        d.update(checked=time.time() - 1200, updated=time.time() - 1200)
        rec.write_text(json.dumps(d))
        self.run_("usage")
        self.assertEqual(len(self.asked()), n + 2)   # nothing left until it resets: nothing to ask

    # --- a sign-in that ends while a session works (cca's mod runs these)

    def test_rescue_puts_the_token_in_and_the_session_carries_on(self):
        self.account(days=20)
        self.end()
        d = self.keep("--rescue")
        self.assertIn("'acme''s sign-in ended, so it runs on its 1-year token now", d["note"])
        self.assertIn("Carry on where you left off", d["again"])
        self.assertEqual(self.signin()["accessToken"], TOKEN)

    def test_rescue_of_a_token_its_owner_revoked_asks_for_one_sign_in(self):
        self.account()
        self.run_("acme")
        d = self.keep("--rescue", FAKE_VALID_TOKEN="another")
        self.assertIn("so it needs one new sign-in: /account-login acme", d["note"])
        self.assertNotIn("again", d)
        r = self.run_("acme", FAKE_VALID_TOKEN="another")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Anthropic no longer takes its 1-year token. Renew it with: cca login acme", r.stderr)
        self.assertEqual(self.keep("--rescue"), {"again": cca.RESCUE_PROMPT})   # it works after all

    def test_rescue_without_a_token_says_how_to_sign_in(self):
        self.account(days=20, token=None)
        self.end()
        d = self.keep("--rescue")
        self.assertIn("/account-login acme", d["note"])
        self.assertNotIn("again", d)

    def test_rescue_leaves_a_sign_in_that_renews(self):
        self.account(days=20)
        api = FakeAnthropic()
        self.addCleanup(api.close)
        api.refresh["fake-refresh-SECRET"] = (200, {"access_token": "new-access", "refresh_token": "new-refresh",
                                                    "expires_in": 28800})
        self.assertEqual(self.keep("--rescue", CCA_API_URL=api.url), {"again": cca.RESCUE_PROMPT})
        self.assertEqual((self.signin()["refreshToken"], self.asked()), ("new-refresh", []))
        # one Anthropic won't renew is over, whatever its date says
        d = self.keep("--rescue", CCA_API_URL=api.url)
        self.assertIn("runs on its 1-year token now", d["note"])
        self.assertEqual(self.signin()["accessToken"], TOKEN)

    def test_rescue_does_nothing_when_anthropic_cant_be_reached(self):
        self.account(days=20)
        before = self.creds()
        self.assertEqual(self.keep("--rescue", CCA_API_URL="http://127.0.0.1:9"), {})
        self.assertEqual(self.creds(), before)

    def test_a_dead_sign_in_the_limits_check_finds_is_replaced_too(self):
        self.account(days=20)
        self.edit(lambda d: d["claudeAiOauth"].update(expiresAt=0))
        api = FakeAnthropic()
        self.addCleanup(api.close)
        self.run_("usage", "--check", "acme", CCA_API_URL=api.url)
        self.assertEqual(self.signin()["accessToken"], TOKEN)
        d = json.loads((self.sb.acct("acme") / "cache" / "cca" / "usage.json").read_text())
        self.assertEqual((d["five_hour"]["used"], d["error"]), (6, None))

    def test_the_timer_says_what_the_sessions_account_runs_on(self):
        self.account(days=20)
        self.account("globex", days=20)
        self.assertEqual({k: v for k, v in self.keep("--session").items() if k != "note"},
                         {"account": "acme", "token": False})
        self.edit(lambda d: d["claudeAiOauth"].update(refreshTokenExpiresAt=(time.time() + 86400) * 1000))
        self.keep("--session")   # starts the takeover in the background
        end = time.time() + 20
        while time.time() < end and "since" not in self.token():
            time.sleep(0.1)
        d = self.keep("--session")
        self.assertTrue(d["token"])
        self.assertIn("sign-in was about to end, so it runs on its 1-year token now", d["note"])
        # what Claude is told there: the way back, and no word about any other account
        self.assertIn("can't use Claude in Chrome, claude.ai connectors, artifacts or Remote Control", d["tell"])
        self.assertLess(d["tell"].index("claude @<account> -c"), d["tell"].index("/account-login acme"))   # no code first
        self.assertNotIn("globex", d["tell"])
        r = self.run_("keep", "--session")   # a session on your default account
        self.assertEqual(json.loads(r.stdout), {})


class FakeAnthropic:
    """Anthropic's usage and sign-in endpoints, on this computer (CCA_API_URL)."""

    def __init__(self):
        import http.server
        import threading
        self.requests, self.tokens, self.refresh, self.refused, self.on_refresh = [], {}, {}, {}, None
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body, headers=()):
                data = json.dumps(body).encode()
                self.send_response(status)
                for k, v in [("Content-Type", "application/json"), ("Content-Length", str(len(data))), *headers]:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                token = self.headers.get("Authorization", "")[len("Bearer "):]
                fake.requests.append(("usage", token, {k.lower(): v for k, v in self.headers.items()}))
                if token in fake.refused:
                    status, headers = fake.refused[token]
                    return self.reply(status, {"type": "error"}, headers)
                if self.path != "/api/oauth/usage" or token not in fake.tokens:
                    return self.reply(401, {"type": "error", "error": {"type": "authentication_error"}})
                self.reply(200, fake.tokens[token])

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(("token", body, {k.lower(): v for k, v in self.headers.items()}))
                if fake.on_refresh:
                    fake.on_refresh()
                status, answer = fake.refresh.get(body.get("refresh_token"), (400, {"error": "invalid_grant"}))
                self.reply(status, answer)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def kinds(self):
        return [r[0] for r in self.requests]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def usage_answer(five=None, week=None):
    def w(used, at):
        return None if used is None else {"utilization": float(used), "utilization_precise": float(used),
                                          "resets_at": at, "limit_dollars": None, "locked_reason": None}
    return {"five_hour": w(five, "2099-01-01T05:00:00.123456+00:00"), "seven_day": w(week, "2099-01-07T00:00:00+00:00"),
            "seven_day_opus": None, "extra_usage": {"is_enabled": False}}


@unittest.skipUnless(sys.platform.startswith("linux"), "cca renews sign-ins only on Linux, where it knows Claude Code's lock")
class LiveCheckTests(unittest.TestCase):
    """Limits asked of Anthropic, renewing a sign-in exactly as Claude Code does."""

    def setUp(self):
        self.sb = Sandbox()
        self.api = FakeAnthropic()
        self.sb.add(login=False)
        self.cfg = self.sb.acct("acme") / "claude"

    def tearDown(self):
        self.api.close()
        self.sb.cleanup()

    def creds(self, access="old-access", refresh="old-refresh", hours=-1.0):
        data = {"claudeAiOauth": {"accessToken": access, "refreshToken": refresh,
                                  "expiresAt": int((time.time() + hours * 3600) * 1000),
                                  "refreshTokenExpiresAt": 1900000000000, "scopes": ["user:inference", "user:profile"],
                                  "subscriptionType": "max"},
                "mcpOAuth": {"server": {"accessToken": "mcp-SECRET"}}}
        f = self.cfg / ".credentials.json"
        f.write_text(json.dumps(data))
        f.chmod(0o600)

    def env(self):
        return {"CCA_API_URL": self.api.url, "CCA_OFFLINE": "0"}

    def check(self):
        return self.sb.run("usage", "--check", "acme", **self.env())

    def record(self):
        return json.loads((self.sb.acct("acme") / "cache" / "cca" / "usage.json").read_text())

    def leftovers(self):
        names = [".oauth_refresh.lock", ".oauth_refresh.lock.owner", ".storage-write.lock"]
        return ([n for n in names if (self.cfg / n).exists()] + [p.name for p in self.cfg.glob("*.tmp.*")]
                + (["claude.lock"] if (self.cfg.parent / "claude.lock").exists() else []))

    def test_an_expired_sign_in_is_renewed_under_claude_codes_lock_and_saved_its_way(self):
        self.creds()
        seen = {}

        def look():   # while the refresh is on the wire
            seen["locks"] = [(self.cfg / ".oauth_refresh.lock").is_dir(), (self.cfg.parent / "claude.lock").is_dir()]
            seen["owner"] = json.loads((self.cfg / ".oauth_refresh.lock.owner").read_text())

        self.api.on_refresh = look
        self.api.refresh["old-refresh"] = (200, {"access_token": "new-access", "refresh_token": "new-refresh",
                                                 "expires_in": 28800, "scope": "user:inference user:profile"})
        self.api.tokens["new-access"] = usage_answer(five=12, week=100)
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.api.kinds(), ["token", "usage"])
        self.assertEqual(self.api.requests[0][1], {"grant_type": "refresh_token", "refresh_token": "old-refresh",
                                                   "client_id": "9d1c250a-e61b-44d9-88ed-5944d1962f5e",
                                                   "scope": "user:inference user:profile"})
        self.assertEqual(seen["locks"], [True, True])
        owner = seen["owner"]
        self.assertTrue({"pid", "lockBirthtimeMs", "legacyLockBirthtimeMs", "parentPid"} <= set(owner), owner)
        if Path("/etc/machine-id").is_file():
            self.assertEqual(list(owner), ["pid", "procStart", "pidDomain", "pidSpace", "lockBirthtimeMs",
                                           "legacyLockBirthtimeMs", "parentPid"])
            self.assertTrue(owner["pidDomain"].startswith("linux:" + Path("/etc/machine-id").read_text().strip()))
        _kind, token, headers = self.api.requests[1]
        self.assertEqual((token, headers["anthropic-beta"]), ("new-access", "oauth-2025-04-20"))
        # saved the way Claude Code saves it: compact, same order, the rest of the file kept, mode 600
        raw = (self.cfg / ".credentials.json").read_text()
        self.assertNotIn("\n", raw)
        d = json.loads(raw)
        self.assertEqual(d["mcpOAuth"], {"server": {"accessToken": "mcp-SECRET"}})
        o = d["claudeAiOauth"]
        self.assertEqual(list(o), ["accessToken", "refreshToken", "expiresAt", "refreshTokenExpiresAt", "scopes",
                                   "subscriptionType"])
        self.assertEqual((o["accessToken"], o["refreshToken"], o["refreshTokenExpiresAt"]),
                         ("new-access", "new-refresh", 1900000000000))
        self.assertAlmostEqual(o["expiresAt"] / 1000, time.time() + 28800, delta=60)
        self.assertEqual(oct((self.cfg / ".credentials.json").stat().st_mode & 0o777), "0o600")
        self.assertEqual(self.leftovers(), [])
        rec = self.record()
        self.assertEqual((rec["five_hour"]["used"], rec["seven_day"]["used"], rec["error"]), (12, 100, None))
        self.assertEqual(rec["seven_day"]["resets_at"], 4071427200)
        out = self.sb.run("usage", "--cached").stdout
        self.assertIn("5h 88% · week 0% left", next(l for l in out.splitlines() if "acme" in l))

    def test_a_renewal_already_under_way_is_waited_for_and_used(self):
        self.creds()
        (self.cfg / ".oauth_refresh.lock").mkdir()   # a session renewing it right now
        self.api.tokens["their-access"] = usage_answer(week=50)
        p = subprocess.Popen([PY, str(CCA), "usage", "--check", "acme"], env=self.sb.env(**self.env()),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)
        self.creds(access="their-access", refresh="their-refresh", hours=8)
        (self.cfg / ".oauth_refresh.lock").rmdir()
        self.assertEqual(p.wait(30), 0)
        self.assertEqual(self.api.kinds(), ["usage"])   # never spent the refresh token a second time
        self.assertEqual(self.record()["seven_day"]["used"], 50)
        self.assertEqual(json.loads((self.cfg / ".credentials.json").read_text())["claudeAiOauth"]["refreshToken"],
                         "their-refresh")

    def test_a_refused_renewal_leaves_the_sign_in_alone_and_waits_before_trying_again(self):
        self.creds()
        before = (self.cfg / ".credentials.json").read_text()
        self.check()
        rec = self.record()
        self.assertIn("no longer works (cca login acme)", rec["error"])
        self.assertGreater(rec["retry"], time.time() + 3000)
        self.assertEqual((self.cfg / ".credentials.json").read_text(), before)
        self.assertEqual(self.leftovers(), [])
        r = self.sb.run("usage", **self.env())
        mine = [x for x in self.api.requests if x[1] in ("old-access", "old-refresh")
                or isinstance(x[1], dict) and x[1].get("refresh_token") == "old-refresh"]
        self.assertEqual(len(mine), 1)   # `cca usage` doesn't ask again before then
        self.assertIn("no longer works", next(l for l in r.stdout.splitlines() if "acme" in l))

    def test_a_fresh_sign_in_is_used_as_it_is_and_429_is_respected(self):
        self.creds(access="good", hours=5)
        self.api.refused["good"] = (429, [("Retry-After", "120")])
        self.check()
        rec = self.record()
        self.assertEqual(self.api.kinds(), ["usage"])
        self.assertIn("less often", rec["error"])
        self.assertAlmostEqual(rec["retry"], time.time() + 120, delta=20)

    def test_cca_usage_checks_live_waits_for_the_answer_and_not_again_within_a_minute(self):
        self.creds(access="good", hours=5)
        self.api.tokens["good"] = usage_answer(five=40, week=10)
        r = self.sb.run("usage", **self.env())
        self.assertIn("5h 60% · week 90% left", next(l for l in r.stdout.splitlines() if "acme" in l), r.stdout)
        asked = len(self.api.requests)
        self.sb.run("usage", **self.env())
        self.assertEqual(len(self.api.requests), asked)


class DaysLeftTests(unittest.TestCase):
    """`cca ls` and the pickers count a sign-in's days the same way."""

    def test_table_and_picker_agree(self):
        m = load_module()
        li = {"signed_in": True, "token": False, "expires": time.time() + 27.6 * 86400}
        self.assertTrue(m.describe_signin(li).endswith("(28d)"), m.describe_signin(li))
        self.assertEqual(m._left(li["expires"]), "28 days left")
        soon = time.time() + 5.5 * 3600
        self.assertEqual((m._left(soon), m._left(soon, short=True)), ("5 h left", "5h"))
        soon = time.time() + 25.5 * 60
        self.assertEqual((m._left(soon), m._left(soon, short=True)), ("25 min left", "25m"))


class TrustTests(unittest.TestCase):
    """The trust you gave a folder goes with the conversation to the account it
    moves to, so Claude doesn't stop there to ask again."""

    def setUp(self):
        self.m = load_module()
        self.m.count_sessions = lambda: {}
        self.tmp = Path(tempfile.mkdtemp(prefix="cca-trust-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def acct(self, name, projects, default=False):
        d = self.tmp / name
        d.mkdir()
        (d / ".claude.json").write_text(json.dumps({"userID": name, "projects": projects}))
        return SimpleNamespace(is_default=default, claude=d, global_json=d / ".claude.json")

    def test_the_nearest_trusted_folder_is_carried_and_nothing_else(self):
        yes = {"hasTrustDialogAccepted": True}
        frm = self.acct("a", {"/": yes, "/w": {**yes, "allowedTools": ["Bash"]}, "/w/p/q": yes})
        to = self.acct("b", {"/w": {"lastCost": 2}, "/x": {"hasTrustDialogAccepted": False}})
        self.m.carry_trust(frm, to, ["/w/p"])
        g = json.loads(to.global_json.read_text())
        self.assertEqual(g["projects"], {"/w": {"lastCost": 2, "hasTrustDialogAccepted": True},
                                         "/x": {"hasTrustDialogAccepted": False}})
        self.assertEqual(g["userID"], "b")

    @unittest.skipIf(os.name == "nt", "cca reads trust entries as POSIX paths")
    def test_trust_above_a_git_repository_doesnt_count_inside_it(self):
        # Claude Code (2.1.337) looks from the folder up to the top of its repository, no further
        yes = {"hasTrustDialogAccepted": True}
        repo, inner = self.tmp / "repo", self.tmp / "repo" / "src"
        inner.mkdir(parents=True)
        (repo / ".git").write_text("gitdir: elsewhere\n")  # a worktree's .git is a file
        self.assertEqual(self.m.git_root(str(inner)), str(repo))
        self.assertIsNone(self.m.git_root(str(self.tmp)))
        above = self.acct("above", {str(self.tmp): yes})
        self.assertFalse(self.m.folder_trusted(above, [str(inner)]))  # Claude would ask there
        self.assertTrue(self.m.folder_trusted(above, [str(self.tmp / "loose")]))
        # so the account it moves to gets the repository's own trust, though it trusts a folder above
        frm = self.acct("frm", {str(repo): yes})
        self.m.carry_trust(frm, above, [str(inner)])
        self.assertIs(json.loads(above.global_json.read_text())["projects"][str(repo)]["hasTrustDialogAccepted"],
                      True)
        self.assertTrue(self.m.folder_trusted(above, [str(inner)]))

    def test_left_alone(self):
        yes = {"hasTrustDialogAccepted": True}
        cases = (
            ({"/w": yes}, {"/": yes}, "/w/p"),           # already trusted there
            ({"/w": {"allowedTools": []}}, {}, "/w/p"),  # never trusted on the first account
            ({"/w": yes}, {}, "/wx"),                    # /w trusts /w/..., not /wx
        )
        for i, (frm_p, to_p, folder) in enumerate(cases):
            frm, to = self.acct(f"a{i}", frm_p), self.acct(f"b{i}", to_p)
            before = to.global_json.read_bytes()
            self.m.carry_trust(frm, to, [folder])
            self.assertEqual(to.global_json.read_bytes(), before, (frm_p, to_p, folder))
        frm = self.acct("src", {"/w": yes})
        mine = self.acct("mine", {}, default=True)  # your own ~/.claude.json
        busy = self.acct("busy", {})
        self.m.count_sessions = lambda: {str(busy.claude): 1}  # one of its sessions is running
        for to in (mine, busy):
            before = to.global_json.read_bytes()
            self.m.carry_trust(frm, to, ["/w"])
            self.assertEqual(to.global_json.read_bytes(), before, to.claude.name)


class CarryOnTests(unittest.TestCase):
    """/account-switch and friends: the session closes, and the conversation
    carries on in the same terminal (zsh function + `cca carry-on`)."""

    def setUp(self):
        if not shutil.which("zsh"):
            self.skipTest("zsh not installed")
        self.sb = Sandbox()
        self.sb.add("acme", "ops@acme.test")
        self.sb.add("globex", "dev@globex.test")
        self.work = self.sb.root / "work"
        self.work.mkdir()
        self.trust("acme", self.work)  # Claude runs in a folder its account trusts
        self.assertEqual(self.sb.run("setup-shell").returncode, 0)
        self.snippet = self.sb.cca_home / "shell" / "cca.zsh"
        self.once = self.sb.root / "ran-once"

    def tearDown(self):
        self.sb.cleanup()

    def trust(self, name, folder):
        p = self.sb.acct(name) / "claude" / ".claude.json"
        g = json.loads(p.read_text())
        g.setdefault("projects", {})[str(folder)] = {"hasTrustDialogAccepted": True}
        p.write_text(json.dumps(g))

    @staticmethod
    def moved(frm="acme", to="globex"):
        """The first message of a session a conversation carried on to."""
        return load_module().CARRY_PROMPT.format(frm=frm, to=to)

    def came_back(self, *says):
        """The conversation went back to acme with a message saying why."""
        (a, a_args, sid), (b, b_args, b_sid) = self.sessions()
        self.assertEqual((a, a_args, b, b_args[:2], b_sid), ("acme", [], "acme", ["--resume", sid], sid))
        self.assertEqual(len(b_args), 3, b_args)
        self.assertIn("The account switch didn't happen (", b_args[2])
        self.assertIn("This conversation is still on 'acme'. Choose another account or carry on here.", b_args[2])
        for s in says:
            self.assertIn(s, b_args[2])

    def zsh(self, body, steps=None, **env):
        """Run `body` in zsh with cca's shell setup, like a terminal. With
        steps, in a pseudo-terminal (for questions and the picker)."""
        script = f"source {self.snippet}\ncd {self.work}\n{body}\nprint -r -- \"rc=$? use=${{CCA_USE-unset}}\"\n"
        env = self.sb.env(**{"FAKE_RUN_ONCE": str(self.once), "FAKE_TRANSCRIPT": "1", **env})
        if steps is None:
            r = subprocess.run([shutil.which("zsh"), "-f", "-c", script], env=env, capture_output=True, text=True,
                               timeout=60)
            return r.returncode, r.stdout + r.stderr
        return run_pty([shutil.which("zsh"), "-f", "-c", script], env, str(self.work), steps=steps, timeout=60)

    def ran(self):
        """What the in-session command printed."""
        return self.once.read_text() if self.once.exists() else ""

    def sessions(self):
        return [(s["env"]["CCA_ACCOUNT"] or "default", s["args"], s["sid"]) for s in self.sb.records("session")]

    def test_switch_carries_the_same_conversation_on_to_the_other_account(self):
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes")
        (a, a_args, sid), (b, b_args, b_sid) = self.sessions()
        self.assertEqual((a, a_args), ("acme", []))
        # Claude Code sends the last argument as the first prompt, so Claude carries on by itself
        self.assertEqual((b, b_args, b_sid), ("globex", ["--resume", sid, self.moved()], sid))
        self.assertEqual(self.moved(), "This conversation just moved from Claude account 'acme' to 'globex'. "
                                       "Carry on where you left off.")
        self.assertIn("carries on as 'globex'", self.ran())
        self.assertIn("Carrying the conversation on to 'globex'", out)
        self.assertIn("carried on from 'acme'", out)  # the banner says why
        s1, s2 = self.sb.records("session")
        self.assertTrue(s1["env"]["CCA_SHELL"])
        self.assertEqual(s1["env"]["CCA_SHELL"], s2["env"]["CCA_SHELL"])
        self.assertIn(str(self.sb.cca_home / "mod"), s1["env"]["CLAUDE_CODE_PLUGIN_DIRS"])
        self.assertEqual(list((self.sb.cca_home / "run").iterdir()), [])  # the note is used up

    def test_the_folder_stays_trusted_on_the_account_it_moves_to(self):
        def trusted(name):
            g = json.loads((self.sb.acct(name) / "claude" / ".claude.json").read_text())
            return (g.get("projects", {}).get(str(self.work)) or {}).get("hasTrustDialogAccepted")
        busy = subprocess.Popen([str(self.sb.bin / "claude")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=self.sb.env(CLAUDE_CONFIG_DIR=str(self.sb.acct("globex") / "claude"),
                                                FAKE_SESSION_SLEEP="30", FAKE_LOG=str(self.sb.root / "busy.log")))
        try:
            time.sleep(0.5)
            # Claude switching on its own: Claude would stop at globex's trust question with nobody
            # there, and globex's running session keeps cca from writing its file, so nothing closes
            code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes", FAKE_AFTER_RUN="0")
            self.assertIn("Not switching, so this session stays open: 'globex' hasn't trusted", self.ran())
            self.assertIn("and one is", self.ran())  # says why cca can't copy it
            self.assertEqual([x[0] for x in self.sessions()], ["acme"])
            # /account-switch, typed by someone who can answer: it goes, and says what to answer
            self.once.unlink()
            code, out = self.zsh("claude @acme", FAKE_RUN="cca slash account-switch globex")
            self.assertIsNone(trusted("globex"))  # one of globex's sessions is running: its file is left alone
            sid = self.sessions()[1][2]
            self.assertIn("hasn't trusted this folder yet, so Claude asks first", out)  # so it says what to do
            self.assertIn(f"claude @acme --resume {sid}", out)
        finally:
            busy.kill()
            busy.wait()
        self.once.unlink()
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes")
        self.assertIs(trusted("globex"), True)
        self.assertNotIn("Claude asks first", out)
        self.assertEqual([x[0] for x in self.sessions()], ["acme", "acme", "globex", "acme", "globex"])

    def test_slash_command_through_the_snippet_inside_the_session(self):
        # the Bash tool loads your shell functions; inside a session they must
        # leave the session's own variables alone. /account-switch carries on by itself too.
        cmd = f"zsh -f -c 'source {self.snippet}; cca slash account-switch globex'"
        code, out = self.zsh("claude", FAKE_RUN=cmd)
        self.assertEqual([x[:2] for x in self.sessions()],
                         [("default", []), ("globex", ["--resume", self.sessions()[0][2], self.moved("default")])])

    def test_picker_in_the_terminal_when_no_account_is_named(self):
        code, out = self.zsh("claude @acme", steps=[("back to 'acme'", "\x1b[B"), ("back to 'acme'", "\r")],
                             FAKE_RUN="cca slash account-switch")
        names = [x[:2] for x in self.sessions()]
        self.assertEqual(names[1], ("globex", ["--resume", self.sessions()[0][2], self.moved()]), out)
        self.assertIn("Carry the conversation on as", out)

    def test_picker_quit_goes_back_to_the_same_conversation(self):
        code, out = self.zsh("claude @acme", steps=[("back to 'acme'", "q")], FAKE_RUN="cca slash account-switch")
        sid = self.sessions()[0][2]
        self.assertEqual([x[:2] for x in self.sessions()], [("acme", []), ("acme", ["--resume", sid])], out)
        self.assertIn("Back to the conversation on 'acme'", out)

    def test_nobody_at_the_picker_goes_back_and_says_why(self):
        # `cca switch` with no account, run by Claude: the list gives up after CARRY_WAIT
        code, out = self.zsh("claude @acme", steps=[], FAKE_RUN="cca switch", CCA_CARRY_WAIT="1")
        self.assertIn("back to 'acme' after 1 s without a key", out)
        self.came_back("nobody chose an account in the terminal within 1 s")

    def test_an_account_that_cant_start_sends_it_back(self):
        p = self.sb.acct("globex") / "claude" / ".credentials.json"
        p.unlink()  # globex isn't signed in, and has no token
        cmd = f"zsh -f -c 'source {self.snippet}; cca slash account-switch globex'"  # typed by a person
        code, out = self.zsh("claude @acme", FAKE_RUN=cmd)
        sid = self.sessions()[0][2]
        self.assertEqual([x[:2] for x in self.sessions()], [("acme", []), ("acme", ["--resume", sid])], out)
        self.assertIn("'globex' isn't signed in", out)

    def test_cca_switch_refuses_an_account_that_cant_start_and_the_session_stays_open(self):
        # Claude runs `cca switch`, often with nobody at the terminal to answer a sign-in question
        p = self.sb.acct("globex") / "claude" / ".credentials.json"
        p.unlink()
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes", FAKE_AFTER_RUN="0")
        self.assertIn("Not switching, so this session stays open: 'globex' isn't signed in", self.ran())
        self.assertEqual([x[0] for x in self.sessions()], ["acme"], out)  # nothing closed

    def test_the_conversation_keeps_its_effort_level(self):
        # `/effort max` lasts one session: the moved one starts at the same level
        code, out = self.zsh("claude @acme", FAKE_RUN="CLAUDE_EFFORT=max cca switch globex --yes --then 'Go on.'")
        sid = self.sessions()[0][2]
        self.assertEqual(self.sessions()[1][:2], ("globex", ["--resume", sid, "--effort", "max", "Go on."]), out)
        self.once.unlink()
        code, out = self.zsh("claude @acme", FAKE_RUN="CLAUDE_EFFORT=bogus cca switch globex --yes --then 'Go on.'")
        self.assertEqual(self.sessions()[3][:2], ("globex", ["--resume", self.sessions()[2][2], "Go on."]), out)

    def test_the_conversation_keeps_its_permission_mode(self):
        # --resume alone starts in the default mode, which asks before every command
        add = (r"""printf '{"permissionMode":"auto"}\n' >> """
               r""""$CLAUDE_CONFIG_DIR/projects/-fake-project/$CLAUDE_CODE_SESSION_ID.jsonl"; """)
        code, out = self.zsh("claude @acme", FAKE_RUN=add + "cca switch globex --yes --then 'Go on.'")
        sid = self.sessions()[0][2]
        self.assertEqual(self.sessions()[1][:2], ("globex", ["--resume", sid, "--permission-mode", "auto", "Go on."]),
                         out)
        self.once.unlink()  # bypassPermissions asks before it starts, so it isn't carried
        add = add.replace("auto", "bypassPermissions")
        code, out = self.zsh("claude @acme", FAKE_RUN=add + "cca switch globex --yes --then 'Go on.'")
        self.assertEqual(self.sessions()[3][:2], ("globex", ["--resume", self.sessions()[2][2], "Go on."]), out)

    def test_a_sign_in_nobody_answers_goes_back_and_says_why(self):
        # `cca switch` with no account: the one picked in the terminal needs a sign-in, and nobody
        # answers the question, so after CARRY_WAIT the conversation goes back saying why
        (self.sb.acct("globex") / "claude" / ".credentials.json").unlink()
        code, out = self.zsh("claude @acme", steps=[("back to 'acme'", "\x1b[B"), ("back to 'acme'", "\r")],
                             FAKE_RUN="cca switch", CCA_CARRY_WAIT="2")
        self.assertIn("Sign in to 'globex' now? [Y/n] (no answer in 2 s: no)", out)
        self.came_back("'globex' couldn't start: 'globex' isn't signed in")

    def test_after_account_switch_a_sign_in_nobody_answers_goes_back_quietly(self):
        # /account-switch, typed by someone who may have walked away: the sign-in offer gives up
        # after CARRY_WAIT too, and the conversation goes back as it was (no message: they typed it)
        (self.sb.acct("globex") / "claude" / ".credentials.json").unlink()
        code, out = self.zsh("claude @acme", steps=[], FAKE_RUN="cca slash account-switch globex", CCA_CARRY_WAIT="1")
        self.assertIn("Sign in to 'globex' now? [Y/n] (no answer in 1 s: no)", out)
        sid = self.sessions()[0][2]
        self.assertEqual([x[:2] for x in self.sessions()], [("acme", []), ("acme", ["--resume", sid])], out)

    def test_yes_needs_the_account(self):
        # --yes means nobody may be at the terminal, so there's nobody to pick one
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch --yes", FAKE_AFTER_RUN="0")
        self.assertIn("--yes needs the account", self.ran())
        self.assertEqual([x[0] for x in self.sessions()], ["acme"], out)

    def test_no_messages_yet_starts_fresh_there(self):
        # nothing to carry on, so no "carry on" either
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes", FAKE_TRANSCRIPT=None)
        self.assertEqual([x[:2] for x in self.sessions()], [("acme", []), ("globex", [])], out)
        self.assertIn("had no messages yet", out)

    def test_the_moved_session_starts_with_the_message_claude_left(self):
        # so the work goes on after a switch without anyone typing
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes --then 'Resume from the log.'")
        sid = self.sessions()[0][2]
        self.assertEqual(self.sessions()[1][:2], ("globex", ["--resume", sid, "Resume from the log."]), out)
        self.once.unlink()
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes --then ''")
        self.assertEqual(self.sessions()[3][:2], ("globex", ["--resume", self.sessions()[2][2]]), out)

    def test_a_message_that_looks_like_an_option_is_refused(self):
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes --then '--model x'", FAKE_AFTER_RUN="0")
        self.assertIn("--then takes a plain message", self.ran())
        self.assertEqual([x[0] for x in self.sessions()], ["acme"], out)  # nothing closed

    def test_another_organisation_asks_when_claude_did_it(self):
        # `cca switch` without --yes is what Claude itself would run
        self.sb.run("login", "globex", FAKE_LOGIN_ORG="Globex Inc")
        code, out = self.zsh("claude @acme", steps=[("Everything in it goes to that account", "n\n")],
                             FAKE_RUN="cca switch globex")
        self.assertIn("'globex' (Globex Inc)?", out)
        sid = self.sessions()[0][2]
        (a, a_args), (b, b_args) = [x[:2] for x in self.sessions()]
        self.assertEqual((a, a_args, b, b_args[:2]), ("acme", [], "acme", ["--resume", sid]), out)
        # Claude ran it, so the conversation comes back saying the switch didn't happen, and why
        self.assertEqual(len(b_args), 3, out)
        self.assertIn("The account switch didn't happen", b_args[2])
        self.assertIn("answered no to moving it to 'globex'", b_args[2])

    def test_nobody_answering_the_organisation_question_keeps_it_there(self):
        # Claude ran `cca switch` without --yes and nobody is at the terminal: after CARRY_WAIT
        # the conversation stays in its organisation, and Claude is told why
        self.sb.run("login", "globex", FAKE_LOGIN_ORG="Globex Inc")
        code, out = self.zsh("claude @acme", steps=[], FAKE_RUN="cca switch globex", CCA_CARRY_WAIT="1")
        self.assertIn("(no answer in 1 s: no)", out)
        self.came_back("moving it to 'globex', in another organisation, needs a yes in the terminal, "
                       "and nobody answered within 1 s")

    def test_switching_on_its_own_asks_nothing_across_organisations(self):
        self.sb.run("login", "globex", FAKE_LOGIN_ORG="Globex Inc")
        code, out = self.zsh("claude @acme", steps=[], FAKE_RUN="cca switch globex --yes --then 'Next: step 4.'")
        self.assertNotIn("Everything in it goes", out)
        self.assertEqual(self.sessions()[1][:2], ("globex", ["--resume", self.sessions()[0][2], "Next: step 4."]))

    def test_the_same_organisation_doesnt_ask(self):
        code, out = self.zsh("claude @acme", steps=[], FAKE_RUN="cca switch globex")  # a terminal, to ask in
        self.assertNotIn("Everything in it goes", out)
        self.assertEqual(self.sessions()[1][0], "globex")

    def test_only_a_session_cca_runs_inside_can_be_closed(self):
        # CLAUDE_PID must be an ancestor of cca itself, so nothing outside a
        # session (or in another one) can close it with borrowed variables
        m = load_module()
        child = subprocess.Popen(["sleep", "30"])
        try:
            env = {"CLAUDE_CODE_SESSION_ID": "0f0e7a3c-1111-2222-3333-444455556666", "CLAUDE_PID": str(child.pid),
                   "CCA_SHELL": str(os.getpid())}
            self.assertIsNone(m.Session(env).waiting_shell())
            env["CLAUDE_PID"] = str(os.getppid())  # a real ancestor, but its parent isn't CCA_SHELL
            self.assertIsNone(m.Session(env).waiting_shell())
        finally:
            child.kill()
            child.wait()

    def test_refuses_where_it_cant_carry_on(self):
        sb = self.sb
        r = sb.run("switch", "globex")
        self.assertEqual(r.returncode, 1)
        self.assertIn("inside a Claude session", r.stderr)
        # started without the shell setup: nothing waits to reopen it
        code, out = self.zsh("command cca acme", FAKE_RUN="CCA_SHELL= cca switch globex --yes", FAKE_AFTER_RUN="0")
        self.assertIn("can't reopen by itself", self.ran())
        self.assertIn("claude @globex --resume", self.ran())
        self.assertEqual(len(self.sessions()), 1)
        # a shell that isn't this session's parent
        self.once.unlink()
        code, out = self.zsh("claude @acme", FAKE_RUN="CCA_SHELL=1 cca switch globex --yes", FAKE_AFTER_RUN="0")
        self.assertIn("can't reopen by itself", self.ran())
        self.assertEqual(len(self.sessions()), 2)
        for cmd, says in (("cca switch acme", "already on 'acme'"), ("cca switch nope", "No account called 'nope'")):
            self.once.unlink()
            self.zsh("claude @acme", FAKE_RUN=cmd, FAKE_AFTER_RUN="0")
            self.assertIn(says, self.ran())
        self.assertEqual(len(self.sessions()), 4)
        self.assertFalse((sb.cca_home / "run").exists() and any((sb.cca_home / "run").iterdir()))

    def test_stale_or_foreign_notes_are_ignored(self):
        sb = self.sb
        run = sb.cca_home / "run"
        run.mkdir(exist_ok=True)
        note = {"v": 1, "action": "switch", "account": "globex", "session": "0f0e7a3c-1111-2222-3333-444455556666",
                "from": "acme", "confirmed": True, "created": time.time() - 3600}
        (run / "4242.json").write_text(json.dumps(note))
        r = sb.run("carry-on", "4242", CCA_SHELL="4242")
        self.assertEqual((r.returncode, sb.records("session")), (0, []))
        self.assertFalse((run / "4242.json").exists())
        note["created"] = time.time()
        (run / "4242.json").write_text(json.dumps(note))
        r = sb.run("carry-on", "4242", CCA_SHELL="5151")   # not this terminal's note
        self.assertEqual(sb.records("session"), [])
        (run / "4242.json").write_text(json.dumps(note))
        r = sb.run("carry-on", "4242", CCA_SHELL="4242")
        self.assertEqual(sb.records("session")[-1]["env"]["CCA_ACCOUNT"], "globex")

    def test_account_login_renews_then_carries_on(self):
        logins = len(self.sb.records("login"))
        code, out = self.zsh("claude @acme", steps=[("Make a 1-year token now?", "n\n")],
                             FAKE_RUN="cca slash account-login")
        self.assertEqual(len(self.sb.records("login")), logins + 1, out)
        self.assertEqual(self.sb.records("login")[-1]["env"]["CCA_ACCOUNT"], "acme")
        sid = self.sessions()[0][2]
        self.assertEqual(self.sessions()[1][:2], ("acme", ["--resume", sid]), out)

    def test_account_login_renews_the_year_too(self):
        old, a = "sk-ant-oat01-" + "o" * 95, self.sb.acct("acme")

        def renew(steps=(), **env):
            (a / "token").write_text(old + "\n")
            (a / "token").chmod(0o600)
            m = json.loads((a / "account.json").read_text())
            m["token"] = {"created": time.time() - 30 * 86400, "expires": time.time() + 335 * 86400, "verified": True,
                          "valid_for": "1 year"}
            (a / "account.json").write_text(json.dumps(m))
            self.once.unlink(missing_ok=True)
            before = len(self.sessions())
            code, out = self.zsh("claude @acme", steps=list(steps), FAKE_RUN="cca slash account-login", CCA_OFFLINE="0",
                                 FAKE_VALID_TOKEN=f"{TOKEN},{old}", **env)
            self.assertIn("Now the year, with the same code", out)
            (_, _, sid), back = self.sessions()[before:]
            self.assertEqual(back[:2], ("acme", ["--resume", sid]), out)   # the same conversation, either way
            return (a / "token").read_text().strip(), out
        self.assertEqual(renew()[0], TOKEN)
        for ctrl_c in ("\x03", "\x1b[99;5u"):   # as most terminals send it, and as kitty does
            with self.subTest(ctrl_c=ctrl_c):
                token, out = renew([("prompted", ctrl_c)], FAKE_SETUP_MODE="wait")   # (it draws no spaces)
                self.assertEqual(token, old)
                self.assertIn("No new token: 'acme' keeps the one it has, until ", out)
                self.assertNotIn("Paste the token here", out)

    def test_ctrl_c_is_known_in_every_shape_a_terminal_sends_it(self):
        m = load_module()
        for keys in (b"\x03", b"\x1b[99;5u", b"\x1b[99;133u", b"\x1b[99;5:1u", b"\x1b[99:67;5u", b"\x1b[1670::99;5u",
                     b"\x1b[27;5;99~", b"ab\x03"):
            self.assertTrue(m.CTRL_C_RE.search(keys), keys)
        for keys in (b"c", b"\x1b[99;1u", b"\x1b[99;6u", b"\x1b[99;5:3u", b"\x1b[118;5u", b"\x1b[200~99;5u\x1b[201~", b""):
            self.assertFalse(m.CTRL_C_RE.search(keys), keys)   # c, Ctrl-Shift-C (copy), letting go of it, Ctrl-V, a paste

    def test_account_add_then_carries_on(self):
        code, out = self.zsh("claude", steps=[("Make a 1-year token now?", "n\n")],
                             FAKE_RUN="cca slash account-add initech it@initech.test")
        self.assertTrue((self.sb.acct("initech") / "account.json").exists(), out)
        sid = self.sessions()[0][2]
        self.assertEqual(self.sessions()[1][:2], ("default", ["--resume", sid]), out)
        # a bad name is refused before anything closes
        self.once.unlink()
        self.zsh("claude", FAKE_RUN="cca slash account-add Bad!", FAKE_AFTER_RUN="0")
        self.assertIn("won't work as a name", self.ran())

    def test_account_use_sets_this_terminal_once_the_session_ends(self):
        body = "claude @acme\nprintenv CCA_USE >/dev/null && echo EXPORTED\nclaude"
        code, out = self.zsh(body, FAKE_RUN="cca slash account-use globex", FAKE_AFTER_RUN="0")
        self.assertIn("this terminal uses **globex**", self.ran())
        self.assertIn("use=globex", out)
        self.assertNotIn("EXPORTED", out)
        self.assertEqual([x[0] for x in self.sessions()], ["acme", "globex"])

    def test_no_screen_is_wider_than_the_window(self):
        # eleven accounts with long names and addresses, every kind of state among them
        m, now = load_module(), time.time()
        both = {"five_hour": {"left": 100, "resets": now + 17900}, "seven_day": {"left": 7, "resets": now + 6.9 * 86400}}
        rows = [{"name": f"client-number-{i}", "here": not i, "left": 7, "facts": [f"someone.with.a.long.name{i}@a-long-company-name.example",
                 "A Company With A Long Name", "Max", "signed in until Jan 23 2027, 1-year token until Nov 15 2027",
                 "used in ~/Documents/Projects/a-long-folder-name/and-one-in-it"], **(both if i % 4 else {}),
                 **({"needs": "sign-in ended"} if i == 8 else {"warn": "sign-in ends in 2 days"} if i == 5 else {"note": "12 sessions"})}
                for i in range(11)]
        for width in 60, 80, 101, 108, 200:
            lines = [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in m.show_rows(rows, width, "this folder")]
            self.assertLessEqual(max(map(len, lines)), width, width)
            shown = [l for l in lines if "client-number-" in l]
            self.assertEqual(len(shown), 11, width)
            for r, line in zip(rows, shown):   # what decides is never cut off
                self.assertIn(r["needs"] if "needs" in r else "7%" if "seven_day" in r else "limits not seen yet", line, width)
            picker = m.Picker.__new__(m.Picker)
            picker.mode, picker.origin, picker.idle, picker.msg, picker.ask = "start", None, 0, None, None
            picker.here, picker.sel, picker.names, picker.rows = "/a/long/path" * 9, 4, [r["name"] for r in rows], {r["name"]: r for r in rows}
            for picker.chat in None, "continue", "resume":
                lines = [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in picker.lines(width)]
                self.assertLess(max(map(len, lines)), width, width)   # (a full line would wrap)
                self.assertTrue(lines[0].endswith("a/long/path as"), lines[0])   # (the folder's end is what tells)
        # a narrow window drops the notes first, then the reset times, then the bars, and never the figures
        got = [m.row_columns(rows, w, 4, "this folder") for w in (200, 85, 62, 40)]
        self.assertEqual([(bool(bar), bool(reset), bool(note)) for _name, bar, reset, note in got],
                         [(True, True, True), (True, True, False), (True, False, False), (False, False, False)])
        help_ = re.sub(r"\x1b\[[0-9;]*m", "", self.sb.run("help").stdout)
        self.assertLessEqual(max(map(len, help_.splitlines())), 80)

    def test_time_left_and_bars(self):
        m = load_module()
        self.assertEqual([m.time_left(1000 + s, 1000) for s in (-5, 0, 30, 2520, 3600, 5040, 35999, 36000, 86400, 180000, 604800)],
                         ["", "", "1m", "42m", "1h", "1h 24m", "10h", "10h", "1d", "2d 2h", "7d"])
        for left, lit in (0, 0), (1, 1), (4, 1), (50, 5), (94, 9), (100, 10):   # something left always shows
            bar = m.bar_segments(left, 10)
            self.assertEqual((bar[0][0], bar[1][0]), ("━" * lit, "─" * (10 - lit)), left)
        self.assertEqual([m.bar_segments(x, 10)[0][1] for x in (50, 49, 20, 19)], ["32", "33", "33", "31"])

    def test_doctor_puts_what_needs_you_last_with_its_command(self):
        sb = self.sb
        (sb.acct("globex") / "claude" / ".credentials.json").unlink()
        r = sb.run("doctor")
        self.assertEqual(r.returncode, 1)
        said = [l for l in r.stderr.splitlines() if l]
        marks = [l[0] for l in said[:-1]]
        self.assertEqual(marks, sorted(marks, key="✓!✗".index), r.stderr)
        self.assertRegex(said[-2], r"^✗ globex: .* cca login globex$")
        self.assertEqual(said[-1], "1 problem.")
        self.assertIn("! acme: no 1-year token, so it stops when the sign-in ends. Make one: cca token acme", said)
        # your default account isn't fine either once its sign-in is over
        p = sb.default / ".credentials.json"
        d = json.loads(p.read_text())
        d["claudeAiOauth"].update(accessToken="", refreshToken="")
        p.write_text(json.dumps(d))
        self.assertRegex(sb.run("doctor").stderr, r"(?m)^! default, your default account: ")

    def test_usage_json_hands_desktop_widgets_every_account(self):
        sb = self.sb
        now = time.time()
        for name, used, ts in (("globex", 70, now - 60), ("acme", 10, now - 3600)):
            f = sb.acct(name) / "cache" / "summit" / "claude-usage.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"five_hour": None, "seven_day": {"used": used, "resets_at": now + 86400},
                                     "updated": ts}))
        r = sb.run("usage", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["latest"], "globex")   # its status line reported last
        rows = {a["name"]: a for a in d["accounts"]}
        self.assertEqual(set(rows), {"default", "acme", "globex"})
        self.assertEqual(rows["globex"]["seven_day"]["used"], 70)
        self.assertEqual(rows["globex"]["seven_day"]["left"], 30)
        self.assertIsNone(rows["globex"]["five_hour"])
        self.assertIsNone(rows["default"]["seven_day"])
        r = sb.run("usage")
        self.assertIn("globex", r.stdout)
        self.assertIn("week 30% left", r.stdout)

    def test_accounts_lists_limits_and_marks_this_conversation(self):
        sb = self.sb
        f = sb.acct("globex") / "cache" / "summit" / "claude-usage.json"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"five_hour": {"used": 20, "resets_at": time.time() + 3600},
                                 "seven_day": {"used": 70, "resets_at": time.time() + 86400},
                                 "updated": time.time()}))
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "0f0e7a3c-1111-2222-3333-444455556666",
               "CLAUDE_PID": "1", "CLAUDE_CONFIG_DIR": str(sb.acct("acme") / "claude")}
        r = sb.run("slash", "accounts", **env)
        self.assertEqual(r.returncode, 0, r.stdout)
        # a line for each, in a code block: this conversation's first, then the most left; the bars are true to scale
        said = [l for l in r.stdout.splitlines() if l.strip()]
        self.assertEqual((said[0], said[5]), ("```", "```"), r.stdout)
        self.assertEqual([l[3:].split()[0] for l in said[2:5]], ["acme", "globex", "default"])
        self.assertTrue(said[2].startswith("◆"), r.stdout)
        week, five = said[3].split("%")[1], said[3].split("%")[0]
        self.assertEqual([round(x.count("━") / (x.count("━") + x.count("─")), 1) for x in (five, week)], [0.8, 0.3])
        self.assertEqual(r.stderr, "")  # all on stdout, for the transcript
        # the choice the mod shows: most limit left first, and never fewer than two options
        r = sb.run("slash", "account-switch", CCA_ASK="1", **env)
        ask = json.loads(r.stdout)["ask"]
        self.assertEqual([o["value"] for o in ask["options"]], ["globex", "default"])
        self.assertIn("5h 80% · week 30% left", ask["options"][0]["label"])
        self.assertEqual(ask["typed"], "")
        ask = json.loads(sb.run("slash", "account-switch", "globx", CCA_ASK="1", **env).stdout)["ask"]
        self.assertEqual((ask["typed"], ask["near"]), ("globx", "globex"))
        self.assertEqual(ask["then"], ["slash", "account-switch", "--raw"])
        # one that needs a sign-in first comes last, whatever it has left; where you renew one, it's on top
        p = sb.acct("globex") / "claude" / ".credentials.json"
        d = json.loads(p.read_text())
        d["claudeAiOauth"].update(accessToken="", refreshToken="")
        p.write_text(json.dumps(d))
        for cmd, order in ("account-switch", ["default", "globex"]), ("account-login", ["acme", "globex"]):
            ask = json.loads(sb.run("slash", cmd, CCA_ASK="1", **env).stdout)["ask"]
            self.assertEqual([o["value"] for o in ask["options"]][:2], order)
        sb.run("rm", "globex", "--yes")
        ask = json.loads(sb.run("slash", "account-switch", CCA_ASK="1", **env).stdout)["ask"]
        self.assertEqual([o["value"] for o in ask["options"]], ["default", "--all-accounts"])

    def test_map_and_global_from_inside(self):
        sb = self.sb
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "0f0e7a3c-1111-2222-3333-444455556666",
               "CLAUDE_PID": "1", "CLAUDE_CONFIG_DIR": str(sb.acct("acme") / "claude")}
        r = sb.run("slash", "account-map", cwd=self.work, **env)   # this session's account
        self.assertIn("now uses **acme**", r.stdout)
        self.assertTrue(r.stdout.startswith("✓ "), r.stdout)  # drawn as Markdown in Claude
        self.assertEqual(sb.run("which", cwd=self.work).stdout.strip(), "acme")
        sb.run("slash", "account-map", "--raw", "--off", cwd=self.work, **env)
        self.assertEqual(sb.run("which", cwd=self.work).stdout.strip(), "default")
        sb.run("slash", "account-global", "--raw", "globex", **env)
        self.assertEqual(sb.run("which", cwd=self.work).stdout.strip(), "globex")

    def test_wrong_names_get_a_suggestion(self):
        sb = self.sb
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "0f0e7a3c-1111-2222-3333-444455556666",
               "CLAUDE_PID": "1", "CLAUDE_CONFIG_DIR": str(sb.acct("acme") / "claude")}
        # in Claude with the mod: the arrow-key choice, likeliest first
        r = sb.run("slash", "account-switch", "--raw", "globx", CCA_ASK="1", **env)
        ask = json.loads(r.stdout)["ask"]
        self.assertTrue(ask["question"].startswith("There's no account called 'globx'."), ask)
        self.assertEqual(ask["options"][0]["value"], "globex")
        # through the command files, or a terminal: the error says what you meant
        r = sb.run("slash", "account-map", "--raw", "acm", cwd=self.work, **env)
        self.assertIn("✗ No account called **acm**. Did you mean **acme**?", r.stdout)
        r = sb.run("login", "globexx")
        self.assertIn("Did you mean 'globex'?", r.stderr)
        r = sb.run("lss")
        self.assertIn("Did you mean `cca ls`?", r.stderr)

    def test_arrow_key_choice_pages_and_every_command_asks(self):
        sb = self.sb
        for n in ("a1", "a2", "a3", "a4"):
            sb.add(n, f"{n}@x.test")
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "0f0e7a3c-1111-2222-3333-444455556666",
               "CLAUDE_PID": "1", "CLAUDE_CONFIG_DIR": str(sb.acct("acme") / "claude"), "CCA_ASK": "1"}
        seen, page = [], "account-switch"
        args = ["slash", "account-switch"]
        for _ in range(5):
            ask = json.loads(sb.run(*args, **env).stdout)["ask"]
            self.assertLessEqual(len(ask["options"]), 4)
            values = [o["value"] for o in ask["options"]]
            seen += [v for v in values if not v.startswith("--")]
            more = [v for v in values if v.startswith("--page=")]
            if not more:
                break
            args = ["slash", "account-switch", "--raw", more[0]]
        self.assertEqual(sorted(seen), ["a1", "a2", "a3", "a4", "default", "globex"])  # all but this one
        for cmd in ("account-map", "account-global", "account-use", "account-login"):
            ask = json.loads(sb.run("slash", cmd, cwd=self.work, **env).stdout)["ask"]
            self.assertEqual(ask["then"], ["slash", cmd, "--raw"], cmd)
        ask = json.loads(sb.run("slash", "account-login", **env).stdout)["ask"]
        self.assertEqual(ask["options"][0]["value"], "acme")  # this conversation's own first
        r = sb.run("slash", "account-use", "--raw", "--cancel", **env)
        self.assertIn("Left as it was.", r.stdout)

    def test_typeahead_names(self):
        sb = self.sb
        env = {"CLAUDE_CONFIG_DIR": str(sb.acct("acme") / "claude")}
        p = sb.default / ".credentials.json"
        mine, d = p.read_text(), json.loads(p.read_text())
        d["claudeAiOauth"].update(accessToken="", refreshToken="")   # as Claude Code leaves a sign-in that ended
        p.write_text(json.dumps(d))
        d = json.loads(sb.run("slash", "complete", **env).stdout)
        self.assertEqual(d["current"], "acme")
        # the ones that need a sign-in last, never first: a name picked in passing should be one that works
        self.assertEqual([(n["name"], n["needs"]) for n in d["names"]],
                         [("acme", False), ("globex", False), ("default", True)])
        self.assertEqual(d["names"][0]["description"], "limits not seen yet")
        for n, used in ("acme", 80), ("globex", 10):   # and the most left first, as in the list
            kept = sb.acct(n) / "cache" / "cca" / "limits.json"
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_text(json.dumps({"five_hour": {"used_percentage": used, "resets_at": time.time() + 3600}}))
        d = json.loads(sb.run("slash", "complete", **env).stdout)
        self.assertEqual([n["name"] for n in d["names"]], ["globex", "acme", "default"])
        self.assertIn("━", d["names"][0]["description"])
        self.assertIn(" 90%", d["names"][0]["description"])
        # and the same for the panel, where this conversation's account is the first
        self.assertEqual([(r["name"], r["here"], "needs" in r) for r in d["rows"]],
                         [("acme", True, False), ("globex", False, False), ("default", False, True)])
        self.assertEqual((d["rows"][1]["five_hour"]["left"], d["rows"][1]["left"], d["rows"][2]["needs"]), (90, 90, "sign-in ended"))
        self.assertIn("ops@acme.test", d["rows"][0]["facts"])
        p.write_text(mine)
        d = json.loads(sb.run("slash", "complete", **env).stdout)
        self.assertEqual([n["needs"] for n in d["names"]], [False] * 3)

    def test_rename_an_account_and_your_default(self):
        sb = self.sb
        sb.run("map", "globex", str(self.work))
        r = sb.run("rename", "globex", "glx")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.run("which", cwd=self.work).stdout.strip(), "glx")  # the mapping came along
        self.assertFalse(os.path.lexists(sb.cca_home / "accounts" / "globex"))  # nothing running: no link
        self.assertEqual(json.loads((sb.acct("glx") / "account.json").read_text()).get("email"), "dev@globex.test")
        self.assertNotEqual(sb.run("rename", "glx", "acme").returncode, 0)  # taken
        # your default account only gets a name; ~/.claude stays where it is
        self.assertEqual(sb.run("rename", "default", "me-ks").returncode, 0)
        out = sb.run("ls").stdout
        self.assertIn("me-ks", out)
        self.assertNotIn(" default ", out)
        self.assertEqual(sb.run("map", "me-ks", str(self.work)).returncode, 0)
        self.assertEqual(sb.run("which", cwd=self.work).stdout.strip(), "default")
        self.assertIn("me-ks", sb.run("which", cwd=self.work).stderr + sb.run("ls").stdout)
        code, out = self.zsh("claude @me-ks")
        self.assertEqual(self.sessions()[-1][0], "default", out)
        self.assertEqual(sb.run("rename", "me-ks", "default").returncode, 0)
        self.assertIn(" default ", sb.run("ls").stdout)

    def test_rename_keeps_running_sessions_working(self):
        sb = self.sb
        busy = subprocess.Popen([str(sb.bin / "claude")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=sb.env(CLAUDE_CONFIG_DIR=str(sb.acct("globex") / "claude"),
                                           FAKE_SESSION_SLEEP="30", FAKE_LOG=str(sb.root / "busy.log")))
        try:
            time.sleep(0.5)
            self.assertEqual(sb.run("rename", "globex", "glx").returncode, 0)
            link = sb.cca_home / "accounts" / "globex"
            self.assertTrue(link.is_symlink())  # the running session's folder still works
            self.assertTrue((link / "claude").is_dir())
            self.assertNotIn("globex", sb.run("ls").stdout.split())  # but it isn't an account
        finally:
            busy.kill()
            busy.wait()
        sb.run("ls")
        self.assertFalse(os.path.lexists(sb.cca_home / "accounts" / "globex"))  # gone once it ended

    def test_the_mod_answers_the_commands_and_files_stand_in(self):
        sb = self.sb
        cmds = sb.default / "commands"
        mark = load_module().SLASH_MARK
        names = sorted(["accounts", "account-switch", "account-map", "account-global",
                        "account-use", "account-login", "account-add", "account-rename"])

        def there():
            return sorted(p.stem for p in cmds.glob("*.md"))
        self.assertEqual(there(), [])   # setup-shell saw that this Claude Code loads the mod
        ts = (sb.cca_home / "mod" / "hooks" / "register.ts").read_text()
        self.assertIn(json.dumps(os.path.realpath(CCA)), ts)
        for n in names:
            self.assertIn(f'"name": "{n}"', ts)
        self.assertNotRegex(ts, r"__[A-Z_]+__")   # every blank is filled in
        self.assertNotRegex(ts, r"\b(?:const|let|var|function) (?:on|next|\$)\b")   # Claude Code refuses these names
        # the files an older cca wrote go, since Claude Code would take those first and make them wait. Yours stay
        cmds.mkdir(exist_ok=True)
        (cmds / "accounts.md").write_text("my own\n")
        (cmds / "account-use.md").write_text("old\n" + mark + "\n")
        sb.run("which")
        self.assertEqual((there(), (cmds / "accounts.md").read_text()), (["accounts"], "my own\n"))
        # a Claude Code that refuses the mod gets the files, and they're kept up to date
        r = sb.run("doctor", FAKE_MOD_ERROR="modules../register.ts: no event is called that")
        self.assertIn("doesn't load in this Claude Code (modules../register.ts: no event is called that)", r.stderr)
        self.assertEqual((there(), (cmds / "accounts.md").read_text()), (names, "my own\n"))
        md = (cmds / "account-map.md").read_text()
        self.assertIn('argument-hint: "[account | --off]"', md)
        self.assertIn("disable-model-invocation: true", md)
        self.assertIn("!`cca slash account-map $ARGUMENTS`", md)
        (cmds / "account-use.md").write_text("old\n" + mark + "\n")
        sb.run("which")
        self.assertIn("!`cca slash account-use", (cmds / "account-use.md").read_text())
        sb.run("keep", "--session")   # a session that's still open with the mod doesn't take them away again
        self.assertEqual(there(), names)
        # the next Claude Code loads it: seen when a session starts, in the background
        sb.run("keep", "--mod")
        self.assertEqual(there(), ["accounts"])
        r = sb.run("setup-shell", "--remove")
        sb.run("doctor", FAKE_MOD_ERROR="no")
        self.assertEqual(there(), ["accounts"])  # stays off

    def test_the_mod_clears_an_older_ccas_files_in_an_open_session(self):
        cmds = self.sb.default / "commands"
        cmds.mkdir(exist_ok=True)
        (cmds / "account-use.md").write_text("old\n" + load_module().SLASH_MARK + "\n")
        (self.sb.cca_home / "cache" / "mod.json").unlink()   # this Claude Code hasn't been asked yet
        self.sb.run("keep", "--session")   # what the mod runs as it loads
        self.assertFalse((cmds / "account-use.md").exists())

    def test_a_new_claude_code_is_asked_about_the_mod_in_the_background(self):
        seen = self.sb.cca_home / "cache" / "mod.json"
        seen.unlink()
        asked = len(self.sb.records("validate"))
        self.sb.run("acme", CCA_OFFLINE="0")
        end = time.time() + 20
        while time.time() < end and not seen.exists():
            time.sleep(0.1)
        self.assertTrue(json.loads(seen.read_text())["loads"])
        self.assertEqual(len(self.sb.records("validate")), asked + 1)
        self.sb.run("run", "acme", CCA_OFFLINE="0")   # and not again
        time.sleep(0.5)
        self.assertEqual(len(self.sb.records("validate")), asked + 1)


class ChromeSetupTests(unittest.TestCase):
    """`cca chrome`, against a stand-in for Microsoft's server (test_portable has the tests of what it sets up)."""

    KEY = "Kk-_" * 10 + "abc"

    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        pkg = self.sb.root / "pw" / "node_modules"
        for name, text in (("@playwright/cli/playwright-cli.js", "#!/bin/sh\n"),
                           ("playwright/cli.js", (ROOT / "tests" / "fake_browser_server.py").read_text())):
            (pkg / name).parent.mkdir(parents=True)
            (pkg / name).write_text(text)
            (pkg / name).chmod(0o755)
        (self.sb.bin / "playwright-cli").symlink_to(pkg / "@playwright/cli/playwright-cli.js")
        (self.sb.bin / "node").write_text(f'#!/bin/sh\nexec "{PY}" "$@"\n')
        (self.sb.bin / "node").chmod(0o755)
        self.box = self.sb.root / "chrome.tabs"
        self.box.write_text(json.dumps({"key": self.KEY, "tabs": []}))
        self.chrome = self.sb.home / ("Library/Application Support/Google/Chrome" if sys.platform == "darwin" else ".config/google-chrome")
        self.saved, self.mod = self.sb.cca_home / "chrome.json", self.sb.cca_home / "mod"
        self.profile("Profile 1", "acme.test")

    def profile(self, folder, name):
        (self.chrome / folder / "Extensions" / "mmlmfjhmonkocbjadbfplnigmagldckm").mkdir(parents=True)
        info = cca.try_json(self.chrome / "Local State", {"profile": {"info_cache": {"Default": {"name": "Jane"}}}})
        info["profile"]["info_cache"][folder] = {"name": name}
        (self.chrome / "Local State").write_text(json.dumps(info))

    def cca(self, *args):
        return self.sb.run("chrome", *args, FAKE_CHROME=str(self.box))

    def set_up(self, *typed, args=()):
        code, out = run_pty([PY, str(CCA), "chrome", *args], self.sb.env(FAKE_CHROME=str(self.box)), self.sb.home,
                            [("skip this profile): ", t + "\n") for t in typed])
        self.assertNotIn(self.KEY, out)
        return code, out.replace("\r", "")

    def test_set_up_once_and_every_session_has_it(self):
        self.sb.add("acme")
        self.sb.run("run", "acme")
        self.assertIsNone(self.sb.records("session")[-1]["env"].get("CCA_OWN_CHROME"))
        code, out = self.set_up("hello", "x" * 43, "PLAYWRIGHT_MCP_EXTENSION_TOKEN=" + self.KEY)
        self.assertEqual(code, 0, out)
        self.assertIn("acme.test · Profile 1", out)
        self.assertIn("That isn't the key", out)
        self.assertIn("It didn't connect with that key", out)
        self.assertIn("✓ Claude works in acme.test now", out)
        self.assertTrue(any("--profile-directory=Profile 1 chrome-extension://" in l and "manage.html" in l
                            for l in self.sb.stub_lines()))
        self.assertEqual(stat.S_IMODE(self.saved.stat().st_mode), 0o600)
        saved = json.loads(self.saved.read_text())
        self.assertEqual(saved["profiles"]["acme.test"]["key"], self.KEY)
        self.assertEqual(saved["profiles"]["acme.test"]["address"], "extension://chrome/Profile 1")
        self.assertFalse((self.sb.cca_home / "chrome-try.json").exists())
        server = json.loads((self.mod / ".mcp.json").read_text())["mcpServers"]["chrome"]
        self.assertEqual(server["args"], ["-I", str(self.mod / "chrome.py"), str(self.saved)])
        for f in self.mod.rglob("*"):   # the key is in no file but that one
            self.assertFalse(f.is_file() and self.KEY in f.read_text(), f)
        self.assertTrue(os.access(self.mod / "chrome-start", os.X_OK))
        self.sb.run("run", "acme")
        self.assertEqual(self.sb.records("session")[-1]["env"].get("CCA_OWN_CHROME"), "1")
        self.assertIn("✓ Claude works in your own Chrome: acme.test", self.sb.run("doctor").stderr)
        self.assertIn("✓ acme.test: connected in", self.cca("--check").stderr)
        self.assertIn("on every account: acme.test", self.cca().stderr)

    def test_one_more_profile_a_new_key_and_off_again(self):
        self.set_up(self.KEY)
        self.profile("Profile 3", "acme.test")      # the same name: the folder tells them apart
        code, out = self.set_up(self.KEY)
        self.assertEqual(code, 0, out)
        self.assertNotIn("Profile 1\n", out)          # (that one is set up)
        names = list(json.loads(self.saved.read_text())["profiles"])
        self.assertEqual(names, ["acme.test", "acme.test (Profile 3)"])
        code, out = self.set_up("", args=["acme.test"])
        self.assertEqual((code, list(json.loads(self.saved.read_text())["profiles"])), (1, names), out)
        self.assertIn("no longer works in acme.test (Profile 3)", self.cca("--off", "acme.test (Profile 3)").stderr)
        self.assertEqual(list(json.loads(self.saved.read_text())["profiles"]), ["acme.test"])
        shutil.rmtree(self.chrome / "Profile 1")
        self.assertRegex(self.sb.run("doctor").stderr, "Playwright Extension is gone from acme.test.*cca chrome --off acme.test")
        self.assertIn("no longer works in your own Chrome", self.cca("--off").stderr)
        self.assertEqual([p.name for p in (self.saved, *(self.mod / n for n in (".mcp.json", *cca.CHROME_FILES))) if p.exists()], [])

    def test_what_is_missing_is_said(self):
        self.assertIn("in a terminal", self.cca().stderr)
        self.assertIn("isn't set up", self.cca("--check").stderr)
        self.assertRegex(self.cca("nobody").stderr, "no Chrome profile 'nobody'.*It's in: acme.test")
        shutil.rmtree(self.chrome)
        r = self.cca()
        self.assertIn("chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm", r.stderr)
        (self.sb.bin / "playwright-cli").unlink()
        self.assertIn("npm install -g @playwright/cli", self.cca().stderr)

    def test_a_session_on_a_token_hears_which_tools_to_use(self):
        acct = SimpleNamespace(name="acme")
        with unittest.mock.patch.dict(os.environ, {"CCA_OWN_CHROME": "1"}):
            said = cca.on_token_for_claude(acct)
        self.assertIn("mcp__plugin_cca_chrome__", said)
        self.assertNotIn("playwright-cli", said)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux says whose helper it is")
    def test_a_browser_helper_goes_when_its_session_has_ended(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        script = self.sb.root / "cliDaemon.js"
        script.write_text("import time; time.sleep(60)\n")
        helpers = {}
        for whose, name in (("ended", f"claude-{gone.pid}"), ("open", f"claude-{os.getpid()}"), ("named", "mine"), ("none", None)):
            env = {**self.sb.env(), **({"PLAYWRIGHT_CLI_SESSION": name} if name else {})}
            helpers[whose] = subprocess.Popen([PY, str(script)], env=env)
            self.addCleanup(helpers[whose].wait)
            self.addCleanup(helpers[whose].kill)
        time.sleep(.3)
        real, only = Path.iterdir, {str(p.pid) for p in helpers.values()}   # this computer's own helpers stay out of it
        with unittest.mock.patch.object(Path, "iterdir", lambda p: (x for x in real(p) if str(p) != "/proc" or x.name in only)):
            cca.end_left_browsers()
        self.assertEqual(helpers["ended"].wait(5), -signal.SIGTERM)
        self.assertEqual([w for w, p in helpers.items() if p.poll() is None], ["open", "named", "none"])


class SeatTests(unittest.TestCase):
    """Linux: a session cca starts runs in a seat, a link to its account's
    folder, and /account-switch turns the link: the same session goes on as the
    other account, nothing closes, and no sign-in moves."""

    trust = CarryOnTests.trust
    zsh = CarryOnTests.zsh
    ran = CarryOnTests.ran
    moved = staticmethod(CarryOnTests.moved)
    tearDown = CarryOnTests.tearDown

    def setUp(self):
        if not sys.platform.startswith("linux"):
            self.skipTest("seats are Linux-only")
        CarryOnTests.setUp(self)
        self.seats = self.sb.cca_home / "seats"
        self.acme, self.globex = (self.sb.acct(n) / "claude" for n in ("acme", "globex"))

    def switch(self, run, **env):
        env = {"CCA_SEATS": "1", "FAKE_AFTER_RUN": "0", **env}
        return self.zsh("claude @acme", FAKE_RUN=run + '; echo "now: $(readlink "$CLAUDE_CONFIG_DIR")"', **env)

    def note(self, seat, **change):
        """What cca noted beside a seat (and, for a test, changes in it)."""
        p = seat.with_name(f".{seat.name}.at")
        d = {**json.loads(p.read_text()), **change}
        p.write_text(json.dumps(d))
        return d

    @contextlib.contextmanager
    def hidden(self):
        """A claude in another group than cca (as after `sg docker`): Linux doesn't show what it runs with."""
        p = subprocess.Popen([PY, "-c", "import ctypes, time; c = ctypes.CDLL(None); c.prctl(15, b'claude'); "
                              "c.prctl(4, 0); print('up', flush=True); time.sleep(60)"], stdout=subprocess.PIPE)
        try:
            p.stdout.readline()
            if os.access(f"/proc/{p.pid}/environ", os.R_OK):
                self.skipTest("this user may read every process")
            yield p.pid
        finally:
            p.kill()
            p.wait()
            p.stdout.close()

    def test_a_session_out_of_sight_keeps_its_seat(self):
        # cca started in another group once took every session for ended, and they were all signed out in the
        # middle of their work
        self.seats.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.hidden() as pid:
            seat = self.seats / str(pid)
            os.symlink(self.acme, seat)
            os.utime(seat, (time.time() - 9 * 86400,) * 2, follow_symlinks=False)
            self.zsh("claude @acme", CCA_SEATS="1", CCA_HIDDEN="1")
            self.assertEqual(os.readlink(seat), str(self.acme))
            self.assertNotIn("ended", self.note(seat))
            self.assertIn("'acme' has 1 Claude session(s) running", self.sb.run("rm", "acme", "--yes", CCA_HIDDEN="1").stderr)
        self.sb.run("ls")
        self.assertIn("ended", self.note(seat))

    def test_a_session_that_cant_be_looked_into_may_be_on_any_account(self):
        with self.hidden():   # it has no seat to tell by
            r = self.sb.run("rm", "acme", "--yes", CCA_HIDDEN="1")
            self.assertEqual(r.returncode, 1)
            self.assertIn("this terminal can't look into", r.stderr)
            self.assertTrue((self.acme / ".credentials.json").is_file())
            self.sb.run("rename", "acme", "apex", CCA_HIDDEN="1")
            self.sb.run("ls", CCA_HIDDEN="1")
            self.assertTrue((self.acme / ".credentials.json").is_file())   # reached under the old name as well
        self.sb.run("ls")
        self.assertFalse(os.path.lexists(self.acme.parent))

    def test_a_lost_seat_is_put_back_on_the_account_the_session_is_on(self):
        # Claude Code says "Not logged in" once the link is gone, and saves the conversation in a folder it makes
        # in the link's place
        before = {p: (p / ".credentials.json").read_bytes() for p in (self.acme, self.globex)}
        saved = self.sb.default / "projects" / "-p" / "c.jsonl"
        saved.parent.mkdir(parents=True)
        saved.write_text('{"n":1}')   # (cut off without its newline)
        self.switch('cca switch globex --yes; s=$CLAUDE_CONFIG_DIR; rm "$s"; mkdir -p "$s/projects/-p" "$s/file-history/x"; '
                    'echo \'{"n":2}\' > "$s/projects/-p/c.jsonl"; echo \'{"m":1}\' > "$s/projects/-p/d.jsonl"; '
                    'echo new > "$s/file-history/x/f"; echo {} > "$s/.claude.json"; cca keep --seat')
        self.assertIn(f"now: {self.globex}", self.ran())   # where it had moved, not where it started
        self.assertEqual(len(self.sb.records("session")), 1)
        self.assertEqual(saved.read_text(), '{"n":1}\n{"n":2}\n')   # the conversation is whole
        self.assertEqual((saved.parent / "d.jsonl").read_text(), '{"m":1}\n')
        self.assertEqual((self.sb.default / "file-history" / "x" / "f").read_text(), "new\n")
        (stray,) = (self.sb.cca_home / "stray").iterdir()   # the rest is kept
        self.assertEqual([p.name for p in stray.rglob("*") if p.is_file()], [".claude.json"])
        for p, was in before.items():
            self.assertEqual((p / ".credentials.json").read_bytes(), was)

    def test_a_seat_lost_in_the_middle_of_a_turn_carries_on(self):
        self.switch('rm "$CLAUDE_CONFIG_DIR"; cca keep --rescue')
        self.assertIn(f"now: {self.acme}", self.ran())
        self.assertIn('{"again": "This session\'s Claude sign-in ended', self.ran())
        self.assertEqual(self.sb.records("print"), [])   # nobody had to be asked

    def test_a_lost_seat_cca_knows_nothing_about_says_the_way_out(self):
        self.switch('rm "$CLAUDE_CONFIG_DIR" "$(dirname "$CLAUDE_CONFIG_DIR")/.$CLAUDE_PID.at"; '
                    'mkdir "$CLAUDE_CONFIG_DIR"; cca keep --rescue')
        self.assertIn("/exit, then claude @<account> -c goes on", self.ran())

    def test_many_at_once_put_a_seat_back_once(self):
        m = load_module()
        m.CCA_HOME = self.sb.cca_home
        saved = self.sb.default / "projects" / "-p" / "c.jsonl"
        saved.parent.mkdir(parents=True)
        saved.write_text('{"n":1}\n')
        live = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"])
        try:
            seat = self.seats / str(live.pid)
            (seat / "projects" / "-p").mkdir(parents=True)
            (seat / "projects" / "-p" / "c.jsonl").write_text('{"n":2}\n')
            m._note_seat(seat, self.acme)
            ps = [subprocess.Popen([PY, str(CCA), "keep", "--seat"], env=self.sb.env(), cwd=self.sb.home) for _ in range(8)]
            self.assertEqual([p.wait(60) for p in ps], [0] * 8)
            self.assertEqual(os.readlink(seat), str(self.acme))
            self.assertEqual(saved.read_text(), '{"n":1}\n{"n":2}\n')
            self.assertEqual(len(list((self.sb.cca_home / "stray").iterdir())), 1)
        finally:
            live.kill()
            live.wait()

    def test_a_session_that_ended_without_its_seat_loses_nothing(self):
        self.zsh("claude @acme", CCA_SEATS="1", FAKE_AFTER_RUN="0",
                 FAKE_RUN='s=$CLAUDE_CONFIG_DIR; rm "$s"; mkdir -p "$s/projects/-p"; echo \'{"n":2}\' > "$s/projects/-p/c.jsonl"')
        self.sb.run("ls")
        self.assertEqual((self.sb.default / "projects" / "-p" / "c.jsonl").read_text(), '{"n":2}\n')
        self.assertEqual([p.name for p in self.seats.iterdir() if p.name[:1].isdigit() or p.name.endswith(".at")], [])

    def test_a_container_leaves_the_seats_outside_it_alone(self):
        self.seats.mkdir(mode=0o700)
        seat = self.seats / "99999998"   # no process here has that number
        seat.symlink_to(self.acme)
        self.sb.run("ls")
        was = self.note(seat, pids="pid:[1]", ended=time.time() - 9 * 86400)
        self.sb.run("ls")
        self.assertTrue(seat.is_symlink())
        self.assertEqual(self.note(seat), was)

    def test_a_session_starts_in_its_own_seat(self):
        self.zsh("claude @acme", CCA_SEATS="1")
        (s,) = self.sb.records("session")
        seat = Path(s["env"]["CLAUDE_CONFIG_DIR"])
        self.assertEqual(seat, self.seats / str(s["pid"]))   # Claude Code took over cca's process
        self.assertEqual(os.readlink(seat), str(self.acme))
        self.assertEqual(s["env"]["CCA_ACCOUNT"], "acme")
        self.assertEqual(oct(self.seats.stat().st_mode & 0o777), "0o700")

    def test_switch_turns_the_seat_and_the_session_goes_on(self):
        before = {p: (p / ".credentials.json").read_bytes() for p in (self.acme, self.globex)}
        self.switch("cca switch globex --yes && cca ls")
        ran = self.ran()
        self.assertEqual(len(self.sb.records("session")), 1, ran)   # nothing closed or reopened
        self.assertIn("On 'globex' now", ran)
        self.assertIn("With your next message Claude Code asks about the other account, twice.", ran)
        self.assertIn('choose "Copy to … and continue", then "Continue". To stop it asking: `cca question --off`', ran)
        self.assertIn(f"now: {self.globex}", ran)
        row = next(l for l in ran.splitlines() if " globex " in f" {l} " and "@" in l)
        self.assertIn(" 1 ", f" {row} ")   # the session counts for the account it's on now
        for p in (self.acme, self.globex):
            self.assertEqual((p / ".credentials.json").read_bytes(), before[p])   # no sign-in moved
            self.assertEqual([x.name for x in p.iterdir() if "lock" in x.name], [])
            self.assertFalse((p.parent / "claude.lock").exists())
        self.assertEqual(list((self.sb.cca_home / "run").glob("*.json")), [])   # no reopening

    def test_with_the_question_off_a_switch_just_carries_on(self):
        self.sb.run("question", "--off")
        self.switch("cca switch globex --yes")
        (s,) = self.sb.records("session")
        self.assertEqual(s["env"]["CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG"], "1")
        self.assertIn(f"now: {self.globex}", self.ran())
        self.assertIn("On 'globex' now", self.ran())
        self.assertNotIn("asks", self.ran())

    def test_with_the_question_off_claude_needs_your_yes_for_another_organisation(self):
        # what someone types themselves (/account-switch) is their yes; `cca switch` may be Claude's own idea
        self.sb.run("question", "--off")
        for name, org in ("acme", "Acme Inc"), ("globex", "Globex"):
            p = self.sb.acct(name) / "claude" / ".claude.json"
            g = json.loads(p.read_text())
            g["oauthAccount"]["organizationName"] = org
            p.write_text(json.dumps(g))
        self.switch("cca switch globex; echo; cca slash account-switch globex")
        self.assertIn("'globex' belongs to another organisation (Globex), and everything in this conversation would go "
                      "there. Ask the person first, then: cca switch globex --yes", self.ran())
        self.assertEqual(self.ran().count("✓ On "), 1)   # the second one did it
        self.assertIn(f"now: {self.globex}", self.ran())
        self.once.unlink()
        self.switch("cca switch globex --yes")
        self.assertIn(f"now: {self.globex}", self.ran())

    def test_a_session_from_before_the_question_was_off_reopens_once(self):
        # Claude Code reads its switch when it starts: this session would still ask, twice
        self.switch("cca question --off; cca switch globex --yes")
        a, b = self.sb.records("session")
        self.assertEqual((a["env"]["CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG"], b["env"]["CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG"]),
                         (None, "1"))
        self.assertEqual((b["env"]["CCA_ACCOUNT"], b["args"]), ("globex", ["--resume", a["sid"], self.moved()]))
        self.assertEqual(b["env"]["CCA_CARRIED"], a["sid"])
        self.assertIn("it started before you turned off Claude Code's question", self.ran())
        self.assertNotIn("asks about the other account", self.ran())

    def test_a_session_from_before_stays_open_for_a_command_in_the_background(self):
        # reopening it would end the dev server Claude started there
        self.switch("cca question --off; cca switch globex --yes", FAKE_BACKGROUND="1")
        self.assertEqual(len(self.sb.records("session")), 1)
        self.assertIn(f"now: {self.globex}", self.ran())
        self.assertIn("asks about the other account, twice", self.ran())
        self.assertIn("cca keeps it open for the command that's still running in it: /exit, then claude -c, goes on "
                      "without it.", self.ran().replace("`", ""))

    def test_a_session_from_before_that_cant_reopen_says_what_to_expect(self):
        self.switch("cca question --off; CCA_SHELL= cca switch globex --yes")
        self.assertEqual(len(self.sb.records("session")), 1)
        self.assertIn(f"now: {self.globex}", self.ran())
        self.assertIn("asks about the other account, twice", self.ran())
        self.assertIn("Only here, since this session started before you turned that off", self.ran())

    def test_a_switch_while_claude_works_never_closes_the_session(self):
        self.sb.run("question", "--off")
        self.switch("CCA_BUSY=1 cca slash account-switch globex")
        self.assertIn("On **globex** now: limits not seen yet. Claude goes on working there.",
                      self.ran())
        # one that needs a sign-in first would close it: not now
        self.once.unlink()
        mine = self.sb.default / ".credentials.json"
        kept = mine.read_text()
        for p in self.globex / ".credentials.json", mine:
            d = json.loads(p.read_text())
            d["claudeAiOauth"].update(accessToken="", refreshToken="")
            p.write_text(json.dumps(d))
        closes = "closes the session and opens it again."
        for args, why in (("globex", "**globex** needs a sign-in first, and that"),
                          ("default", "**default** needs a sign-in first, and that"),
                          ("--all-accounts", "The full list opens in your terminal, which")):
            self.switch(f"CCA_BUSY=1 cca slash account-switch {args}")
            self.assertIn(f"Claude is still working, so nothing changed. {why} {closes}", self.ran())
            self.assertIn(f"now: {self.acme}", self.ran())
            self.once.unlink()
        # your default account works, but its settings live elsewhere
        mine.write_text(kept)
        self.switch("CCA_BUSY=1 cca slash account-switch default")
        self.assertTrue(self.ran().startswith(   # the first line is all that a notice shows
            "Claude is still working, so nothing changed. Going to **default** closes the session and opens it again (your "
            "default account keeps its settings outside its folder)."), self.ran())
        self.assertEqual(len(self.sb.records("session")), 5)   # each stayed open

    def test_a_switch_after_a_limit_says_claude_carries_on(self):
        self.sb.run("question", "--off")
        self.switch("CCA_LIMITED=1 cca slash account-switch globex")
        self.assertIn("Claude carries on there by itself. The line about the limit is **acme**'s: Esc clears it.", self.ran())

    def test_account_switch_in_the_session_does_the_same(self):
        self.switch("cca slash account-switch globex")
        self.assertEqual(len(self.sb.records("session")), 1)
        self.assertIn(f"now: {self.globex}", self.ran())
        self.assertIn("✓ On **globex** now", self.ran())   # the mod shows it as markdown

    def test_the_seat_turns_only_between_renewals(self):
        # a session renewing acme's sign-in holds Claude Code's lock: the switch waits for it to finish
        lock = self.acme / ".oauth_refresh.lock"
        lock.mkdir()
        freed = []

        def free():
            freed.append(time.time())
            lock.rmdir()
        timer = threading.Timer(2.0, free)
        timer.start()
        try:
            self.switch("cca switch globex --yes")
        finally:
            timer.cancel()
        (s,) = self.sb.records("session")
        self.assertIn(f"now: {self.globex}", self.ran())
        self.assertTrue(freed)
        self.assertGreaterEqual(Path(s["env"]["CLAUDE_CONFIG_DIR"]).lstat().st_mtime, freed[0] - 0.05)

    def test_connector_sign_ins_make_it_reopen_instead(self):
        # a session keeps the connector sign-ins it read in memory and saves them where it runs:
        # with real ones on either side, the conversation moves the old way, by reopening
        p = self.globex / ".credentials.json"
        d = json.loads(p.read_text())
        d["mcpOAuth"] = {"plugin:x:slack|abc": {"serverName": "slack", "accessToken": "t", "refreshToken": "r"},
                         "plugin:x:docs|def": {"serverName": "docs", "accessToken": ""}}
        p.write_text(json.dumps(d))
        code, out = self.switch("cca switch globex --yes")
        (a, sid), (b, b_sid) = [(s["env"]["CCA_ACCOUNT"], s["sid"]) for s in self.sb.records("session")]
        self.assertEqual((a, b, b_sid), ("acme", "globex", sid))
        self.assertIn("reopens instead of switching in place: 'globex' has connectors signed in (plugin:x:slack)",
                      self.ran())
        self.assertIn('Claude Code asks about the other account, twice. Enter alone says no both times: choose "Copy to',
                      out)

    def with_a_token(self):
        """initech: its sign-in has ended, and it has a 1-year token that works."""
        self.sb.add("initech", "it@initech.test")
        meta = self.sb.acct("initech") / "account.json"
        c = self.sb.acct("initech") / "claude" / ".credentials.json"
        d = json.loads(c.read_text())
        d["claudeAiOauth"]["refreshTokenExpiresAt"] = (time.time() - 86400) * 1000
        c.write_text(json.dumps(d))
        (self.sb.acct("initech") / "token").write_text(TOKEN)
        m = json.loads(meta.read_text())
        m["token"] = {"created": time.time(), "expires": time.time() + 300 * 86400, "verified": True}
        meta.write_text(json.dumps(m))
        self.trust("initech", self.work)
        return c

    def test_an_account_whose_sign_in_ended_goes_on_in_place_with_its_token(self):
        c = self.with_a_token()
        self.switch("cca switch initech --yes")
        self.assertEqual(len(self.sb.records("session")), 1, self.ran())
        self.assertIn(f"now: {c.parent}", self.ran())
        self.assertEqual(json.loads(c.read_text())["claudeAiOauth"]["accessToken"], TOKEN)

    def test_a_session_that_started_on_a_token_hears_how_to_have_chrome(self):
        # Claude Code decides about Chrome when a session starts, so switching in place doesn't bring it
        stays_off = "Claude in Chrome and claude.ai connectors stay off in this session"
        self.switch("cca switch globex --yes")
        self.assertNotIn(stays_off, self.ran())
        self.assertIsNone(self.sb.records("session")[-1]["env"]["CCA_ON_TOKEN"])
        self.once.unlink()
        self.with_a_token()
        self.zsh("claude @initech", FAKE_RUN="cca switch globex --yes", CCA_SEATS="1", FAKE_AFTER_RUN="0")
        self.assertIn("On 'globex' now", self.ran())
        self.assertIn(stays_off, self.ran())
        self.assertIn("/exit, then claude @globex -c", self.ran())
        self.assertEqual(self.sb.records("session")[-1]["env"]["CCA_ON_TOKEN"], "1")

    def test_a_token_that_goes_through_the_environment_reopens_the_session(self):
        self.with_a_token().unlink()   # no sign-in saved at all
        self.switch("cca switch initech --yes")
        self.assertIn("would run on its 1-year token", self.ran())
        self.assertEqual([s["env"]["CCA_ACCOUNT"] for s in self.sb.records("session")], ["acme", "initech"])

    def test_an_ended_sessions_seat_goes_a_day_later_unless_something_uses_it(self):
        # an agent a session left in the background goes on through its seat, and isn't always called claude
        self.seats.mkdir(mode=0o700)
        old, used = self.seats / "99999998", self.seats / "99999999"   # (more than Linux ever gives out)
        agent = subprocess.Popen([PY, "-c", "print('up', flush=True); import time; time.sleep(60)"],
                                 stdout=subprocess.PIPE, env={**os.environ, "CLAUDE_CONFIG_DIR": str(used)})
        try:
            agent.stdout.readline()
            for s in (old, used):
                s.symlink_to(self.acme)
                (self.seats / f".{s.name}.seen").write_text("x")
            self.sb.run("ls")
            for s in (old, used):
                self.assertTrue(s.is_symlink())
                self.note(s, ended=time.time() - 2 * 86400)
            self.sb.run("ls")
            self.assertEqual([p.name for p in self.seats.iterdir() if old.name in p.name and ".seen" not in p.name], [])
            self.assertTrue(used.is_symlink())
            self.assertGreater(self.note(used)["ended"], time.time() - 60)   # it's asked again in a day
        finally:
            agent.kill()
            agent.wait()
            agent.stdout.close()

    def test_seats_off_starts_in_the_folder_and_reopens_to_switch(self):
        code, out = self.zsh("claude @acme", FAKE_RUN="cca switch globex --yes", CCA_SEATS="0")
        (a, a_cfg), (b, b_cfg) = [(s["env"]["CCA_ACCOUNT"], s["env"]["CLAUDE_CONFIG_DIR"])
                                  for s in self.sb.records("session")]
        self.assertEqual((a, a_cfg, b, b_cfg), ("acme", str(self.acme), "globex", str(self.globex)))

    def test_status_line_follows_the_seat_and_old_figures_stay_with_the_old_account(self):
        seat = self.seats / "4242"
        self.seats.mkdir(mode=0o700)
        seat.symlink_to(self.acme)

        for a in (self.acme, self.globex):
            (a.parent / "statusline.cmd").write_text("cat")   # your own status line: here it shows what it's given

        def draw(limits):
            return subprocess.run(["bash", "-c", cca.STATUSLINE_SH],
                                  input=json.dumps({"cwd": "/w", "rate_limits": limits, "version": "2"}),
                                  text=True, capture_output=True,
                                  env={**os.environ, "CLAUDE_CONFIG_DIR": str(seat), "CCA_ACCOUNT": "acme",
                                       "CCA_ACCOUNT_DIR": str(self.acme.parent)}).stdout

        def saved(folder):
            f = folder.parent / "cache" / "cca" / "limits.json"
            return json.loads(f.read_text()) if f.exists() else None
        x = {"five_hour": {"used_percentage": 10, "resets_at": 4000}}
        y = {"five_hour": {"used_percentage": 55, "resets_at": 4100}}
        def given(line):
            return json.loads(line.split("\x1b[0m", 2)[2])
        before = draw(x)
        self.assertIn("◆ acme", before)
        self.assertEqual(given(before), {"cwd": "/w", "rate_limits": x, "version": "2"})
        self.assertEqual(saved(self.acme), x)
        cca._point(seat, self.globex)   # the session switched in place
        after = draw(x)
        self.assertIn("◆ globex", after)
        self.assertEqual(given(after), {"cwd": "/w", "rate_limits": {}, "version": "2"})   # acme's aren't shown as globex's
        # until Claude Code runs it again, the mod shows the new name alone, as this will
        label = re.match(re.search(r"^const LABEL = /(.+)/$", cca.MOD_TS, re.M).group(1), before)
        self.assertEqual(label[2], "acme")
        self.assertTrue(after.startswith(label[1] + "globex\x1b[0m"))
        self.assertIsNone(saved(self.globex))   # acme's figures, redrawn: not globex's
        self.assertEqual(given(draw(y))["rate_limits"], y)   # a reply on globex brings its own
        self.assertEqual(saved(self.globex), y)
        self.assertEqual(saved(self.acme), x)
        cca._point(seat, self.acme)              # and back: globex's figures stay globex's
        self.assertEqual(given(draw(y))["rate_limits"], {})
        self.assertEqual(saved(self.acme), x)
        seat.unlink()                            # lost, with Claude Code's own folder in its place
        seat.mkdir()
        self.assertIn("◆ ?", draw(y))
        self.assertFalse((self.seats / "cache").exists())


if __name__ == "__main__":
    unittest.main()
