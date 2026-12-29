# Claude Code Accounts (`cca`)

**Use several Claude accounts in Claude Code, and move a running conversation
from one account to another without logging out.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.9+, standard library only](https://img.shields.io/badge/python-3.9%2B%20stdlib-informational)
![Linux · macOS · Windows](https://img.shields.io/badge/platform-Linux%20%C2%B7%20macOS%20%C2%B7%20Windows-lightgrey)
[![tests](https://github.com/VicegerentPrince/claude-code-accounts/actions/workflows/tests.yml/badge.svg)](https://github.com/VicegerentPrince/claude-code-accounts/actions/workflows/tests.yml)
![Tests: 212](https://img.shields.io/badge/tests-212%20passing-brightgreen)

![/account-switch moves a running conversation from acme to globex: same history, other account](docs/img/switch.webp)

You work for several clients, or you have a work account and a personal one.
Claude Code keeps one sign-in, so switching means `/logout`, `/login`, and
often asking someone for a one-time code, every single time, and you lose your
place. `cca` fixes that:

- **Sign in once per account, then switch freely.** No more logging out.
  Each account keeps its own sign-in in its own folder, so nothing is copied
  between accounts or revoked.
- **One code a year, not one a month.** A Claude sign-in ends after about a
  month, and renewing it takes another code from whoever owns the account.
  Give the account a 1-year token once, and cca moves it to that before the
  sign-in ends, in open sessions too: no "Your login expires" warning, and no
  session that stops halfway.
- **`/account-switch` keeps the conversation, and the session.** Inside
  Claude, switch to another account and the same session goes on there, with
  its full history, like `/effort`: nothing restarts (on Linux; elsewhere it
  reopens in about 1.5 seconds). It works while Claude is working too, and when
  a limit has stopped the work, Claude carries on by itself on the new account.
- **The right account per folder.** `cca map acme ~/work/acme` means plain
  `claude` in that folder always uses acme. Everywhere else nothing changes.
- **Accounts side by side.** Sessions on different accounts run at the same
  time without touching each other.
- **Every limit at a glance.** `cca ls` and `/accounts` show each account's
  5-hour and weekly limit left, and when its sign-in ends.
- **/ commands that work even at a limit.** `/account-switch`, `/accounts`,
  `/account-map` and the others run on your computer, not the model, with
  typeahead, arrow-key lists and "did you mean" for typos.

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
| Switch from inside Claude | no | / commands, while it works and at a limit |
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
| The token takes over | before the sign-in ends, in open sessions too | once the sign-in has ended, in new sessions | once the sign-in has ended, in new sessions |
| Shared folders | symbolic links | symbolic links | symbolic links with Developer Mode; otherwise junctions and hard links (no admin needed) |

The test suite runs on all three on every push (the badge at the top).

## Add a client's account

```sh
cca add acme --email ops@acme.com
cca map acme ~/work/acme        # plain `claude` in that folder now uses acme
```

`cca add` opens a Chrome window with **acme's own browser profile**. You sign
in there. If claude.ai sends a code, it goes to the client.

Then cca offers a **1-year token**. If the client is fine with it, say yes: it's
one more click now, and it saves asking them for another code every month (see
[How long a sign-in lasts](#how-long-a-sign-in-lasts)). Every later `cca login
acme` renews both with one code.

## Switching

| You want | Type |
|---|---|
| Claude in a mapped client folder | `claude` |
| Another account, just this once | `claude @acme` |
| To pick with the arrow keys | `cca` (or `claude @`) |
| To pick an account, then an older conversation | `cca -r` (`cca -c`: the last one; any other Claude option works too) |
| To move this conversation to another account (say you hit a limit) | `/account-switch` inside Claude |
| This terminal on one account, in every folder | `cca use acme`, undo with `cca use --off` |
| One account in every folder without a mapping | `cca global acme`, undo with `cca global --off` |
| Every session at the effort level you like | `cca effort max`, undo with `cca effort --off` |
| No question when a conversation moves to another account | `cca question --off` ([why it asks](#claude-codes-question)) |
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
   4 ◆ initech  5h 64% · week 38% left             peter@initech.example  1-year token · 311 days left

     ops@acme.com · Acme Inc · team
     limits: 5-hour 9% left (resets 16:30) · weekly 95% left (resets Thu 09:00) · as of 12 min ago
     sign-in until Dec 28 (26 days left) · 1-year token until Nov 30 2027, which takes over by itself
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
| `/account-login [name]` | renews the sign-in and the 1-year token in that account's own browser, then carries on |
| `/account-add <name> [email]` | adds an account, then carries on |
| `/account-rename <name> <new>` | renames an account |

- **Suggestions as you type:** after `/account-switch ` (and map, global,
  use, login), the typeahead lists your accounts with their limits and
  sign-in, the most limit left first and the ones that need a sign-in last. Type
  a letter or two to narrow it.
- **Arrow keys:** give no name and Claude asks with an arrow-key list. More
  than four accounts go in pages, with "More accounts…" at the bottom.
- **A wrong name** (`/account-switch ambx`) asks "There's no account called
  'ambx'" with the closest names first. In a terminal, cca says
  `Did you mean 'acme'?`.
- Output is drawn as Markdown: ✅ done, ⚠️ warnings, ❌ errors, account names
  in bold, and `/accounts` as a table with 🟢 🟡 🔴 for limits and sign-ins.

They run on your computer, not through Claude. They answer at once, also while
Claude is working, use none of your limit, and still work when the account is at
its limit. (Three wait until Claude is done, since they close the session or
move an account's folder: `/account-login`, `-add` and `-rename`.) The rest of
cca (`cca token`, `browser`, `doctor`, `rm`, `reset-settings`) runs in a
terminal.

### Moving a conversation: /account-switch

`/account-switch globex` moves this session to globex while it runs, the way
`/effort` changes the effort: nothing closes or restarts, so background work,
MCP servers, `/effort` and the permission mode all stay (on Linux; see "When it
reopens instead").

```
✓ This session runs on 'globex' now (5h 80% · week 95% left).
```

**In the middle of work.** Type it while Claude is working. The step it's on
finishes on the old account, the next one goes to the new account with the whole
conversation, and so do agents and background commands that are still running. A
notice says so at once; the command's own line follows when the step is done.
(This needs Claude Code's question off, see below: with it on, the switch waits
until Claude is done, because the question would stop the work.)

**After a limit.** When an account's limit has stopped the work, switch, and
Claude carries on where it was. Without that, Claude Code would wait for the old
account's limit to reset ("Continuing automatically at …"; that line stays until
you press Esc, and does nothing any more). cca sends nothing if you've typed
something in the meantime.

<a name="claude-codes-question"></a>
**Claude Code's question.** Since 2.1.339, Claude Code checks whose a
conversation is whenever the account under it changes, however it changes
(`claude login` in another terminal too), and asks before it goes on:

```
 This session belongs to another account
 Started as    ops@acme.io
 Logged in as  dev@globex.io
 ❯ Exit Claude Code
   Change login
   Copy to dev@globex.io and continue
```

Choose "Copy to … and continue" (it may say "your current account" instead of
the email), then "Continue". Enter alone says no both times. Claude Code then
copies the conversation, on this computer (the original stays with acme), and
sends your message.

The question is there because everything in the conversation, the files Claude
read included, goes to the other account. If every account is yours to use and
you've had enough of it, turn it off:

```sh
cca question --off     # cca question --on brings it back
```

That sets Claude Code's own switch for it (`CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG`)
in the sessions cca starts. A conversation then just goes on, in the same file,
and cca says so in one line when you *reopen* one that was on another
organisation's account. Claude Code reads the switch when a session starts, so a
session that was open before reopens itself at its first `/account-switch`, once
(not while a command Claude started is still running in it, such as a dev
server: then it stays open, and Claude Code asks that time).

**How it works.** On Linux each session cca starts runs in a *seat*,
`~/.claude-accounts/seats/<pid>`: a link to its account's folder, where Claude
Code reads the sign-in each time it needs it. A switch turns the link to the
other account's folder. No sign-in is moved or copied, since each stays in its
own account's folder, and the link turns only while neither account's sign-in
is being renewed: cca holds Claude Code's own locks for that moment. Your
status line follows the seat too, and the limits it showed before the switch
stay with the old account. Claude Code may note in the new account's folder
which connectors (MCP servers) are waiting for a sign-in: empty records, with
no token in them. A real connector sign-in on either side makes the session
reopen instead, so none crosses over.

If a seat ever goes missing under a running session (Claude Code then says "Not
logged in" to everything), cca puts it back before the next message goes out, on
the account the session was on.

**When it reopens instead.** Then the session closes and the same conversation
opens as the other account in the same terminal, in about a second and a half
(and Claude Code asks its question there, unless it's off):

```
▸ Carrying the conversation on to 'globex'.
▸ Claude account: globex · dev@globex.io · sign-in until Dec 28 · carried on from 'acme'
```

That's the way for your default account (its settings live outside its
folder), an account with a 1-year token and no sign-in saved at all (Claude Code
gets that token only when it starts), an account with a connector (MCP server) signed in, on either
side (a session keeps those sign-ins in memory and would save them into the
other account's folder), macOS and Windows (on macOS the sign-in is in the
Keychain, filed under the folder), a session started before seats or before
`cca question --off`, and `CCA_SEATS=0`, which turns seats off. While Claude is
working, cca doesn't close a session: it says what it would take and leaves the
work alone.

With no name, Claude asks which account, the ones with the most limit left
first and the ones that need a sign-in last:

```
 This conversation is on 'acme' (5h 0% · week 40% left). Carry it on to which account?
 ❯ 1. globex · 5h 80% · week 95% left (3 h ago) · signed in · 26 days left
   2. default · 5h 9% · week 60% left · signed in · 20 days left
```

With more than four other accounts, it shows three at a time, and "More
accounts…" goes on to the next ones. When there's only one to show, "All accounts,
in the terminal" stands below it: that opens the full picker above, with every
account's details. Enter carries the conversation on there, `l` renews a sign-in
first, and `q` goes back to the conversation where it was.
An account whose sign-in has ended offers to sign in on the spot either way.

Good to know:

- **The whole conversation goes to the new account**, the same as with
  `/login`: its next reply sends everything in the conversation to that
  account.
- **If Anthropic refuses it.** Its docs say a conversation from another
  organisation can get a 403 error. It hasn't come up in daily use here. If it
  does, nothing is lost, and cca says which account to switch back to.
- **Claude can switch by itself** (`cca switch <name>`), but not to another
  organisation without your yes: Claude Code's question sees to that, or cca
  refuses until Claude has asked you and says `--yes`. Where the session reopens,
  cca asks in the terminal instead: Enter is yes; with no answer in a minute, it's
  no, and the conversation stays where it was. With Claude Code's question on, a
  switch Claude runs waits for you: Claude stops until someone answers it.
- **A reopened session gets a first message** ("This conversation just moved
  from Claude account 'acme' to 'globex'. Carry on where you left off."), which
  Claude Code sends by itself, or once you've answered its question.
  `cca switch --then "<message>"` says something more specific, and
  `--then ""` sends nothing.
- **A reopened conversation keeps its permission mode** (auto mode, say),
  read from its history: `--resume` alone would start in the default mode,
  which asks before every command. Bypass mode isn't carried, since it asks
  first. **And its effort level** (`/effort max` lasts one session; the
  reopened one starts at the same level, passed as `--effort`). In place,
  both simply stay.
- **Nothing cca asks waits when Claude switches.** Before it closes anything,
  `cca switch <name>` refuses an account that would ask for a sign-in, or that
  would ask whether you trust the folder (see "Trust comes along"), so the
  session stays open to pick another. `--yes` needs the account's name, since
  nobody may be there to pick one. A question that can still come up (another
  company without `--yes`, the list with no name, or signing in again) gives
  up after a minute (`CCA_CARRY_WAIT`, in seconds), after `/account-switch`
  too, and keeps the conversation where it was. If a move Claude ran doesn't
  happen, the conversation reopens where it was with a message saying why, so
  Claude can choose again.
- **Don't switch with `/login` any more.** It overwrites the saved sign-in of
  whichever account the session is on, which brings the codes back. Use
  `/account-switch`, and `/account-login` to renew: that makes a new 1-year token
  too, which `/login` can't. If you do use it, cca notices the new sign-in, says
  so when it's another person's, and tells you how to renew the year as well.
- **The first reply after a switch is slower and costs more.** The new account
  has no cache of the conversation yet, so it reads all of it once.
- **Where it reopens, switch between replies.** The session closes the way
  `/exit` does, so anything Claude was still doing stops.
- **Where it reopens, flags don't come along.** If you started the session
  with flags like `--model` or `--permission-mode`, the new session starts
  with that account's own settings instead.
- **Trust comes along** when it reopens. If the new account hasn't opened this folder before,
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

### Where the / commands come from

**cca's mod** (a small plugin) is loaded into every session cca starts. It
answers the commands without Claude, shows the lists, and lets them run while
Claude works.

Two cases leave the mod out. Where a client's policy turns plugins off,
`! cca ls` shows the accounts and `! cca switch globex --yes` switches. In a
session cca didn't start (an IDE, `command claude`), cca can't switch: `/exit`,
then `claude @globex -c`.

If a new Claude Code ever stops loading the mod, cca notices when the next
session starts and puts **command files** in `~/.claude/commands` instead. They
do the same through Claude: a switch waits until it's done, and at a limit only
`/account-switch` works. They go again once the mod loads. A file of your own
with one of those names always stays yours, and `cca setup-shell --remove`
deletes cca's.

### Limits left

`cca ls`, `cca usage`, `/accounts`, the `/account-switch` choice and both pickers
show how much of each account's 5-hour and weekly limits is left, like
`5h 9% · week 95% left`. cca asks Anthropic, with the same request Claude Code's
`/usage` makes, so the figures count everything the account did: on claude.ai,
on your phone, on other computers and in sessions cca didn't start. An answer
is reused for a minute. The pickers show what cca already has at once and update
each row as its answer lands.

The check runs in a small process of its own (`cca usage --check`), so Ctrl-C,
quitting a picker or starting Claude never interrupts it. An account's access
token lasts about 8 hours after it was last used. When it has expired, cca renews
it the way Claude Code does, under Claude Code's own lock: a session renewing the
same account at the same moment waits for cca and then uses the renewed sign-in,
so a refresh token is never spent twice (spending one twice ends the sign-in).
cca does this on Linux, where it has checked that lock against Claude Code 2.1.
On macOS and Windows it uses the token while it's fresh and leaves renewing to
Claude Code. Renewing doesn't extend the sign-in itself (see below).

An account on its 1-year token can't make that request: Anthropic doesn't answer
it for tokens. So cca has Claude Code answer one word on the account and reads the
limits off the answer, as Claude Code does itself when a session starts. That is a
message, if a tiny one (about 500 Haiku tokens; it starts a 5-hour window when none
is running), so cca sends it only when you look at the figures, at most every 15
minutes, and not while a limit is used up. Desktop
widgets (`cca usage --json`) never cause one: they show what the last reply said.

When an account can't be checked (offline, its sign-in ended), cca shows the
newest figures it has, with their age, like `(3 h ago)`, and `cca usage` says
why. Those come from the status line: Claude Code hands it the limits each reply
came with, and cca's status-line wrapper (which runs your own status line, if
you have one) keeps them in the account's folder. It rewrites them only when
they change, because Claude Code redraws the status line with the last figures
it had, hours after the reply that brought them. Your default account
(`~/.claude`) is left exactly as it was, so its fallback is only what your own
status line saves to `~/.cache/summit/claude-usage.json` (as the
[Summit](https://github.com/VicegerentPrince/summit-desktop) status line does).

A limit whose reset time has passed shows 100%. `cca usage --cached` shows the
figures without asking, and `CCA_OFFLINE=1` turns the live check off everywhere.

`cca usage --json` hands every account's figures to desktop widgets: the
Summit desktop's Claude card uses it to show the account you're on and list the
rest.

## How long a sign-in lasts

**The sign-in** (what `cca add` and `cca login` make) lasts about 28 to 30 days
from when you signed in. Claude Code's refreshes don't extend it, and Anthropic
may end it up to 3 days early, which is when Claude Code starts to say "Your
login expires in N days". Renewing it (`cca login acme`, or `/account-login acme`
inside Claude) is a whole new sign-in: claude.ai can ask for one even while acme's
browser profile is still signed in there, and mails a code to the account's owner.

**The 1-year token** is how you ask for that code once a year instead. `cca add`
offers to make one right after the sign-in (`claude setup-token`, one more click
in the same browser). From then on cca does the rest (this is Linux; macOS and
Windows below):

- **A little over 3 days before the sign-in ends, the token takes its place.**
  Same plan, same models, same limits, and no warning. An open session goes on
  without a restart and says so in one line.
- **You don't have to start the account for that.** Any cca command looks after
  every account in the background, and so does every open session, each 5
  minutes.
- **Nothing is replaced on faith.** cca first has Claude Code answer one word on
  the token. If Anthropic doesn't take it, the sign-in stays and cca says so.
- **If a sign-in ends early, while Claude works,** that session has cca put the
  token in and carries on by itself, before Claude Code asks for a sign-in.
- **One code renews both.** Whenever you have a code from the owner, `cca login
  acme` (or `/account-login` inside Claude) signs in for the month and then makes a
  new token in the old one's place: one click on Authorize, no other code. So
  you're on the full sign-in while it lasts and on the token after that, and the
  year starts again each time. The old token is replaced only once the new one
  works. One made in the last week stays, and `--no-token` renews only the month.
- **The token's own end:** cca warns a month ahead.
- **A token is only ever used for the person who made it.** Sign someone else in to
  the account and cca asks for a new one.

What to know before you make one:

- **Claude in Chrome, claude.ai connectors, artifacts and Remote Control need a
  normal sign-in**, so they're off while an account is on its token. `cca login
  acme` brings them back for about 25 days, with a code. If you use Chrome a lot,
  keep one account whose codes reach you on a normal sign-in and start that work
  there (`claude @me`). Claude Code decides about Chrome when a session starts, so
  a conversation from a token account gets it with `/exit` and `claude @me -c`, not
  with `/account-switch`. Ask for Chrome on a token, and Claude tells you this
  (except on a Team or Enterprise account, where cca can't let Claude know).
- **Your own Chrome works on a token too, another way.** Install Microsoft's
  [playwright-cli](https://github.com/microsoft/playwright-cli) with its skill, and
  its [extension](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm)
  in the Chrome profile Claude should use (Microsoft's: the store has others with
  similar names). It needs no claude.ai sign-in. When it's installed, cca tells
  Claude to use it in sessions on a token, in the profile that has the extension:
  you click Allow in Chrome within a minute and a half. Each session gets a
  connection of its own that ends after half an hour without a command. Allowing one
  lets that session read the whole browser profile, so allow only what you'd do
  yourself.
- The rest stays. Side by side on Claude Code 2.1.358, a token session had the
  same model, plan, limits, plugins, agents and advisor as a normal one, and voice
  dictation works.
- **The account's owner can see the token at claude.ai/settings/claude-code and
  revoke it.** It outlives the code-by-email step, so ask the client first.
- Some organisations don't allow these tokens. cca says so if that happens.
- cca reads the token off Claude's screen. If it can't, it asks you to paste it
  (hidden). It checks the token with one tiny request before saving it
  (`~/.claude-accounts/accounts/<name>/token`, mode 600), and never prints it.
- On macOS and Windows cca can't put the token in the sign-in's place, so it
  takes over once the sign-in has ended, in sessions you start after that. Claude
  Code gets it through `CLAUDE_CODE_OAUTH_TOKEN` there and doesn't know the plan,
  so it may start on another model than you're used to: `/model` sets yours.

An account with no token: `cca ls` shows when its sign-in ends, and starting it
after that offers to sign in on the spot. You hear about it before that: a week,
3 days, a day and 3 hours ahead, the session you're typing in says so, once, for
every account and not just its own. The same goes for a token whose year is
ending (a month, a week and a day ahead).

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
stays with that account (for `/effort max`, which Claude Code forgets with every
session, there's `cca effort max`). `cca doctor` lists those changes, and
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
  you choose to keep that sign-in, removes it from this computer and puts back
  the one the account had.
- When a 1-year token takes over, cca writes one file, the account's own
  `.credentials.json`, while holding both locks Claude Code takes for it, onto a
  fresh read: connectors signed in there stay, and a sign-in made in the
  meantime is never overwritten.
- The account's browser window is closed after a sign-in only if cca opened
  it. It's found by the profile's `SingletonLock`, checked against the files the
  process has open, so a stale lock never closes anything else.
- `/account-switch` turns only the seat of the session it was typed in, while
  holding both accounts' sign-in locks, and never writes a sign-in. Where it
  reopens instead, it only closes the session it was typed in, and only when
  that session's parent is the terminal shell waiting to reopen it. The note
  it leaves for that shell is read once, by that shell only, within two
  minutes. Anything older or meant for another terminal is ignored.
- Your own `~/.claude.json` is never written. Trust is copied only into a
  client account's own file.

## Files

```
~/.claude-accounts/
  config.json                folder mappings, the global account, `cca effort` and `cca question`
  bin/browser, bin/statusline, shell/cca.zsh, shell/cca.bash, mod/
                             helpers and the / commands' mod, rewritten whenever cca runs
  run/                       notes the shell reads to carry a conversation on (gone in seconds)
  seats/<pid>                Linux: each session's link to its account's folder, which
                             /account-switch turns (gone a day after the session, once
                             nothing uses it), .<pid>.at, where it leads, and .<pid>.seen,
                             the limits its status line showed last
  stray/                     what a session saved while its seat was missing, apart from
                             its conversation, which goes back to your history
  cache/claude.json, cache/mod.json
                             whether this Claude Code takes a token saved as a sign-in, and
                             whether it loads the mod
  cache/told.json            which accounts' last days a session has already mentioned
  accounts/<name>/
    account.json             email, organisation, plan, token dates (no secrets)
    claude/                  the account's Claude config folder (CLAUDE_CONFIG_DIR)
    browser/                 its Chrome profile
    token                    its 1-year token (mode 600), if made
    settings.base.json       what cca last gave it, for carrying its own changes
    cache/                   its status line's cache; cache/cca/usage.json is its limits as
                             Anthropic last gave them, cache/cca/limits.json as its status
                             line last saw them
~/.claude/commands/accounts.md, account-*.md
                             only while a Claude Code doesn't load the mod: the / commands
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
- The 1-year token in the sign-in's place (Linux):
  - Claude Code takes a `claudeAiOauth` entry in `.credentials.json` that has an
    access token, `expiresAt` and the scope `user:inference` but no refresh token,
    and an open session reads the file again before its next message.
  - When a sign-in ends, Claude Code empties its tokens and leaves the rest
    (whose account, which plan).
  - `claude -p … --output-format stream-json` prints the limits
    (`rate_limit_event`) and a `result` with `is_error` and `api_error_status`.
  - A turn that fails reaches the mod as `turn.complete` with the reason `error`.
    The conversation's file says why, a moment later: a line with
    `isApiErrorMessage`, `error` (`authentication_failed`) and `apiErrorStatus`,
    under the id `$.session.messages` gives. `$.prompt.submit` carries the session
    on. (`classic.StopFailure` would say it all, but see the next point.)
  - In a Team or Enterprise organisation, Claude Code's own plugin
    `cc-plugin-sec-default` keeps some events from the mods a person installs:
    all of `classic.*`, and `prompt.compose`, which lets cca tell Claude what a
    token can't do. cca leaves it at that, so Claude isn't told there.
  - Claude Code starts a session's mods over when their files change (cca was
    updated, say) and when the session moves from a personal account to one of a
    Team or Enterprise organisation: at once when idle, else at the end of the
    turn. A message a mod has queued is lost then, and the end of that turn can go
    unheard. What cca's mod has to know afterwards is in `$.state`, declared in its
    `types/index.d.ts`.
  - When a sign-in can't be renewed, Claude Code opens its sign-in window by itself
    right after that turn, and messages wait behind it. It gets there as `/login`,
    so the mod's `command.run` hook holds it until cca has tried the token.
  - cca asks each new version once, with `claude auth status`, whether it still
    takes a saved token. If it doesn't, sessions get theirs the documented way,
    through `CLAUDE_CODE_OAUTH_TOKEN` (`cca acme --token` does that at any time).
- Switching in place (Linux):
  - Claude Code reads its sign-in from `$CLAUDE_CONFIG_DIR/.credentials.json`
    when it needs it and follows a link there; `CLAUDE_CONFIG_DIR` set to a
    link works like the folder it points at.
  - It renews a sign-in under `<config>/.oauth_refresh.lock` (a folder, with
    `.oauth_refresh.lock.owner`) and saves it under `.storage-write.lock`.
  - After the account under a session changes, the next message asks "Copy to
    <account> and continue", which copies the conversation and sends it on the
    new account in the same session. `CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG=1`, set
    when the session starts, turns that off, and the conversation goes on in the
    same file with a `credential_org` line for the new organisation.
  - A request on the new account that refers to the old account's side of the
    conversation gets a 404 (`thread_not_found`), and Claude Code sends it again
    in full by itself.
  - A turn that a limit stops is one that failed (above), with `rate_limit`, and
    `turn.start` and `turn.complete` say whether Claude works.
  - The mod's `prompt.submit` and `turn.start` hooks run before Claude Code
    reads the sign-in, so a seat put back there is in time.
  - After a switch, Claude Code runs the status line again with the next reply.
    Until then the mod's `ui.render` hook on `StatusLine` shows the new account's
    name alone: the rest of that line, such as its limits, is the old account's.
- For the / commands:
  - Plugin folders load from `CLAUDE_CODE_PLUGIN_DIRS`. The mod's commands
    are registered with `$.command.register` and answered by a `command.run`
    hook without Claude, and `immediate: true` has them run while Claude works. A
    command file of the same name would be taken first. `claude plugin validate`
    passes on `~/.claude-accounts/mod`: cca asks each new version once, and `cca
    doctor` every time.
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

212 tests run against a fake `claude` (`tests/fake_claude.py`) and stub
browsers, in a throwaway home folder. They don't use the network or touch your
real setup.

## Pictures

The pictures above come from `docs/make_visuals.py`: it runs the real cca and
the real Claude Code in a throwaway home with made-up accounts, and draws the
terminal. Nothing in them is a real account or a real conversation.

## Status

- In daily use with nine accounts across several organisations, on Linux
  with Claude Code 2.1.35x.
- `tests/smoke_real_claude.py` drives the real Claude Code in a sandbox with
  no real credentials: sign-in and token links open in the account's own
  profile, `/accounts` and `/account-switch` work through the mod, and through
  the command files where the mod is refused, the conversation carries on on the
  other account, and the folder's trust comes along. Run it after a Claude Code
  upgrade.
- macOS and Windows: the unit tests pass on both in CI (`tests/test_portable.py`
  runs the same on all three systems). Daily use so far is on Linux, so
  reports from Mac and Windows users are very welcome.

## FAQ

**Is this allowed?** cca runs the official Claude Code with the official
sign-in, once per account; it doesn't share, pool or resell anything. Use
only accounts you're allowed to use, and follow each account's and each
organisation's terms. A 1-year token is visible to, and can be revoked by,
the account's owner at claude.ai/settings/claude-code.

**Does it send anything anywhere?** Only to Anthropic, as the account in
question. cca asks for each account's limits (renewing its sign-in for that, as
Claude Code does; `CCA_OFFLINE=1` turns it off), and tries a 1-year token with one
word before using it. The rest is Claude Code talking to Anthropic as it always
does.

**Will it touch my own `~/.claude`?** Your default account is left exactly as
it is. Only if your Claude Code doesn't load cca's mod does cca add its / command
files to `~/.claude/commands` (removed again by `cca setup-shell --remove`), and
nothing else.

**How do I undo everything?** `cca setup-shell --remove`, then delete
`~/.claude-accounts` and the `cca` link.

## License

MIT. Not affiliated with Anthropic. Claude and Claude Code are trademarks of
Anthropic.
