"""Stand-in for Claude Code in cca's tests. It never touches the network.

The tests copy it to <tmp>/bin/claude with an absolute python shebang, so a
running fake shows up in /proc as `claude`, like the real one.

It records how it was started (args and the env vars cca controls) as JSON
lines in $FAKE_LOG, and imitates:
  auth status --json   from the config folder's .credentials.json/.claude.json
  auth login           opens $BROWSER, then saves a fake sign-in
  setup-token          opens $BROWSER, then draws the token the way Claude's UI
                       does: only the cells that changed since the last frame
  -p                   succeeds only with the token $FAKE_VALID_TOKEN, in CLAUDE_CODE_OAUTH_TOKEN or saved
                       as the sign-in, and answers in stream-json when asked to, with the plan limits.
                       $FAKE_ANSWER: "limit" (accepted, at its weekly limit) or "offline".
                       $FAKE_IGNORES_SAVED_TOKEN: a version that takes a saved sign-in only with a refresh token
  plugin validate      takes cca's mod, or refuses it with $FAKE_MOD_ERROR
  anything else        an interactive session (sleeps $FAKE_SESSION_SLEEP). Its
                       session id is --resume's, or a new one. With
                       $FAKE_TRANSCRIPT it saves a line of conversation under
                       projects/, as Claude does. With $FAKE_RUN, the first
                       session (marker file $FAKE_RUN_ONCE) runs that shell
                       command the way a slash command or the Bash tool would,
                       with CLAUDE_PID and CLAUDE_CODE_SESSION_ID set, then
                       waits $FAKE_AFTER_RUN seconds to be closed. With
                       $FAKE_BACKGROUND, a command of Claude's runs in the background.
"""
import json
import os
import subprocess
import sys
import time
import uuid

args = sys.argv[1:]
home = os.environ["HOME"]
custom = os.environ.get("CLAUDE_CONFIG_DIR")
cfg = custom or os.path.join(home, ".claude")
global_json = os.path.join(cfg, ".claude.json") if custom else os.path.join(home, ".claude.json")
creds_path = os.path.join(cfg, ".credentials.json")
KEYS = ("CLAUDE_CONFIG_DIR", "BROWSER", "CCA_ACCOUNT", "CCA_OWN_CHROME", "CCA_ACCOUNT_DIR", "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_API_KEY", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "KEEP_ME", "CCA_USE", "CCA_SHELL",
        "CLAUDE_CODE_PLUGIN_DIRS", "CLAUDE_CODE_REMOTE_MEMORY_DIR", "CCA_ON_TOKEN",
        "PLAYWRIGHT_CLI_SESSION", "PLAYWRIGHT_MCP_IDLE_TIMEOUT", "PLAYWRIGHT_MCP_CDP_TIMEOUT",
        "CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG", "CCA_CARRIED")


def record(kind, **extra):
    log = os.environ.get("FAKE_LOG")
    if log:
        with open(log, "a") as f:
            f.write(json.dumps({"kind": kind, "args": args, "cwd": os.getcwd(), "pid": os.getpid(),
                                "env": {k: os.environ.get(k) for k in KEYS}, **extra}) + "\n")


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f)


def open_browser(url):
    b = os.environ.get("BROWSER")
    if b:
        subprocess.call([b, url])


def hard_wrap(line, width):
    return [line[i:i + width] for i in range(0, len(line), width)] or [""]


def rows_of(lines, width):
    out = []
    for line in lines:
        out.extend(hard_wrap(line, width))
    return out


def draw(old, new, out, color_rows=()):
    """Redraw like Claude's UI: back to the frame's top, then write only the
    runs of cells that differ from the previous frame, jumping with CHA."""
    if old:
        out.append(f"\x1b[{len(old)}A\r")
    new = new + [""] * (len(old) - len(new))
    for i, row in enumerate(new):
        prev = old[i] if i < len(old) else ""
        width = max(len(row), len(prev))
        a, b = prev.ljust(width), row.ljust(width)
        j = 0
        while j < width:
            if a[j] == b[j]:
                j += 1
                continue
            k = j
            while k < width and a[k] != b[k]:
                k += 1
            chunk = b[j:k]
            if i in color_rows:
                chunk = f"\x1b[38;5;220m{chunk}\x1b[39m"
            out.append(f"\x1b[{j + 1}G{chunk}")
            j = k
        out.append("\x1b[1B\r" if i + 1 < len(old) else "\r\n")
    return new


