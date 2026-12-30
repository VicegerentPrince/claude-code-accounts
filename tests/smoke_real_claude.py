"""Check cca against the REAL Claude Code, in a throwaway home with no
credentials. Run it after a Claude Code upgrade:

    python3 tests/smoke_real_claude.py [setup | mod | files]

Three parts, side by side, about a minute (name one to run it alone). `setup`:
signing in, tokens, seats. `mod`: the / commands in a terminal, /accounts and
/account-switch. `files`: the same switch through the command files, with a
Claude Code that refuses the mod.

It never reads ~/.claude/.credentials.json. It copies your plugins folder
into the throwaway home, uses stub browsers (nothing opens), makes one request
with a made-up token (expected to fail with 401), and deletes everything when
done."""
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
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import tempfile

PARTS = ("setup", "mod", "files")
if len(sys.argv) < 2:
    runs = []
    for part in PARTS:
        out = tempfile.TemporaryFile("w+", encoding="utf-8")
        runs.append((part, out, subprocess.Popen([sys.executable, __file__, part], stdout=out, stderr=out)))
    good = total = 0
    for part, out, proc in runs:
        proc.wait()
        out.seek(0)
        said = out.read().strip()
        print(f"== {part}\n{said}\n", flush=True)
        n = re.search(r"(\d+)/(\d+) passed$", said)   # (none: it stopped halfway)
        good, total = good + int(n[1] if n else 0), total + int(n[2] if n else 1)
    print(f"{good}/{total} passed")
    sys.exit(0 if good == total else 1)
PART = sys.argv[1]
if PART not in PARTS:
    sys.exit(f"Parts: {', '.join(PARTS)}")

S = Path(tempfile.mkdtemp(prefix="cca-smoke-"))
REAL_HOME = Path.home()
CCA = Path(__file__).resolve().parent.parent / "cca"
CLAUDE = shutil.which("claude", path=f"{REAL_HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin")
if not CLAUDE:
    sys.exit("Can't find Claude Code (`claude`).")
home, binp = S / "home", S / "bin"
default = home / ".claude"
default.mkdir(parents=True)
binp.mkdir()
stub_log = S / "stub.log"
# plugins: a copy, so nothing here can change your real ones
if (REAL_HOME / ".claude/plugins").is_dir():
    shutil.copytree(REAL_HOME / ".claude/plugins", default / "plugins", symlinks=True)
else:
    (default / "plugins").mkdir()
try:
    real_settings = json.loads((REAL_HOME / ".claude/settings.json").read_text())
except (OSError, ValueError):
    real_settings = {}
(default / "settings.json").write_text(json.dumps({"enabledPlugins": real_settings.get("enabledPlugins", {}),
                                                   "model": "opus"}))
(default / "CLAUDE.md").write_text("sandbox rules\n")
(home / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True}))
(binp / "google-chrome").write_text('#!/bin/bash\nprintf "chrome %s\\n" "$*" >> "$STUB_LOG"\n')
(binp / "xdg-open").write_text('#!/bin/bash\nprintf "xdg-open %s\\n" "$*" >> "$STUB_LOG"\n')
for f in binp.iterdir():
    f.chmod(0o755)

ENV = {"HOME": str(home), "PATH": f"{binp}:{os.path.dirname(CLAUDE)}:/usr/bin:/bin", "TERM": "xterm-256color",
       "LANG": "C.UTF-8", "STUB_LOG": str(stub_log), "CCA_CHROME": "google-chrome",
       "DISABLE_AUTOUPDATER": "1", "NO_COLOR": "1", "CCA_CLAUDE_BIN": CLAUDE,
       "CCA_OFFLINE": "1",   # the made-up tokens below aren't asked about, except in step 4
       "CCA_HIDDEN": "0"}    # your own open sessions, when this runs in a group that can't look into them


def cca(*args, timeout=120, **env):
    return subprocess.run(["/usr/bin/python3", str(CCA), *args], env={**ENV, **env}, cwd=home, capture_output=True,
                          text=True, timeout=timeout, stdin=subprocess.DEVNULL)


