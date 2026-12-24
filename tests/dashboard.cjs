// Exercise the shipped page offline, with controlled reply ordering.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(0, 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];
const css = html.split('<style>')[1].split('</style>')[0];
const tick = () => new Promise(resolve => setImmediate(resolve));

function element(tagName) {
  let content = '';
  return {
    tagName, children: [], options: [], value: '', hidden: false,
    attributes: {}, style: {setProperty(name, value) { this[name] = value; }},
    get textContent() {
      return content + this.children.map(child => typeof child === 'string' ? child : child.textContent).join('');
    },
    set textContent(value) {
      content = String(value ?? '');
      this.children = [];
    },
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) {
      this.textContent = '';
      this.children = items;
      if (tagName === 'select') {
        this.options = items;
        this.value = items[0]?.value || '';
      }
    },
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return this.attributes[name]; }
  };
}

function boot() {
  const nodes = new Map();
  function el(id) {
    if (!nodes.has(id)) nodes.set(id, element(['assets', 'action'].includes(id) ? 'select' : 'div'));
    return nodes.get(id);
  }
  for (const id of ['inspector', 'audit']) el(id).hidden = true;
  const pending = [];
  const timers = [];
  let refresh;
  const page = {
    URLSearchParams, setTimeout(run, delay) { timers.push({run, delay}); },
    setInterval(run) { refresh = run; },
    matchMedia: query => ({matches: query === '(prefers-color-scheme: dark)'}),
    document: {documentElement: el('root'), getElementById: el, createElement: element, hidden: false},
    fetch(url, {headers}) {
      return new Promise((resolve, reject) => pending.push({
        url, headers, reject, send(data, status = 200) {
          resolve({
            status, ok: status >= 200 && status < 300,
            async json() {
              if (typeof data === 'string') throw new SyntaxError('not JSON');
              return data;
            },
            async blob() { return data; }
          });
        }
      }));
    }
  };
  vm.runInNewContext(script, page, {timeout: 1000});
  function take(url) {
    const request = pending.shift();
    assert.equal(request?.url, '/api/' + url, 'Unexpected dashboard request');
    return request;
  }
  return {
    el, page, take, read: id => el(id).textContent, pending, timers,
    submit: id => el(id).onsubmit({preventDefault() {}}),
    refresh: () => refresh(),
    async reply(url, data, status) {
      take(url).send(data, status);
      await tick();
    }
  };
}

const market = 'Will the rain reach the market before noon on Friday?';
const markets = {assets: {
  1: {title: market, outcome: 'Rain'},
  2: {title: market, outcome: 'Dry'}
}};
const health = {assets: 2, last_ms: 10000};
const depth = {state: 'ok', t: 5100, bids: [[0.4, 5]], asks: [[0.6, 3]]};

async function loadDemo(h) {
  const done = h.el('demo').onclick();
  await h.reply('wallet?demo=1', {summary: null, hint: 'Sample'});
  await h.reply('tape/health?demo=1', health);
  await h.reply('tape/markets?demo=1', markets);
  await h.reply('tape/book?asset=1&demo=1', depth);
  await done;
}

async function changeView(h) {
  const done = h.submit('search');
  await h.reply('wallet?', {hint: 'Current'});
  await h.reply('mode?', {tape: false});
  await done;
}

function depthCleared(h) {
  assert.equal(h.read('stamp'), '', 'The previous receive time is still visible');
  assert.equal(h.el('bids').children.length, 0, 'The previous bids are still visible');
  assert.equal(h.el('asks').children.length, 0, 'The previous asks are still visible');
}

