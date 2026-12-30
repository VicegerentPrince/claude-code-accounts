// How long Claude's steps in Chrome wait (cca's chrome-page.js), played through without a browser: a page that does what
// each case says, and the few things of Microsoft's server that the script changes.
//   node tests/chrome_page_test.js <chrome-page.js>
const { EventEmitter } = require('node:events')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const script = require(path.resolve(process.argv[2])).default
const out = fs.mkdtempSync(path.join(os.tmpdir(), 'cca-page-test-'))
process.env.CCA_OUT = out
const rest = (ms) => new Promise((done) => setTimeout(done, ms))
const never = new Promise(() => {})
const look = (page) => { page.title(); return JSON.parse(fs.readFileSync(path.join(out, 'look'), 'utf8')) }   // (at once: other cases write it too)
const news = () => { try { return fs.readFileSync(path.join(out, 'news'), 'utf8') } catch { return '' } finally { fs.rmSync(path.join(out, 'news'), { force: true }) } }

class Locator {
  constructor(page) { this.of = page }
  page() { return this.of }
  async click(fails) { if (fails) throw new Error(fails) }
  async screenshot() {}
}

// The server's own side of a page, as far as the script reaches into it: its connection to Chrome (one per frame from
// another site), what that was told, and the frames it knows.
const inside = () => {
  const frames = new Map()
  const view = { delegate: { utilityWorldName: 'world_7', _sessions: new Map() }, loaded: [], frameManager: { frame: (id) => frames.get(id), frameLifecycleEvent: (id, event) => view.loaded.push(id + ' ' + event) } }
  let ids = 0
  class Own {
    constructor(tree) {
      this._client = new EventEmitter()
      this._contextIdToContext = new Map()
      this.tree = tree
      this.sent = []
      this._client.send = async (method, a) => {
        this.sent.push(method)
        if (method === 'Page.getFrameTree') return { frameTree: this.tree }
        if (method === 'Page.createIsolatedWorld') this._onExecutionContextCreated({ id: ++ids, name: a.worldName, auxData: { frameId: a.frameId } })
      }
      this._client.on('Page.frameNavigated', ({ frame }) => { for (const id of [...frames.keys()]) if (id !== frame.id) frames.delete(id) })
    }
    _onExecutionContextCreated(context) {
      const frame = frames.get(context.auxData.frameId)
      if (!frame) return
      this._contextIdToContext.set(context.id, { frame })
      const which = context.auxData.isDefault ? 'main' : context.name === view.delegate.utilityWorldName ? 'utility' : null
      if (which) frame._contextData.set(which, { context })
    }
    _onExecutionContextDestroyed(id) { this._contextIdToContext.delete(id) }
    _onExecutionContextsCleared() {
      for (const { frame } of this._contextIdToContext.values()) frame._contextData.clear()
      this._contextIdToContext.clear()
    }
    _handleFrameTree({ frame }) { frames.set(frame.id, { id: frame.id, _contextData: new Map() }) }
    _handleLocalRootFrameTree(tree) { this._handleFrameTree(tree) }
  }
  // Chrome shows a page: first where its scripts run, each with this world of the server's (or not), then the page
  const shows = (own, tree, type, name = view.delegate.utilityWorldName) => {
    own.tree = tree
    own._onExecutionContextsCleared()
    const each = ({ frame, childFrames }) => {
      if (name) own._onExecutionContextCreated({ id: ++ids, name, auxData: { frameId: frame.id } })
      own._onExecutionContextCreated({ id: ++ids, name: '', auxData: { frameId: frame.id, isDefault: true } })
      childFrames?.forEach(each)
    }
    each(tree)
    own._client.emit('Page.frameNavigated', { frame: tree.frame, type })
  }
  const add = (id, tree) => {
    const own = new Own(tree)
    own._handleFrameTree(tree)
    view.delegate._sessions.set(id, own)
    return own
  }
  view.delegate._mainFrameSession = add('main', { frame: { id: 'main' } })
  const names = (...of) => of.map((id) => (frames.get(id)?._contextData.get('main') ? '' : 'no scripts ') + frames.get(id)?._contextData.get('utility')?.context.name).join()
  return { view, shows, add, names, main: view.delegate._mainFrameSession }
}

