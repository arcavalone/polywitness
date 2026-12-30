// Run the phone's page against an adapter on a real loopback socket. The clock and the phone's own unlock are made up.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const {url, files} = JSON.parse(fs.readFileSync(0, 'utf8'));
const html = files['/'];
const typed = '0x' + '0'.repeat(36) + 'AbCd';
const blank = value => value === undefined || value === null ? '' : String(value);

class Node {
  constructor(tag) { Object.assign(this, {tagName: tag, style: {}, children: [], attributes: {}, parentNode: null, value: '', className: '', disabled: false, checked: false}); }
  get id() { return blank(this.attributes.id); }
  set id(value) { this.attributes.id = value; }
  get hidden() { return 'hidden' in this.attributes; }
  set hidden(value) { if (value) this.attributes.hidden = ''; else delete this.attributes.hidden; }
  get textContent() { return this.children.map(child => typeof child === 'string' ? child : child.textContent).join(''); }
  set textContent(value) { this.children = value === '' ? [] : [String(value)]; }
  get all() { return this.children.filter(child => child instanceof Node).flatMap(child => [child, ...child.all]); }
  own(items) { for (const item of items) if (item instanceof Node) item.parentNode = this; return items; }
  append(...items) {
    for (const item of items) {
      if (item.tagName === 'fragment') this.append(...item.children.splice(0));
      else {
        if (item.parentNode) item.parentNode.children = item.parentNode.children.filter(n => n !== item);
        this.children.push(...this.own([item]));
      }
    }
  }
  after(item) {
    item.parentNode.children = item.parentNode.children.filter(n => n !== item);
    this.parentNode.own([item]);
    this.parentNode.children.splice(this.parentNode.children.indexOf(this) + 1, 0, item);
  }
  prepend(...items) { this.children.unshift(...this.own(items)); }
  before(item) { this.parentNode.own([item]); this.parentNode.children.splice(this.parentNode.children.indexOf(this), 0, item); }
  replaceChildren(...items) { this.children = this.own(items); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name]; }
  removeAttribute(name) { delete this.attributes[name]; }
  cloneNode() { const copy = new Node(this.tagName); copy.children = [...this.children]; return copy; }
  focus() {}
  getBoundingClientRect() { return {left: 0, width: 480}; }
}

function parse(text) {
  const root = new Node('body');
  let at = root;
  for (const [, words, close, tag, rest] of text.matchAll(/([^<]+)|<(\/?)([a-z0-9]+)((?:"[^"]*"|[^>"])*)>/gi)) {
    if (words) at.children.push(words);
    else if (close) at = at.parentNode;
    else {
      const n = new Node(tag);
      for (const [, name, value] of rest.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) n.attributes[name] = value ?? '';
      n.className = blank(n.attributes.class);
      at.append(n);
      if (!rest.endsWith('/') && !['input', 'br'].includes(tag)) at = n;
    }
  }
  return root;
}

const loose = pending => new Promise(resolve => pending ? setTimeout(resolve, 1) : setImmediate(resolve));
async function control(what) {
  const response = await fetch(url + '/test', {method: 'POST', body: JSON.stringify(what)});
  return response.json();
}