function testMarkup() {
  assert.doesNotMatch(html, /<nav\b|role="navigation"/);
  assert.match(html, /<header><div class="masthead">/);
  assert.match(html, /<small>Local · Read only<\/small>/);
  assert.match(html, /<svg id="mark"[^>]*aria-hidden="true"><rect rx="28" width="200" height="200" fill="#2E5CFF"\/>/);
  assert.match(html, /<output id="position"[^>]*aria-live="off"/);
  assert.match(css, /\.masthead small\s*\{[^}]*font-size:\s*14px/);
  for (const id of ['wallet', 'assets', 'time']) assert.ok(html.includes('<label for="' + id + '">'));
  assert.match(html, /id="ledger"[^>]*role="region"[^>]*aria-labelledby="ledgerTitle"[^>]*tabindex="0"/);
  assert.match(html, /id="search"[\s\S]*?Inspect wallet<\/button>\s*<\/form>\s*<p[^>]*id="walletMessage"/);
  assert.match(html, /id="lookup"[\s\S]*?View<\/button>\s*<\/form>\s*<\/div>\s*<p[^>]*id="tapeMessage"/);
  assert.match(html, /id="tapeTitle">Checking for a tape…<\/h3>/);
  assert.match(css, /\.market-field\s*\{[^}]*grid-column:\s*1\s*\/\s*-1/);
  assert.match(css, /#selectedMarket\s*\{[^}]*overflow-wrap:\s*anywhere/);
  assert.match(css, /@container wallet \(max-width:\s*34rem\)/);
  assert.match(css, /\.data-table tbody tr\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(css, /\.grid\s*\{[^}]*minmax\(0,\s*1fr\)\s+minmax\(0,\s*1\.4fr\)/);
  assert.match(css, /button,\s*select\s*\{[^}]*cursor:\s*pointer/);
  for (const state of ['hover', 'active']) {
    assert.match(css, new RegExp('button:enabled:' + state + ',\\s*select:enabled:' + state));
    assert.match(css, new RegExp('button\\.primary:enabled:' + state));
  }
  assert.match(css, /:focus-visible\s*\{[^}]*outline:\s*3px solid var\(--focus\)[^}]*outline-offset:\s*2px/);
  assert.match(css, /:root\[data-theme="dark"\]/);
  assert.match(css, /@media \(max-width: 850px\)/);
  assert.doesNotMatch(html, /\u2014/);
  checkContrast();
}

function checkContrast() {
  const tokens = block => Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[\da-f]{6})\b/gi)]
    .map(match => [match[1], match[2]]));
  const [light, dark] = [...css.matchAll(/:root(?:\[data-theme="dark"\])?\s*\{([^}]+)\}/g)].map(match => tokens(match[1]));
  function luminance(hex) {
    const [r, g, b] = hex.slice(1).match(/../g).map(pair => parseInt(pair, 16) / 255)
      .map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  for (const [theme, palette] of [['light', light], ['dark', {...light, ...dark}]]) {
    const surfaces = ['page', 'surface', 'subtle', 'hover', 'pressed'];
    const pairs = [
      ...surfaces.flatMap(bg => ['ink', 'muted'].map(fg => [fg, bg, 4.5])),
      ...surfaces.map(bg => ['focus', bg, 3]),
      ...['action', 'action-hover', 'action-pressed'].map(bg => ['on-action', bg, 4.5]),
      ...['up', 'down', 'warning', 'chart'].map(fg => [fg, 'surface', 4.5]),
      ['warning', 'subtle', 4.5], ['sea', 'tag', 4.5],
      ['masthead-muted', 'masthead', 4.5], ['masthead-ink', 'masthead', 4.5]
    ];
    for (const [fg, bg, threshold] of pairs) {
      assert.ok(palette[fg] && palette[bg], theme + ' is missing a colour token');
      const a = luminance(palette[fg]), b = luminance(palette[bg]);
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      assert.ok(ratio >= threshold, [theme, fg, bg, ratio.toFixed(2), threshold].join(' / '));
    }
  }
  assert.notEqual(light.page, dark?.page, 'The system dark theme needs a dark page surface');
}

function testNumberLayout() {
  assert.match(css, /\.metric strong,\s*\.number,\s*\.axis\s*\{[^}]*white-space:\s*nowrap/,
    'Figures must stay on one line');
  assert.match(css, /\.metrics\s*\{[^}]*display:\s*flex;[^}]*flex-wrap:\s*wrap/,
    'Metrics must wrap onto new rows when figures need room');
  assert.match(css, /\.metric\s*\{[^}]*flex:\s*1 1 min-content/,
    'Metric cards must account for their figure width');
  assert.match(css, /\.principal\s*\{[^}]*flex-basis:\s*100%/,
    'The headline figure must have its own row');

  const h = boot();
  const large = -999999999999.99;
  const formatted = '-999,999,999,999.99';
  h.page.showWallet({
    audit: {mark_to_market_net: large, floor_net: large, posture: {maker: {count: 1, dollars: large}}},
    cash_flow: {points: [[0, 0], [1, large]]},
    activity: [{timestamp: 1700000000, size: -large, price: 0.1234, usdc_size: large}], activity_count: 1
  });
  h.page.showBook({state: 'ok', t: 5100, bids: [[0.1234, -large]], asks: [[0.5678, -large]]});

  assert.equal(h.el('numbers').children[1].children[1].textContent, formatted);
  const tableValue = (id, column) => h.el(id).children[0].children[1].children[0].children[column].children.at(-1);
  for (const [value, expected] of [
    [h.el('chartSummary').children[1], formatted],
    [tableValue('fees', 3), formatted], [tableValue('ledger', 6), formatted],
    [tableValue('bids', 1), formatted.slice(1)], [tableValue('asks', 1), formatted.slice(1)]
  ]) {
    assert.equal(value?.className, 'number', 'The complete figure needs its own no-wrap span');
    assert.equal(value.textContent, expected);
  }
}

function testAmountText() {
  // Text amounts are shown only in the decimal form the server accepts.
  const h = boot();
  for (const [value, expected] of [
    ['0x10', 'Not available'], ['1e3', '1,000.00'], ['Infinity', 'Not available'],
    ['-Infinity', 'Not available'], ['', 'Not available'], ['  ', 'Not available'],
    ['+5', '5.00'], ['12.5', '12.50'], ['-0.1234', '-0.1234']
  ]) {
    h.page.showWallet({
      audit: {mark_to_market_net: value},
      activity: [{timestamp: 1700000000, side: 'BUY', size: value, price: value, usdc_size: value}],
      activity_count: 1
    });
    const row = h.el('ledger').children[0].children[1].children[0];
    for (const column of [4, 5, 6]) {
      assert.equal(row.children[column].children.at(-1).textContent, expected,
        `Ledger column ${column} for ${JSON.stringify(value)}`);
    }
    assert.equal(h.el('numbers').children[0].children[1].textContent, expected,
      `Headline figure for ${JSON.stringify(value)}`);
  }
}

function testChartScale() {
  const h = boot();
  const labels = () => ['chartHigh', 'chartMid', 'chartLow'].map(h.read);
  h.page.showCashFlow({points: [[0, 0], [1, -25956002.45]]});
  assert.deepEqual(labels(), ['0.00', '-12,978,001.23', '-25,956,002.45'],
    'The chart midpoint must round to two decimals');

  h.page.showCashFlow({points: [[0, 0], [1, 12.3456], [2, -9.8765]]});
  assert.deepEqual(labels(), ['12.35', '1.23', '-9.88'], 'All chart ticks must round to two decimals');
  assert.equal(h.read('chartSummary'), 'Latest -9.8765 USDC.');
}

