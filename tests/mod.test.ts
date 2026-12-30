// The tests of cca's mod (MOD_TS in cca), run by Claude Code itself: `claude plugin test` on the folder that
// tests/smoke_real_claude.py lays out. Nothing here is real: every hook below stands for Claude Code or for cca,
// and the clock moves only when a test moves it.
import { expect, mock, test } from 'claude-code/testing'

/* eslint-disable @typescript-eslint/no-explicit-any */
const BACK = 'The connection dropped and is back now. Carry on where you left off.'
const DROPPED = { error: 'server_error', status: null, text: 'API Error: Connection lost mid-response.' }
const LIMIT = { error: 'rate_limit', status: 429, text: "You've hit your 5-hour limit" }
const MINUTE = 60000

const row = (name: string, five: number, week: number, more: object = {}) => ({
  name, here: false, facts: [`dev@${name}.example`, 'Max'], left: Math.min(five, week),
  five_hour: { left: five, resets: Date.now() / 1000 + 17900 }, seven_day: { left: week, resets: Date.now() / 1000 + 6.9 * 86400 }, ...more,
})

// What's beneath the mod: cca's answers, the network, the prompt box, the seat's link
function world(on: any, set: object = {}) {
  const w: any = {
    account: 'acme', failed: DROPPED, net: 'up', typed: '', said: [], ran: [], logs: [], looked: 0, asked: [], kept: undefined, opened: 0, place: true,
    panes: [], shutting: [], commands: [], registered: [],
    rows: [row('acme', 9, 55, { here: true }), row('umbrella', 81, 90), row('globex', 47, 83), { name: 'soylent', here: false, facts: [], left: -1, needs: 'sign-in ended' }],
    ...set,
  }
  const value = (v: unknown) => ({ value: v })
  w.clock = mock.clock(on, { now: 1e12 })
  mock.env(on, { CLAUDE_CONFIG_DIR: '/h/.claude-accounts/seats/7', CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG: '1' })
  on('process.hookEnv', () => value({}))
  on('process.run', (_: any, e: any) => {
    const said = e.argv.slice(1).join(' ')
    w.ran.push(said)
    let out: any = ''
    if (said.startsWith('keep --failed')) out = w.failed
    else if (said.startsWith('keep')) out = { account: w.account, token: false }
    else if (said.startsWith('slash complete')) out = { current: w.account, names: [], rows: w.rows }
    else if (said.startsWith('slash account-switch')) {
      const to = e.argv.at(-1)
      if (to === 'globx') out = { ask: { question: "There's no account called 'globx'.", options: [], then: ['slash', 'account-switch', '--raw'], typed: to, near: 'globex' } }
      else if (to && to !== '--raw') {
        w.account = to
        out = `✓ On **${to}** now: 5h 81% · week 90% left.`
      } else out = { ask: { question: 'Go on with which account?', options: [{ label: 'umbrella · 81%', value: 'umbrella' }, { label: 'globex · 47%', value: 'globex' }], then: ['slash', 'account-switch', '--raw'], typed: '' } }
    }
    return value({ exitCode: 0, stdout: typeof out === 'string' ? out : JSON.stringify(out), stderr: '', isStdoutTruncated: false, isStderrTruncated: false })
  })
  on('fs.stat', () => value({ isLink: true, realPath: `/h/.claude-accounts/accounts/${w.account}/claude` }))
  on('http.fetch', (_: any, e: any) => {
    w.looked++
    w.url = e.url
    w.headers = e.init?.headers
    if (w.net === 'forbidden') return { deny: 'web access is off in this organization' }
    if (w.net === 'down') return { deny: `$.http.fetch(${e.url}/) failed: ENOTFOUND: getaddrinfo ENOTFOUND` } // (as Claude Code words it)
    return value({ status: 404, ok: false, headers: {}, text: '' }) // (any answer will do)
  })
  on('prompt.read', () => value({ text: w.typed, cursor: 0 }))
  on('prompt.submit', (_: any, e: any) => {
    w.said.push(e.text)
    return { text: e.text }
  })
  on('session.messages', () => value([{ role: 'assistant', text: '', toolUses: [], uuid: 'u1' }]))
  on('session.id', () => value('s1'))
  on('session.root', () => value('/work'))
  on('session.info', () => value({ transcriptPath: '', state: { status: 'idle' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('session.measure', (_: any, e: any) => ({ changed: e.changed }))
  on('agent.list', () => value([]))
  on('command.list', () => value(w.commands))
  on('command.register', (_: any, e: any) => {
    w.registered.push(e.name)
    return value({ command: e.name })
  })
  on('state.get', () => value({ value: w.kept, version: 1 }))
  on('state.set', (_: any, e: any) => {
    w.kept = e.value
    return value({ isSet: true, version: 1 })
  })
  on('ui.log', (_: any, e: any) => {
    w.logs.push(e.text)
    return value(undefined)
  })
  on('ui.toast', () => value(undefined))
  on('ui.open', () => {
    w.opened++
    if (!w.place) return value({ isPlaced: false, reason: 'no room' })
    return new Promise(done => (w.shut = (chosen: unknown) => done(value({ isPlaced: true, value: chosen }))))
  })
  on('ui.panes', () => value(w.panes))
  on('ui.close', (_: any, e: any) => {
    w.shutting.push(e.id)
    w.shut?.(e.value)
    return value(undefined)
  })
  on('tool.call', (_: any, e: any) => {
    w.asked.push(e.questions?.[0])
    return { result: { questions: e.questions, answers: { [e.questions[0].question]: e.questions[0].options[w.pick ?? 0].label } } }
  })
  on('turn.start', (_: any, e: any) => ({ turnId: e.turnId }))
  on('turn.complete', () => ({ text: '' }))
  on('ui.render', ($: any, e: any) => {
    const { Text } = $.ui.resolve(e)
    return h(Text, null, 'nothing of cca')
  })
  return w
}

declare const h: any
let n = 0
const begin = ($: any) => $.session.start({ cwd: '/work', surface: 'terminal', isInteractive: true })
const turn = async ($: any, w: any, reason = 'answer') => {
  const turnId = `t${++n}`
  await $.turn.start({ text: 'do the work', turnId })
  await $.turn.complete({ reason, answer: '', durationMs: 1, isAborted: false, turnId })
  await w.clock.settle()
}
const above = async ($: any, columns = 101) => {
  const ui = await $.ui.mount({
    plugin: 'cca', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false }, viewport: { columns, rows: 40 },
  })
  const text = (await ui.findAll({ type: 'Text' })).map((t: any) => t.text).filter((t: string) => t !== 'nothing of cca').join('|')
  return { ui, text }
}

test('after a dropped connection Claude carries on by itself, once', async ($, on) => {
  const w = world(on)
  await begin($)
  await turn($, w, 'error')
  expect((await above($)).text).toContain('Claude carries on by itself')
  await w.clock.advance(5000)
  expect(w.said).toEqual([BACK])
  expect(w.url).toBe('https://api.anthropic.com')
  expect(w.headers).toBeUndefined() // nothing about the account goes along
  await w.clock.advance(10 * MINUTE)
  expect(w.said).toEqual([BACK])
})

test('it waits as long as the connection is away', async ($, on) => {
  const w = world(on, { net: 'down' })
  await begin($)
  await turn($, w, 'error')
  await w.clock.advance(180 * MINUTE)
  expect(w.said).toEqual([])
  w.net = 'up'
  await w.clock.advance(15000)
  expect(w.said).toEqual([BACK])
})

test('it never writes over words in the prompt box, nor after another message', async ($, on) => {
  const w = world(on, { typed: 'half a thought' })
  await begin($)
  await turn($, w, 'error')
  await w.clock.advance(MINUTE)
  expect(w.said).toEqual([])
  w.typed = ''
  await turn($, w)
  await w.clock.advance(10 * MINUTE)
  expect(w.said).toEqual([])
  expect((await above($)).text).toBe('')
})

test("a refusal is an answer: that isn't a dropped connection", async ($, on) => {
  const w = world(on)
  await begin($)
  for (const failed of [{ error: 'server_error', status: 529 }, { error: 'invalid_request', status: 400 }, { error: 'invalid_request', status: null }, {}]) {
    w.failed = failed
    await turn($, w, 'error')
    await w.clock.advance(MINUTE)
  }
  await turn($, w, 'aborted') // Esc
  await w.clock.advance(MINUTE)
  expect(w.said).toEqual([])
})

test('leave it stopped, and it stays stopped', async ($, on) => {
  const w = world(on, { net: 'down' })
  await begin($)
  await turn($, w, 'error')
  const { ui } = await above($)
  await ui.press({ key: 'cca1' })
  await ui.unmount()
  w.net = 'up'
  await w.clock.advance(10 * MINUTE)
  expect(w.said).toEqual([])
  expect((await above($)).text).toBe('')
})

test('a connection that keeps dropping: longer each time, and after the last it is up to you', async ($, on) => {
  const w = world(on)
  await begin($)
  await turn($, w, 'error')
  const at: number[] = []
  const start = w.clock.now()
  for (let i = 0; i < 48; i++) {
    const before = w.said.length
    await w.clock.advance(5 * MINUTE)
    if (w.said.length > before) {
      at.push(Math.round((w.clock.now() - start) / MINUTE))
      await turn($, w, 'error')
    }
  }
  expect(w.said.length).toBe(10)
  expect(at.at(-1)! > 60).toBe(true)
  const { ui, text } = await above($)
  expect(text).toContain('The connection keeps dropping.')
  await ui.press({ key: 'cca1' })
  await ui.unmount()
  await w.clock.advance(5000)
  expect(w.said.length).toBe(11)
})

test("where the organisation lets no mod look, it doesn't look elsewhere: it tries again now and then", async ($, on) => {
  const w = world(on, { net: 'forbidden' })
  await begin($)
  await turn($, w, 'error')
  await w.clock.advance(20000)
  expect(w.said).toEqual([])
  await w.clock.advance(20000)
  expect(w.said).toEqual([BACK])
  expect(w.ran.filter((x: string) => /online|curl|fetch/.test(x))).toEqual([])
})

test('a new copy of the mod goes on waiting', async ($, on) => {
  const w = world(on, { kept: { turns: 4, running: false, limited: -1, failed: -1, goOn: 0, rescued: 0, lost: { turn: 4, tries: 0, sent: 0 } } })
  await begin($)
  await w.clock.advance(5000)
  expect(w.said).toEqual([BACK])
})

test('at a limit, one key goes on with the account that has the most left', async ($, on) => {
  const w = world(on, { failed: LIMIT })
  await begin($)
  await turn($, w, 'error')
  const { ui, text } = await above($)
  expect(text).toContain('acme')
  expect(text).toContain('is at its limit')
  expect((await ui.findAll({ type: 'Button' })).map((b: any) => b.props.hotkey)).toEqual(['1', '2'])
  expect((await ui.find({ type: 'Button', key: 'cca1' }))?.text).toContain('go on with umbrella 81% left')
  await ui.press({ key: 'cca1' })
  await ui.unmount()
  await w.clock.advance(1000)
  expect(w.ran).toContain('slash account-switch --raw umbrella')
  expect(w.said.length).toBe(1) // and the work goes on there
  expect((await above($)).text).toBe('') // nothing left to say
})

test('at 10% left it says so once, and a digit only opens the list', async ($, on) => {
  const w = world(on)
  await begin($)
  const measure = (five: number) => $.session.measure({
    context: { usedTokens: 1, windowTokens: 2 } as any, changed: ['rateLimits'],
    rateLimits: [{ kind: 'five_hour', percentUsed: five, resetsAt: 1e12 / 1000 + 3600 }] as any,
  })
  await turn($, w)
  await measure(80)
  expect((await above($)).text).toBe('')
  await measure(91)
  const { ui, text } = await above($)
  expect(text).toContain('has 9% of its 5 hours left')
  expect((await ui.findAll({ type: 'Button' })).map((b: any) => [b.props.hotkey, b.text])).toEqual([['0', 'other accounts']])
  await ui.unmount()
  await turn($, w)
  await measure(93)
  expect((await above($)).text).toBe('')
  expect(w.ran.filter((x: string) => x.startsWith('slash account'))).toEqual([])
})

test('looking at a page in Chrome needs no question, acting on one goes the usual way', async ($, on) => {
  let engine: any = { decision: 'ask' }
  world(on)
  on('tool.check', () => engine)
  const answer = async (name: string, input: any = {}, more: any = {}) =>
    (await $.tool.check({ tool: `mcp__plugin_cca_chrome__${name}`, input, ...more } as any)).decision
  for (const look of ['browser_snapshot', 'browser_take_screenshot', 'browser_find', 'browser_wait_for', 'chrome_profile'])
    expect(await answer(look)).toBe('allow')
  expect(await answer('browser_tabs', { action: 'list' })).toBe('allow')
  for (const act of ['browser_click', 'browser_navigate', 'browser_evaluate', 'browser_run_code_unsafe', 'browser_network_requests'])
    expect(await answer(act)).toBe('ask')
  expect(await answer('browser_tabs', { action: 'close', index: 0 })).toBe('ask')
  expect(await answer('browser_snapshot', { filename: '/home/me/.bashrc' })).toBe('ask') // it writes a file there
  expect(await answer('browser_snapshot', {}, { ceiling: 'ask' })).toBe('ask') // the organization's word
  for (const said of [{ decision: 'deny' }, { decision: 'ask', rule: 'mcp__plugin_cca_chrome' }]) {
    engine = said
    expect(await answer('browser_snapshot')).toBe(said.decision)
  }
  engine = { decision: 'ask' }
  expect((await $.tool.check({ tool: 'mcp__other__browser_snapshot', input: {} } as any)).decision).toBe('ask')
})

// The panel as Claude Code would show it: `columns` wide, `lines` high
const pane = ($: any, columns = 97, lines = 20, placement = 'inline') => $.ui.mount({
  plugin: 'cca', surface: 'terminal', component: 'Pane', requestId: 'accounts',
  props: { title: '', isFocused: true, bodyColumns: columns, placement, scroll: { offset: 0, bodyRows: lines }, view: {} },
})
const type = ($: any, command: string, args = '', kind = 'composer') => $.command.run({
  command, args, origin: { kind }, presentation: { isFullscreen: true, columns: 101 },
})
// Types the command and waits until its panel is there
const open = async ($: any, w: any, command = 'account-switch', args = '') => {
  const answer = type($, command, args)
  for (let i = 0; i < 40 && !w.opened; i++) await w.clock.advance(5)
  const ui = await pane($)
  await w.clock.advance(3000)
  return { answer, ui }
}
const choices = async (ui: any) => (await ui.findAll({ type: 'Button' })).map((b: any) => [b.key, b.props.hotkey ?? '', Boolean(b.props.autoFocus)])

test('the panel: this conversation first, a digit for each other account, the cursor on the most left', async ($, on) => {
  const w = world(on)
  await begin($)
  const { answer, ui } = await open($, w)
  expect(await choices(ui)).toEqual([['acme', '', false], ['umbrella', '1', true], ['globex', '2', false], ['soylent', '3', false]])
  const text = (await ui.findAll({ type: 'Text' })).map((t: any) => t.text)
  expect(text.some((t: string) => /^◆ {2}acme +━─+ +9%.*this conversation$/.test(t))).toBe(true)
  expect(text.some((t: string) => /^umbrella +━+─+ +81%/.test(t))).toBe(true)
  expect(text.some((t: string) => /^soylent +sign-in ended$/.test(t))).toBe(true)
  await ui.press({ key: 'globex' })
  const { text: said } = await answer
  expect(said).toContain('On **globex** now')
  expect(w.ran).toContain('slash account-switch --raw globex')
  await ui.unmount()
})

test('/accounts is the same panel, and closing it changes nothing', async ($, on) => {
  const w = world(on)
  await begin($)
  const { answer, ui } = await open($, w, 'accounts')
  expect((await choices(ui)).length).toBe(4)
  w.shut(undefined)
  expect(await answer).toEqual({})
  expect(w.ran.filter((x: string) => x.startsWith('slash account'))).toEqual([])
  await ui.unmount()
})

test('for a project the cursor starts on the account it has, and there is a way out of the mapping', async ($, on) => {
  const w = world(on)
  await begin($)
  const { answer, ui } = await open($, w, 'account-map')
  const all = await choices(ui)
  expect(all[0]).toEqual(['acme', '', true])
  expect(all.at(-1)).toEqual(['--off', '', false])
  await ui.press({ key: '--off' })
  await answer
  expect(w.ran).toContain('slash account-map --raw --off')
  await ui.unmount()
})

test('where no panel can be shown, the question comes instead', async ($, on) => {
  const w = world(on, { place: false, pick: 1 })
  await begin($)
  const answer = type($, 'account-switch')
  for (let i = 0; i < 20; i++) await w.clock.advance(100)
  expect((await answer).text).toContain('On **globex** now')
  expect(w.asked.length).toBe(1)
})

test('a panel left over from before this file was replaced goes: nobody would answer it', async ($, on) => {
  const w = world(on, { panes: [{ id: 'accounts', title: 'Go on with which account?' }] })
  await begin($)
  expect(w.shutting).toEqual(['accounts'])
})

test("an earlier cca's commands are taken over, whatever their words; one of the person's own stays theirs", async ($, on) => {
  const w = world(on, { commands: [
    { name: 'account-map', description: '📌 Always use an account in this project, or --off (cca map)', source: 'plugin' },
    { name: 'account-switch', description: 'Something else of mine', source: 'user' },
  ] })
  await begin($)
  expect(w.registered).toContain('account-map')
  expect(w.registered).toContain('accounts')
  expect(w.registered.includes('account-switch')).toBe(false)
})

test('typed on a phone, the question comes there: no panel opens in the terminal', async ($, on) => {
  const w = world(on)
  await begin($)
  expect((await type($, 'account-switch', '', 'bridge')).text).toContain('On **umbrella** now')
  expect([w.opened, w.asked.length]).toEqual([0, 1])
})

test("a name nobody has opens the panel on the nearest one, and says so", async ($, on) => {
  const w = world(on)
  await begin($)
  const { answer, ui } = await open($, w, 'account-switch', 'globx')
  expect((await choices(ui)).filter((c: any) => c[2])).toEqual([['globex', '2', true]])
  expect((await ui.find({ type: 'Text', text: /no account called 'globx'/ }))?.text).toBeDefined()
  await ui.press({ key: 'globex' })
  expect((await answer).text).toContain('On **globex** now')
  await ui.unmount()
})

test('while something else has the keys, the question comes instead, and the panel goes', async ($, on) => {
  const w = world(on)
  await begin($)
  const answer = type($, 'account-switch')
  for (let i = 0; i < 100; i++) await w.clock.advance(100) // (nothing draws it: it never gets the keys)
  expect((await answer).text).toContain('On **umbrella** now')
  expect(w.asked.length).toBe(1)
})

test('no line of the panel is wider than its place, whatever its width', async ($, on) => {
  const long = (i: number) => row(`client-number-${i}`, 100 - 9 * i, 7 + 9 * i, {
    facts: [`someone.with.a.long.name${i}@a-long-company-name.example`, 'Max', 'on its 1-year token until Oct 26 2027'], warn: i === 5 ? 'sign-in ends in 2 days' : undefined,
  })
  const w = world(on, { rows: [...Array(11)].map((_, i) => ({ ...long(i), here: i === 0, ...(i === 8 ? { needs: 'sign-in ended' } : {}) })) })
  await begin($)
  const { answer, ui } = await open($, w)
  await ui.unmount()
  for (const columns of [45, 60, 67, 76, 97, 104, 196]) {
    for (const placement of ['inline', 'full', 'dock']) {
      const now = await pane($, columns, 24, placement)
      for (const b of await now.findAll({ type: 'Button' })) {
        const digit = b.props.hotkey ? 3 : 0
        const line = b.text
        expect(digit + line.length <= columns, `${columns} ${placement}: ${line}`).toBe(true)
        expect(line).toMatch(/\d%|sign-in ended/)
      }
      for (const t of await now.findAll({ type: 'Text' })) expect(t.text.length <= columns, `${columns} ${placement}: ${t.text}`).toBe(true)
      await now.unmount()
    }
  }
  w.shut(undefined)
  await answer
})
const flat = (node: any): string => (typeof node === 'string' ? node : (node?.children ?? []).map(flat).join(''))

test('the answer to a switch is one line with bars, and what else there is to say under it', async ($, on) => {
  world(on)
  await begin($)
  const shown = async (text: string, command = 'account-switch') => {
    const ui = await $.ui.mount({ plugin: 'cca', surface: 'terminal', component: 'CommandOutput', props: { command, args: '', text, isErrored: false } })
    const tree = flat(await ui.drawn())
    await ui.unmount()
    return tree
  }
  const said = await shown('cca: ✓ On **umbrella** now: 5h 81% · week 90% left. Claude goes on working there.')
  expect(said).toMatch(/◆ umbrella +5 hours +━{10}─{2} +81% +week +━{11}─ +90%/)
  expect(said).toContain('Claude goes on working there.')
  expect(await shown('cca: ✓ On **umbrella** now: limits not seen yet.')).toContain('umbrella')
  for (const other of ['cca: Left as it was.', "cca: ✗ No account called **acm**."]) expect(await shown(other)).toBe('nothing of cca')
})
