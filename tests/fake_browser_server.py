"""Stands in for Microsoft's browser server, its extension and Chrome (tests of cca's chrome.py): what it's asked comes
on stdin, as JSON-RPC. The tabs live in the file $FAKE_CHROME, as they'd live in Chrome, and stay when this ends."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote

BOX = Path(os.environ["FAKE_CHROME"])
ARGS = sys.argv[1:]
TITLE = ARGS[ARGS.index("--session-name") + 1]
OUT = Path(ARGS[ARGS.index("--output-dir") + 1])
TOOLS = ["browser_close", "browser_tabs", "browser_navigate", "browser_snapshot", "browser_click", "browser_evaluate",
         "browser_wait_for"]


def box(change=None):
    it = json.loads(BOX.read_text())
    if change:
        change(it)
        new = BOX.with_suffix(f".{os.getpid()}")
        new.write_text(json.dumps(it))
        os.replace(new, BOX)
    return it


def note(what, **more):
    with open(str(BOX) + ".log", "a") as f:
        f.write(json.dumps({"what": what, "pid": os.getpid(), **more}) + "\n")


def answer(n, text, bad=False):
    if connected and not box().get("mute"):   # as the script in each page does it
        ids = [] if os.environ.get("FAKE_UNNUMBERED") else [t["id"] for t in mine()]
        Path(os.environ["CCA_OUT"], "look").write_text(json.dumps({"line": f"{os.getpid()}.{connected}", "ids": ids}))
    result = {"content": [{"type": "text", "text": text}], **({"isError": True} if bad else {})}
    print(json.dumps({"jsonrpc": "2.0", "id": n, "result": result}), flush=True)


connected, current = 0, 0   # (0, or how often it has)
times = 0


def mine():
    return [t for t in box()["tabs"] if t["group"] == TITLE and not t.get("asleep")]


def opened(url):
    def change(it):
        it["made"] = it.get("made", 0) + 1
        it["tabs"].append({"url": url, "group": TITLE, "id": f"tab{it['made']}"})
    box(change)


def connect():
    """Opens its page in Chrome (through cca's start script), and takes the tabs of its group, or a blank one."""
    global connected, current, times
    late = box().get("late", 0)   # that often it isn't up in time
    if late:
        box(lambda it: it.update(late=late - 1))
    if late or os.environ.get("PLAYWRIGHT_MCP_EXTENSION_TOKEN") != box()["key"]:
        return "### Error\nTimeoutError: Playwright extension did not connect within 12s after opening the connect page."
    m = re.search(r"executablePath=([^&]+)", ARGS[ARGS.index("--cdp-endpoint") + 1])
    if m:
        subprocess.run([unquote(m[1]), "--profile-directory=Default", "chrome-extension://x/connect.html?token=KEY"], check=True)
    if any(t.get("hangs") for t in mine()):
        return "### Error\nTimeoutError: initializeServer: Timeout 12000ms exceeded."
    if not mine():
        opened("about:blank")
    times += 1
    connected, current = times, 0
    note("connect")


def listed():
    return "\n".join(f"- {i}: {'(current) ' if i == current else ''}[{'(not answering)' if t.get('hangs') else 'A page'}]({t['url']})"
                     for i, t in enumerate(mine()))


def go_to(url):
    def change(it):
        [t for t in it["tabs"] if t["group"] == TITLE and not t.get("asleep")][current]["url"] = url
    box(change)


def page(url):
    """A page's text, as a file and then the way to it; http://long has a lot of it, http://refs two buttons."""
    text = f"- heading \"{url}\"\n" + ('- button "Save" [ref=e2]\n- button "Mail" [ref=f1e3]\n' if "refs" in url else "") + ("- link \"Another row\"\n" * 4000 if "long" in url else "")
    (OUT / "page.yml").write_text(text)
    return text, f"### Page\n- Page URL: {url}\n### Snapshot r1\n- [Snapshot]({OUT / 'page.yml'})"


def step(n, name, a):
    global connected, current
    if box().get("silent"):
        return None
    if box().get("slips") == name:   # the connection goes just before it, and it makes a new one by itself
        box(lambda it: it.pop("slips"))
        connected = 0
    if not connected:
        why = connect()
        if why:
            return answer(n, why, bad=True)
    note("step", name=name, args=a, tab=mine()[current]["id"] if current < len(mine()) else None)
    if box().get("break") == name:   # the connection goes in the middle of this one
        box(lambda it: it.pop("break"))
        connected = 0
        if name == "browser_click":
            box(lambda it: it.update(clicks=it.get("clicks", []) + [mine()[current]["url"]]))
        return answer(n, "### Error\nError: Target page, context or browser has been closed", bad=True)
    if name == "browser_tabs":
        if a["action"] == "list" and not mine():
            opened("about:blank")
            current = 0
        if a["action"] == "new":
            opened(a.get("url") or "about:blank")
            current = len(mine()) - 1
        elif a["action"] == "select":
            current = a["index"]
        elif a["action"] == "close":
            gone = mine()[a.get("index", current)]
            box(lambda it: it["tabs"].remove(gone))
            current = 0
        return answer(n, "### Result\n" + (listed() or "No open tabs. Navigate to a URL to create one."))
    if current < len(mine()) and mine()[current].get("hangs"):
        return None
    if a.get("target") == "e9":
        return answer(n, "### Error\nError: Ref e9 not found in the current page snapshot. Try capturing new snapshot.", bad=True)
    if name == "browser_navigate":
        go_to(a["url"])
        if "slow" in a["url"]:   # as the script in the page does it
            Path(os.environ["CCA_OUT"], "news").write_text("The page was still loading.")
        return answer(n, page(a["url"])[1] + f"\n### Events\n- New console entries: {OUT / 'console.log'}#L1")
    closing = name == "browser_click" and a.get("target") == "close"   # the page closes itself,
    if closing or name == "browser_handle_dialog":                     # or was asked whether it may be closed
        gone = mine()[current]
        box(lambda it: it["tabs"].remove(gone))
        current = 0
        if closing and not mine():
            return answer(n, "### Open tabs\nNo open tabs. Navigate to a URL to create one.\n### Error\nNo open tabs. "
                             "The page was closed before a snapshot could be captured.", bad=True)
        return answer(n, "")
    if name == "browser_click":
        box(lambda it: it.update(clicks=it.get("clicks", []) + [mine()[current]["url"]]))
        if a.get("target") == "die":
            os._exit(1)
        if a.get("target") == "slow page":   # it was clicked; what's on the page then didn't come in time
            return answer(n, "### Error\nTimeoutError: browserBackend.callTool: Timeout 30000ms exceeded.", bad=True)
        return answer(n, page(mine()[current]["url"])[1] + "\n### Snapshot changes since r1\n```diff\n+ - text: clicked\n```\n"
                         f"### Events\n- New console entries: {OUT / 'console.log'}#L2\n- Downloading file a.pdf")
    if name == "browser_evaluate" and a.get("function") == "hang":
        return None
    if name == "browser_snapshot" and "filename" in a:
        if Path(a["filename"]).parent.exists():
            Path(a["filename"]).write_text(page(mine()[current]["url"])[0])
        return answer(n, f"### Result\n- [Snapshot]({a['filename']})")
    if name == "browser_snapshot" and "long" in mine()[current]["url"]:
        return answer(n, "### Snapshot r2\n```yaml\n" + page(mine()[current]["url"])[0] + "```")
    if name in ("browser_evaluate", "browser_snapshot", "browser_wait_for"):
        return answer(n, "### Result\n" + json.dumps(mine()[current]["url"] if mine() else None))
    return answer(n, f"### Error\nError: no tool {name}", bad=True)


note("start", args=ARGS, env=sorted(os.environ))
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"capabilities": {"tools": {}}}}), flush=True)
    elif m.get("method") == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"tools": [
            {"name": t, "inputSchema": {"type": "object"}} for t in TOOLS]}}), flush=True)
    elif m.get("method") == "tools/call":
        step(m["id"], m["params"]["name"], m["params"]["arguments"])
    elif m.get("method") == "notifications/cancelled":
        note("stop")
note("end")
time.sleep(.01)