async function testWallet() {
  const h = boot();
  await h.reply('mode?', {});
  const values = () => h.el('numbers').children.map(box => box.children[1].textContent);
  for (const stats of [null, {}, {portfolio_value: 'N/A', all_time_pnl: {position_pnl: ''}},
                       {portfolio_value: ' ', all_time_pnl: Infinity}]) {
    assert.doesNotThrow(() => h.page.showWallet({summary: stats && {stats}, hint: 'No estimate'}),
      'A missing public summary must still render');
    assert.deepEqual(values(), ['Not available', 'Not available']);
    assert.equal(h.read('warning'), 'No estimate');
  }
  h.page.showWallet({summary: {stats: {portfolio_value: '0', all_time_pnl: 0}}});
  assert.deepEqual(values(), ['0.00', '0.00']);
  h.page.showWallet({summary: {stats: {all_time_pnl: {position_pnl: 4.25}}}});
  assert.equal(h.el('numbers').children[0].children[0].textContent, 'Venue position PnL');
  assert.equal(values()[0], '4.25');

  const audit = {
    mark_to_market_net: 1000000, complete: false, mark_incomplete: true, unpriced: {count: 1},
    totals_scope: 'Totals use only the activity rows read.',
    reasons: [{reason: 'partial_walk', endpoint: 'activity'},
              {reason: 'partial_walk', endpoint: 'activity'},
              {reason: 'partial_walk', endpoint: 'trades'},
              {reason: 'unreadable_file', endpoint: 'combo_positions'},
              {reason: 'invalid_value', source: 'default_fee_rate'},
              {reason: 'future_warning', endpoint: 'markets'}],
    posture: {
      maker: {count: 1, dollars: 1000000, count_share: 1, dollar_share: 1},
      taker: {count: 0, dollars: 0}
    }
  };
  const activity = [
    {timestamp: 1700000000, type: 'REDEEM', size: 1000000, usdc_size: 1000000},
    {timestamp: null, side: 'BUY', outcome: 'Rain', price: 0.4, usdc_size: 2},
    ...Array.from({length: 198}, () => ({type: 'TRADE', side: 'SELL', usdc_size: 7}))
  ];
  h.page.showWallet({
    audit, activity, activity_count: 250,
    cash_flow: {points: [[0, 0], [100, -500], [205, 750]], skipped: 1}
  });
  const [headline] = h.el('numbers').children;
  assert.match(headline.className, /\bprincipal\b/);
  assert.equal(headline.children[0].textContent, 'Marked net');
  assert.equal(headline.children[1].textContent, '1,000,000.00');
  assert.equal(headline.children[2]?.textContent, 'Incomplete estimate');
  assert.match(h.read('warning'), /Totals use only the activity rows read.*Unpriced shares/);
  assert.deepEqual(h.el('warnings').children.map(item => item.textContent), [
    'Wallet activity: Collection is incomplete (2).',
    'Trade history: Collection is incomplete.',
    'Combo positions: The saved file could not be read.',
    'Default fee rate: A value was invalid.',
    'Market data: The audit flagged a problem.'
  ]);
  assert.equal(h.read('matches'), 'Rows 1 to 200 of 250 saved. Newest first. The saved history is incomplete.');
  assert.equal(h.el('pager').hidden, false);
  assert.equal(h.read('chartHigh'), '750.00');
  assert.equal(h.read('chartLow'), '-500.00');
  assert.match(h.read('chartSummary'), /Latest 750\.00 USDC.*1 trade.*omitted/);
  assert.equal(h.el('line').getAttribute('points').split(' ').length, 3);
  const table = h.el('ledger').children[0];
  assert.equal(table.children[0].children[0].children[0].textContent, 'Date and time (UTC)');
  const [first, second] = table.children[1].children;
  assert.equal(first.children[0].children[1].textContent, '2023-11-14 22:13:20');
  assert.equal(second.children[0].children[1].textContent, 'Not available');
  assert.equal(first.children[2].children[1].textContent, 'Not available');
  assert.equal(first.children[3].children[1].textContent, 'Not available');
  assert.equal(h.el('fees').children[0].children[1].children[1].children[2].children[1].textContent,
    'Not available');

  h.page.showWallet({ledger: {complete: true},
    audit: {...audit, complete: true, mark_incomplete: false, unpriced: {}, reasons: [], posture: {}},
    activity: [], activity_count: 0, cash_flow: {points: [[0, 0]], skipped: 0}
  });
  assert.equal(h.el('numbers').children[0].children.length, 2);
  assert.equal(h.el('plot').hidden, true);
  assert.equal(h.read('chartSummary'), 'No trades in the saved activity.');
  assert.equal(h.el('fees').children[0].textContent, 'No fills with a visible fee classification.');
  assert.equal(h.el('ledger').children[0].textContent, 'No activity rows in the saved snapshot.');
  assert.equal(h.read('matches'), '');
  assert.equal(h.el('pager').hidden, true);
  assert.equal(h.el('export').disabled, true);
  assert.equal(h.el('warnings').children.length, 0);
  for (const limited of [{complete: false}, {mark_incomplete: true}, {unpriced: {count: 1}}]) {
    h.page.showWallet({audit: {...limited}, activity: []});
    assert.equal(h.el('numbers').children[0].children[2]?.textContent, 'Incomplete estimate');
    if (limited.mark_incomplete) assert.equal(h.read('warning'), 'Marked estimate incomplete.');
    if (limited.unpriced) assert.equal(h.read('warning'), 'Unpriced shares excluded.');
  }
}

