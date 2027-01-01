// Drive the shipped script with controlled, offline replies.
'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const html = require('node:fs').readFileSync(0, 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];
const tick = () => new Promise(resolve => setImmediate(resolve));

function boot() {
  const nodes = new Map(), calls = [];
  const document = {createElement, getElementById: el, documentElement: createElement('html')};
  function createElement(tag) {
    let text = '';
    return {
      tag, children: [], attributes: {}, value: '',
      set textContent(value) { text = String(value); this.children = []; },
      get textContent() { return text + this.children.map(n => n.textContent).join(''); },
      set innerHTML(value) { assert.fail('HTML reached ' + tag); },
      setAttribute(key, value) { this.attributes[key] = value; },
      getAttribute(key) { return this.attributes[key]; },
      append(...items) { this.children.push(...items); },
      replaceChildren(...items) { this.textContent = ''; this.append(...items); },
      focus() { document.activeElement = this; }
    };
  }
  function el(id) {
    assert.ok(html.includes('id="' + id + '"'));
    if (!nodes.has(id)) {
      const item = createElement('div');
      const markup = html.split('id="' + id + '"')[1].split('>')[0];
      item.hidden = markup.includes('hidden');
      item.disabled = markup.includes('disabled');
      nodes.set(id, item);
    }
    return nodes.get(id);
  }
  function fetch(url, options) {
    return new Promise((resolve, reject) => calls.push({
      url, options, reject,
      answer(data, ok = true) { resolve({ok, json: async () => data}); },
      unreadable() { resolve({ok: true, json: async () => { throw Error(); }}); }
    }));
  }
  function timer() { assert.fail('Unexpected timer'); }
  // Only failures from get() belong in the list and market error handlers.
  const context = vm.createContext({document, fetch, URLSearchParams, setTimeout: timer,
    setInterval: timer, requestErrors: new WeakSet()});
  vm.runInContext(script.replaceAll('catch (error) {',
    'catch (error) { if (!requestErrors.has(error)) throw error;'), context);
  const get = context.get;
  context.get = (...args) => get(...args).catch(error => {
    context.requestErrors.add(error);
    throw error;
  });
  assert.deepEqual(calls.map(call => call.url), ['/api/mode']);
  function buttons(item = el('rows')) {
    return item.tag === 'button' ? [item] : item.children.flatMap(buttons);
  }
  el('kind').value = 'event';
  const load = () => el('search').onsubmit({preventDefault() {}});
  function buttonAt(index) {
    const button = buttons()[index];
    assert.ok(button, 'Missing market button ' + index);
    return button;
  }
  return {el, document, calls, load, buttons, buttonAt};
}

const hostile = '<svg onload="bad()">';
const row = (ticker, title = ticker) => ({
  ticker, title, status: 'open', yes_bid: '0.000100', yes_ask: 'none',
  last: null, volume_24h: '12345678901234.56', closes: null
});
const page = (rows, next = null) => ({rows, next, read_at: '2027-01-01 11:00:00'});
const view = ticker => ({
  market: {...row(ticker), event: 'EVENT', last: '0.3500', volume: '72.00',
    volume_24h: '48.25', open_interest: '32.10', rules: 'Example rule',
    opens: '2027-01-01 10:12:00', closes: '2027-01-02 13:15:00'},
  read_at: '2027-01-01 12:34:56',
  book: {yes: [['0.4200', '2.50']], no: [['0.5600', '7.75']],
    yes_ask: '0.4400', no_ask: '0.5800'},
  trades: {more: true, rows: [{price: '0.3100', count: '9.25', time: '12:34:00',
    taker: 'no', block: true}]}
});

function checkTable(parent, caption, expected) {
  const table = parent.children.find(n => n.tag === 'table' && n.children[0]?.textContent === caption);
  assert.ok(table, caption);
  const [, head, body] = table.children;
  assert.deepEqual(head.children[0].children.map(th => th.textContent), expected.map(pair => pair[0]));
  assert.equal(body.children.length, 1);
  assert.deepEqual(body.children[0].children.map(td =>
    [td.getAttribute('data-label'), td.textContent]), expected);
}

async function live() {
  const {calls, load} = boot();
  calls[0].answer({demo: false});
  await tick();
  assert.equal(calls.length, 1);
  load();
  assert.equal(calls.length, 2);
}

async function opening() {
  for (const early of [true, false]) {
    const {calls, load} = boot();
    if (early) load();
    calls[0].answer({demo: true});
    await tick();
    assert.equal(calls.length, 2);
    assert.match(calls[1].url, /^\/api\/kalshi\/markets/);
  }
  const {calls, load, el} = boot();
  calls[0].reject(Error());
  await tick();
  assert.equal(calls.length, 1);
  load();
  calls[1].unreadable();
  await tick();
  assert.match(el('status').textContent, /unreadable/);
}

