"""Make the pictures in the README, from a throwaway home with made-up accounts.

    python3 -m venv /tmp/v && /tmp/v/bin/pip install pyte pillow fonttools
    /tmp/v/bin/python docs/make_visuals.py

It runs the real cca and the real Claude Code in a virtual terminal (pyte) and
draws what the terminal shows with Pillow. Every account, email, figure and
conversation here is invented. Nothing reads your own ~/.claude or your
accounts, all of it runs with the network cut off (unshare, so on Linux), and
the throwaway home is deleted at the end.

Writes docs/img/: ls.png, picker.png, accounts.png, typeahead.png,
switch.webp (the whole /account-switch, animated) and switched.png."""
import fcntl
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
import tempfile
import termios
import time
import uuid
from pathlib import Path

import pyte
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
CCA = HERE.parent / "cca"
OUT = HERE / "img"
REAL_HOME = Path.home()
CLAUDE = shutil.which("claude", path=f"{REAL_HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin")
ZSH = shutil.which("zsh")
if not CLAUDE or not ZSH or not shutil.which("unshare"):
    sys.exit("Needs Claude Code (`claude`), zsh and unshare (Linux).")
if "CCA_VISUALS" not in os.environ:   # once more, with no network: the made-up sign-ins never leave this computer
    os.execvpe("unshare", ["unshare", "--user", "--map-current-user", "--net", sys.executable, *sys.argv],
               dict(os.environ, CCA_VISUALS="1"))

# ------------------------------------------------------------------ drawing

FONT_DIRS = ["/usr/share/fonts/jetbrains-mono-fonts", "/usr/share/fonts/truetype/jetbrains-mono",
             str(REAL_HOME / ".local/share/fonts")]
EMOJI_FONT = "/usr/share/fonts/google-noto-emoji-fonts/NotoEmoji-Regular.ttf"
# the emoji are drawn in one colour each, from the black-and-white Noto Emoji
EMOJI_COLOUR = {"⚠": "#e3b341", "▶": "#7cb7ff", "⏸": "#8693a1"}
# block elements as the quarters of a cell they fill
_Q = ("tl", "tr", "bl", "br")
BLOCKS = {"█": _Q, "▀": ("tl", "tr"), "▄": ("bl", "br"), "▌": ("tl", "bl"), "▐": ("tr", "br"),
          "▘": ("tl",), "▝": ("tr",), "▖": ("bl",), "▗": ("br",), "▚": ("tl", "br"), "▞": ("tr", "bl"),
          "▛": ("tl", "tr", "bl"), "▜": ("tl", "tr", "br"), "▙": ("tl", "bl", "br"), "▟": ("tr", "bl", "br")}
# the lines cca's bars and Claude Code's frames are made of: name: (how thick, in cells)
LINES = {"━": 0.13, "─": 0.05}
# lines that only the made-up accounts cause (a real one has neither)
NOISE = ("Remote managed settings failed", "organization's settings didn't load", "manual mode on",
         "could not be restored")


def find_font(name):
    for d in FONT_DIRS:
        for ext in (".ttf", ".otf"):
            p = Path(d) / (name + ext)
            if p.exists():
                return str(p)
    sys.exit(f"Can't find the font {name} (JetBrains Mono).")


# a calm dark palette (the 16 ANSI colours, then the default text and background)
PALETTE = {
    "black": "#1b2129", "red": "#f47067", "green": "#84cc6a", "brown": "#e3b341", "yellow": "#e3b341",
    "blue": "#7cb7ff", "magenta": "#b9a3f5", "cyan": "#4fd1c5", "white": "#dce3ea",
    "brightblack": "#5c6773", "brightred": "#ff8a80", "brightgreen": "#a3e48a", "brightyellow": "#f5d06b",
    "brightblue": "#a5cdff", "brightmagenta": "#d2c3ff", "brightcyan": "#7ee8de", "brightwhite": "#ffffff",
}
FG, BG = "#dce3ea", "#0f141a"