async function testWalletRetry() {
  const h = boot();
  await h.reply('mode?', {});
  const address = '0x' + '0'.repeat(40);
  h.el('wallet').value = address;
  const done = h.submit('search');
  const request = h.take('wallet?');
  assert.equal(request.headers['X-Wallet'], address);
  request.send({status: 'computing'}, 202);
  await h.reply('mode?', {tape: false});
  assert.equal(h.read('walletState'), 'Computing');
  assert.match(h.read('walletMessage'), /Still computing/);
  assert.equal(h.pending.length, 0);
  const timer = h.timers.shift();
  assert.equal(timer?.delay, 1000);
  timer.run();
  await tick();
  const retry = h.take('wallet?');
  assert.equal(retry.headers['X-Wallet'], address);
  retry.send({hint: 'Audit finished'});
  await done;
  assert.equal(h.read('walletState'), 'Public summary');
  assert.equal(h.read('walletMessage'), '');
}

async function testTapeStates() {
  const idle = boot();
  await idle.reply('mode?', {tape: false});
  assert.equal(idle.read('health'), 'Idle');
  assert.equal(idle.read('tapeTitle'), 'No tape loaded');
  const h = boot();
  await h.reply('mode?', {tape: true});
  assert.equal(h.read('health'), 'Loading');
  assert.equal(h.read('tapeTitle'), 'Loading tape…');
  await h.reply('tape/health?', {error: 'HTTP 500 {"private":true}'}, 502);
  assert.equal(h.read('tapeTitle'), 'Tape unavailable');
  assert.equal(h.read('tapeMessage'), 'The tape source could not be read. Try again.');
  assert.equal(h.el('inspector').hidden, true);

  const search = h.submit('search');
  await h.reply('wallet?', {error: 'expected a 40-hex address beginning with 0x'}, 400);
  await h.reply('mode?', {tape: true});
  await h.reply('tape/health?', 'busy', 503);
  await search;
  assert.equal(h.read('walletMessage'), 'expected a 40-hex address beginning with 0x');
  assert.equal(h.read('walletState'), 'Unavailable');
  assert.equal(h.read('tapeMessage'), 'The tape is busy. Try again.');

  const recovered = h.refresh();
  await h.reply('tape/health?', {assets: 2, last_ms: 10000});
  await h.reply('tape/markets?', markets);
  await h.reply('tape/book?asset=1', depth);
  await recovered;
  assert.equal(h.read('walletMessage'), 'expected a 40-hex address beginning with 0x');
  assert.equal(h.read('tapeMessage'), '');
  assert.equal(h.read('quote'), 'Order book');
  assert.equal(h.read('range'), '');
  assert.match(h.read('selectedMarket'), /^Rain · Will the rain reach the market before noon on Friday\?$/);
  const oldOption = h.el('assets').options[0];
  const inverted = h.refresh();
  await h.reply('tape/health?', {assets: 2, first_ms: 100, last_ms: 99});
  await h.reply('tape/markets?', markets);
  await h.reply('tape/book?asset=1', depth);
  await inverted;
  assert.equal(h.read('range'), '');

  for (const endpoint of ['health', 'markets', 'book']) {
    const refresh = h.refresh();
    if (endpoint !== 'health') await h.reply('tape/health?', health);
    if (endpoint === 'book') await h.reply('tape/markets?', markets);
    const route = endpoint === 'book' ? 'book?asset=1' : endpoint + '?';
    await h.reply('tape/' + route, {reason: 'format_version', error: 'format_version'}, 502);
    await refresh;
    assert.equal(h.read('health'), 'Unavailable');
    assert.equal(h.read('quote'), 'Order book unavailable');
    assert.equal(h.read('tapeMessage'), 'This recording uses an unsupported format. Record into a new folder.');
    depthCleared(h);
    const retry = h.refresh();
    await h.reply('tape/health?', {...health, first_ms: 100});
    await h.reply('tape/markets?', markets);
    await h.reply('tape/book?asset=1', depth);
    await retry;
    assert.equal(h.read('tapeMessage'), '');
    assert.match(h.read('range'), /00:00:00\.100 UTC to 1970-01-01 00:00:10\.000 UTC/);
    assert.equal(h.el('assets').options[0], oldOption);
  }
  const empty = h.refresh();
  await h.reply('tape/health?', {assets: 0, first_ms: 100, last_ms: 99});
  await h.reply('tape/markets?', {assets: {}});
  await empty;
  assert.equal(h.read('tapeTitle'), 'No outcomes available');
  assert.equal(h.el('inspector').hidden, true);
  depthCleared(h);
  assert.equal(h.pending.length, 0);
}