const chrome = {}   // (one connection to it)
// `shows` says what the page has at that moment: [document.readyState, letters of text]
const world = async (shows, { browser = chrome, others = [],  middle = null, link = false, load = 100, old = false, view = null } = {}) => {
  const page = new EventEmitter()
  const start = Date.now()
  const frame = (parent, has) => ({ parentFrame: () => parent, evaluate: async (f) => (f.name === 'calm' ? (await rest(600), has(Date.now() - start)) : false) })
  const main = frame(null, shows)
  const inner = middle && frame(main, middle)
  const ad = frame(main, () => ['complete', 0])
  Object.assign(page, {
    context: () => browser, mainFrame: () => main, isClosed: () => false, locator: () => new Locator(page), mouse: { async click() {} }, keyboard: { async press() {} },
    evaluate: async (f) => (f.name === 'goes' ? link : main.evaluate(f)),
    evaluateHandle: async (f) => ({ asElement: () => (inner && String(f).includes('elementFromPoint') ? { contentFrame: async () => inner } : null), dispose: async () => {} }),
    title: async () => (page.hangs ? never : 'Shop'), screenshot: async () => {}, goto: async () => {}, goBack: async () => {}, goForward: async () => {}, reload: async () => {}, close: async () => {},
  })
  if (view) page._connection = { toImpl: (page) => page.view ?? view }
  class Tab {
    constructor() { this._initializedPromise = Promise.resolve(); this.context = { config: {}, tabs: () => [this, ...others] }; this.page = page; this.dialogs = [] }
    modalStates() { return this.dialogs }
    async waitForLoadState() { await rest(load) }
    headerSnapshot() { return this.dialogs.length ? 'asks' : this.page.title() }
    async navigate(url) { if (url === 'nowhere') throw new Error('ERR_NAME_NOT_RESOLVED'); page.emit('framenavigated', main); await rest(load) }
    async reload() {}
    async goBack() { await this.back() }
    async goForward() {}
    async waitForCompletion(step) { await step(); await rest(9000) }
  }
  if (old) delete Tab.prototype.goForward
  const tab = page[Symbol('tabSymbol')] = new Tab()
  await script({ page })
  // the page asks for something, and gets it after `ms`
  const asks = (type, ms = Infinity, by = main, opens = false) => {
    const over = ms === Infinity ? never : rest(ms)
    const request = { frame: () => by, isNavigationRequest: () => opens, resourceType: () => type, url: () => 'http://x/', response: () => over.then(() => ({ finished: async () => null })) }
    page.emit('request', request)
    over.then(() => page.emit('requestfinished', request))
  }
  const time = async (what) => { const t = Date.now(); await what(); return (Date.now() - t) / 1000 }
  return { page, tab, main, inner, ad, asks, time, moves: () => page.emit('framenavigated', main) }
}
const full = () => ['complete', 900]