def kill_sandbox_procs():
    me = os.getpid()
    for p in os.listdir("/proc"):
        if not p.isdigit() or int(p) == me:
            continue
        try:
            blob = Path(f"/proc/{p}/cmdline").read_bytes() + Path(f"/proc/{p}/environ").read_bytes()
        except OSError:
            continue
        if str(S).encode() in blob:
            try:
                os.kill(int(p), signal.SIGKILL)
            except ProcessLookupError:
                pass


def pty_until(argv, env, cwd, until, timeout=40, cols=120, rows=40):
    """Run in a pty until until(output_bytes) is true or timeout; then kill the group."""
    pid, fd = pty.fork()
    if pid == 0:
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.chdir(cwd)
            os.execve(argv[0], argv, env)
        finally:
            os._exit(127)
    out, deadline, hit = b"", time.time() + timeout, False
    while time.time() < deadline:
        r, _, _ = select.select([fd], [], [], 0.2)
        if fd in r:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            out += data
        if until(out):
            hit = True
            time.sleep(1.0)  # let the frame finish drawing
            try:
                while select.select([fd], [], [], 0.3)[0]:
                    data = os.read(fd, 65536)
                    if not data:
                        break
                    out += data
            except OSError:
                pass
            break
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    os.waitpid(pid, 0)
    os.close(fd)
    return hit, out


ANSI = re.compile(r"\x1b\[[0-9;?<>=!]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[=>78NOMc]")