async function lateList(error) {
  const {calls, load, el, buttons} = boot();
  calls[0].answer({demo: false});
  el('filter').value = 'old';
  load();
  el('filter').value = 'new';
  load();
  calls[1].answer(error ? {error: 'late'} : page([row('old')]), !error);
  await tick();
  assert.equal(el('list').attributes['aria-busy'], 'true');
  assert.equal(buttons().length, 0);
  assert.doesNotMatch(el('status').textContent, /late/);
  calls[2].answer(page([row('new')]));
  await tick();
  assert.deepEqual(buttons().map(b => b.textContent), ['new']);
  assert.equal(el('list').attributes['aria-busy'], 'false');
}

async function paging() {
  const {el, calls, load, buttons, buttonAt} = boot();
  el('kind').value = 'series';
  el('filter').value = 'A';
  load();
  calls[1].answer(page([{...row('T', hostile), yes_ask: '0.6800', last: '0.2700',
    closes: '2027-01-04 02:03:04'}], '+/=&'));
  await tick();
  const button = buttonAt(0);
  assert.equal(button.textContent, hostile);
  checkTable(el('rows'), 'Open markets on Kalshi', [['Market', hostile + 'T'],
    ['Yes bid', '$0.000100'], ['Yes ask', '$0.6800'], ['Last', '$0.2700'],
    ['24-hour volume (contracts)', '12345678901234.56'], ['Closes (UTC)', '2027-01-04 02:03:04']]);
  assert.equal(button.attributes['aria-label'], 'Open market: ' + hostile + ', ticker T');
  el('filter').value = 'B';
  el('kind').value = 'event';
  const more = el('more');
  more.onclick();
  more.onclick();
  assert.equal(calls.length, 3);
  assert.equal(calls[2].url, '/api/kalshi/markets?series=A&cursor=%2B%2F%3D%26');
  calls[2].answer({error: 'Kalshi did not send usable data. Try again.'}, false);
  await tick();
  assert.equal(buttonAt(0), button);
  assert.equal(more.hidden, false);
  more.onclick();
  assert.equal(calls.length, 4);
  assert.equal(calls[3].url, calls[2].url);
  calls[3].answer(page([row('T'), row('B')], 'next'));
  await tick();
  assert.equal(buttons().length, 2);
  more.onclick();
  calls[4].answer(page([row('B')], 'next'));
  await tick();
  assert.equal(buttons().length, 2);
  assert.equal(more.hidden, true);
  assert.match(el('status').textContent, /same markets/);
  load();
  assert.equal(buttons().length, 0);
  calls[5].answer(page([row('C')], 'cursor'));
  await tick();
  more.onclick();
  calls[6].answer({error: 'expired', reason: 'cursor_refused'}, false);
  await tick();
  assert.equal(more.hidden, true);
}

async function market() {
  const {el, document, calls, load, buttonAt} = boot();
  load();
  calls[1].answer(page([row('T')]));
  await tick();
  const button = buttonAt(0);
  assert.ok(el('rows').textContent.includes('$0.000100NoneNot available12345678901234.56'));
  button.onclick();
  assert.equal(document.activeElement, el('heading'));
  assert.equal(calls[2].url, '/api/kalshi/market?ticker=T');
  calls[2].answer(view('T'));
  await tick();
  const old = el('figures').textContent;
  assert.equal(el('refresh').hidden, false);
  assert.ok(old.includes('Read from Kalshi at 12:34:56 UTC. Its replies can lag the exchange by several seconds.'));
  assert.ok(old.includes('Best Yes bid $0.4200 · Best Yes ask $0.4400'));
  assert.ok(old.includes('Best No bid $0.5600 · Best No ask $0.5800'));
  checkTable(el('figures'), 'Yes bids', [['Price', '$0.4200'], ['Contracts', '2.50']]);
  checkTable(el('figures'), 'No bids', [['Price', '$0.5600'], ['Contracts', '7.75']]);
  checkTable(el('figures'), 'Trades', [['Time (UTC)', '12:34:00'], ['Yes price', '$0.3100'],
    ['Contracts', '9.25'], ['Taker side', 'no'], ['Trade type', 'Block trade']]);
  el('refresh').onclick();
  calls[3].answer({error: 'busy'}, false);
  await tick();
  assert.match(el('status').textContent, /^Nothing was refreshed\./);
  assert.equal(el('figures').textContent, old);
  el('back').onclick();
  assert.equal(document.activeElement, button);
  assert.equal(calls.length, 4);
  assert.equal(el('list').hidden, false);
}