class Painter:
    def __init__(self, scale=2.0):
        self.s = scale
        size = round(14 * scale)
        self.font = ImageFont.truetype(find_font("JetBrainsMono-Regular"), size)
        self.bold = ImageFont.truetype(find_font("JetBrainsMono-Bold"), size)
        self.italic = ImageFont.truetype(find_font("JetBrainsMono-Italic"), size)
        self.cw = self.font.getlength("M")
        self.ch = round(size * 1.38)
        self.size = size
        self.emoji = ImageFont.truetype(EMOJI_FONT, round(size * 0.95)) if Path(EMOJI_FONT).exists() else None
        # symbols JetBrains Mono lacks (Claude Code's ⎿ ⏺ ✻ …) come from Symbola
        self.has = set(TTFont(find_font("JetBrainsMono-Regular")).getBestCmap())
        self.has_emoji = set(TTFont(EMOJI_FONT).getBestCmap()) if self.emoji else set()
        sym = "/usr/share/fonts/gdouros-symbola/Symbola.ttf"
        self.symbols = ImageFont.truetype(sym, size) if Path(sym).exists() else self.font

    def colour(self, c, default):
        if c in ("default", None):
            return default
        if c in PALETTE:
            return PALETTE[c]
        if len(c) == 6:
            return "#" + c
        return default

    def terminal(self, snap, title, crop_rows=None):
        """A terminal window holding one screen snapshot."""
        rows = snap if crop_rows is None else snap[crop_rows[0]:crop_rows[1]]
        kept = []
        for r in rows:
            text = "".join(c[0] for c in r)
            if any(n in text for n in NOISE):
                continue
            if not text.strip() and kept and not "".join(c[0] for c in kept[-1]).strip():
                continue   # no double gaps where a line went
            kept.append(r)
        if crop_rows is None:   # same size every frame: what went comes back as blank rows below
            kept += [[(" ", "default", "default", False, False, False)] * len(rows[0])] * (len(rows) - len(kept))
        rows = kept
        cols = max(len(r) for r in rows)
        s = self.s
        pad, bar = round(18 * s), round(34 * s)
        w = round(cols * self.cw + 2 * pad)
        h = round(len(rows) * self.ch + 2 * pad + bar)
        win = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(win)
        r = round(12 * s)
        d.rounded_rectangle([0, 0, w - 1, h - 1], r, fill=BG)
        d.rounded_rectangle([0, 0, w - 1, bar + r], r, fill="#161c23")
        d.rectangle([0, bar, w - 1, bar + r], fill=BG)
        d.line([0, bar, w, bar], fill="#232b34", width=max(1, round(s)))
        d.rounded_rectangle([0, 0, w - 1, h - 1], r, outline="#2a323c", width=max(1, round(s)))
        for i, c in enumerate(("#f47067", "#e3b341", "#84cc6a")):
            cx, cy, rr = round((20 + i * 20) * s), bar // 2, round(6 * s)
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=c)
        tw = d.textlength(title, font=self.font)
        d.text(((w - tw) / 2, (bar - self.size) / 2 - s), title, font=self.font, fill="#8693a1")
        y0 = bar + pad
        X = lambda x: round(pad + x * self.cw)   # whole-pixel cell edges: no seams between cells
        Y = lambda y: round(y0 + y * self.ch)
        cells = []
        for y, row in enumerate(rows):
            for x, cell in enumerate(row):
                ch, fg, bg, bold, italic, rev = cell
                fgc, bgc = self.colour(fg, FG), self.colour(bg, None)
                if rev:
                    fgc, bgc = (bgc or BG), fgc
                if bgc:   # every background first, so no cell paints over its neighbour's glyph
                    d.rectangle([X(x), Y(y), X(x + 1) - 1, Y(y + 1) - 1], fill=bgc)
                if ch and ch != " ":
                    cells.append((x, y, ch, fgc, bold, italic))
        for x, y, ch, fgc, bold, italic in cells:
            px, py = pad + x * self.cw, y0 + y * self.ch
            if ch[0] == "⏵":   # (before "auto mode on") in no font here: a small triangle, as a terminal shows it
                mx, my, k = px + self.cw * 0.18, py + self.ch * 0.5, self.cw * 0.62
                d.polygon([(mx, my - k * 0.62), (mx, my + k * 0.62), (mx + k, my)], fill=fgc)
                continue
            if self.emoji and (ch[0] in EMOJI_COLOUR or (ord(ch[0]) not in self.has and ord(ch[0]) in self.has_emoji)):
                d.text((px, py + (self.ch - self.size) / 2 - s), ch[0], font=self.emoji,
                       fill=EMOJI_COLOUR.get(ch[0], "#c9d1d9"))
                continue
            if ch[0] in BLOCKS:   # block elements fill their quarters of the cell, as a terminal draws them
                xs = (X(x), round(pad + (x + 0.5) * self.cw), X(x + 1))
                ys = (Y(y), round(y0 + (y + 0.5) * self.ch), Y(y + 1))
                for q in BLOCKS[ch[0]]:
                    i, j = (0 if "l" in q else 1), (0 if "t" in q else 1)
                    d.rectangle([xs[i], ys[j], xs[i + 1] - 1, ys[j + 1] - 1], fill=fgc)
                continue
            if ch[0] in LINES:   # whole cells wide, so a bar has no gaps
                th = max(1, round(self.ch * LINES[ch[0]] * 0.62))
                mid = round(y0 + (y + 0.5) * self.ch)
                d.rectangle([X(x), mid - th // 2, X(x + 1) - 1, mid - th // 2 + th - 1], fill=fgc)
                continue
            font = self.bold if bold else self.italic if italic else self.font
            if ord(ch[0]) not in self.has:
                font = self.symbols
            d.text((px, py + (self.ch - self.size) / 2 - 2 * s), ch, font=font, fill=fgc)
        return win

    def framed(self, win, margin=48):
        """The window on a soft backdrop, with a shadow."""
        m = round(margin * self.s)
        im = Image.new("RGBA", (win.width + 2 * m, win.height + 2 * m))
        top, bottom = (0x23, 0x2f, 0x3f), (0x10, 0x1a, 0x22)
        g = ImageDraw.Draw(im)
        for y in range(im.height):
            t = y / im.height
            g.line([0, y, im.width, y], fill=tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
        shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle([m, m + round(10 * self.s), m + win.width, m + win.height + round(10 * self.s)],
                                                 round(14 * self.s), fill=(0, 0, 0, 120))
        from PIL import ImageFilter
        im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(round(18 * self.s))))
        im.alpha_composite(win, (m, m))
        return im


# ----------------------------------------------------------------- terminal

class Term:
    """A program in a pty, seen through pyte."""

    def __init__(self, argv, env, cwd, cols=118, rows=32):
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                os.chdir(cwd)
                os.execve(argv[0], argv, env)
            finally:
                os._exit(127)
        self.frames = []          # (time, snapshot) whenever the screen changed
        self.recording = False
        self._last = None

    def snap(self):
        out = []
        for y in range(self.screen.lines):
            line = self.screen.buffer[y]
            row = []
            for x in range(self.screen.columns):
                c = line[x]
                row.append((c.data, c.fg, c.bg, c.bold, c.italics, c.reverse))
            out.append(row)
        if self.screen.cursor and not self.screen.cursor.hidden:
            y, x = self.screen.cursor.y, self.screen.cursor.x
            if 0 <= y < len(out) and 0 <= x < len(out[y]):
                ch, fg, bg, b, i, _r = out[y][x]
                out[y][x] = (ch, fg, bg, b, i, True)
        return out

    def text(self):
        return "\n".join(self.screen.display)

    def pump(self, t=0.05):
        if select.select([self.fd], [], [], t)[0]:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                return False
            if not data:
                return False
            # keyboard-protocol queries (CSI ? u and friends) that pyte would print as text
            # (and pyte knows no dimmed text: that gets its colour here)
            data_seen = re.sub(rb"\x1b\[[?>=<][0-9;]*u", b"", data)
            self.stream.feed(re.sub(rb"\x1b\[2m", b"\x1b[38;2;128;138;150m", data_seen))
            # answer "where is the cursor?" so full-screen programs draw
            if b"\x1b[6n" in data:
                os.write(self.fd, f"\x1b[{self.screen.cursor.y + 1};{self.screen.cursor.x + 1}R".encode())
            if self.recording:
                s = self.snap()
                if s != self._last:
                    self.frames.append((time.time(), s))
                    self._last = s
        return True

    def wait(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.pump(0.05)
        if self.recording:   # hold the last frame
            self.frames.append((time.time(), self._last or self.snap()))

    def expect(self, text, timeout=40):
        end = time.time() + timeout
        while time.time() < end:
            if text in self.text().replace(" ", " "):
                return True
            self.pump(0.1)
        raise RuntimeError(f"never saw {text!r} on screen:\n{self.text()}")

    def settle(self, quiet=1.2, cap=20):
        end, last, still = time.time() + cap, self.text(), time.time()
        while time.time() < end:
            self.pump(0.1)
            now = self.text()
            if now != last:
                last, still = now, time.time()
            elif time.time() - still >= quiet:
                return

    def keys(self, s, delay=0.07):
        for ch in s:
            os.write(self.fd, ch.encode())
            self.wait(delay)

    def close(self):
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass
        os.close(self.fd)


# ------------------------------------------------------------------ sandbox

S = Path(tempfile.mkdtemp(prefix="cca-visuals-"))
home, binp = S / "home", S / "bin"
default = home / ".claude"
work = home / "work" / "acme-site"
for d in (default / "plugins", binp, work, home / "work" / "globex-api"):
    d.mkdir(parents=True)
(binp / "google-chrome").write_text("#!/bin/sh\nexit 0\n")
(binp / "xdg-open").write_text("#!/bin/sh\nexit 0\n")
(binp / "statusline").write_text(
    "#!/bin/bash\n# a small status line for the pictures: model and folder\n"
    "j=$(cat)\nm=$(printf '%s' \"$j\" | python3 -c 'import json,sys; print(json.load(sys.stdin)[\"model\"][\"display_name\"])' 2>/dev/null)\n"
    f"h='{home}'\nd=$PWD; d=${{d/#$h/\\~}}\n"
    "printf '\\033[38;2;79;209;197m%s\\033[0m \\033[38;2;92;103;115m│\\033[0m \\033[38;2;220;227;234m%s\\033[0m\\n' \"${m:-Claude}\" \"$d\"\n")
for f in binp.iterdir():
    f.chmod(0o755)
(binp / "cca").symlink_to(CCA)

NOW = time.time()
DAY = 86400
version = (subprocess.run([CLAUDE, "--version"], capture_output=True, text=True).stdout.split() or ["0"])[0]
ENV = {"HOME": str(home), "PATH": f"{binp}:{os.path.dirname(CLAUDE)}:/usr/bin:/bin", "TERM": "xterm-256color",
       "COLORTERM": "truecolor", "LANG": "C.UTF-8", "CCA_CHROME": "google-chrome", "DISABLE_AUTOUPDATER": "1",
       "CCA_CLAUDE_BIN": CLAUDE, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "SHELL": ZSH,
       "CCA_OFFLINE": "1", "USER": "you"}

base_json = {"hasCompletedOnboarding": True, "theme": "dark", "lastOnboardingVersion": version,
             "projects": {str(home / "work"): {"hasTrustDialogAccepted": True}}}
(default / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": str(binp / "statusline")}}))
(home / ".claude.json").write_text(json.dumps(dict(base_json, oauthAccount={"emailAddress": "you@example.com"})))


def cca(*args):
    r = subprocess.run(["/usr/bin/python3", str(CCA), *args], env=ENV, cwd=home, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=60)
    if r.returncode:
        raise RuntimeError(f"cca {' '.join(args)}: {r.stdout}{r.stderr}")
    return r


ACCOUNTS = {   # name: email, organisation, days left of the sign-in (None: on its token) and the token, 5h and week used, hours ago
    "acme": ("ops@acme.example", "Acme Inc", 26, 361, 91, 45, 0.1),
    "globex": ("dev@globex.example", "Globex", 9, 344, 5, 17, 0.1),
    "initech": ("peter@initech.example", "Initech", None, 311, 36, 62, 0.1),
}


def usage(folder, five, week, ago):
    """An account's limits, the way cca keeps Anthropic's last answer."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "usage.json").write_text(json.dumps({
        "five_hour": {"used": five, "resets_at": int(NOW + 2.3 * 3600)},
        "seven_day": {"used": week, "resets_at": int(NOW + 4.6 * DAY)},
        "updated": NOW - ago * 3600, "error": None, "retry": 0, "checked": NOW - ago * 3600}))


def signed_in(folder, days, token=None):
    """A made-up sign-in as Claude Code saves it, or the 1-year token in its place."""
    o = {"accessToken": token or "sk-ant-oat01-" + "Y" * 92 + "AA", "refreshToken": None if token else "sk-ant-ort01-" + "X" * 92 + "AA",
         "expiresAt": int((NOW + (days * DAY if token else 7 * 3600)) * 1000), "subscriptionType": "max",
         "scopes": ["user:inference"] if token else ["user:inference", "user:mcp_servers", "user:profile", "user:sessions:claude_code"]}
    if not token:
        o["refreshTokenExpiresAt"] = int((NOW + days * DAY) * 1000)
    (folder / ".credentials.json").write_text(json.dumps({"claudeAiOauth": o}))
    (folder / ".credentials.json").chmod(0o600)


try:
    for name, (email, org, days, year, five, week, ago) in ACCOUNTS.items():
        cca("add", name, "--email", email, "--no-login")
        a = home / ".claude-accounts" / "accounts" / name
        ids = {"accountUuid": str(uuid.uuid4()), "organizationUuid": str(uuid.uuid4())}
        (a / "claude" / ".claude.json").write_text(json.dumps(dict(
            base_json, oauthAccount={"emailAddress": email, "organizationName": org, **ids})))
        token = "sk-ant-oat01-" + name[0].upper() * 92 + "AA"
        (a / "token").write_text(token)
        (a / "token").chmod(0o600)
        meta = json.loads((a / "account.json").read_text())
        meta["token"] = {"created": NOW - (365 - year) * DAY, "expires": NOW + year * DAY, "verified": True,
                         "checked": NOW, "valid_for": "1 year"}
        (a / "account.json").write_text(json.dumps(meta))
        signed_in(a / "claude", days or year, None if days else token)
        usage(a / "cache" / "cca", five, week, ago)
    signed_in(default, 20)
    usage(home / ".claude-accounts" / "cache" / "default", 38, 20, 0.1)
    cca("rename", "default", "personal")
    cca("map", "acme", str(work))
    cca("map", "globex", str(home / "work" / "globex-api"))
    cca("setup-shell")
    cca("question", "--off")   # nothing here belongs to anyone: the switch just goes on

    OUT.mkdir(exist_ok=True)
    P = Painter(2.0)

    def shell(cols=118, rows=32):
        zdot = S / "zdot"
        zdot.mkdir(exist_ok=True)
        (zdot / ".zshrc").write_text(
            f"source {home}/.claude-accounts/shell/cca.zsh\n"
            "PROMPT='%F{#4fd1c5}%~%f %F{#b9a3f5}❯%f '\nunsetopt PROMPT_SP\n")
        env = dict(ENV, ZDOTDIR=str(zdot))
        t = Term([ZSH, "-i"], env, str(work), cols=cols, rows=rows)
        t.settle(0.8, 10)
        return t

    def rows_used(snap):
        last = max((i for i, r in enumerate(snap) if "".join(c[0] for c in r).strip()), default=0)
        return last + 1

    # 1. cca ls
    t = shell(cols=104, rows=34)
    t.keys("cca ls\r", 0.01)
    t.expect("5 hours left")
    t.settle(0.8)
    s = t.snap()
    P.framed(P.terminal(s, "cca ls", (0, rows_used(s)))).convert("RGB").save(OUT / "ls.png", optimize=True)
    t.close()

    # 2. the picker
    t = shell(cols=104, rows=24)
    t.keys("cca\r", 0.01)
    t.expect("enter")
    t.settle(0.8)
    os.write(t.fd, b"\x1b[B")   # one write: a lone Escape would quit
    t.settle(0.8)
    s = t.snap()
    P.framed(P.terminal(s, "cca", (0, rows_used(s)))).convert("RGB").save(OUT / "picker.png", optimize=True)
    t.keys("q")
    t.close()

    # 3. inside Claude: a conversation on acme, and /account-switch to globex, which the same session
    #    goes on as. It holds the sample conversation below; nothing is sent to a model.
    sid = str(uuid.uuid4())
    proj = default / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(work))
    proj.mkdir(parents=True, exist_ok=True)
    lines, parent = [], None
    talk = [
        ("user", "The checkout page double-charges when someone clicks Pay twice. Can you fix it?"),
        ("assistant", "Found it: `submitPayment()` in `src/checkout/pay.ts` has no guard, so a second click "
                      "starts a second charge before the first one returns.\n\nI've made the button disable itself "
                      "while a payment is in flight, and the server now rejects a repeat with the same idempotency "
                      "key. Two tests cover the double click. Want me to run the suite?"),
        ("user", "Yes, run it"),
    ]
    for i, (role, text) in enumerate(talk):
        u = str(uuid.uuid4())
        ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - 600 + i * 60))
        e = {"parentUuid": parent, "isSidechain": False, "userType": "external", "cwd": str(work), "sessionId": sid,
             "version": version, "gitBranch": "main", "type": role, "uuid": u, "timestamp": ts}
        if role == "user":
            e["message"] = {"role": "user", "content": text}
        else:
            e["message"] = {"id": "msg_" + u[:8], "type": "message", "role": "assistant", "model": "claude-sonnet-5-6",
                            "content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}
        lines.append(json.dumps(e))
        parent = u
    (proj / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")

    t = shell(cols=104, rows=30)
    t.recording = True
    t.wait(0.6)
    t.keys("claude --resume " + sid[:0], 0.0)   # typed fast: the id isn't the point
    os.write(t.fd, (sid + "\r").encode())
    t.expect("Claude account: acme", 40)
    t.expect("idempotency", 40)
    t.settle(1.5, 30)
    t.wait(1.5)
    t.keys("/account-switch", 0.09)
    t.settle(1.0, 10)
    t.wait(1.2)
    P.framed(P.terminal(t.snap(), "claude · /account-switch")).convert("RGB").save(OUT / "typeahead.png", optimize=True)
    t.keys("\r", 0)
    t.expect("Go on with which account?", 30)
    t.settle(1.0, 15)
    t.wait(2.0)
    s = t.snap()
    P.framed(P.terminal(s, "claude · /account-switch", (0, rows_used(s)))).convert("RGB").save(OUT / "accounts.png", optimize=True)
    t.keys("\r", 0)
    t.expect("◆ globex    5 hours", 20)
    t.expect("◆ globex", 5)           # and the status line says so at once
    t.settle(1.5, 30)
    t.wait(3.0)
    frames = list(t.frames)
    t.keys("/exit\r", 0.02)
    t.settle(1.0, 10)
    t.close()

    # the animation: the window at 1x, each frame held until the next one
    P1 = Painter(1.0)
    imgs, durs = [], []
    t0 = frames[0][0]
    prev_t = t0
    for i, (ts, snap) in enumerate(frames):
        nxt = frames[i + 1][0] if i + 1 < len(frames) else ts + 2.5
        dur = max(40, min(4000, int((nxt - ts) * 1000)))
        if imgs and dur < 40:
            continue
        imgs.append(P1.framed(P1.terminal(snap, "claude · /account-switch keeps the session"), 28).convert("RGB"))
        durs.append(dur)
    imgs[0].save(OUT / "switch.webp", save_all=True, append_images=imgs[1:], duration=durs, loop=0,
                 quality=82, method=4)
    imgs[-1].save(OUT / "switched.png", optimize=True)
    print(f"{len(imgs)} frames in switch.webp")
finally:
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                blob = Path(f"/proc/{p}/environ").read_bytes()
            except OSError:
                continue
            if str(S).encode() in blob and int(p) != os.getpid():
                try:
                    os.kill(int(p), signal.SIGKILL)
                except ProcessLookupError:
                    pass
    shutil.rmtree(S, ignore_errors=True)

for f in sorted(OUT.iterdir()):
    print(f"{f.name}: {f.stat().st_size // 1024} KB")
