# Claude Code Accounts (`cca`)

**Use several Claude accounts in Claude Code, and move a running conversation
from one account to another without logging out.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.9+, standard library only](https://img.shields.io/badge/python-3.9%2B%20stdlib-informational)
![Linux · macOS · Windows](https://img.shields.io/badge/platform-Linux%20%C2%B7%20macOS%20%C2%B7%20Windows-lightgrey)
[![tests](https://github.com/VicegerentPrince/claude-code-accounts/actions/workflows/tests.yml/badge.svg)](https://github.com/VicegerentPrince/claude-code-accounts/actions/workflows/tests.yml)
![Tests: 127](https://img.shields.io/badge/tests-127%20passing-brightgreen)

![/account-switch moves a running conversation from acme to globex: same history, other account](docs/img/switch.webp)

You work for several clients, or you have a work account and a personal one.
Claude Code keeps one sign-in, so switching means `/logout`, `/login`, and
often asking someone for a one-time code, every single time, and you lose your
place. `cca` fixes that:

- **Sign in once per account, then switch freely.** No more codes, no more
  logging out. Each account keeps its own sign-in in its own folder, so
  nothing is copied, swapped or revoked.
- **`/account-switch` keeps the conversation.** Inside Claude, switch to
  another account and the same conversation carries on there, with its full
  history, in about 1.5 seconds. Handy when one account hits its limit
  mid-task.
- **The right account per folder.** `cca map acme ~/work/acme` means plain
  `claude` in that folder always uses acme. Everywhere else nothing changes.
- **Accounts side by side.** Sessions on different accounts run at the same
  time without touching each other.
- **Every limit at a glance.** `cca ls` and `/accounts` show each account's
  5-hour and weekly limit left, and when its sign-in ends.
- **/ commands that work even at a limit.** `/account-switch`, `/accounts`,
  `/account-map` and the others run on your computer, not the model, with
  typeahead, arrow-key lists and "did you mean" for typos.
- **A sign-in that lasts.** Each account can get a 1-year token, and each one
  has its own browser profile, so renewing a sign-in is usually one click.

One Python file, standard library only. Linux and macOS (zsh or bash), and Windows (PowerShell).

![cca ls: every account with its limits left, email, sign-in, 1-year token and folders](docs/img/ls.png)

## How it compares

Most Claude Code account switchers swap the credentials file (or the keychain
entry) in place, so only one account is live at a time, and a conversation
started on one account can't be resumed on another. `cca` gives each account
its own `CLAUDE_CONFIG_DIR` and shares the rest:

| | Credential-swapping switchers | `cca` |
|---|---|---|
| Accounts signed in at once | one | all of them |
| Sessions on two accounts at the same time | no | yes |
| Continue the same conversation on another account | no | yes, `/account-switch` |
| History, `/resume`, memory, settings, plugins | per account or swapped | shared |
| Account chosen by folder | rarely | `cca map` |
| Switch from inside Claude | no | / commands, even at a limit |
| Risk of a swap logging an account out | yes | none: nothing is swapped |

## Install

**Linux and macOS**

```sh
git clone https://github.com/VicegerentPrince/claude-code-accounts.git ~/.local/share/claude-code-accounts
mkdir -p ~/.local/bin && ln -s ~/.local/share/claude-code-accounts/cca ~/.local/bin/cca
cca setup-shell     # one line in ~/.zshrc or ~/.bashrc (with a backup), and the / commands
```

**Windows** (PowerShell, with [Git for Windows](https://git-scm.com/download/win), which Claude Code needs anyway)

```powershell
git clone https://github.com/VicegerentPrince/claude-code-accounts.git $HOME\.claude-code-accounts
python $HOME\.claude-code-accounts\cca setup-shell   # your PowerShell profile, PATH, and the / commands
```

Open a new terminal. `cca setup-shell --remove` takes it out again; `git pull`
updates it. Needs Claude Code and Python 3.9+, and for signing in each account
in its own browser profile: Chrome, Chromium, Brave, Edge or Firefox.

### What differs by system

| | Linux | macOS | Windows |
|---|---|---|---|
| Accounts, folders, `/account-switch`, limits | ✓ | ✓ | ✓ |
| Shell | zsh, bash | zsh, bash | PowerShell 5.1 and 7 |
| Where Claude keeps a sign-in | file | Keychain (cca reads it with `security`; allow it once per account) | file |
| Sign-in links open in the account's own browser profile | ✓ | ✓ | `cca browser <name>` opens that profile; links Claude opens go to your normal browser |
| 1-year token | read off the screen | read off the screen | Claude shows it and you paste it |
| Shared folders | symbolic links | symbolic links | symbolic links with Developer Mode; otherwise junctions and hard links (no admin needed) |

The test suite runs on all three on every push (the badge at the top).

## Add a client's account

```sh
cca add acme --email ops@acme.com
cca map acme ~/work/acme        # plain `claude` in that folder now uses acme
```

`cca add` opens a Chrome window with **acme's own browser profile**. You sign
in there. If claude.ai sends a code, it goes to the client, and this is the one
time you need them. The profile keeps that claude.ai sign-in, so later renewals
are usually a single click with no code.

Then cca offers a **1-year token** (see below). Say yes only if the client is
fine with it.

## Switching

| You want | Type |
|---|---|
| Claude in a mapped client folder | `claude` |
| Another account, just this once | `claude @acme` |
| To pick with the arrow keys | `cca` (or `claude @`) |
| To move this conversation to another account (say you hit a limit) | `/account-switch` inside Claude |
| This terminal on one account, in every folder | `cca use acme`, undo with `cca use --off` |
| One account in every folder without a mapping | `cca global acme`, undo with `cca global --off` |
| To know which account plain `claude` uses here, and why | `cca which` |
| Every account, its limits left, and when its sign-in ends | `cca ls` (or `/accounts` inside Claude) |
| To rename an account | `cca rename acme acme-old` |
| Your own account, with no cca involved | `command claude` |

Plain `claude` picks the account in this order:

1. `claude @name`: you said so, for this session.
2. `CLAUDE_CONFIG_DIR` already set: left alone.
3. Inside a running Claude session (when Claude itself runs `claude`): it stays
   on that session's account.
4. This terminal's `cca use`. It's a shell variable that is never exported, so
   nothing started from the terminal inherits it. If it overrides a folder's
   mapping, cca says so every time.
5. The folder's mapping (`cca map`). The deepest mapped folder wins.
6. Your global account (`cca global`), in every folder without a mapping.
7. Your default account (`~/.claude`), unchanged.

Every session on another account starts with a line like this, and its status
line shows `◆ acme` in front:

```
▸ Claude account: acme · ops@acme.com · sign-in until Dec 28 · folder ~/work/acme
```

Your default account's sessions look exactly as before.

### The picker

Run `cca` (or `claude @`):

![The picker: arrow keys over the accounts, with the chosen one's details below](docs/img/picker.png)

```
  Claude account for ~/work/acme-site

   1 ◆ default  5h 62% · week 80% left             you@example.com        signed in · 20 days left · 2 running
 ❯ 2 ◆ acme     5h 9% · week 95% left              ops@acme.com           signed in · 26 days left   ← here
   3 ◆ globex   5h 100% · week 71% left (3 h ago)  dev@globex.io          signed in · 3 days left
   4 ◆ initech  limits not seen yet                peter@initech.example  1-year token only

     ops@acme.com · Acme Inc · team
     limits: 5-hour 9% left (resets 16:30) · weekly 95% left (resets Thu 09:00) · as of 12 min ago
     sign-in until Dec 28 (26 days left) · 1-year token until Nov 30 2027
     plain `claude` uses it in ~/work/acme · here because: folder ~/work/acme

  enter start   c continue last chat   r resume a chat   m always here   l sign in   q quit
```

| Key | Does |
|---|---|
| ↑ ↓, j k, 1–9 | move |
| Enter | start Claude here as that account |
| c / r | continue the last conversation here / pick one to resume, on that account |
| m | always use that account in this folder (asks before replacing a mapping) |
| l | renew that account's sign-in, then come back to the list |
| q, Esc | quit |

`cca use` with no name opens the same list and picks this terminal's account.

## Inside Claude: the / commands

![/accounts inside Claude Code: a table of every account, its limits left and sign-in](docs/img/accounts.png)

Type `/account-switch` and a letter or two, and the typeahead lists the
matching accounts with their limits:

![Typeahead for /account-switch showing globex with 100% of its 5-hour limit left](docs/img/typeahead-glo.png)

| Command | Does |
|---|---|
| `/account-switch [name]` | moves this conversation to another account |
| `/accounts` | every account, its limits left, and which one this conversation is on |
| `/account-map [name \| --off]` | always use an account in this project |
| `/account-global [name \| --off]` | the account for every project without a mapping |
| `/account-use [name \| --off]` | this terminal's account, for the sessions after this one |
| `/account-login [name]` | renews a sign-in in that account's own browser, then carries on |
| `/account-add <name> [email]` | adds an account, then carries on |
| `/account-rename <name> <new>` | renames an account |

- **Suggestions as you type:** after `/account-switch ` (and map, global,
  use, login), the typeahead lists your accounts with their limits and
  sign-in. Type a letter or two to narrow it.
- **Arrow keys:** give no name and Claude asks with an arrow-key list. More
  than four accounts go in pages, with "More accounts…" at the bottom.
- **A wrong name** (`/account-switch ambx`) asks "There's no account called
  'ambx'" with the closest names first. In a terminal, cca says
  `Did you mean 'acme'?`.
- Output is drawn as Markdown: ✅ done, ⚠️ warnings, ❌ errors, account names
  in bold, and `/accounts` as a table with 🟢 🟡 🔴 for limits and sign-ins.

They run on your computer, not through Claude. They answer at once, use none
of your limit, and still work when the account is at its limit. The rest of
cca (`cca token`, `browser`, `doctor`, `rm`, `reset-settings`) runs in a
terminal.

### Moving a conversation: /account-switch

`/account-switch globex` closes this session and opens the same conversation
(same history, same session) as globex, in the same terminal. It takes about a
second and a half:

```
▸ Carrying the conversation on to 'globex'.
▸ Claude account: globex · dev@globex.io · sign-in until Dec 28 · carried on from 'acme'
```

With no name, Claude asks which account, the ones with the most limit left
first:

```
 This conversation is on 'acme' (5h 0% · week 40% left). Carry it on to which account?
 ❯ 1. globex · 5h 80% · week 95% left (3 h ago) · signed in · 26 days left
   2. default · 5h 9% · week 60% left · signed in · 20 days left
```

With more than four other accounts, it lists the three with the most limit
left, plus "All accounts, in the terminal". That opens the full picker above,
with every account's details: Enter carries the conversation on there, `l`
renews a sign-in first, and `q` goes back to the conversation where it was.
An account whose sign-in has ended offers to sign in on the spot either way.

Good to know:

- **The whole conversation goes to the new account**, the same as with
  `/login`: its next reply sends everything in the conversation to that
  account. When Claude itself runs the switch (`cca switch`), cca asks you
  first if the companies differ, unless you have told Claude it may switch
  on its own (`cca switch <name> --yes`). Enter is yes; with no answer in a
  minute, it's no, and the conversation stays where it was.
- **Claude carries on by itself after a switch.** The session it moves to
  starts with a message ("This conversation just moved from Claude account
  'acme' to 'globex'. Carry on where you left off."), after `/account-switch`
  and `cca switch` alike, so the work goes on without anyone typing.
  `cca switch --then "<message>"` says something more specific, and
  `--then ""` sends nothing.
- **The conversation keeps its permission mode** (auto mode, say), read from
  its history: `--resume` alone would start in the default mode, which asks
  before every command. Bypass mode isn't carried, since it asks first.
- **And its effort level** (`/effort max` lasts one session; the moved one
  starts at the same level, passed as `--effort`).
- **Nothing waits on a question when Claude switches.** Before it closes
  anything, `cca switch <name>` refuses an account that would ask for a
  sign-in, or that would ask whether you trust the folder (see "Trust comes
  along"), so the session stays open to pick another. `--yes` needs the
  account's name, since nobody may be there to pick one. A question that can
  still come up (another company without `--yes`, the list with no name, or
  signing in again) gives up after a minute (`CCA_CARRY_WAIT`, in seconds),
  after `/account-switch` too, and keeps the conversation where it was. If a
  move Claude ran doesn't happen, the conversation reopens where it was with
  a message saying why, so Claude can choose again.
- **Don't switch with `/login` any more.** It overwrites the saved sign-in of
  whichever account the session is on, which brings the codes back. Use
  `/account-switch`, and `/account-login` to renew.
- **The first reply after a switch is slower and costs more.** The new account
  has no cache of the conversation yet, so it reads all of it once.
- **Switch between replies.** The session closes the way `/exit` does, so
  anything Claude was still doing stops.
- **Flags don't come along.** If you started the session with flags like
  `--model` or `--permission-mode`, the new session starts with that
  account's own settings instead.
- **Trust comes along.** If the new account hasn't opened this folder before,
  cca copies the trust you gave it on the old account, so Claude doesn't stop
  to ask. It skips this while one of that account's sessions is running,
  because they rewrite the same file: then `/account-switch` tells you to
  answer yes, and `cca switch` refuses before it closes anything. Inside a git
  repository, Claude Code counts only trust given to the repository or a
  folder in it, not to a folder above it, and so does cca.
- If the new account's sign-in has ended and it has no token, cca offers to
  sign in. Say no (or nothing, for a minute), or if it can't start at all,
  and the conversation goes back to the old account.
- A conversation with no messages yet starts fresh on the new account, with
  no first message.

How it works: the session closes, and the `claude` shell function that
started it reopens it with `claude @globex --resume <id>`. History is shared,
so the other account finds it. That's why the switch needs a session you
started from a terminal with cca's shell setup (`claude`, `claude @name` or
`cca`). Anywhere else, like an IDE or `command claude`, the command tells you
what to type instead: `/exit`, then `claude @globex --resume <id>`.

### Two ways in, in case a client's policy blocks one

1. **cca's mod** (a small plugin): loaded into every session cca starts. It
   answers the commands without Claude, and shows the account question above.
2. **Command files** in `~/.claude/commands`: for sessions cca didn't start,
   or a client organisation that turns plugins off. Each runs `cca slash …`
   through a `!` shell line. `/account-switch` works the same this way,
   except that with no name it goes straight to the terminal picker. The
   others hand their output to Claude to show you, so at a limit use
   `! cca ls` for the list.

If a client's policy also blocks the command files' shell lines, type
`! cca switch globex` at the prompt, or `/exit` and `claude @globex -c`.

The command files are only written where you have none of your own: a
`~/.claude/commands/accounts.md` you wrote stays yours. cca keeps its own up
to date, and `cca setup-shell --remove` deletes them.

### Limits left

`cca ls`, `/accounts` and both pickers show how much of each account's 5-hour
and weekly limits is left, like `5h 9% · week 95% left`. Claude Code sends
these figures to the status line with every update, and cca's status-line
wrapper (which runs your own status line, if you have one) keeps the last
update in each account's own folder. Nothing is fetched from the network.

Your default account (`~/.claude`) is left exactly as it was, so cca only sees
its limits if your own status line saves them to
`~/.cache/summit/claude-usage.json` (as the [Summit](https://github.com/VicegerentPrince/summit-desktop)
status line does).

`cca usage --json` hands every account's figures to desktop widgets: the
Summit desktop's Claude card uses it to show the account you're on and list the
rest.

So the figures are as fresh as that account's last session. cca adds the age
when they're older than 15 minutes, like `(3 h ago)`. A limit whose reset
time has passed shows 100%. An account you haven't used since adding it
shows `limits not seen yet`, and so does a plan without these limits.

## How long a sign-in lasts

- **The sign-in** (what `cca add` and `cca login` make) lasts about 28 to 30 days
  from when you signed in. Claude Code's refreshes don't extend it. `cca ls`
  shows each end date, and cca warns a week ahead. If an account's sign-in has
  ended and it has no token, starting it offers to sign in on the spot.
- **Renewing:** `cca login acme`, or `/account-login acme` inside Claude. It
  opens acme's own browser profile, which normally still holds the claude.ai
  sign-in, so it's one click and no code. claude.ai's own sign-in in that
  profile has its own lifetime that cca can't extend. If it has run out,
  claude.ai asks for a code again.
- **The 1-year token** (`claude setup-token`) is made in the same browser, one
  more click and no code. When an account's sign-in has ended, cca uses the
  token automatically. Its limits:
  - Chat only: **Claude in Chrome and claude.ai connectors are off** in a token
    session. `cca login` brings them back.
  - Some organisations don't allow these tokens. cca says so if that happens.
  - **The account's owner can see it at claude.ai/settings/claude-code and
    revoke it.** It outlives the code-by-email step, so ask the client before
    you make one.
  - cca reads the token off Claude's screen. If it can't, it asks you to paste
    it (hidden). It then checks the token with one tiny request before saving
    it (`~/.claude-accounts/accounts/<name>/token`, mode 600). The token is
    never printed.

## What's shared and what isn't

| Shared by every account (links into `~/.claude`) | Kept per account |
|---|---|
| CLAUDE.md, agents, commands, skills, plugins, output styles, hooks, rules, keybindings | the sign-in (`.credentials.json`) and `.claude.json` (which includes folder trust) |
| conversations and memory (`projects/`), prompt history, file history, plans, tasks, todos | the organisation's policy files, background agents and jobs, caches |
| | its browser profile, and its status-line cache (plan usage stays separate) |

**Memory:** a session cca starts reads and writes its memory straight in
`~/.claude/projects/<project>/memory` (cca sets `CLAUDE_CODE_REMOTE_MEMORY_DIR`
to `~/.claude`). Reached through the account's `projects` link instead, the
notes sit outside the memory folder Claude Code allows itself, and every memory
save would stop to ask for permission.

**Renaming:** `cca rename <old> <new>` moves the account's folder, and its
sign-in, token, browser profile and mappings come along. Sessions already
running keep working through a link under the old name, which goes once they
end. Your default account can be renamed too (`cca rename default me`); only
its name changes, `~/.claude` stays put, and typing `default` still works.

**Settings:** each account gets its own real `settings.json`, made from yours.
When you change yours, every account picks the change up the next time it
starts. Anything a session changes inside an account (`/model`, `/config`)
stays with that account. `cca doctor` lists those changes, and
`cca reset-settings acme` drops them. The file can't be a link to yours,
because Claude would then write an account's changes into your own settings.

## Safety

- cca never runs `claude auth logout`, which would revoke the sign-in on
  Anthropic's side. `cca rm` deletes local files only. Revoke a token at
  claude.ai/settings/claude-code (that's the account owner's page).
- Before starting a session, cca removes inherited sign-in variables
  (`ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN` and the like) and Claude's
  session variables. A client session can't pick up your login, and yours
  can't pick up theirs.
- Signing in as the wrong person is caught: the wrong email, your own default
  account, or an email another account already uses. cca warns you, and unless
  you choose to keep that sign-in, removes it from this computer.
- The account's browser window is closed after a sign-in only if cca opened
  it. It's found by the profile's `SingletonLock`, checked against the files the
  process has open, so a stale lock never closes anything else.
- `/account-switch` only closes the session it was typed in, and only when
  that session's parent is the terminal shell waiting to reopen it. The note
  it leaves for that shell is read once, by that shell only, within two
  minutes. Anything older or meant for another terminal is ignored.
- Your own `~/.claude.json` is never written. Trust is copied only into a
  client account's own file.

## Files

```
~/.claude-accounts/
  config.json                folder mappings and the global account
  bin/browser, bin/statusline, shell/cca.zsh, shell/cca.bash, mod/
                             helpers and the / commands' mod, rewritten whenever cca runs
  run/                       notes the shell reads to carry a conversation on (gone in seconds)
  accounts/<name>/
    account.json             email, organisation, plan, token dates (no secrets)
    claude/                  the account's Claude config folder (CLAUDE_CONFIG_DIR)
    browser/                 its Chrome profile
    token                    its 1-year token (mode 600), if made
    settings.base.json       what cca last gave it, for carrying its own changes
    cache/                   its status line's cache; cache/cca/status.json is the last
                             update Claude Code sent it (where its limits left come from)
~/.claude/commands/accounts.md, account-*.md
                             the / commands for sessions cca didn't start
```

## After a Claude Code upgrade

Run `cca doctor`, then:

```sh
python3 tests/smoke_real_claude.py
```

This runs the real Claude Code through cca in a throwaway home with made-up
credentials. It takes about two minutes. Nothing opens, nothing reaches a
model, and it cleans up after itself. Step 8 types the / commands into a real
session and switches a conversation back and forth. If something fails, these
are what cca relies on:

- `claude auth status --json` reports `loggedIn`, `email`, `orgName` and
  `loginExpiresAt`.
- `claude auth login` and `claude setup-token` open links through `$BROWSER`.
- `setup-token`'s last screen shows `Your OAuth token (valid for …):`, then the
  token, then `Store this token securely…`. If that wording changes, cca falls
  back to asking you to paste the token.
- The settings file is still written as its own file (not followed through a
  link). The `projects/` folder still holds conversations and memory.
- `CLAUDECODE=1` is still set inside sessions. Plain `claude` uses it to stay
  on the session's account.
- For the / commands:
  - Plugin folders load from `CLAUDE_CODE_PLUGIN_DIRS`. The mod's commands
    are registered with `$.command.register` and answered by a `command.run`
    hook without Claude. `claude plugin validate` passes on
    `~/.claude-accounts/mod`, which `cca doctor` checks.
  - Hooks and `!` lines see `CLAUDE_CODE_SESSION_ID` and `CLAUDE_PID`.
  - A session that gets SIGTERM saves the conversation, puts the terminal back
    as it was, and exits.
  - `claude --resume <id>` finds a conversation another account's session
    saved, since `projects/` is shared. `claude --resume <id> "<message>"`
    sends the message as the first prompt, so Claude answers without anyone
    typing, and `--permission-mode <mode>` beside it sets the mode.
  - A folder trusted on a parent folder (`projects[<parent>].hasTrustDialogAccepted`
    in `.claude.json`) counts as trusted, but inside a git repository only up
    to the repository's top folder (the nearest one with a `.git`).

## Tests

```sh
python3 -m unittest discover -s tests -v
```

127 tests run against a fake `claude` (`tests/fake_claude.py`) and stub
browsers, in a throwaway home folder. They don't use the network or touch your
real setup.

## Pictures

The pictures above come from `docs/make_visuals.py`: it runs the real cca and
the real Claude Code in a throwaway home with made-up accounts, and draws the
terminal. Nothing in them is a real account or a real conversation.

## Status

- In daily use with eight accounts across several organisations, on Linux
  with Claude Code 2.1.33x.
- `tests/smoke_real_claude.py` drives the real Claude Code in a sandbox with
  no real credentials: sign-in and token links open in the account's own
  profile, `/accounts` and `/account-switch` work through both the mod and the
  command files, the conversation reopens on the other account, and the
  folder's trust comes along. Run it after a Claude Code upgrade.
- macOS and Windows: the unit tests pass on both in CI (`tests/test_portable.py`
  runs the same on all three systems). Daily use so far is on Linux, so
  reports from Mac and Windows users are very welcome.

## FAQ

**Is this allowed?** cca runs the official Claude Code with the official
sign-in, once per account; it doesn't share, pool or resell anything. Use
only accounts you're allowed to use, and follow each account's and each
organisation's terms. A 1-year token is visible to, and can be revoked by,
the account's owner at claude.ai/settings/claude-code.

**Does it send anything anywhere?** No. cca makes no network requests of its
own. Claude Code signs in and talks to Anthropic as it always does.

**Will it touch my own `~/.claude`?** Your default account is left exactly as
it is. cca adds its / command files to `~/.claude/commands` (removed again by
`cca setup-shell --remove`) and nothing else.

**How do I undo everything?** `cca setup-shell --remove`, then delete
`~/.claude-accounts` and the `cca` link.

## License

MIT. Not affiliated with Anthropic. Claude and Claude Code are trademarks of
Anthropic.