def setup_token():
    record("setup-token")
    mode = os.environ.get("FAKE_SETUP_MODE", "ok")
    token = os.environ["FAKE_TOKEN"]
    try:
        width = os.get_terminal_size(1).columns
    except OSError:
        width = 80
    out = []
    if mode == "refuse":
        sys.stdout.write("Error: This step creates a long-lived Claude.ai subscription token, which this "
                         "policy does not permit — use an API key instead.\r\n")
        sys.stdout.flush()
        sys.exit(1)
    # A line under the token's row that shares every third character with it,
    # so the redraw skips those cells: plain-text reading would lose them.
    decoy = "".join(ch if i % 3 == 0 else ("x" if ch != "x" else "y") for i, ch in enumerate(token))
    url = "https://claude.ai/oauth/authorize?code=true&state=abc"
    frame1 = ["✢ Waiting for sign-in", "Browser didn't open? Use the URL below to sign in (c to copy)",
              url, "", "", decoy, "", "Paste code here if prompted",
              "╭" + "─" * 20 + "╮", "│ >" + " " * 18 + "│", "╰" + "─" * 20 + "╯"]
    old = draw([], rows_of(frame1, width), out)
    sys.stdout.write("".join(out))
    sys.stdout.flush()
    out = []
    open_browser("https://claude.com/cai/oauth/authorize?code=true&scope=user%3Ainference")
    if mode == "wait":   # for a click that never comes. One Ctrl-C doesn't end the real one either
        import tty
        tty.setraw(0)
        time.sleep(20)
        sys.exit(0)
    time.sleep(0.2)
    heading = "Your OAuth token (valid for 1 year):" if mode != "garbled" else "Here it is:"
    frame2 = ["", "✔ Long-lived authentication token created", "", heading, "", token, "",
              "Store this token securely. You won't be able to see it again.", "",
              "Use this token by setting: export CLAUDE_CODE_OAUTH_TOKEN=<token>"]
    rows2 = rows_of(frame2, width)
    token_rows = set(range(5, 5 + len(hard_wrap(token, width))))
    draw(old, rows2, out, color_rows=token_rows)
    sys.stdout.write("".join(out))
    sys.stdout.flush()
    sys.exit(0)


if args[:2] == ["plugin", "validate"]:
    record("validate")
    why = os.environ.get("FAKE_MOD_ERROR")
    print("⚠ Found 1 warning:\n\n  ❯ author: No author information provided.\n")
    print(f"✘ Found 1 error:\n\n  ❯ {why}\n\n✘ Validation failed" if why else "✔ Validation passed with warnings")
    sys.exit(1 if why else 0)

if args[:2] == ["auth", "status"]:
    c = load(creds_path, {}).get("claudeAiOauth") or {}
    oa = load(global_json, {}).get("oauthAccount") or {}
    exp = c.get("refreshTokenExpiresAt")
    record("auth-status")
    print(json.dumps({
        "loggedIn": bool(c.get("refreshToken") or c.get("accessToken") and not os.environ.get("FAKE_IGNORES_SAVED_TOKEN")),
        "authMethod": "claude.ai" if c else "none",
        "email": oa.get("emailAddress"), "orgName": oa.get("organizationName"),
        "subscriptionType": c.get("subscriptionType"), "configDirectory": cfg,
        "loginExpiresAt": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(exp / 1000)) if exp else None,
    }))
    sys.exit(0)

if args[:2] == ["auth", "login"]:
    record("login")
    email = args[args.index("--email") + 1] if "--email" in args else None
    open_browser("https://claude.com/cai/oauth/authorize?code=true" + (f"&login_hint={email}" if email else ""))
    time.sleep(float(os.environ.get("FAKE_LOGIN_DELAY", "0") or 0))  # the person signing in
    if os.environ.get("FAKE_LOGIN_FAIL"):
        print("Login failed")
        sys.exit(1)
    if os.environ.get("FAKE_LOGIN_CANCEL"):   # Ctrl-C, or the browser closed: 2.1.358 exits 0 all the same
        sys.exit(0)
    now = time.time() * 1000
    days = float(os.environ.get("FAKE_LOGIN_DAYS", "28"))
    creds = load(creds_path, {})
    creds["claudeAiOauth"] = {
        "accessToken": "fake-access-SECRET", "refreshToken": "fake-refresh-SECRET",
        "expiresAt": now + 8 * 3600 * 1000, "refreshTokenExpiresAt": now + days * 86400 * 1000,
        "scopes": ["user:inference", "user:profile"], "subscriptionType": "max",
        "rateLimitTier": "default_claude_max_5x", "subscriptionTypeSource": "sign_in",
        "accountUuid": "fake-account", "organizationUuid": "fake-org"}
    save(creds_path, creds)
    g = load(global_json, {})
    g["oauthAccount"] = {"emailAddress": os.environ.get("FAKE_LOGIN_EMAIL") or email or "someone@example.test",
                         "organizationName": os.environ.get("FAKE_LOGIN_ORG") or "Fake Org",
                         **({"accountUuid": os.environ["FAKE_LOGIN_UUID"]} if os.environ.get("FAKE_LOGIN_UUID") else {})}
    save(global_json, g)
    print("Login successful.")
    sys.exit(0)