async function lateMarket(action, error) {
  const {el, calls, load, buttonAt} = boot();
  load();
  calls[1].answer(page([row('A'), row('B')]));
  await tick();
  const card = el('market');
  buttonAt(0).onclick();
  assert.equal(card.getAttribute('aria-busy'), 'true');
  if (action === 'load') load();
  else el('back').onclick();
  assert.equal(card.hidden, true);
  assert.equal(card.getAttribute('aria-busy'), 'false');
  if (action === 'another') {
    buttonAt(1).onclick();
    assert.equal(card.getAttribute('aria-busy'), 'true');
  }
  calls[2].answer(error ? {error: 'late'} : view('late'), !error);
  await tick();
  assert.doesNotMatch(el('heading').textContent + el('status').textContent, /late/);
  assert.equal(el('figures').textContent, '');
  assert.equal(card.getAttribute('aria-busy'), action === 'another' ? 'true' : 'false');
  if (action === 'another') {
    calls[3].answer(view('B'));
    await tick();
    assert.equal(el('heading').textContent, 'B');
    assert.equal(el('market').attributes['aria-busy'], 'false');
  }
}

async function listed(next = null, demo = false) {
  const app = boot();
  app.calls[0].answer({demo});
  await tick();
  if (!demo) app.load();
  app.calls[1].answer({...page([row('A'), row('B')], next), demo});
  await tick();
  return app;
}

async function detail(kind) {
  const demo = kind === 'demo';
  const {el, calls, buttonAt} = await listed(null, demo);
  assert.equal(el('sample').hidden, !demo);
  buttonAt(0).onclick();
  assert.equal(el('refresh').hidden, true);
  const data = {...view('A'), demo};
  const empty = kind === 'empty' || kind === 'emptyMore';
  if (empty) data.trades = {rows: [], more: kind === 'emptyMore'};
  if (kind === 'scalar') data.book.yes_ask = data.book.no_ask = null;
  if (kind === 'one') Object.assign(data.book, {no: [], yes_ask: 'none'});
  calls[2].answer(data);
  await tick();
  const figures = el('figures'), text = figures.textContent;
  if (kind === 'demo') {
    assert.match(html, /id="sample" hidden>Synthetic demo\. Every name and figure on this page is made up\./);
    assert.ok(text.includes('Made-up data, read at 12:34:56 UTC.'));
    assert.doesNotMatch(text, /Read from Kalshi|lag/);
  } else if (empty) {
    assert.equal(figures.children.at(-2).textContent, kind === 'emptyMore' ?
      'Kalshi sent an empty page of trades. More trades may follow.' :
      'Kalshi returned no trades for this market.');
    assert.equal(figures.children.filter(n => n.tag === 'table').length, 2);
  } else if (kind === 'more') {
    assert.ok(text.includes('Kalshi has more trades than the ones shown here.'));
  } else if (kind === 'one') {
    assert.ok(text.includes('no Yes ask'));
  } else if (kind === 'scalar') {
    assert.ok(text.includes('Asks are shown only for $1 yes/no markets.'));
  } else if (kind === 'rules') {
    const rules = figures.children.find(n => n.tag === 'details');
    assert.ok(rules);
    assert.deepEqual(rules.children.map(n => n.textContent), [
      'Primary rules from Kalshi', 'Example rule', "Kalshi's secondary rules are not shown here."]);
  } else {
    const facts = figures.children.find(n => n.tag === 'dl');
    assert.ok(facts);
    assert.deepEqual(facts.children.map(n => n.textContent), [
      'Event', 'EVENT', 'Opens (UTC)', data.market.opens, 'Closes (UTC)', data.market.closes,
      'Last price', '$0.3500', 'Volume (contracts)', '72.00',
      '24-hour volume (contracts)', '48.25', 'Open interest (contracts)', '32.10']);
  }
}

async function retry(action) {
  const {el, calls, document, buttonAt} = await listed();
  const refresh = el('refresh');
  buttonAt(0).onclick();
  const first = action === 'first';
  calls[2].answer(first ? {error: 'failed'} : view('A'), !first);
  await tick();
  assert.equal(refresh.hidden, false);
  refresh.onclick();
  if (action === 'busy') {
    refresh.focus();
    refresh.onclick();
    assert.equal(document.activeElement, refresh);
    assert.equal(refresh.disabled, false);
    assert.equal(refresh.hidden, false);
    assert.equal(calls.length, 4);
  }
  calls[3].answer({error: 'failed'}, false);
  await tick();
  const message = first ? 'failed' : 'Nothing was refreshed. failed';
  assert.equal(el('status').textContent, message);
  assert.equal(el('refreshError').textContent, message);
  assert.match(html, /id="refreshError" aria-hidden="true"/);
  if (action === 'another') {
    el('back').onclick();
    buttonAt(1).onclick();
  } else {
    refresh.onclick();
    calls[4].answer(view('A'));
    await tick();
    assert.equal(el('status').textContent, '');
  }
  assert.equal(el('refreshError').textContent, '');
}