async function testLookups() {
  const h = boot();
  await h.reply('mode?', {});
  await loadDemo(h);
  const mode = h.page.get('mode');
  await h.reply('mode?', {});
  await mode;
  assert.match(h.read('range'), /00:00:00\.000 UTC to 1970-01-01 00:00:10\.000 UTC/);
  for (const invalid of ['1e3', '9'.repeat(30), '-1', '1.5', '32535216000000']) {
    h.el('time').value = invalid;
    const refused = h.submit('lookup');
    assert.equal(h.pending.length, 0, 'Invalid receive times must never reach the tape');
    await refused;
    assert.match(h.read('tapeMessage'), /whole number of Unix milliseconds/);
    depthCleared(h);
  }
  h.el('time').value = '200';
  const timed = h.submit('lookup');
  await h.reply('tape/book_at?asset=1&t=200&demo=1', {
    error: 'The tape server did not answer in time.', reason: 'deadline'
  }, 503);
  await timed;
  assert.match(h.read('tapeMessage'), /took too long/);
  const demoMessage = h.read('demoMessage');

  for (const [state, reason, heading, message] of [
    ['ok', '', 'Order book', ''],
    ['dirty', 'bba_mismatch', 'Book needs a fresh snapshot', 'Best bid or ask disagrees with the book.'],
    ['stale_conn', '', 'Feed connection lost', ''],
    ['unsynced', '', 'Waiting for a book snapshot', ''],
    ['pending', '', 'Waiting for depth to catch up', ''],
    ['resolved', '', 'Market resolved', ''],
    ['unknown_asset', '', 'Outcome not found', ''],
    ['unavailable', 'missing_file', 'Order book unavailable', 'No recording file covers this time.'],
    ['unavailable', 'invalid_recording', 'Order book unavailable', 'The recording could not be read.'],
    ['unavailable', 'unrecognized', 'Order book unavailable', 'Details are unavailable.'],
    ['unrecognized', '', 'Order book unavailable', '']
  ]) {
    const lookup = h.submit('lookup');
    await h.reply('tape/book_at?asset=1&t=200&demo=1', {
      state, t: 200, reasons: reason ? [reason] : [], bids: [], asks: []
    });
    await lookup;
    assert.equal(h.read('quote'), heading);
    assert.equal(h.read('tapeMessage'), message);
    assert.equal(h.read('demoMessage'), demoMessage);
    assert.equal(h.read('stamp'), 'Receive time: 1970-01-01 00:00:00.200 UTC');
    assert.equal(h.el('bids').children.length, state === 'ok' ? 1 : 0);
    if (state === 'ok') {
      assert.equal(h.el('bids').children[0].textContent, 'No bids at this time.');
      assert.equal(h.el('asks').children[0].textContent, 'No asks at this time.');
    }
  }
  const gone = h.submit('lookup');
  h.take('tape/book_at?asset=1&t=200&demo=1').reject(new Error('Failed to fetch'));
  await gone;
  assert.equal(h.read('tapeMessage'), 'The dashboard server could not be reached.');
  depthCleared(h);
  assert.equal(h.pending.length, 0);
}

async function testOrder() {
  const h = boot();
  await h.reply('mode?', {});
  const search = h.submit('search');
  const oldWallet = h.take('wallet?');
  const oldMode = h.take('mode?');
  await loadDemo(h);
  oldWallet.send({hint: 'Old wallet'});
  oldMode.send({tape: true});
  await tick();
  assert.equal(h.pending.length, 0, 'An obsolete mode reply must not start a tape refresh');
  await search;
  assert.equal(h.el('inspector').hidden, false);
  assert.equal(h.read('walletState'), 'Synthetic');
  assert.equal(h.read('warning'), 'Sample');

  for (const endpoint of ['health', 'markets', 'book']) {
    const previous = h.page.tape();
    if (endpoint !== 'health') await h.reply('tape/health?demo=1', health);
    if (endpoint === 'book') await h.reply('tape/markets?demo=1', markets);
    const path = endpoint === 'book' ? 'book?asset=1&demo=1' : endpoint + '?demo=1';
    const old = h.take('tape/' + path);
    await changeView(h);
    old.send({...markets, t: 999, state: 'ok'});
    await previous;
    depthCleared(h);
    assert.equal(h.el('inspector').hidden, true);
    assert.equal(h.read('health'), 'Idle');
    assert.equal(h.read('warning'), 'Current');
    assert.equal(h.pending.length, 0);
    await loadDemo(h);
  }

  for (const failure of [false, true]) {
    const previous = h.page.tape();
    await h.reply('tape/health?demo=1', health);
    await h.reply('tape/markets?demo=1', markets);
    const stale = h.take('tape/book?asset=1&demo=1');
    h.el('assets').value = '2';
    const changed = h.el('assets').onchange();
    assert.match(h.read('selectedMarket'), /^Dry · /);
    assert.equal(h.read('quote'), 'Loading order book…');
    depthCleared(h);
    await h.reply('tape/book?asset=2&demo=1', {...depth, t: 6000});
    await changed;
    if (failure) stale.reject(new Error('late reply'));
    else stale.send({state: 'ok', t: 200});
    await previous;
    assert.equal(h.read('stamp'), 'Receive time: 1970-01-01 00:00:06.000 UTC');
    assert.equal(h.read('quote'), 'Order book');
    assert.equal(h.el('bids').children.length, 1);
    assert.equal(h.read('health'), 'Demo tape · 2 outcomes');
    assert.equal(h.read('tapeMessage'), '');
    if (!failure) await loadDemo(h);
  }

  const staleCatalog = h.page.tape();
  await h.reply('tape/health?demo=1', health);
  const staleMarkets = h.take('tape/markets?demo=1');
  h.el('time').value = '300';
  const first = h.submit('lookup');
  const staleSuccess = h.take('tape/book_at?asset=2&t=300&demo=1');
  h.el('time').value = '400';
  const second = h.submit('lookup');
  await h.reply('tape/book_at?asset=2&t=400&demo=1', {error: 'busy'}, 503);
  await second;
  staleMarkets.send({error: 'raw error'}, 502);
  staleSuccess.send({...depth, t: 300});
  await Promise.all([first, staleCatalog]);
  assert.equal(h.read('tapeMessage'), 'The tape is busy. Try again.');
  assert.equal(h.read('quote'), 'Order book unavailable');
  depthCleared(h);

  // The lookup can start either side of the poll and finish before or after its catalogue.
  for (const ordering of ['started before', 'started after', 'finished before']) {
    h.el('time').value = '400';
    let manual;
    let reply;
    if (ordering === 'started before') {
      manual = h.submit('lookup');
      reply = h.take('tape/book_at?asset=2&t=400&demo=1');
    }
    const catalogue = h.page.tape();
    await h.reply('tape/health?demo=1', health);
    const marketReply = h.take('tape/markets?demo=1');
    if (ordering !== 'started before') {
      manual = h.submit('lookup');
      reply = h.take('tape/book_at?asset=2&t=400&demo=1');
    }
    if (ordering === 'finished before') {
      reply.send(depth);
      await manual;
    }
    marketReply.send(markets);
    await tick();
    assert.equal(h.pending.length, 0, 'A catalogue refresh must not replace an interactive lookup');
    if (ordering !== 'finished before') reply.send(depth);
    await Promise.all([manual, catalogue]);
    assert.equal(h.read('quote'), 'Order book');
  }

  // If the selected outcome disappears, refresh immediately disowns its book.
  const removed = h.page.tape();
  await h.reply('tape/health?demo=1', {assets: 1});
  await h.reply('tape/markets?demo=1', {assets: {1: markets.assets[1]}});
  assert.equal(h.el('assets').value, '1');
  depthCleared(h);
  await h.reply('tape/book_at?asset=1&t=400&demo=1', depth);
  await removed;
  assert.equal(h.read('health'), 'Demo tape · 1 outcome');
  assert.equal(h.pending.length, 0);
}