class Term:
    """One terminal: type into it, wait for text on it."""

    def __init__(self, argv, env, cwd, cols=120, rows=40):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                os.chdir(cwd)
                os.execve(argv[0], argv, env)
            finally:
                os._exit(127)
        self.raw = bytearray()

    def pump(self, t=0.2):
        if select.select([self.fd], [], [], t)[0]:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            if not data:
                return False
            self.raw += data
        return True

    def text(self, since=0):
        s = self.raw[since:].decode("utf-8", "replace")
        return ANSI.sub("", re.sub(r"\x1b\[(\d*)C", lambda m: " " * int(m.group(1) or 1), s))

    def expect(self, pat, timeout=40, since=0):
        end = time.time() + timeout
        while time.time() < end:
            m = re.search(pat, self.text(since))
            if m or not self.pump():
                return m or re.search(pat, self.text(since))
        return None

    def settle(self, quiet=2.0, cap=30):
        end, last, still = time.time() + cap, len(self.raw), time.time()
        while time.time() < end and self.pump():
            if len(self.raw) != last:
                last, still = len(self.raw), time.time()
            elif time.time() - still >= quiet:
                return

    def type(self, line):
        """Type a line and press Enter; returns where its output starts."""
        mark = len(self.raw)
        for ch in line:
            os.write(self.fd, ch.encode())
            time.sleep(0.03)
        time.sleep(0.4)
        os.write(self.fd, b"\r")
        return mark

    def escape(self):
        time.sleep(0.8)
        os.write(self.fd, b"\x1b")
        self.settle(quiet=1.0, cap=10)

    def close(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass
        os.close(self.fd)


results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def setup():
    r = cca("add", "smoke", "--email", "nobody@example.invalid", "--no-login")
    check("add --no-login", r.returncode == 0, r.stderr)
    acct = home / ".claude-accounts/accounts/smoke"
    cfg = acct / "claude"

    # 1. auth status through cca, real binary: sees the account's own folder, not signed in
    r = cca("run", "smoke", "--login", "--", "auth", "status", "--json")
    try:
        st = json.loads(r.stdout)
    except ValueError:
        st = {}
    print("   auth status:", {k: st.get(k) for k in ("loggedIn", "authMethod", "configDirectory", "email")})
    check("real auth status runs in the account", r.returncode in (0, 1) and st.get("loggedIn") is False,
          r.stdout[-300:] + r.stderr[-300:])
    if "configDirectory" in st:
        # on Linux the session runs in a seat: a link to the account's folder (switching in place)
        seen = st["configDirectory"]
        check("configDirectory is the account's (or its seat)",
              seen == str(cfg) or ("/seats/" in seen and os.path.realpath(seen) == os.path.realpath(cfg)), seen)
    check("no ~/.claude.json written for the account", not (default / ".claude.json").exists())

    # 2. plugin list through the symlinked plugins folder
    r = cca("run", "smoke", "--login", "--", "plugin", "list")
    try:
        n_installed = len(json.loads((default / "plugins/installed_plugins.json").read_text()).get("plugins", {}))
    except (OSError, ValueError):
        n_installed = 0
    print(f"   plugin list rc={r.returncode}, {n_installed} installed in the copy; first lines:")
    print("   " + "\n   ".join((r.stdout or r.stderr).strip().splitlines()[:6]))
    check("plugin list works through the shared plugins link", r.returncode == 0 and r.stdout.strip(), r.stderr[-300:])

    # 3. real `auth login`: the URL goes through the shim to the account's own browser profile
    stub_log.unlink(missing_ok=True)
    hit, out = pty_until(["/usr/bin/python3", str(CCA), "login", "smoke"], ENV, str(home),
                         lambda o: stub_log.exists() and "chrome" in stub_log.read_text(), timeout=45)
    kill_sandbox_procs()
    lines = stub_log.read_text().splitlines() if stub_log.exists() else []
    print("   browser calls:", [l[:160] for l in lines])
    ok = hit and lines and f"--user-data-dir={acct}/browser" in lines[0] and (
        "claude.com" in lines[0] or "claude.ai" in lines[0])
    check("real auth login opens the account's browser profile", ok, out.decode(errors="replace")[-800:])
    check("login hint carries the account email", any("nobody%40example.invalid" in l or "nobody@example.invalid" in l
                                                     for l in lines), lines[:1])
    check("no sign-in saved by the aborted login", not (cfg / ".credentials.json").exists()
          or "claudeAiOauth" not in (cfg / ".credentials.json").read_text())

    # 4. the token check fails on auth with a bogus token, not on our flags
    loader = importlib.machinery.SourceFileLoader("cca_mod", str(CCA))
    spec = importlib.util.spec_from_loader("cca_mod", loader)
    os.environ.update(ENV)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    bogus = "sk-ant-oat01-" + "x" * 95
    # (on Linux it goes in as the saved sign-in, so a 401 also says Claude Code still takes that shape)
    verdict, _limits, detail = mod.ask_claude(mod.token_signin(bogus, None, {}))
    print("   bogus-token check:", verdict, detail.replace("\n", " | ")[:300])
    low = detail.lower()
    flag_trouble = any(w in low for w in ("unknown option", "error: option", "unknown argument", "invalid option",
                                          "too many arguments"))
    check("token check rejects a bogus token (auth error, not a flag error)", verdict is False and not flag_trouble,
          f"{verdict} {detail}")

    # 5. real setup-token: the first screen through cca's emulator, and its URL through the shim
    stub_log.unlink(missing_ok=True)
    env = mod.account_env(mod.Account("smoke"))
    hit, out = pty_until([CLAUDE, "setup-token"], env, str(home),
                         lambda o: stub_log.exists() and b"Paste" in o, timeout=45, cols=100, rows=30)
    kill_sandbox_procs()
    screen = mod.Screen(100, 30)
    screen.feed(out.decode(errors="replace"))
    shown = [l for l in screen.lines() if l.strip()]
    print("   setup-token screen:")
    print("   | " + "\n   | ".join(shown[:20]))
    lines = stub_log.read_text().splitlines() if stub_log.exists() else []
    check("setup-token URL opens in the account's profile",
          lines and f"--user-data-dir={acct}/browser" in lines[0], lines)
    check("emulator shows setup-token's prompt intact", any("Paste code here" in l for l in shown), shown[-5:])
    urls = [l for l in screen.text().split() if l.startswith("https://")]
    print("   urls on screen:", [u[:90] + "…" for u in urls])
    check("extract_token finds nothing on the first screen", mod.extract_token(screen) == (None, None))

    # 6. the path plain `claude` takes through the shell function
    r = cca("run", "--auto", "--", "--version")
    check("plain claude (run --auto) reaches Claude Code", r.returncode == 0 and "Claude Code" in r.stdout,
          r.stdout[-200:] + r.stderr[-300:])
    r = cca("run", "--auto", "--", "@default", "--version")
    check("claude @default reaches Claude Code", r.returncode == 0 and "Claude Code" in r.stdout,
          r.stdout[-200:] + r.stderr[-300:])
    r = cca("run", "--auto", "--", "@nosuch", "--version")
    check("claude @nosuch is refused with the way out", r.returncode == 1 and "command claude" in r.stderr,
          r.stderr[-300:])

    # 7. ls / doctor on the sandbox
    r = cca("ls")
    print("   ls:\n   " + "\n   ".join(r.stdout.splitlines()))
    check("ls runs", r.returncode == 0, r.stderr)
    r = cca("doctor")
    print("   doctor:\n   " + "\n   ".join((r.stdout + r.stderr).splitlines()))
    check("doctor runs", r.returncode in (0, 1) and "Traceback" not in r.stdout + r.stderr, r.stderr[-300:])

    # 7b. an account whose sign-in has ended goes on its 1-year token, saved as its sign-in (Linux)
    if mod.HAS_PROC:
        r = cca("add", "c", "--email", "c@example.invalid", "--no-login")
        c = home / ".claude-accounts/accounts/c"
        (c / "token").write_text(bogus)
        meta = json.loads((c / "account.json").read_text())
        meta["token"] = {"created": time.time(), "expires": time.time() + 300 * 86400, "verified": True}
        (c / "account.json").write_text(json.dumps(meta))
        (c / "claude/.credentials.json").write_text(json.dumps({"claudeAiOauth": {
            "accessToken": "", "refreshToken": "", "expiresAt": 0, "loginEnded": "time_limit",
            "refreshTokenExpiresAt": int((time.time() - 3600) * 1000), "subscriptionType": "max",
            "scopes": ["user:inference", "user:profile"]}}))
        r = cca("run", "c", "--", "auth", "status", "--json")
        try:
            st = json.loads(r.stdout)
        except ValueError:
            st = {}
        print("   on its token:", {k: st.get(k) for k in ("loggedIn", "loginExpiresAt", "subscriptionType")})
        check("a 1-year token saved as the sign-in counts as signed in, with its plan and no end date",
              st.get("loggedIn") is True and st.get("loginExpiresAt") is None and st.get("subscriptionType") == "max",
              r.stdout[-300:] + r.stderr[-300:])

        # 7c. a session that loses its seat (the link to its account's folder) has it back before its next
        #     message goes out, and never says "Not logged in"
        g = json.loads((c / "claude/.claude.json").read_text())
        g["projects"] = {str(home): {"hasTrustDialogAccepted": True}}
        (c / "claude/.claude.json").write_text(json.dumps(g))
        t = Term(["/usr/bin/python3", str(CCA), "run", "c"], ENV, str(home))
        try:
            t.settle(quiet=3.0, cap=40)
            seats = [p for p in (home / ".claude-accounts/seats").iterdir() if p.name == str(t.pid)]
            check("a session runs in its seat", seats and seats[0].is_symlink(), t.text()[-600:])
            seats[0].unlink()
            (seats[0] / "plugins").mkdir(parents=True)   # what Claude Code does next
            m = t.expect(r"API\s*Error|401|Please\s*run\s*/login", since=t.type("hello without a seat"))
            check("a lost seat is put back before the message goes out", m and seats[0].is_symlink()
                  and not re.search(r"Not\s*logged\s*in", t.text()), t.text()[-600:])
        finally:
            t.close()
            kill_sandbox_procs()
        for _ in range(20):   # a session that was just killed can still count for a moment
            r = cca("rm", "c", "--yes")
            if r.returncode == 0:
                break
            time.sleep(0.5)
        check("an account can be removed again", r.returncode == 0 and not c.exists(), r.stdout[-300:] + r.stderr[-300:])


def commands(door):
    """The / commands in a terminal with cca's shell setup. default uses a made-up API key
    and "b" a made-up 1-year token, so nothing reaches a model."""
    cca("add", "smoke", "--email", "nobody@example.invalid", "--no-login")
    key = "sk-ant-api03-" + "Q" * 86 + "AA"
    (default / "settings.json").write_text("{}")  # your plugins' hooks stay out of these sessions
    if not (binp / "cca").exists():
        (binp / "cca").symlink_to(CCA)  # the shell functions call cca by name
    version = (subprocess.run([CLAUDE, "--version"], capture_output=True, text=True, env=ENV).stdout.split()
               or ["0"])[0]
    g = json.loads((home / ".claude.json").read_text())
    g.update(theme="dark", lastOnboardingVersion=version, projects={},
             customApiKeyResponses={"approved": [key[-20:]], "rejected": []})
    (home / ".claude.json").write_text(json.dumps(g))
    r = cca("add", "b", "--email", "b@example.invalid", "--no-login")
    check("add b", r.returncode == 0, r.stderr)
    b = home / ".claude-accounts/accounts/b"
    (b / "token").write_text("sk-ant-oat01-" + "Z" * 90 + "AA")
    (b / "token").chmod(0o600)
    meta = json.loads((b / "account.json").read_text())
    meta["token"] = {"created": time.time(), "expires": time.time() + 300 * 86400, "verified": True,
                     "valid_for": "1 year"}
    (b / "account.json").write_text(json.dumps(meta))
    work = S / "work"
    work.mkdir()
    g["projects"] = {str(S): {"hasTrustDialogAccepted": True}}  # trusted on default only, from the folder above
    (home / ".claude.json").write_text(json.dumps(g))
    r = cca("setup-shell")
    files = default / "commands"
    if door == "the mod":
        check("setup-shell sees that the mod loads, and writes no command files", r.returncode == 0
              and "are there in every session cca starts" in r.stderr and not list(files.glob("*.md")), r.stderr[-300:])
        r = subprocess.run([CLAUDE, "plugin", "validate", str(home / ".claude-accounts/mod")], env=ENV,
                           capture_output=True, text=True, timeout=120)
        check("claude plugin validate passes cca's mod", r.returncode == 0, (r.stdout + r.stderr)[-400:])
        # what the mod promises, one test each (tests/mod.test.ts)
        trial = S / "modtest"
        shutil.copytree(home / ".claude-accounts/mod", trial)
        shutil.copy(Path(__file__).resolve().parent / "mod.test.ts", trial / "hooks")
        r = subprocess.run([CLAUDE, "plugin", "test", str(trial)], env=ENV, capture_output=True, text=True, timeout=180)
        passed = re.search(r"(\d+) pass\b", r.stdout + r.stderr)
        check(f"claude plugin test passes cca's mod ({passed[1] if passed else 0} tests)", r.returncode == 0 and passed
              and int(passed[1]) >= 15, (r.stdout + r.stderr)[-1500:])
    nomod = binp / "claude-nomod"
    nomod.write_text("#!/bin/sh\nunset CLAUDE_CODE_PLUGIN_DIRS\n[ \"$1 $2\" = 'plugin validate' ] && exit 1\n"
                     f"exec {CLAUDE} \"$@\"\n")
    nomod.chmod(0o755)
    zsh = shutil.which("zsh")
    if not zsh:
        check("zsh is installed (needed here)", False)
    claude_bin = CLAUDE if door == "the mod" else str(nomod)
    env = dict(ENV, ANTHROPIC_API_KEY=key, SHELL=zsh or "/bin/sh", CCA_CLAUDE_BIN=claude_bin,
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    env.pop("NO_COLOR", None)
    if door != "the mod":
        r = cca("doctor", CCA_CLAUDE_BIN=claude_bin)
        check("the command files come where the mod is refused", (files / "account-switch.md").exists()
              and "doesn't load in this Claude Code" in r.stderr, r.stderr[-600:])
    script = (f"source {home}/.claude-accounts/shell/cca.zsh\ncd {work}\nclaude\n"
              "print -r -- \"LOOP-DONE rc=$?\"\nsleep 1\n")
    t = Term([zsh, "-f", "-c", script], env, str(work)) if zsh else None
    if not t:
        return
    try:
        t.settle(quiet=2.0, cap=40)
        if door == "the mod":
            # (the panel: this conversation's account first, with its mark)
            m = t.expect(r"◆\s*default\s+not\s*signed\s*in", since=t.type("/accounts"), timeout=30)
            check("/accounts shows the accounts, on this computer (mod)", m, t.text()[-600:])
            t.escape()
            # a command file of cca's that comes and goes takes the mod's command with it: it's offered again
            files.mkdir(exist_ok=True)
            old = files / "accounts.md"
            old.write_text("---\ndescription: \"\U0001F4CB Your Claude accounts: limits left, sign-ins, which one this "
                           "project uses (cca)\"\n---\nSay nothing.\n")
            time.sleep(4)
            old.unlink()
            time.sleep(4)
            m = t.expect(r"◆\s*default\s+not\s*signed\s*in", since=t.type("/accounts"), timeout=30)
            check("/accounts still answers after a command file came and went", m, t.text()[-600:])
            t.escape()
        # (the footer after it: Claude is done, not just showing its notice about the key at the start)
        mark = t.type("hello from the smoke test")
        m = t.expect(r"(Invalid\s*API\s*key|API\s*Error)[\s\S]*?\?\s*for\s*shortcuts", since=mark)
        check(f"a prompt fails with 401 ({door})", m, t.text(mark)[-400:])
        t.settle(quiet=1.5, cap=15)
        mark = t.type("/account-switch b")
        m = t.expect(r"Claude\s*account:\s*b", since=mark)
        t.settle(quiet=3.0, cap=40)
        after = t.text(mark)
        check(f"/account-switch b reopens the conversation as b ({door})",
              m and "hello from the smoke test" in after, after[-900:])
        check(f"no trust question on b: the folder's trust came along ({door})",
              m and not re.search(r"trust", after, re.I), after[-600:])
        if door == "the mod":
            m = t.expect(r"◆\s*b\s+limits", since=t.type("/accounts"), timeout=30)
            check("/accounts sees the conversation on b", m, t.text(mark)[-600:])
            t.escape()
            mark = t.type("/account-switch")
            m = t.expect(r"1:\s*default\s+not\s*signed\s*in", since=mark, timeout=30)
            check("/account-switch with no name shows them too, a digit for each other one", m, t.text(mark)[-600:])
            time.sleep(1.2)
            os.write(t.fd, b"1")
            m = t.expect(r"Carrying\s*the\s*conversation\s*on\s*to\s*'default'", since=mark)
            check("picking default carries it back", m, t.text(mark)[-600:])
            t.settle(quiet=3.0, cap=40)
        mark = t.type("/exit")
        m = t.expect(r"LOOP-DONE rc=\d+", since=mark, timeout=30)
        check(f"/exit ends the terminal's loop ({door})", m, t.text(mark)[-400:])
    finally:
        t.close()
        kill_sandbox_procs()
    left = list((home / ".claude-accounts/run").glob("*")) if (home / ".claude-accounts/run").exists() else []
    check(f"no notes left behind ({door})", not left, left)
    done = sorted(default.glob("projects/*/*.jsonl"))
    check(f"one conversation the whole time ({door})", len(done) == 1, [p.name for p in done])
    for f in done:
        f.unlink()


try:
    if PART == "setup":
        setup()
    else:
        commands({"mod": "the mod", "files": "the command files"}[PART])
finally:
    kill_sandbox_procs()
    shutil.rmtree(S, ignore_errors=True)

print()
print(f"{sum(ok for _, ok in results)}/{len(results)} passed")
sys.exit(0 if all(ok for _, ok in results) else 1)