if args[:1] == ["setup-token"]:
    setup_token()

if "-p" in args:
    saved = load(creds_path, {}).get("claudeAiOauth") or {}
    record("print", signin=saved, seeded=load(global_json, None))
    if os.environ.get("FAKE_IGNORES_SAVED_TOKEN") and not saved.get("refreshToken"):
        saved = {}
    tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or saved.get("accessToken")
    mode = os.environ.get("FAKE_ANSWER")
    if mode == "offline":
        time.sleep(float(os.environ.get("FAKE_OFFLINE_SECONDS", "0") or 0))
        mode, code, said, more = "failed", 1, "API Error: Unable to connect to API (ConnectionRefused)", {
            "is_error": True, "api_error_status": None}
    elif not tok:
        mode, code, said, more = "failed", 1, "Not logged in · Please run /login", {
            "is_error": True, "api_error_status": None, "api_error": "no_credential"}
    elif tok not in os.environ.get("FAKE_VALID_TOKEN", "").split(","):
        mode, code, said, more = "failed", 1, "Failed to authenticate. API Error: 401 OAuth access token is invalid.", {
            "is_error": True, "api_error_status": 401}
    elif mode == "limit":
        code, said, more = 1, "You've hit your weekly limit · resets Jan 1, 2099, 7pm (Asia/Karachi)", {
            "is_error": True, "api_error_status": 429, "api_error": "usage_limit_reached"}
    else:
        code, said, more = 0, "ok", {"is_error": False, "api_error_status": None}
    if "stream-json" not in args:
        print(said, file=sys.stderr if code else sys.stdout)
        sys.exit(code)
    print(json.dumps({"type": "system", "subtype": "init", "apiKeySource": "none"}))
    if mode != "failed":
        windows = {"seven_day": {"utilization": 1, "resetsAt": 4071427200, "status": "rejected"}} if mode == "limit" else {
            "five_hour": {"utilization": 0.06, "resetsAt": 4070926800, "status": "allowed"},
            "seven_day": {"utilization": 0.29, "resetsAt": 4071427200, "status": "allowed"}}
        print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": windows}}))
    print(json.dumps({"type": "result", "subtype": "success", "result": said, **more}))
    sys.exit(code)

sid = args[args.index("--resume") + 1] if "--resume" in args[:-1] else str(uuid.uuid4())
record("session", sid=sid)
if os.environ.get("FAKE_TRANSCRIPT"):
    save(os.path.join(cfg, "projects", "-fake-project", sid + ".jsonl"), {"sessionId": sid})
once = os.environ.get("FAKE_RUN_ONCE")
if os.environ.get("FAKE_RUN") and once and not os.path.exists(once):
    open(once, "w").close()
    env = dict(os.environ, CLAUDE_PID=str(os.getpid()), CLAUDE_CODE_SESSION_ID=sid, CLAUDECODE="1")
    dev = subprocess.Popen(["/bin/sh", "-c", "sleep 30; : ~/.claude/shell-snapshots/snapshot-sh-1.sh"],
                           start_new_session=True) if os.environ.get("FAKE_BACKGROUND") else None
    with open(once, "w") as out:  # the command's output, for the test to read (it may close us midway)
        subprocess.run(["/bin/sh", "-c", os.environ["FAKE_RUN"]], env=env, stdout=out, stderr=subprocess.STDOUT)
    if dev:
        os.killpg(dev.pid, 9)
    time.sleep(float(os.environ.get("FAKE_AFTER_RUN", "10") or 0))
    sys.exit(0)
pause = float(os.environ.get("FAKE_SESSION_SLEEP", "0") or 0)
if pause:
    time.sleep(pause)
sys.exit(0)