async function overlap(error) {
  const {el, calls, buttonAt} = await listed();
  buttonAt(0).onclick();
  el('back').onclick();
  buttonAt(0).onclick();
  calls[3].answer(view('A'));
  await tick();
  const old = view('A');
  old.market.title = 'older';
  old.market.volume = '99';
  const current = el('figures').textContent;
  assert.ok(current.includes('72.00'));
  calls[2].answer(error ? {error: 'late'} : old, !error);
  await tick();
  assert.equal(el('heading').textContent, 'A');
  assert.equal(el('figures').textContent, current);
  assert.equal(el('market').getAttribute('aria-busy'), 'false');
  assert.equal(el('status').textContent, '');
  assert.equal(el('refresh').hidden, false);
}

async function emptyFirstPage() {
  const {el, calls, load} = boot();
  const none = 'Kalshi returned no open markets.';
  for (const [filter, next, message] of [
    ['', null, none],
    ['ABC', null, none + ' An unknown ticker can also give an empty list, so check the spelling.'],
    ['ABC', 'next', 'Kalshi sent an empty page. More markets may follow.']
  ]) {
    el('filter').value = filter;
    load();
    calls.at(-1).answer(page([], next));
    await tick();
    assert.equal(el('status').textContent, message);
    assert.equal(el('more').hidden, !next);
  }
}

async function continuation(kind) {
  const {document, el, calls, buttonAt} = await listed('first');
  const more = el('more');
  more.focus();
  more.onclick();
  if (kind === 'moved') el('filter').focus();
  if (kind === 'opened') buttonAt(0).onclick();
  if (kind === 'cycle' || kind === 'cycleAdded') {
    calls[2].answer(page([], 'second'));
    await tick();
    assert.equal(more.hidden, false);
    more.onclick();
    assert.equal(calls[3].url, '/api/kalshi/markets?cursor=second');
    calls[3].answer(page(kind === 'cycle' ? [] : [row('C')], 'first'));
  } else if (kind === 'refused') {
    calls[2].answer({reason: 'cursor_refused', error: 'expired'}, false);
  } else {
    const rows = kind === 'added' ? [row('A'), row('C'), row('D')] :
      kind === 'repeat' ? [row('A')] : [];
    calls[2].answer(page(rows, ['empty', 'repeat'].includes(kind) ? 'second' : null));
  }
  await tick();
  const status = el('status').textContent;
  if (kind === 'end') assert.equal(status, 'Kalshi has no more markets to list.');
  if (kind === 'empty') assert.equal(status, 'Kalshi sent an empty page. More markets may follow.');
  if (['repeat', 'cycle', 'cycleAdded'].includes(kind)) assert.match(status, /same markets again/);
  assert.equal(more.hidden, kind !== 'empty');
  const target = {moved: 'filter', opened: 'heading', empty: 'more'}[kind] || 'times';
  assert.equal(document.activeElement, ['added', 'cycleAdded'].includes(kind) ? buttonAt(2) : el(target));
  if (target === 'times') assert.match(html, /id="times"[^>]*tabindex="-1"/);
}

function filters() {
  const {el, calls, load} = boot();
  for (const kind of ['event', 'series']) {
    el('kind').value = kind;
    el('filter').value = '  ABC  ';
    load();
    assert.equal(calls.at(-1).url, '/api/kalshi/markets?' + kind + '=ABC');
    el('filter').value = '   ';
    load();
    assert.equal(calls.at(-1).url, '/api/kalshi/markets?');
  }
}

async function run() {
  assert.match(html, /<label for="kind">Ticker type<\/label>/);
  filters();
  await live();
  await emptyFirstPage();
  for (const kind of ['demo', 'empty', 'emptyMore', 'more', 'rules', 'facts', 'one', 'scalar'])
    await detail(kind);
  for (const action of ['first', 'busy', 'success', 'another']) await retry(action);
  for (const kind of ['end', 'empty', 'repeat', 'cycle', 'cycleAdded', 'added', 'moved', 'opened', 'refused'])
    await continuation(kind);
  await opening();
  await paging();
  await market();
  for (const error of [true, false]) {
    await overlap(error);
    await lateList(error);
    for (const action of ['another', 'back', 'load']) await lateMarket(action, error);
  }
  console.log('Kalshi page behavior passed');
}
run();