function testRepeatedStatus() {
  const h = boot();
  const status = h.el('tapeMessage');
  let writes = 0, content = '';
  Object.defineProperty(status, 'textContent', {
    get: () => content, set(value) { writes++; content = String(value); }
  });
  for (const value of ['Busy', 'Busy', 'Late']) h.page.failTape(value);
  assert.equal(writes, 2, 'An unchanged status must not be announced again');
}

async function testDepthAndReplay() {
  const h = boot();
  await h.reply('mode?', {});
  await loadDemo(h);
  assert.equal(h.read('spread'), '0.20');
  assert.equal(h.el('asks').children[0].children[1].children[0].style['--size'], '60%');
  assert.equal(h.el('depth').hidden, false);
  assert.equal(h.el('buyCurve').getAttribute('d'), 'M196 110 V4 h-196 V110');
  const first = h.el('early').onclick();
  const old = h.take('tape/book_at?asset=1&t=200&demo=1');
  assert.equal(h.el('depth').hidden, true);
  const middle = h.el('middle').onclick();
  await h.reply('tape/book_at?asset=1&t=1600&demo=1', {...depth, state: 'dirty'});
  await middle;
  old.send(depth);
  await first;
  assert.equal(h.el('depth').hidden, true);
  assert.equal(h.el('middle').getAttribute('aria-pressed'), 'true');
  const late = h.el('late').onclick();
  await h.reply('tape/book_at?asset=1&t=6000&demo=1', {...depth, bids: [[0.4, 5], [0.3, 10]]});
  await late;
  assert.match(h.read('depthSummary'), /15.00 bid \/ 3.00 ask/);
  assert.equal(h.el('depth').hidden, false);
  const latest = h.el('latest').onclick();
  assert.equal(h.el('time').value, '');
  await h.reply('tape/book?asset=1&demo=1', {...depth, asks: []});
  await latest;
  assert.equal(h.el('depth').hidden, true);
  assert.equal(h.el('bids').children.length, 1);
  h.page.showBook({...depth, asks: [[0.6, 'invalid']]});
  assert.equal(h.el('depth').hidden, true);
  h.page.showBook({...depth, asks: [[0.3, 5]]});
  assert.equal(h.el('depth').hidden, true);
  const real = h.submit('search');
  await h.reply('wallet?', {});
  await h.reply('mode?', {tape: true});
  await h.reply('tape/health?', health);
  await h.reply('tape/markets?', markets);
  await h.reply('tape/book?asset=1', depth);
  await real;
  for (const id of ['early', 'middle', 'late']) assert.equal(h.el(id).hidden, true);
  assert.equal(h.el('latest').hidden, false);
}