const cases = {
  async 'a step is done when the page has what it asked for'(is) {
    const { tab, asks, time } = await world(full)
    is(await time(() => tab.waitForCompletion(async () => asks('fetch', 3000))), 3, 4)
    is(await time(() => tab.waitForCompletion(async () => {})), .5, 1)
  },
  async 'what follows from it is waited for too'(is) {
    const { tab, asks, time } = await world(full)
    is(await time(() => tab.waitForCompletion(async () => { asks('fetch', 1200); setTimeout(asks, 1230, 'fetch', 900) })), 2.6, 3.4)
    const polls = setInterval(asks, 700, 'fetch', 50)   // and what comes every now and then isn't
    is(await time(() => tab.waitForCompletion(async () => asks('fetch', 300))), 1, 1.6)
    clearInterval(polls)
  },
  async 'ads, pictures and a chat take little of its time'(is) {
    const { tab, asks, ad, time } = await world(full)
    is(await time(() => tab.waitForCompletion(async () => asks('image'))), 1.9, 2.6)
    is(await time(() => tab.waitForCompletion(async () => asks('document', Infinity, ad, true))), 2.9, 3.6)
    is(await time(() => tab.waitForCompletion(async () => asks('fetch'))), 5.9, 6.7)
  },
  async 'a page that opens is there once it has text and rests'(is) {
    const { tab, time } = await world(full, { load: 5000 })
    is(await time(() => tab.navigate('http://x/')), .5, 1.5)
  },
  async 'one that still builds itself gets time for it'(is) {
    const { tab, asks, time } = await world((ms) => ['complete', ms < 3500 ? 15 : 900])
    setTimeout(asks, 60, 'script', 3300)
    is(await time(() => tab.navigate('http://x/')), 3.5, 5.5)
  },
  async 'one that never stops loading is there after a while'(is) {
    const { tab, asks, time } = await world(() => ['interactive', 900], { load: 9000 })
    setTimeout(asks, 60, 'script')
    is(await time(() => tab.navigate('http://x/')), 2.5, 4.5)
    is(news() === '', true)
  },
  async 'on a slow connection Claude hears that it still loads'(is) {
    const { tab, time } = await world(() => ['loading', 900], { load: 9000 })
    is(await time(() => tab.navigate('http://x/')), 4, 6)
    is(news().includes('still loading'), true)
  },
  async 'an app in a frame counts as the page'(is) {
    const { tab, asks, inner, time } = await world(full, { middle: (ms) => ['complete', ms < 2500 ? 0 : 900] })
    is(await time(() => tab.navigate('http://x/')), 2.5, 4)
    is(await time(() => tab.waitForCompletion(async () => asks('fetch', 4000, inner))), 4, 5)
  },
  async 'a link whose page is fetched first'(is) {
    const { page, tab, asks, moves, time } = await world(full, { link: true })
    const click = async () => { asks('fetch', 5600); setTimeout(moves, 6300); await page.locator('a').click() }
    is(await time(() => tab.waitForCompletion(click)), 6.3, 8)
    is(await time(() => tab.waitForCompletion(() => page.locator('a').click())), 1.5, 2.8)   // it did something else
    is(await time(() => tab.waitForCompletion(async () => {})), .5, 1)                       // no click, no link
  },
  async 'back is a step like others'(is) {
    const { tab, main, asks, moves, time } = await world(full)
    tab.back = async () => { moves(); await never }   // Chrome had kept the page: it's there, whole
    is(await time(() => tab.goBack()), .5, 1)
    tab.back = async () => { asks('document', 600, main, true); setTimeout(moves, 620); await rest(5000) }
    is(await time(() => tab.goBack()), 1.1, 2.6)
    tab.back = async () => { throw new Error('no way back') }
    is(await tab.goBack().then(() => 'fine', (e) => e.message), 'no way back')
  },
  async 'a page Chrome had kept gets what the server lost of it'(is) {
    const { view, shows, add, names, main } = inside()
    await world(full, { view })
    const page = { frame: { id: 'main' }, childFrames: [{ frame: { id: 'inner', parentId: 'main' }, childFrames: [{ frame: { id: 'innermost', parentId: 'inner' } }] }] }
    shows(main, page, 'BackForwardCacheRestore')
    const other = add('other', { frame: { id: 'other', parentId: 'main' } })   // from another site: it comes by itself
    shows(other, other.tree, 'BackForwardCacheRestore')
    await rest(700)
    is(names('main', 'inner', 'innermost', 'other'), Array(4).fill(view.delegate.utilityWorldName).join())   // new, so none has a ref yet
    is(view.delegate.utilityWorldName === 'world_7', false)
    is(main.sent.includes('Page.addScriptToEvaluateOnNewDocument'), true)   // and the next page has it too
    is(view.loaded.includes('inner load'), true)
    const first = view.delegate.utilityWorldName
    shows(main, page, 'BackForwardCacheRestore')
    await rest(700)
    is(names('main', 'inner'), Array(2).fill(view.delegate.utilityWorldName).join())
    is(view.delegate.utilityWorldName === first, false)
  },
  async 'other pages are left alone, unless that world is missing'(is) {
    const { view, shows, names, main } = inside()
    await world(full, { view })
    shows(main, { frame: { id: 'main' } }, 'Navigation')
    await rest(500)
    is([names('main'), main.sent.length].join(), 'world_7,0')
    shows(main, { frame: { id: 'main' } }, 'Navigation', null)   // it was loaded in advance
    is(names('main'), 'undefined')
    await rest(1000)
    is([names('main'), main.sent.includes('Page.createIsolatedWorld')].join(), 'world_7,true')
  },
  async 'a click whose page takes long was done all the same'(is) {
    const { page, tab, main, asks, moves, time } = await world(full)
    const click = (what) => tab.waitForCompletion(async () => { asks('document', 1500, main, true); setTimeout(moves, 1550); await page.locator('a').click(what) })
    is(await time(() => click('Timeout 10000ms exceeded.\n  - click action done\n  - waiting for scheduled navigations to finish')), 1.5, 3)
    is(await click('Timeout 10000ms exceeded.\n  - element is not visible').then(() => 'fine', () => 'failed'), 'failed')
    is(news(), '')
    await tab.waitForCompletion(async () => { asks('document', Infinity, main, true); await page.locator('a').click() })
    is(news().includes('Don\'t do it again'), true)
  },
  async 'a tab that hangs holds up the others no longer than a moment'(is) {
    const { page, time } = await world(full)
    is(await page.title(), 'Shop')
    page.hangs = true
    is(await time(page.title), 1.9, 2.4)
    is(await time(page.title), .1, .5)
    is(await page.title(), '(not answering)')
  },
  async 'each answer says through which connection, and which tab is which'(is) {
    const { view } = inside()
    view.delegate._targetId = 'A1'
    const { page } = await world(full, { view, others: [{ page: { view: { delegate: { _targetId: 'B2' } } } }] })
    const first = look(page)
    is(first.ids.join(), 'A1,B2')
    is(look(page).line, first.line)
    const next = await world(full, { browser: {} })
    is(look(next.page).line === first.line, false)
    is(look(next.page).ids.length, 0)   // (another version may not tell)
    const { tab } = await world(full, { view, browser: { asks: true } })   // while a page asks something too
    tab.dialogs.push('alert')
    is(tab.headerSnapshot(), 'asks')
    is(JSON.parse(fs.readFileSync(path.join(out, 'look'), 'utf8')).ids.join(), 'A1')
  },
  async 'an address that fails, a page that asks something, another version'(is) {
    let { tab, time } = await world(full)
    is(await tab.navigate('nowhere').then(() => 'fine', (e) => e.message), 'ERR_NAME_NOT_RESOLVED')
    ;({ tab, time } = await world(() => ['loading', 0]))
    tab.dialogs.push('alert')
    is(await time(() => tab.navigate('http://x/')), .1, .5)
    ;({ tab, time } = await world(full, { old: true }))
    is(await time(() => tab.waitForCompletion(async () => {})), 9, 9.8)
  },
}

const one = async ([name, run]) => {
  const bad = []
  const is = (got, least, most) => { if (most === undefined ? got !== least : got < least - .02 || got > most) bad.push(`${got} instead of ${[least, most].filter((x) => x !== undefined).join(' to ')}`) }
  try { await run(is) } catch (e) { bad.push(e.stack) }
  console.log(`${bad.length ? 'not ok' : 'ok'} ${name}${bad.length ? ': ' + bad.join('; ') : ''}`)
  return !bad.length
}
process.exitCode = 1   // (if something never ends, Node just stops here)
;(async () => {
  const all = await Promise.all(Object.entries(cases).map(one))
  fs.rmSync(out, { recursive: true, force: true })
  process.exit(all.every(Boolean) ? 0 : 1)
})()