async function boot({paired = true, demo = true} = {}) {
  await control({do: 'reset', paired, demo});
  const body = parse(html.split('<body>')[1].split('</body>')[0]);
  const root = new Node('html');
  const h = {body, sent: [], held: [], hold: null, open: 0, peak: 0, now: 1e12, timers: new Map(), stored: [], made: new Set(), phone: true, asked: []};
  const classes = new Set(), listeners = {};
  body.classList = {add: name => classes.add(name), remove: name => classes.delete(name)};
  const style = {replaceWith() {}};
  const saved = {get content() {
    const fragment = parse(html.split('<template id="savedPage">')[1].split('</template>')[0].split('</style>')[1]);
    fragment.tagName = 'fragment';
    fragment.querySelector = () => style;
    return fragment;
  }};
  const byId = id => id === 'savedPage' ? saved : body.all.find(n => n.id === id);
  let last = 0;
  const timer = every => (action, wait) => { h.timers.set(++last, {action, wait, at: h.now + wait, every}); return last; };
  const storage = {getItem: name => { h.stored.push(name); return null; }, setItem: name => h.stored.push(name), removeItem: name => h.stored.push(name)};
  const document = {
    head: {querySelector: () => style}, createDocumentFragment: () => new Node('fragment'),
    body, documentElement: root, hidden: false, getElementById: id => { const n = byId(id); assert.ok(n, 'The page has no element ' + id); return n; },
    createElement: tag => { h.made.add(tag); return new Node(tag); }, addEventListener: (name, action) => { listeners[name] = action; },
    querySelector: what => what === '.intro' ? body.all.find(n => n.className === 'intro') : what === '.brand' ? body.all.find(n => n.className === 'brand') :
      body.all.find(n => n.tagName === 'header').all.find(n => n.tagName === 'a')
  };
  const bytes = text => new TextEncoder().encode(text).buffer;
  const signed = async (what, {publicKey}) => {
    h.asked.push([what, publicKey]);
    if (!h.phone) throw Error('refused');
    return {rawId: bytes(h.id || 'phone-1'), response: {clientDataJSON: bytes(Buffer.from(publicKey.challenge).toString('base64url')),
      getAuthenticatorData: () => bytes('auth'), getPublicKey: () => bytes('key'), authenticatorData: bytes('auth'), signature: bytes('signed')}};
  };
  class Clock extends Date { static now() { return h.now; } }
  const page = {
    document, URLSearchParams, AbortSignal, TextEncoder, Uint8Array, btoa, atob, crypto, Date: Clock,
    location: {hostname: 'localhost', assign() { h.left = true; }}, matchMedia: () => ({matches: true}), scrollTo() {},
    localStorage: storage, sessionStorage: storage, PublicKeyCredential: true,
    navigator: {credentials: {create: found => signed('create', found), get: found => signed('get', found)}, clipboard: {async writeText() {}}},
    setTimeout: timer(false), setInterval: timer(true), clearTimeout: id => h.timers.delete(id), clearInterval: id => h.timers.delete(id),
    async fetch(path, options) {
      const entry = {path, options, data: JSON.parse(options.body)};
      h.sent.push(entry);
      ++h.open;
      const calls = () => h.sent.filter(sent => sent.path === '/call' && !sent.done).length;
      h.peak = Math.max(h.peak, calls());
      try {
        if (h.down) throw TypeError('down');
        let response = h.reply?.(entry.data) ?? await fetch(url + path, {...options, headers: {...options.headers, Origin: url}});
        response = new Response(response.status === 204 ? null : await response.arrayBuffer(),
          {status:response.status, headers:response.headers});
        if (h.adjust && entry.data.path === '/api/wallet') response = Response.json(h.adjust(await response.json()));
        if (h.hold?.(entry)) {
          --h.open;
          await new Promise(resolve => h.held.push(resolve));
          ++h.open;
        }
        return response;
      } finally {
        --h.open;
        entry.done = true;
      }
    }
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(files['/phone.js'], page, {timeout: 10000});
  h.settle = async () => {
    const deadline = performance.now() + 15000;
    for (let quiet = 0; quiet < 5;) {
      assert.ok(performance.now() < deadline, 'The page never came to rest');
      await loose(h.open);
      quiet = h.open ? 0 : quiet + 1;
    }
  };
  h.wait = async ms => {
    for (const until = h.now + ms; ;) {
      const due = [...h.timers].filter(([, t]) => t.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) { h.now = until; break; }
      const [id, t] = due;
      h.now = t.at;
      if (t.every) t.at += t.wait; else h.timers.delete(id);
      t.action();
      await h.settle();
    }
    await h.settle();
  };
  h.see = async hidden => { document.hidden = hidden; listeners.visibilitychange(); await h.settle(); };
  h.release = async () => { h.hold = null; for (const go of h.held.splice(0)) go(); await h.settle(); };
  h.read = id => byId(id).textContent;
  h.el = byId;
  h.page = page;
  h.screen = () => classes.has('gated') ? byId('gate').getAttribute('data-screen') : 'page';
  h.tap = async id => {
    const n = byId(id);
    assert.ok(visible(n) && !n.disabled, id + ' cannot be pressed');
    n.onclick();
    await h.settle();
  };
  h.load = async () => {
    byId('address').value = typed;
    byId('search').onsubmit({preventDefault() {}});
    await h.settle();
  };
  h.type = async value => {
    byId('gateCode').value = value;
    byId('gateForm').onsubmit({preventDefault() {}});
    await h.settle();
  };
  // Everything in the page but the phone's own screens. The demo hides the search for good.
  h.state = () => body.all.filter(n => !inside(n, 'gate')).map(n => JSON.stringify([n.tagName, n.className.trim(), n.tagName === 'select' ? '' : n.value,
    n.children.filter(child => typeof child === 'string'),
    Object.entries(n.attributes).filter(([name, value]) => (value !== '' || name === 'hidden') && !(name === 'hidden' && ['search', 'sample'].includes(n.id))).sort()]));
  h.calls = () => h.sent.filter(sent => sent.path === '/call').map(sent => sent.data);
  vm.runInContext(files['/overview.js'], page, {timeout: 10000});
  if (page.phone.prepare) vm.runInContext(files['/audit.js'], page, {timeout: 10000});
  h.wiped = h.state();
  await h.settle();
  return h;
}
function inside(n, id) { for (; n; n = n.parentNode) if (n.id === id) return true; return false; }
function visible(n) { for (; n; n = n.parentNode) if (n.hidden) return false; return true; }
async function opened(options) {
  const h = await boot(options);
  assert.equal(h.screen(), 'unlock');
  await h.tap('gateGo');
  assert.equal(h.screen(), 'page', h.read('gateNote'));
  return h;
}
async function afterLostMode() {
  const h = await boot({demo:false});
  h.hold = ({data}) => data.path === '/api/mode';
  await h.tap('gateGo');
  assert.equal(h.held.length, 1);
  await h.load();
  await h.tap('audit');
  await h.release();
  await h.tap('backWallet');
  assert.equal(h.read('name'), 'Walker');
  return h;
}
function same(h, state, message) {
  const now = h.state();
  assert.deepEqual([...now.filter((line, i) => line !== state[i]), now.length], [state.length], message);
}
function empty(h, message) {
  assert.equal(h.el('board').hidden, true, message);
  same(h, h.wiped, message);
}

const tests = {
  async pairedTools() {
    const h = await boot({demo: false});
    let state = 'idle', starts = 0;
    h.reply = ({path, params}) => {
      if (path === '/api/mode') return Response.json({demo: false, paired: {recording: true, collection: true}});
      if (!path?.startsWith('/api/paired/')) return null;
      if (path.endsWith('/recording')) return Response.json({first: 1, last: 1000, assets: {'1': 'Rain'}});
      if (path.endsWith('/book')) return Response.json({state: 'ok', bids: [[0.3, 42]], asks: []});
      if (path.endsWith('/start')) {
        assert.equal(params.confirmation, 'one');
        ++starts;
        state = 'running';
      }
      if (path.endsWith('/stop')) state = 'stopped';
      return Response.json({address: typed, state, rows: 12, requests: 2, expected: 'new', confirmation: 'one'});
    };
    assert.equal(h.el('pairedTools').hidden, true);
    await h.tap('gateGo');
    assert.equal(h.read('pairedAddress'), typed);
    await h.tap('pairedOpen');
    assert.match(h.read('pairedBook'), /42/);
    const time = h.el('pairedTime'), before = h.calls().length;
    time.value = '10';
    time.oninput();
    assert.equal(h.calls().length, before);
    time.onchange();
    await h.settle();
    assert.equal(h.calls().at(-1).params.t, '10');
    await h.tap('pairedLatest');
    h.el('pairedExact').value = '1001';
    const calls = h.calls().length;
    await h.tap('pairedSeek');
    assert.equal(h.calls().length, calls);
    assert.match(h.read('pairedBook'), /whole number/);
    h.el('pairedExact').value = '47';
    await h.tap('pairedSeek');
    assert.equal(h.calls().at(-1).params.t, '47');
    await h.tap('pairedStart');
    await h.tap('pairedCancel');
    assert.equal(starts, 0);
    await h.tap('pairedStart');
    await h.tap('pairedConfirm');
    assert.equal(starts, 1);
    await h.tap('lock');
    assert.equal(h.read('pairedTools'), '');
    await h.tap('gateGo');
    await h.tap('pairedStop');
    assert.match(h.read('pairedProgress'), /Stopped/);
    assert.equal(starts, 1);
    assert.deepEqual(h.stored, []);
  },
  async pairedRecovery() {
    const h = await boot({demo: false});
    let starts = 0, stops = 0;
    let job = {state: 'idle', expected: 'new', confirmation: 'one'};
    h.reply = ({path}) => {
      if (path === '/api/mode') return Response.json({demo: false, paired: {collection: true}});
      if (!path?.startsWith('/api/paired/')) return null;
      if (path.endsWith('/start')) {
        ++starts;
        job = {state: 'running'};
        throw Error('Lost start reply');
      }
      if (path.endsWith('/stop')) {
        ++stops;
        job = {state: 'stopped'};
      }
      return Response.json({address: typed, rows: 12, requests: 2, ...job});
    };
    await h.tap('gateGo');
    await h.tap('pairedStart');
    await h.tap('pairedConfirm');
    assert.match(h.read('pairedProgress'), /status unknown/);
    assert.equal(h.el('pairedStart'), undefined);
    await h.tap('pairedStop');
    assert.equal(stops, 1);
    assert.match(h.read('pairedProgress'), /Stopped/);
    await h.tap('lock');
    job = {state: 'paused', limited: true};
    await h.tap('gateGo');
    assert.match(h.read('pairedProgress'), /limit reached/);
    await h.tap('lock');
    job = {state: 'paused', computer_only: true};
    await h.tap('gateGo');
    assert.match(h.read('pairedProgress'), /Finish on the computer/);
    await h.tap('lock');
    job = {state: 'incomplete', snapshot_kept: true};
    await h.tap('gateGo');
    assert.match(h.read('pairedProgress'), /Earlier rows kept · 12 rows read/);
    assert.equal(starts, 1);
  },
  async pairedLate() {
    for (const next of ['lock', 'audit']) {
      const h = await boot({demo: false});
      let state = 'running';
      h.reply = ({path}) => {
        if (path === '/api/mode') return Response.json({demo: false, paired: {collection: true}});
        if (path === '/api/paired/status') return Response.json({address: typed, state, rows: 9, requests: 3});
        return null;
      };
      h.hold = ({data}) => data.path === '/api/paired/status';
      await h.tap('gateGo');
      assert.equal(h.held.length, 1);
      const previous = h.el('pairedTools');
      if (next === 'lock') await h.tap('lock');
      else {
        h.page.phone.saved(typed);
        await h.settle();
      }
      assert.equal(previous.textContent, '');
      state = 'stopped';
      const held = h.held.splice(0);
      h.hold = null;
      await h.tap(next === 'lock' ? 'gateGo' : 'backWallet');
      for (const release of held) release();
      await h.settle();
      assert.match(h.read('pairedProgress'), /Stopped/);
      assert.equal(h.el('pairedStop'), undefined);
    }
  },
  async pairing() {
    const h = await boot({paired: false});
    assert.equal(h.screen(), 'code');
    assert.equal(h.sent.length, 1, 'Nothing is asked before the unlock');
    await h.type('12345');
    assert.match(h.read('gateNote'), /all 10 digits/);
    assert.equal(h.asked.length, 0, 'The phone is asked only for a whole code');
    await h.type('0000000001');
    assert.equal(h.read('gateNote'), 'The computer did not accept that code. Check it and try again.');
    assert.equal(h.screen(), 'code');
    await h.type('0123 456-789');
    assert.equal(h.asked.length, 1, 'A mistyped code must not make another passkey');
    const made = h.asked[0][1];
    assert.equal(made.authenticatorSelection.authenticatorAttachment, 'platform', 'The key is made on the phone itself');
    assert.equal(made.authenticatorSelection.userVerification, 'required');
    assert.equal(made.rp.id, 'localhost');
    assert.equal(made.user.id.length, 16);
    assert.equal(h.screen(), 'waiting');
    assert.equal(h.read('gateText'), 'Type these 8 characters on your computer to confirm this phone.');
    assert.equal(h.read('gateMatch'), '1a2b3c4d');
    await h.wait(2000);
    assert.equal(h.screen(), 'waiting');
    h.down = true;
    await h.wait(2000);
    assert.match(h.read('gateNote'), /could not be reached/);
    h.down = false;
    await control({do: 'confirm'});
    await h.wait(2000);
    assert.equal(h.screen(), 'finish');
    assert.equal(h.read('gateGo'), 'Unlock to finish');
    assert.equal(h.asked.length, 1, 'The unlock waits for a tap');
    await h.tap('gateGo');
    assert.equal(h.asked[1][1].userVerification, 'required');
    assert.equal(h.screen(), 'page');
    assert.equal(h.read('name'), 'Demo wallet');
  },
  async unfinished() {
    for (const left of ['forget', 'other']) {
      const h = await boot({paired: false});
      await h.type('0123456789');
      await control({do: 'confirm'});
      await h.wait(2000);
      assert.equal(h.screen(), 'finish');
      await control({do: left});
      await h.tap('gateGo');
      assert.equal(h.screen(), 'code', 'A dropped pairing starts again: ' + left);
      assert.match(h.read('gateNote'), /^Pairing did not finish\./);
      assert.equal(h.asked.length, 1);
    }
  },
  async refused() {
    for (const answer of ['refuse', 'other']) {
      const h = await boot({paired: false});
      await h.type('0123456789');
      await control({do: answer});
      await h.wait(2000);
      assert.equal(h.screen(), 'code');
      assert.match(h.read('gateNote'), /did not confirm this phone/);
    }
  },
  async closed() {
    const h = await boot({paired: false});
    await control({do: 'refuse'});
    await h.type('0123456789');
    assert.equal(h.screen(), 'closed');
    h.down = true;
    await h.tap('gateGo');
    assert.equal(h.screen(), 'unreachable');
    h.down = false;
    await control({do: 'end'});
    await h.tap('gateGo');
    assert.equal(h.screen(), 'ended');
  },
  async unlock() {
    const h = await boot();
    h.phone = false;
    await h.tap('gateGo');
    assert.equal(h.screen(), 'unlock');
    assert.match(h.read('gateNote'), /did not unlock/);
    h.phone = true;
    await control({do: 'deny'});
    await h.tap('gateGo');
    assert.equal(h.read('gateNote'), 'The computer did not accept that. Try again.');
    assert.equal(h.calls().length, 0, 'No call goes out before a session');
    await h.tap('gateGo');
    assert.equal(h.screen(), 'page');
    assert.deepEqual(h.calls()[0], {path: '/api/mode', params: {}, wallet: ''});
    for (const {path, options} of h.sent) {
      assert.match(path, /^\/(options|unlock|call)$/, 'Nothing goes into an address');
      assert.equal(options.headers['X-Polywitness-Session'], path === '/call' ? 'token-1' : undefined);
      assert.doesNotMatch(options.body, /token-1/);
    }
    assert.doesNotMatch(JSON.stringify(Object.keys(h.page.phone)), /token/);
    assert.ok(h.peak <= 2, 'At most two calls at a time');
  },
  async slots() {
    const h = await opened();
    h.hold = ({path}) => path === '/call';
    const query = new URLSearchParams({site: 'pumpfun'}), before = h.calls().length;
    const answers = [1, 2, 3, 4].map(() => h.page.phone.ask('overview', query, {}));
    await h.settle();
    assert.equal(h.calls().length - before, 2, 'Two calls at a time');
    await h.release();
    assert.deepEqual((await Promise.all(answers)).map(found => found.status), [200, 200, 200, 200]);
  },
  async wallet() {
    const h = await opened({demo: false});
    empty(h, 'No wallet loads by itself');
    await h.load();
    assert.equal(h.read('name'), 'Walker');
    assert.equal(h.calls().at(-1).wallet, typed);
    assert.equal(h.read('avatar'), 'W', 'The initial stays');
    assert.ok(!h.made.has('img'), 'No picture is asked for');
    await h.tap('lock');
    assert.equal(h.screen(), 'locked');
    empty(h, 'A lock leaves nothing in the page');
    assert.equal(h.sent.at(-1).path, '/close', 'The computer is told');
    await h.tap('gateGo');
    assert.equal(h.read('name'), 'Walker', 'The same wallet is read again');
    assert.equal(h.el('address').value, typed);
    await control({do: 'end'});
    await h.wait(10000);
    assert.equal(h.screen(), 'ended');
    empty(h, 'An end leaves nothing in the page');
  },
  async controls() {
    const live = await opened({demo: false});
    await live.load();
    assert.equal(visible(live.el('remember')), false);
    assert.ok(visible(live.el('audit')));
    assert.equal(live.read('audit'), 'Saved audit');
    assert.deepEqual(live.stored, []);
    const h = await opened();
    for (const id of ['remember']) {
      assert.ok(!h.el(id).onclick && !h.el(id).onchange, id + ' does nothing');
    }
    assert.equal(visible(h.body.all.find(n => n.tagName === 'a' && n.getAttribute('href') === '/')), false);
    for (const site of ['polymarket', 'hyperliquid', 'pumpfun']) {
      h.el('site').value = site;
      h.el('site').onchange();
      await h.settle();
      assert.equal(h.el('board').hidden, false, site);
      assert.equal(h.el('audit').hidden, site !== 'polymarket');
      assert.equal(visible(h.el('audit')), site === 'polymarket');
      const pressed = new Set();
      for (let next; (next = h.body.all.find(n => n.tagName === 'button' && n.onclick && !pressed.has(n) && !['lock','audit'].includes(n.id) && !inside(n, 'gate') && visible(n)));) {
        pressed.add(next);
        next.onclick();
        await h.settle();
      }
      assert.ok(pressed.size > 5);
    }
    assert.deepEqual(h.stored, [], 'Nothing is stored or looked up');
    assert.ok(!h.left);
    await h.tap('lock');
    h.el('site').value = 'polymarket';
    assert.equal(h.el('paymentsCard').textContent.match(/\d/), null, 'No figure of a site left earlier stays');
  },
  async away() {
    const h = await opened();
    await h.see(true);
    const before = h.sent.length;
    await h.wait(29999);
    assert.equal(h.sent.length, before, 'A hidden page sends no heartbeat');
    assert.equal(h.screen(), 'page');
    await h.see(false);
    assert.equal(h.sent.at(-1).path, '/heartbeat');
    assert.equal(h.screen(), 'page', 'A short look elsewhere does not lock');
    await h.see(true);
    await h.wait(30000);
    assert.equal(h.screen(), 'locked');
    empty(h, 'A hidden page is cleared');
    await h.see(false);
    await h.tap('gateGo');
    // A suspended page runs no timer.
    await h.see(true);
    h.now += 30000;
    h.page.document.hidden = false;
    const back = h.see(false);
    assert.equal(h.screen(), 'locked', 'The clock decides before anything is shown');
    await back;
  },
  async lateMode() {
    const h = await afterLostMode();
    await h.tap('lock');
    await h.tap('gateGo');
    assert.equal(h.read('name'), 'Walker');
  },
  async lateModeSite() {
    const h = await afterLostMode();
    h.el('site').value = 'hyperliquid';
    h.el('site').onchange();
    const draft = '0x' + '1'.repeat(40);
    h.el('address').value = draft;
    await h.tap('lock');
    assert.equal(h.el('address').value, '');
    await h.tap('gateGo');
    assert.equal(h.el('address').value, draft);
    await h.tap('lock');
    await control({do:'reset',demo:true});
    await h.tap('gateGo');
    assert.ok(visible(h.el('sample')));
    assert.equal(h.read('name'), '0x0000…0001');
    assert.ok(h.el('search').hidden);
    assert.equal(h.el('address').value, '');
  },
  async firstMode() {
    const h = await boot({demo: false});
    h.reply = data => data.path === '/api/mode' ? Response.json({error: 'busy'}, {status: 503}) : null;
    await h.tap('gateGo');
    h.reply = null;
    await h.load();
    assert.equal(h.read('name'), 'Walker');
    await h.tap('lock');
    await h.tap('gateGo');
    assert.equal(h.read('name'), 'Walker');
    assert.equal(h.el('address').value, typed);
  },
  async audits() {
    const h = await opened();
    let builds = 0;
    const attach = h.page.phone.attach;
    h.page.phone.attach = value => { ++builds; attach(value); };
    for (let n = 0; n < 10; ++n) {
      await h.tap('audit');
      assert.equal(builds, 1);
      assert.equal(h.read('access'), 'Demo · Read only');
      assert.equal(h.read('walletState'), 'Synthetic');
      assert.ok(h.read('numbers').length, h.read('walletMessage'));
      for (const id of ['tapePanel','tapeTab','demo','walletControls','export','claimTitle','claimHelp',
        'claim','claimMessage','claimResult','pageNote']) assert.ok(h.el(id).hidden, id);
      await h.tap('backWallet');
      assert.equal(h.read('name'), 'Demo wallet');
    }
    assert.equal(h.asked.length, 1);
    assert.deepEqual(h.stored, []);
    for (const call of h.calls()) {
      assert.ok(!('demo' in call.params));
      if (call.path === '/api/wallet') assert.deepEqual(call, {path:'/api/wallet', wallet:'', params:{}});
    }
  },
  async auditTheme() {
    const h = await opened();
    await h.tap('mode');
    await h.tap('audit');
    assert.equal(h.el('light').getAttribute('aria-pressed'), 'true');
    await h.tap('dark');
    await h.tap('lock');
    await h.tap('gateGo');
    assert.equal(h.el('dark').getAttribute('aria-pressed'), 'true');
    await h.tap('backWallet');
    assert.equal(h.read('mode'), 'Light mode');
    await h.tap('audit');
    await h.tap('light');
    await h.tap('backWallet');
    assert.equal(h.read('mode'), 'Dark mode');
    assert.deepEqual(h.stored, []);
  },
  async auditWindow() {
    const h = await opened();
    await h.tap('audit');
    await h.tap('lock');
    await control({do:'reset',demo:false});
    await h.tap('gateGo');
    empty(h, 'Demo ended');
    assert.ok(visible(h.el('search')));
    await h.load();
    await h.tap('audit');
    assert.match(h.read('walletMessage'), /No saved audit/);
    assert.equal(h.read('access').toLowerCase(), typed.slice(0,6) + '…' + typed.slice(-4).toLowerCase() + ' · read only');
    await h.tap('lock');
    assert.equal(h.read('access'), '');
    await control({do:'reset',demo:true});
    await h.tap('gateGo');
    assert.equal(h.read('name'), 'Demo wallet');
    assert.equal(h.el('address').value, '');
    assert.equal(h.calls().filter(c => c.path === '/api/wallet').length, 2);
  },
  async auditPages() {
    const h = await opened();
    let row;
    h.adjust = view => {
      row = view.activity[0];
      view.activity = Array(200).fill(row);
      view.activity_count = 201;
      view.audit.cash_by_market = {...view.audit.cash_by_market,markets: Array.from({length:26}, (_, n) =>
        ({condition_id:String(n+1),title:'Sample '+n,cash:1,paid:0,received:1,net:1,open_value:0}))};
      return view;
    };
    h.reply = data => data.path === '/api/ledger' ? Response.json({offset:Number(data.params.offset),
      matched:201, total:201, rows:data.params.offset === '200' ? [row] : Array(200).fill(row)}) : null;
    await h.tap('audit');
    assert.equal(h.read('walletMessage'), '');
    assert.match(h.read('marketNote'), /1 to 25 of 26/);
    await h.tap('marketsNext');
    assert.match(h.read('marketNote'), /26 to 26/);
    await h.tap('marketsBack');
    for (const id of ['light','dark','activityTab','older']) await h.tap(id);
    assert.match(h.read('matches'), /201 to 201/);
    await h.tap('newer');
    assert.match(h.read('matches'), /1 to 200/);
    await h.tap('walletTab');
    for (const id of ['lines','markets']) {
      for (const button of h.el(id).all.filter(n => n.onclick)) {
        button.onclick();
        await h.settle();
        await h.tap('everything');
        await h.tap('walletTab');
      }
    }
    assert.deepEqual(h.stored, []);
    const allowed = ['mode','overview','overview/rows','overview/extras','wallet','ledger'];
    for (const call of h.calls()) assert.ok(allowed.includes(call.path.slice(5)));
    await h.tap('backWallet');
    h.adjust = view => ({...view,activity:[],activity_count:0});
    await h.tap('audit');
    assert.ok(h.el('pager').hidden);
    assert.ok(h.el('term').disabled);
    await h.tap('backWallet');
    h.adjust = () => ({saved:false});
    await h.tap('audit');
    assert.equal(h.read('numbers'), '');
    assert.equal(h.read('walletMessage'), 'No saved audit for this wallet on your computer.');
  },
  async auditLock() {
    const h = await opened();
    await h.tap('audit');
    h.el('term').value = 'test';
    h.hold = ({data}) => data.path === '/api/ledger';
    h.el('find').onsubmit({preventDefault() {}});
    await h.settle();
    assert.equal(h.held.length, 1);
    await h.tap('lock');
    for (const id of ['wallet', 'claimed', 'claimTime', 'term', 'time']) assert.equal(h.el(id).value, '', id);
    for (const id of ['access','numbers','warning','warnings','sourceNote','lines','claimHelp','claimMessage',
      'claimResult','pageNote','chartSummary','chartHigh','chartMid','chartLow','share','volumeLabel',
      'fees','marketNote','markets','action','scopeLabel','matches','ledger','walletState','walletMessage',
      'demoMessage','assets','selectedMarket','position','tapeMessage','stamp','quote','bestBid','spread',
      'bestAsk','depthSummary','bids','asks','health','range']) assert.equal(h.read(id), '', id);
    for (const [id,key] of [['line','points'],['cashFill','points'],['ring','stroke-dasharray'],
      ['buyCurve','d'],['sellCurve','d'],['chart','aria-label'],['scrub','aria-valuetext']])
      assert.equal(h.el(id).getAttribute(key), undefined, id);
    assert.equal(h.el('makerBar').style.width, '');
    h.hold = null;
    await h.tap('gateGo');
    assert.ok(h.read('numbers').length);
    const restored = h.state();
    await h.release();
    assert.deepEqual(h.state(), restored);
    await h.tap('backWallet');
    h.hold = ({data}) => data.path === '/api/wallet';
    await h.tap('audit');
    assert.equal(h.held.length, 1);
    await h.tap('backWallet');
    const back = h.state();
    await h.release();
    assert.deepEqual(h.state(), back);
    h.hold = ({data}) => data.path === '/api/wallet';
    await h.tap('audit');
    assert.equal(h.held.length, 1);
    await h.tap('lock');
    const locked = h.state();
    await h.release();
    assert.deepEqual(h.state(), locked);
  },
  async auditLabels() {
    const h = await opened();
    h.adjust = view => {
      view.audit.reasons = [{reason:'unknown',count:7}];
      view.audit.cash_by_market = {...view.audit.cash_by_market, markets_total:501,
        markets:Array.from({length:500}, (_, i) => ({condition_id:'key'+i, shared_title:i===0,
          title:'Market '+i, cash:1, net:1, paid:0, received:1, open_value:0}))};
      return view;
    };
    await h.tap('audit');
    assert.match(h.read('marketNote'), /500 largest of 501 markets/);
    assert.match(h.read('warnings'), /\(7\)/);
    assert.match(h.read('markets'), /Market 0 \(key0\)/);
  },
  async auditErrors() {
    const h = await opened();
    const failed = 'The computer could not be reached.Try again';
    for (const bad of [() => new Response('Not JSON'), () => {throw Error('offline');}]) {
      h.reply = data => data.path === '/api/wallet' ? bad() : null;
      await h.tap('audit');
      assert.equal(h.read('walletMessage'), failed);
      h.reply = null;
      h.el('walletMessage').all.find(n => n.onclick).onclick();
      await h.settle();
      assert.equal(h.read('walletState'), 'Synthetic');
      h.reply = data => data.path === '/api/ledger' ? bad() : null;
      h.el('find').onsubmit({preventDefault() {}});
      await h.settle();
      assert.equal(h.read('matches'), failed);
      h.reply = null;
      h.el('matches').all.find(n => n.onclick).onclick();
      await h.settle();
      assert.match(h.read('matches'), /saved/);
      await h.tap('backWallet');
    }
  },
  async auditModeRetry() {
    const h = await opened();
    await h.tap('audit');
    await h.tap('lock');
    h.reply = data => data.path === '/api/mode' ? Response.json({error:'Busy'}, {status:503}) : null;
    await h.tap('gateGo');
    assert.equal(h.read('walletMessage'), 'BusyTry again');
    h.reply = null;
    h.hold = ({data}) => data.path === '/api/mode';
    h.el('walletMessage').all.find(n => n.onclick).onclick();
    await h.settle();
    assert.equal(h.held.length, 1);
    assert.equal(h.read('walletMessage'), '');
    await h.release();
    assert.equal(h.read('walletState'), 'Synthetic');
    assert.ok(h.read('numbers').length);
  },
  async auditRowsRetry() {
    const h = await opened();
    await h.tap('audit');
    await h.tap('activityTab');
    const calls = [];
    let busy = true;
    h.reply = data => {
      if (data.path === '/api/wallet' && busy) return Response.json({error:'Busy'}, {status:503});
      if (data.path !== '/api/ledger') return null;
      calls.push(data.params);
      if (calls.length === 2) return Response.json({reason:'ledger_gone',error:'Expired'}, {status:410});
      if (calls.length === 3) return Response.json({error:'Rows unavailable'}, {status:503});
      return Response.json({rows:[{title:'test'}], matched:201, total:202, offset:Number(data.params.offset)});
    };
    h.el('term').value = 'test';
    h.el('find').onsubmit({preventDefault() {}});
    await h.settle();
    await h.tap('older');
    assert.equal(h.read('walletMessage'), 'BusyTry again');
    busy = false;
    h.el('walletMessage').all.find(n => n.onclick).onclick();
    await h.settle();
    assert.equal(h.el('term').value, 'test');
    assert.equal(h.read('matches'), 'Rows unavailableTry again');
    h.el('matches').all.find(n => n.onclick).onclick();
    await h.settle();
    assert.deepEqual(calls.map(p => [p.q, p.offset]), [['test','0'],['test','200'],['test','200'],['test','200']]);
    assert.match(h.read('matches'), /201 to 201/);
  },
  async auditScope() {
    const h = await opened();
    for (const [id, key] of [['lines','line'],['markets','market']]) {
      await h.tap('audit');
      let calls = [];
      h.reply = data => {
        if (data.path !== '/api/ledger') return null;
        calls.push(data.params);
        if (calls.length === 2) return Response.json({reason:'ledger_gone',error:'Expired'}, {status:410});
        return Response.json({rows:[],matched:201,total:201,offset:Number(data.params.offset)});
      };
      h.el(id).all.find(n => n.onclick).onclick();
      await h.settle();
      await h.tap('older');
      assert.equal(calls.length, 3);
      assert.ok(calls[0][key]);
      assert.equal(calls[2][key], calls[0][key]);
      assert.equal(calls[2].offset, '200');
      await h.tap('backWallet');
    }
  },
  async auditFilter() {
    const h = await opened();
    await h.tap('audit');
    h.reply = data => data.path === '/api/ledger' ? Response.json({reason:'ledger_gone',error:'Expired'}, {status:410}) : null;
    h.el('term').value = 'test';
    h.el('find').onsubmit({preventDefault() {}});
    await h.settle();
    assert.equal(h.calls().filter(c => c.path === '/api/wallet').length, 2);
    assert.deepEqual(h.calls().filter(c => c.path === '/api/ledger').map(c => c.params.q), ['test','test']);
    assert.equal(h.el('term').value, 'test');
  },
  async computing() {
    const h = await opened();
    const count = () => h.calls().filter(c => c.path === '/api/wallet').length;
    let status = 202;
    h.reply = data => data.path === '/api/wallet' ? Response.json({status:'computing', error:'Too large'}, {status}) : null;
    await h.tap('audit');
    assert.equal(h.read('walletState'), 'Computing');
    await h.wait(2999);
    assert.equal(count(), 1);
    await h.wait(1);
    assert.equal(count(), 2);
    await h.wait(60000);
    assert.equal(count(), 21);
    assert.equal(h.read('walletMessage'), 'Try again');
    status = 413;
    h.el('walletMessage').children[0].onclick();
    await h.settle();
    await h.wait(3100);
    assert.equal(count(), 22);
    assert.equal(h.read('walletMessage'), 'Too largeTry again');
    assert.equal(h.read('numbers'), '');
  },
  async changeWindow() {
    const h = await opened();
    assert.equal(h.read('name'), 'Demo wallet');
    await h.tap('lock');
    await control({do: 'reset', demo: false});
    await h.tap('gateGo');
    assert.ok(visible(h.el('search')));
    assert.ok(h.el('sample').hidden);
    empty(h, 'The real window has no demo figures');
    await h.load();
    assert.equal(h.read('name'), 'Walker');
    await h.tap('lock');
    await control({do: 'reset', demo: true});
    await h.tap('gateGo');
    assert.equal(h.read('name'), 'Demo wallet');
    assert.equal(h.el('address').value, '');
    assert.ok(h.el('search').hidden);
  },
  async connecting() {
    const h = await boot();
    h.hold = ({path}) => path === '/options';
    await h.tap('gateGo');
    assert.equal(h.read('gateGo'), 'Connecting…');
    await h.release();
    assert.equal(h.screen(), 'page');
  },
  async heartbeat() {
    const h = await opened();
    const beats = () => h.sent.filter(({path}) => path === '/heartbeat').length;
    await h.wait(30000);
    assert.equal(beats(), 3);
    await control({do: 'lock'});
    await h.wait(10000);
    assert.equal(h.screen(), 'locked');
    empty(h, 'The computer locked it');
    await h.wait(30000);
    assert.equal(beats(), 4, 'A locked page sends no heartbeat');
    await h.tap('gateGo');
    h.down = true;
    await h.wait(20000);
    assert.equal(h.el('lostTouch').hidden, false);
    h.down = false;
    await h.wait(10000);
    assert.equal(h.el('lostTouch').hidden, true);
    h.down = true;
    await h.wait(20000);
    assert.equal(h.screen(), 'page', 'One lost heartbeat is not the end');
    await h.wait(10000);
    assert.equal(h.screen(), 'locked', 'A computer that stays away ends the session');
    assert.match(h.read('gateNote'), /could not be reached/);
  },
  async busy() {
    const h = await opened();
    const name = h.read('name');
    await control({do: 'busy'});
    await h.tap('activity');
    assert.equal(h.screen(), 'page');
    assert.match(h.read('rowsNote'), /^Wait a moment and try again\./);
    assert.equal(h.read('name'), name, 'A busy computer keeps the place');
  },
  async retry() {
    const h = await boot();
    await control({do: 'lock-next'});
    await h.tap('gateGo');
    assert.equal(h.screen(), 'locked', 'The first call was refused');
    await h.tap('gateGo');
    assert.equal(h.screen(), 'page');
    assert.equal(h.read('name'), 'Demo wallet', 'The page still learns its mode');
    assert.equal(h.calls().filter(({path}) => path === '/api/mode').length, 2);
    await control({do: 'lock-next'});
    const before = h.calls().length;
    await h.tap('activity');
    assert.equal(h.screen(), 'locked');
    empty(h, 'A refused call clears the page');
    await h.tap('gateGo');
    const rows = h.calls().slice(before).filter(({params}) => params.kind === 'activity');
    assert.equal(rows.length, 1, 'Rows the page no longer wants are not asked again');
  },
  async late() {
    const h = await opened();
    h.hold = ({data}) => data.path === '/api/overview';
    h.el('site').value = 'hyperliquid';
    h.el('site').onchange();
    await h.settle();
    assert.equal(h.held.length, 1);
    await h.tap('lock');
    const state = h.state();
    await h.release();
    same(h, state, 'A late reply must not fill a locked page');
    assert.equal(h.el('board').hidden, true);
  },
  async replaced() {
    const h = await opened();
    h.hold = ({data}) => data.path === '/api/overview' && data.params.site === 'hyperliquid';
    h.el('site').value = 'hyperliquid';
    h.el('site').onchange();
    await h.settle();
    await h.tap('lock');
    h.hold = null;
    await h.tap('gateGo');
    h.el('site').value = 'pumpfun';
    h.el('site').onchange();
    await h.settle();
    const state = h.state();
    assert.match(h.read('pnl'), /SOL$/);
    await h.release();
    same(h, state, 'A reply of the session before must not reach another wallet');
  },
  // The two guards against a late reply, one at a time.
  async session() {
    const h = await opened(), seen = [];
    h.hold = ({path}) => path === '/call';
    const query = new URLSearchParams({site: 'pumpfun'}), before = h.calls().length;
    for (const name of ['first', 'second', 'queued']) h.page.phone.ask('overview', query, {}).then(() => seen.push(name), () => seen.push(name));
    await h.settle();
    assert.equal(h.held.length, 2);
    await h.tap('lock');
    const old = h.held.splice(0);
    h.hold = null;
    await h.tap('gateGo');
    const after = h.calls().slice(before).filter(({params}) => params.site === 'pumpfun').length;
    assert.equal(after, 2, 'A queued call is dropped');
    for (const go of old) go();
    await h.settle();
    assert.deepEqual(seen, [], 'A reply of an earlier session is ignored');
  }
};

async function page() {
  // The page alone, with a stand-in for phone.js that delivers a reply after the wipe.
  let hooks;
  const pending = [];
  const real = files['/phone.js'];
  files['/phone.js'] = 'window.phone = window.made;';
  const before = vm.createContext;
  vm.createContext = found => before(Object.assign(found, {made: {ask: path => new Promise(resolve => pending.push([path, resolve])), attach(found) { hooks = found; }}}));
  try {
    const h = await boot();
    const answer = async data => { pending.shift()[1]({ok: true, async json() { return data; }}); await h.settle(); };
    await answer({demo: true});
    assert.equal(pending[0][0], 'overview');
    hooks.wipe();
    const state = h.state();
    const query = await fetch(url + '/test', {method: 'POST', body: JSON.stringify({do: 'sample'})});
    await answer(await query.json());
    same(h, state, 'The page must ignore a reply after a wipe');
  } finally {
    vm.createContext = before;
    files['/phone.js'] = real;
  }
}
tests.page = page;

const timer = setTimeout(() => { throw Error('The phone page did not finish'); }, 50000);
(async () => {
  for (const name of process.argv[2] ? [process.argv[2]] : Object.keys(tests)) await tests[name]();
})().then(() => { clearTimeout(timer); console.log('Phone behavior passed'); process.exit(0); })
  .catch(error => { console.error(error); process.exit(1); });