async function testLedger() {
  const h = boot();
  await h.reply('mode?', {});
  const row = title => ({timestamp: 1700000000, side: 'BUY', title, outcome: 'Yes', size: 1, price: 0.5, usdc_size: 0.5});
  const rows = (length, title) => Array.from({length}, () => row(title));
  const data = id => ({
    audit: {}, activity_count: 450, activity: rows(200, 'First page'),
    ledger: {id, actions: ['BUY', 'REDEEM'], complete: true}
  });
  h.page.showWallet(data('a1'));
  assert.deepEqual(h.el('action').options.map(option => [option.value, option.textContent]),
    [['', 'All actions'], ['BUY', 'BUY'], ['REDEEM', 'REDEEM']]);
  assert.equal(h.el('newer').disabled, true);
  assert.equal(h.el('older').disabled, false);
  assert.match(h.read('ledger'), /First page/);
  assert.equal(h.pending.length, 0, 'The first page needs no request');

  const older = h.el('older').onclick();
  await h.reply('ledger?id=a1&offset=200&action=&q=', {rows: rows(200, 'Second page'), offset: 200, matched: 450, total: 450});
  await older;
  assert.equal(h.read('matches'), 'Rows 201 to 400 of 450 saved. Newest first.');
  assert.match(h.read('ledger'), /Second page/);
  assert.equal(h.el('newer').disabled, false);
  h.el('older').focus = h.el('newer').focus = function () { h.page.document.activeElement = this; };
  h.page.document.activeElement = h.el('older');
  const last = h.el('older').onclick();
  await h.reply('ledger?id=a1&offset=400&action=&q=', {rows: rows(50, 'Last page'), offset: 400, matched: 450, total: 450});
  await last;
  assert.equal(h.el('older').disabled, true);
  assert.equal(h.page.document.activeElement, h.el('newer'), 'The last page dropped keyboard focus');

  // A search starts again at the newest match and carries the chosen action.
  h.el('action').value = 'BUY';
  h.el('term').value = ' rain ';
  const found = h.submit('find');
  const slow = h.take('ledger?id=a1&offset=0&action=BUY&q=rain');
  h.el('action').value = '';
  const wider = h.el('action').onchange();
  await h.reply('ledger?id=a1&offset=0&action=&q=rain', {rows: rows(3, 'Rain'), offset: 0, matched: 3, total: 450});
  await wider;
  slow.send({rows: rows(1, 'Late reply'), offset: 0, matched: 1, total: 450});
  await found;
  assert.equal(h.read('matches'), '3 matching, 450 saved. Newest first.');
  assert.doesNotMatch(h.read('ledger'), /Late reply/);
  assert.equal(h.el('pager').hidden, true);

  // Paging keeps the old offset, so it waits for the new filter.
  h.page.showWallet(data('a1'));
  h.el('term').value = 'rain';
  const pendingFind = h.submit('find');
  h.el('older').onclick();
  assert.equal(h.pending.length, 1, 'Paging ran ahead of a new filter');
  await h.reply('ledger?id=a1&offset=0&action=&q=rain', {rows: rows(3, 'Rain'), offset: 0, matched: 3, total: 450});
  await pendingFind;

  const none = h.submit('find');
  await h.reply('ledger?id=a1&offset=0&action=&q=rain', {rows: [], offset: 0, matched: 0, total: 450});
  await none;
  assert.equal(h.read('ledger'), 'No saved rows match.');

  h.el('term').focus = function () { h.page.document.activeElement = this; };
  h.page.document.activeElement = h.el('older');
  const gone = h.submit('find');
  await h.reply('ledger?id=a1&offset=0&action=&q=rain', {error: 'These rows are no longer loaded.', reason: 'ledger_gone'}, 410);
  await gone;
  assert.equal(h.read('matches'), 'These rows are no longer loaded.');
  assert.equal(h.read('ledger'), 'The rows could not be loaded.');
  assert.equal(h.page.document.activeElement, h.el('term'), 'A failed page dropped keyboard focus');

  // The export carries the applied filter, even if the search box has since changed.
  h.el('term').value = 'unapplied';
  const links = [];
  h.page.document.createElement = tag => {
    const made = element(tag);
    made.click = () => links.push(made);
    return made;
  };
  h.page.URL = {createObjectURL: file => 'blob:' + file, revokeObjectURL() {}};
  const saving = h.el('export').onclick();
  await h.reply('ledger.csv?id=a1&action=&q=rain', 'row,time');
  await saving;
  assert.equal(links[0]?.download, 'polywitness-ledger-a1.csv');
  assert.equal(links[0].href, 'blob:row,time');

  // A reply for the previous wallet must not replace the next one's rows.
  const stale = h.submit('find');
  const old = h.take('ledger?id=a1&offset=0&action=&q=unapplied');
  h.page.showWallet(data('b2'));
  old.send({rows: rows(1, 'Old wallet'), offset: 0, matched: 1, total: 1});
  await stale;
  assert.match(h.read('ledger'), /First page/);
  assert.equal(h.el('term').value, '');
  const next = h.el('older').onclick();
  await h.reply('ledger?id=b2&offset=200&action=&q=', {rows: rows(200, 'New wallet'), offset: 200, matched: 450, total: 450});
  await next;
  assert.match(h.read('ledger'), /New wallet/);
  assert.equal(h.pending.length, 0);

  const failed = h.el('export').onclick();
  h.el('export').onclick();
  assert.equal(h.pending.length, 1, 'A second export started');
  await h.reply('ledger.csv?id=b2&action=&q=', {error: 'Try again.'}, 503);
  await failed;
  assert.equal(h.read('matches'), 'The CSV was not saved. Try again.');

  // An unreadable history must not look like an empty one.
  h.page.showWallet({audit: {}, activity_count: 0, activity: [], ledger: {id: 'c3', actions: [], complete: false}});
  assert.match(h.read('ledger'), /No readable activity rows. The saved history is incomplete/);
  h.page.showWallet({audit: {}, activity_count: 1, activity: [{size: 0.000001}],
    ledger: {id: 'c3', actions: [], complete: false}});
  assert.equal(h.read('matches'), '1 saved. Newest first. The saved history is incomplete.');
  assert.match(h.read('ledger'), /0\.000001/);

  // A download for the previous wallet must not arrive beside the next one.
  const before = links.length;
  const late = h.el('export').onclick();
  const csv = h.take('ledger.csv?id=c3&action=&q=');
  h.submit('search');
  csv.send('row,time');
  await late;
  assert.equal(links.length, before, 'The previous wallet was downloaded');
}

async function testWorkspace() {
  const h = boot();
  const attr = (id, key) => h.el(id).getAttribute(key);
  assert.equal(attr('root', 'data-theme'), 'dark');
  h.el('light').onclick();
  assert.equal(attr('root', 'data-theme'), 'light');
  assert.equal(attr('light', 'aria-pressed'), 'true');
  await h.reply('mode?', {});
  await loadDemo(h);
  assert.equal(h.el('activityTab').disabled, true);
  h.page.showWallet({audit: {posture: {maker: {dollar_share: 0.6}}}, activity: []});
  assert.equal(h.read('share'), '60.0%');
  assert.equal(h.el('activityTab').disabled, false);
  h.el('activityTab').onclick();
  assert.equal(attr('board', 'data-panel'), 'activity');
  h.el('tapeTab').onclick();
  assert.equal(attr('board', 'data-panel'), 'tape');
  const slider = h.el('scrub');
  slider.value = '4000';
  slider.oninput();
  assert.equal(h.read('position'), '4000 ms');
  assert.equal(h.pending.length, 0);
  const done = slider.onchange();
  await h.reply('tape/book_at?asset=1&t=4000&demo=1', {state: 'stale_conn', t: 4000});
  await done;
  assert.equal(h.el('depth').hidden, true);
  h.el('dark').onclick();
  assert.equal(h.el('time').value, '4000');
  h.el('activityTab').onclick();
  h.page.showWallet({summary: {}});
  assert.equal(attr('board', 'data-panel'), 'wallet');
  assert.equal(h.el('activityPanel').hidden, true);
  assert.equal(h.el('fillPanel').hidden, true);
  assert.equal(h.pending.length, 0);

  const recording = boot();
  await recording.reply('mode?', {tape: true});
  const first = 1780000000123;
  await recording.reply('tape/health?', {source: 'recording', first_ms: first, last_ms: first + 6000});
  await recording.reply('tape/markets?', markets);
  await recording.reply('tape/book?asset=1', depth);
  const r = recording.el('scrub');
  assert.equal(r.min, String(first));
  assert.equal(r.max, String(first + 6000));
  r.value = String(first + 1);
  r.oninput();
  const refresh = recording.refresh();
  await recording.reply('tape/health?', {source: 'recording', first_ms: first, last_ms: first + 6000});
  await recording.reply('tape/markets?', markets);
  await recording.reply('tape/book?asset=1', depth);
  await refresh;
  assert.equal(r.value, String(first + 1), 'Polling interrupted a drag');
  const answer = r.onchange();
  await recording.reply('tape/book_at?asset=1&t=' + (first + 1), depth);
  await answer;
  async function press(key, expected) {
    let stopped = false;
    const moved = r.onkeydown({key, preventDefault() { stopped = true; }});
    await recording.reply('tape/book_at?asset=1&t=' + expected, depth);
    await moved;
    assert.equal(stopped, true);
    assert.equal(r.value, String(expected));
  }
  assert.equal(recording.read('position'), '2026-05-28 20:26:40.124 UTC');
  assert.equal(r.getAttribute('aria-valuetext'), '2026-05-28 20:26:40.124 UTC');
  await press('ArrowRight', first + 61);
  await press('ArrowLeft', first + 1);
  await press('ArrowDown', first);
  function limit(key, time) {
    let stopped = false;
    const book = recording.read('quote');
    assert.equal(r.onkeydown({key, preventDefault() { stopped = true; }}), undefined);
    assert.equal(stopped, true);
    assert.equal(recording.pending.length, 0);
    assert.equal(recording.el('time').value, time);
    assert.equal(recording.el('latest').getAttribute('aria-pressed'), String(time === ''));
    assert.equal(recording.read('quote'), book);
    assert.equal(recording.el('depth').hidden, false);
  }
  limit('ArrowLeft', String(first));
  limit('ArrowDown', String(first));
  const newest = recording.el('latest').onclick();
  await recording.reply('tape/book?asset=1', depth);
  await newest;
  limit('ArrowRight', '');
  limit('ArrowUp', '');
  assert.equal(r.onkeydown({key: 'Home'}), undefined);
  assert.equal(recording.pending.length, 0);
  assert.ok(html.indexOf('id="tapePanel"') < html.indexOf('class="wallet-panel"'), 'Tab order differs from the layout');
  recording.page.showRange({last_ms: first + 1});
  assert.equal(recording.el('timeline').hidden, true);
  recording.page.showRange({first_ms: first, last_ms: first});
  assert.equal(recording.el('timeline').hidden, true);
}

async function run() {
  testMarkup();
  testNumberLayout();
  testChartScale();
  testAmountText();
  testRepeatedStatus();
  await testWallet();
  await testWalletRetry();
  await testTapeStates();
  await testLookups();
  await testOrder();
  await testWorkspace();
  await testLedger();
  await testDepthAndReplay();
}

const timer = setTimeout(() => { throw Error('Unanswered synthetic request'); }, 5000);
run().then(() => { clearTimeout(timer); console.log('Dashboard behavior passed'); })
     .catch(error => { clearTimeout(timer); console.error(error); process.exitCode = 1; });
