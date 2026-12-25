// Exercise the shipped overview page offline, with controlled reply ordering.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(0, 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];
const css = html.split('<style>')[1].split('</style>')[0];
const tick = () => new Promise(resolve => setImmediate(resolve));
const typed = '0x' + '0'.repeat(36) + 'AbCd';
const other = '0x' + '0'.repeat(39) + 'c';
const sun = 'Made' + 'Up'.repeat(18), moon = 'Moon' + 'Up'.repeat(18);

function element(tagName) {
  let content = '';
  return {
    tagName, children: [], value: '', className: '', hidden: false, attributes: {},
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
    },
    focus() { this.focused = true; },
    getBoundingClientRect() { return {left: 100, width: 960}; },
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return this.attributes[name]; }
  };
}

function boot({blocked = false, phone = false, saved = {}} = {}) {
  const nodes = new Map();
  function el(id) {
    assert.ok(html.includes('id="' + id + '"') || id === 'root', 'The page has no element ' + id);
    if (!nodes.has(id)) {
      nodes.set(id, element('div'));
      const tag = html.match(new RegExp('<[^>]* id="' + id + '"[^>]*>'))?.[0] || '';
      for (const [, name, value] of tag.matchAll(/ ([\w-]+)="([^"]*)"/g)) nodes.get(id).setAttribute(name, value);
    }
    return nodes.get(id);
  }
  for (const id of ['board', 'sample', 'more', 'plot', 'controls', 'parts']) el(id).hidden = true;
  const pending = [];
  const kept = new Map(), stored = new Map(Object.entries(saved));
  function guarded(read) { if (blocked) throw Error('blocked'); return read(); }
  const page = {
    URLSearchParams,
    document: {documentElement: el('root'), getElementById: el, createElement: element},
    location: {assign(url) { page.address = url; }},
    matchMedia: query => ({matches: phone && query === '(max-width: 740px)'}),
    scrollTo(x, y) { page.scrolled = [x, y]; },
    localStorage: {
      getItem: name => guarded(() => stored.get(name) ?? null),
      setItem: (name, value) => guarded(() => { stored.set(name, value); }),
      removeItem: name => guarded(() => { stored.delete(name); })
    },
    sessionStorage: {setItem(k, v) { if (blocked) throw Error('blocked'); kept.set(k, v); }},
    fetch(url, {headers}) {
      return new Promise((resolve, reject) => pending.push({
        url, headers, reject, send(data, status = 200) {
          resolve({status, ok: status < 300, async json() {
            if (typeof data === 'string') throw new SyntaxError('not JSON');
            return data;
          }});
        }
      }));
    }
  };
  page.window = page;
  page.copied = [];
  page.navigator = {clipboard: {async writeText(value) { if (blocked) throw Error('blocked'); page.copied.push(value); }}};
  vm.runInNewContext(script, page, {timeout: 10000});
  // Every request must name its site.
  function take(url, site = 'polymarket') {
    const request = pending.shift();
    assert.equal(request?.url, '/api/' + url.replace('?', '?site=' + site + '&').replace(/&$/, ''), 'Unexpected overview request');
    return request;
  }
  return {
    el, page, take, pending, kept, stored, read: id => el(id).textContent,
    load(address) {
      el('address').value = address;
      return el('search').onsubmit({preventDefault() {}});
    },
    choose(name) {
      el('site').value = name;
      return el('site').onchange();
    },
    async reply(url, data, status, site) {
      const request = take(url, site);
      request.send(data, status);
      await tick();
      return request;
    }
  };
}

const stats = {
  pnl: 1234.56, realized: 1300, unrealized: -65.44, fees_paid: 65.5, fees_refunded: 14.5, maker_rebate: 3.25, taker_rebate: null, reward_income: 12,
  yield_income: 0.5, referral_income: null, trades: 4321, markets: 45, views: 1200, joined: '2024-05-06'
};
const period = {board: 7, volume: 100, pnl_rank: 1234, volume_rank: null};
const view = {
  address: typed.toLowerCase(),
  profile: {name: 'walker', bio: 'Weather only.', joined: '2024-05-05', tier: 'Gold', picture: null},
  stats, value: 88.5, periods: {day: period, week: {...period, board: -230238}, month: period, all: period},
  series: {points: [[86400, -5], [172800, 10], [345600, 15]], skipped: 0, changes: {
    day: {pnl: -0.000008, since: 172800}, week: {pnl: -12.5, since: 86400}, month: {pnl: 40, since: 86400}}}, errors: {}
};
const position = {token_id: '1', title: 'Rain by noon?', event_slug: 'rain-by-noon', outcome: 'Rain', size: 10, average: 0.4,
  price: 0.55, value: 5.5, pnl: 1.5, fees: 0.2};
const trade = {title: 'Rain by noon?', event_slug: 'rain-by-noon', outcome: 'Rain', side: 'BUY', price: 0.4, size: 5, timestamp: 1700000000};
const empty = {rows: [], excluded: 0, next: null};
const paid = {count: 3, total: 40, complete: true, excluded: 0};
const opened = {count: 5, complete: true, excluded: 0, fees: 1.25, implied: 1.5, redeemable: {count: 2, worthless: 1, value: 7}};
const parts = {open: opened, redeems: paid, rewards: {...paid, count: 1}, maker: paid, taker: {...paid, count: 0}};
async function answer(h, changed = {}) {
  for (const [part, found] of Object.entries({...parts, ...changed})) {
    await h.reply('overview/extras?part=' + part, ...(Array.isArray(found) ? found : [found]));
  }
}

const table = h => h.el('rows').children[0];
const heads = h => table(h).children[0].children[0].children.map(th => th.textContent);
const lines = h => table(h).children[1].children.map(tr => tr.children.map(td => td.textContent));
const facts = h => ['tier', 'joined', 'markets', 'count', 'views'].map(h.read);
const link = h => table(h).children[1].children[0].children.find(td => td.children[0]?.tagName === 'a')?.children[0];

async function loaded(data = view, rows = {...empty, rows: [position]}, options = {}) {
  const h = boot(options);
  await h.reply('mode?', {demo: false});
  const done = h.load(typed);
  await h.reply('overview?', data);
  await h.reply('overview/rows?kind=open', rows);
  await answer(h, options.parts);
  await done;
  return h;
}

function testMarkup() {
  assert.match(html, /<html lang="en" data-theme="dark">/, 'The page is dark by default');
  assert.match(html, /<div class="brand"><svg viewBox="0 0 200 200" aria-hidden="true">.*<\/svg>Polywitness<\/div>/);
  assert.match(html, /<header>[^]*<a href="\/">Audit and replay<\/a>[^]*<\/header>/);
  const ids = [...html.matchAll(/ id="([^"]+)"/g)].map(found => found[1]);
  assert.equal(new Set(ids).size, ids.length, 'Two elements share an id');
  assert.match(html, /<label for="address">/);
  assert.match(html, /id="status" role="status"/);
  assert.match(html, /id="rowsNote" role="status"/);
  assert.match(html, /id="rows" role="region"[^>]*tabindex="0"/);
  const order = [...html.matchAll(/<h([1-3])(?: class="\w+")?(?: id="(\w+)")?>([^<]*)/g)].map(found => found[1] + ' ' + (found[3] || found[2]));
  assert.deepEqual(order, ['1 emptyTitle', '1 name', '2 resultTitle', '2 PnL history', '2 Fees', '2 Rebates', '2 Redeems', '2 Rewards',
    '2 Balances', '2 Fees paid', '2 Account mode', '2 Wallet records', '2 Period comparison']);
  for (const [id, pressed] of [['open', true], ['closed', false], ['activity', false], ['trades', false]]) {
    assert.ok(html.includes('<button id="' + id + '" type="button" aria-pressed="' + pressed + '">'));
  }
  const h = boot();
  assert.deepEqual(['emptyTitle', 'resultTitle', 'portfolioTitle', 'paymentsTitle'].map(h.read), ['Wallet overview', 'All-time PnL', 'Portfolio value', 'Payments']);
  for (const word of ['PnL rank', 'Volume rank', 'Fees', 'Redeems', 'Rewards']) {
    assert.ok(html.includes('>' + word + '<'), 'The page lost ' + word);
  }
  assert.match(css, /header\s*\{[^}]*position:\s*sticky/);
  assert.match(css, /@media \(max-width: 1000px\) \{[^@]*\n  #board \{ display: flex; flex-direction: column; \}/, 'Cards need one column on a small screen');
  assert.match(css, /\.scroll\s*\{[^}]*overflow:\s*auto/, 'A wide table must scroll inside its card');
  assert.match(css, /:focus-visible\s*\{[^}]*outline:\s*3px solid var\(--focus\)/);
  assert.doesNotMatch(css, /overflow-x/, 'A page that is too wide must not hide it');
  assert.doesNotMatch(css, /transition|animation|smooth/, 'The page does not move by itself');
  for (const target of ['button', 'input', 'header a', 'td a']) {
    assert.match(css, new RegExp('\\n' + target + ' \\{[^}]*min-height: 44px'), target + ' is too small to press');
  }
  assert.doesNotMatch(html, /\u2014|innerHTML|insertAdjacent|@import|url\(|preset/);
  assert.doesNotMatch(html, /<(?:script|link|img)[^>]*(?:src|href)="(?!\/icon\.png)/, 'The page must not load anything else');
  assert.deepEqual(html.match(/https?:[^'"\s]*/g), ['https://polymarket.com/event/']);
}

function testContrast() {
  const tokens = block => Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[\da-f]{6})\b/gi)]
    .map(match => [match[1], match[2]]));
  const themes = [...css.matchAll(/:root(?:\[data-theme="light"\])?\s*\{([^}]+)\}/g)].map(match => tokens(match[1]));
  assert.equal(themes.length, 2);
  function luminance(hex) {
    const [r, g, b] = hex.slice(1).match(/../g).map(pair => parseInt(pair, 16) / 255)
      .map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  const words = ['text', 'muted', 'blue', 'green', 'red', 'gold'];
  const pairs = [...['bg', 'panel', 'raised'].flatMap(back => words.map(word => [word, back, 4.5])),
    ['on-button', 'button', 4.5], ...['on-chosen', 'green', 'red'].map(word => [word, 'chosen', 4.5]),
    ['focus', 'bg', 3], ['focus', 'panel', 3], ['muted', 'panel', 4.5]];
  themes.forEach((palette, i) => {
    for (const [front, back, least] of pairs) {
      assert.ok(palette[front] && palette[back], 'Missing colour ' + front + ' or ' + back);
      const a = luminance(palette[front]), b = luminance(palette[back]);
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      assert.ok(ratio >= least, [i ? 'light' : 'dark', front, back, ratio.toFixed(2)].join(' / '));
    }
  });
}

async function testOverview() {
  const h = boot();
  await h.reply('mode?', {demo: false});
  assert.equal(h.pending.length, 0, 'The page must not load a wallet by itself');
  assert.equal(h.el('board').hidden, true);
  const done = h.load('  ' + typed + ' ');
  assert.equal(h.read('status'), 'Reading public data…');
  assert.equal(h.read('emptyNote'), 'Loading this wallet…');
  assert.equal(h.el('empty').hidden, false);
  const request = await h.reply('overview?', view);
  assert.equal(request.headers['X-Wallet'], typed, 'The address belongs in the header');
  assert.equal(h.el('board').hidden, false);
  assert.equal(h.el('empty').hidden, true);
  assert.equal(h.pending.length, 1, 'Rows come before the extras');
  const rows = await h.reply('overview/rows?kind=open', {...empty, rows: [position]});
  assert.equal(rows.headers['X-Wallet'], typed);
  await answer(h);
  await done;
  assert.equal(h.read('status'), 'Official Polymarket data');
  assert.equal(h.read('name'), 'walker');
  assert.equal(h.read('avatar'), 'W');
  assert.equal(h.read('shown'), typed.toLowerCase());
  assert.deepEqual(facts(h), ['Tier Gold', 'Joined 2024-05-05', 'Markets traded 45', 'Trades 4,321', 'Views 1,200']);
  assert.deepEqual(['portfolio', 'pnl', 'pnlRank', 'volumeRank'].map(h.read), ['$88.50', '$1,235', '#1,234', 'Not available']);
  assert.equal(h.el('pnl').className, 'value pos');
  assert.equal(h.read('pnlNote'), 'Realized $1,300 · Open -$65.44. After fees, before rebates and rewards.');
  const cards = h.el('periods').children;
  const results = cards.map(card => card.children[0].children);
  assert.deepEqual(results.map(found => found[0].textContent), ['Day', 'Week', 'Month', 'All time']);
  assert.deepEqual(results.map(found => found[1].textContent), ['$0.00', '-$12.50', '$40.00', '$1,235'],
    'A loss that rounds to zero has no sign');
  assert.deepEqual(results.map(found => found[1].className.trim()), ['value', 'value neg', 'value pos', 'value pos']);
  assert.deepEqual(results.map(found => found[2].textContent),
    ['Since 1970-01-03', 'Since 1970-01-02', 'Since 1970-01-02', 'Realized and open']);
  assert.equal(h.read('periodsNote'), 'Wallet PnL and Polymarket leaderboard');
  assert.deepEqual(cards[1].children[1].children.map(found => found.textContent),
    ['Board PnL -$230,238', 'Volume $100.00', 'PnL rank #1,234', 'Volume rank Not available']);
  assert.equal(h.read('fees'), '$65.50');
  assert.equal(h.read('feesNote'), 'Paid, after refunds of $14.50.All time, reported by Polymarket.');
  assert.equal(h.read('rewards'), '$12.00');
  assert.equal(h.read('rewardsNote'), 'Yield $0.50 · Referrals Not availableAll time, reported by Polymarket.');
  assert.equal(h.read('redeems'), '$40.00');
}

async function testChart() {
  let h = await loaded();
  assert.equal(h.el('plot').hidden, false);
  assert.equal(h.el('line').getAttribute('points'), '0,214 160,58 480,6', 'Points follow their dates');
  assert.deepEqual(['high', 'middle', 'low'].map(h.read), ['$15.00', '$5.00', '-$5.00']);
  assert.equal(h.read('chartNote'), 'Realized and open positions. After fees, before rebates and rewards. 1970-01-02 to 1970-01-05, ' +
    'latest $15.00, range -$5.00 to $15.00.');
  h = await loaded({...view, series: {points: [[86400, 3]], skipped: 2}});
  assert.equal(h.el('line').getAttribute('points'), '0,110 480,110');
  assert.match(h.read('chartNote'), /range \$3\.00 to \$3\.00\. 2 unreadable points left out\.$/);
  assert.deepEqual(['high', 'middle', 'low'].map(h.read), ['', '$3.00', ''], 'A level line has one value');
  h = await loaded({...view, series: {points: [[86400, 123456.2], [172800, 123456.9]], skipped: 0}});
  assert.deepEqual(['high', 'middle', 'low'].map(h.read), ['$123,456.90', '$123,456.55', '$123,456.20']);
  h = await loaded({...view, series: {...view.series, skipped: 1, changes: {...view.series.changes, day: {pnl: null, since: 172800}}}});
  const unknown = h.el('periods').children[0].children[0].children[1];
  assert.equal(unknown.textContent, 'Not available', 'an unknown result is not zero');
  assert.equal(unknown.className.trim(), 'value');
  h = await loaded({...view, series: {points: [], skipped: 7}});
  assert.equal(h.read('chartNote'), 'The profit history could not be read.');
  h = await loaded({...view, series: {points: [], skipped: 0}});
  assert.equal(h.el('plot').hidden, true);
  assert.equal(h.el('controls').hidden, true);
  assert.equal(h.read('chartNote'), 'No profit history is available.');
  assert.ok(h.el('periods').children.every(card => card.children[0].disabled), 'There is no history to choose from');
}

async function testViews() {
  const names = ['see-overview', 'see-chart', 'see-records', 'see-payments'];
  const h = await loaded(view, empty, {phone: true});
  const seen = () => pressed(h, names).join() + ' ' + h.el('board').getAttribute('data-view');
  assert.match(html, /<nav id="parts" aria-label="[^"]+" hidden>/);
  assert.equal(h.el('parts').hidden, false);
  assert.equal(seen(), 'see-overview overview');
  for (const name of ['chart', 'records', 'payments', 'overview']) {
    h.page.scrolled = null;
    h.el('see-' + name).onclick();
    assert.equal(seen(), 'see-' + name + ' ' + name);
    assert.equal(h.page.scrolled?.join(), '0,0', 'Another part starts at its top');
    assert.ok(css.includes('#board[data-view="' + name + '"] > :not([data-in~="' + name + '"])'));
  }
  const parts = [...html.matchAll(/<section class="card" id="(\w+)Card" data-in="([^"]+)"/g)].map(found => found[1] + ': ' + found[2]);
  assert.deepEqual(parts, ['profile: overview', 'chart: overview chart', 'records: records', 'periods: chart']);
  assert.match(html, /<section id="paymentsCard" data-in="overview payments"/);
  // A period chosen on a phone leads to its chart, with the focus on it.
  h.el('periods').children[1].children[0].onclick();
  assert.equal(seen(), 'see-chart chart');
  assert.deepEqual(pressed(h, ranges), ['range-week']);
  assert.equal(h.el('chart').focused, true);
  h.load(typed);
  assert.equal(h.el('parts').hidden, true, 'There is nothing to choose without a wallet');
  await h.reply('overview?', view);
  assert.equal(seen(), 'see-overview overview', 'A new wallet starts with who it is');
  const wide = await loaded();
  wide.el('periods').children[0].children[0].onclick();
  assert.equal(wide.el('board').getAttribute('data-view'), 'overview');
  assert.equal(wide.el('chart').focused, undefined, 'The focus stays where both cards are in view');

  assert.match(html, /viewport-fit=cover/, 'Without it a phone reports no safe area');
  assert.match(css, /html \{ --bar: calc\(70px \+ env\(safe-area-inset-bottom\)\); scroll-padding-bottom: calc\(var\(--bar\) \+ 12px\); \}/);
  assert.match(css, /body \{ padding-bottom: var\(--bar\); \}/, 'The bar must not cover the end of the page');
  assert.match(css, /#parts \{[^}]*height: var\(--bar\);[^}]*calc\(6px \+ env\(safe-area-inset-bottom\)\)/);
}

const d = (h, id) => h.el(id).getAttribute('d');
const pressed = (h, ids) => ids.filter(id => h.el(id).getAttribute('aria-pressed') === 'true');
const styles = ['as-line', 'as-steps', 'as-bars'];
const ranges = ['range-day', 'range-week', 'range-month', 'range-all'];

async function testStyles() {
  let h = await loaded();
  assert.deepEqual(pressed(h, styles), ['as-line']);
  assert.equal(h.el('area').getAttribute('points'), '0,214 0,214 160,58 480,6 480,214');
  assert.equal(d(h, 'gains') + d(h, 'losses') + d(h, 'zeros'), '');
  h.el('as-steps').onclick();
  assert.deepEqual(pressed(h, styles), ['as-steps']);
  assert.equal(h.el('line').getAttribute('points'), '0,214 160,214 160,58 480,58 480,6', 'A step holds the older value until the next point');
  assert.equal(h.el('area').getAttribute('points'), '');
  h.el('as-bars').onclick();
  assert.equal(h.el('line').getAttribute('points') + h.el('area').getAttribute('points'), '');
  assert.equal(d(h, 'gains'), 'M160 162V58M480 162V6', 'Bars stand at the same dates and start at zero');
  assert.equal(d(h, 'losses'), 'M0 162V214');
  assert.equal(h.el('gains').getAttribute('stroke-width'), '12');
  h.el('as-line').onclick();
  assert.equal(h.el('line').getAttribute('points'), '0,214 160,58 480,6');
  assert.equal(d(h, 'gains') + d(h, 'losses'), '');

  // Bars far from zero must show the distance. A tiny loss is a zero, with a mark of its own.
  h = await loaded({...view, series: {points: [[86400, 100], [172800, -0.001], [172801, 104]], skipped: 0}});
  h.el('as-bars').onclick();
  assert.deepEqual(['high', 'middle', 'low'].map(h.read), ['$104.00', '$52.00', '$0.00']);
  assert.match(d(h, 'gains'), /^M0 (213\.9\d+)V13\.99\d+M480 \1V6$/);
  assert.match(d(h, 'zeros'), /^M479\.\d+ 212\.9\d+V214\.9\d+$/);
  assert.equal(d(h, 'losses'), '');
  assert.equal(h.el('gains').getAttribute('stroke-width'), '1', 'Close bars get thin');
  h = await loaded({...view, series: {points: [[86400, 3]], skipped: 0}});
  h.el('as-bars').onclick();
  assert.equal(d(h, 'gains'), 'M240 214V6', 'One point is one bar');
  assert.equal(h.read('to'), '');
}

async function testRanges() {
  const h = await loaded({...view, series: {...view.series, skipped: 1}});
  const buttons = h.el('periods').children.map(card => card.children[0]);
  const chosen = () => buttons.map(button => button.getAttribute('aria-pressed')).indexOf('true');
  assert.deepEqual(pressed(h, ranges), ['range-all']);
  assert.equal(chosen(), 3);
  h.el('range-day').onclick();
  assert.deepEqual(pressed(h, ranges), ['range-day']);
  assert.equal(chosen(), 0);
  assert.equal(h.el('line').getAttribute('points'), '0,214 480,6', 'A period starts at the point its result is counted from');
  assert.deepEqual(['from', 'to'].map(h.read), ['1970-01-03', '1970-01-05']);
  assert.match(h.read('chartNote'), /1970-01-03 to 1970-01-05, latest \$15\.00, range \$10\.00 to \$15\.00\. 1 unreadable points left out of the whole history\.$/);
  buttons[1].onclick();
  assert.deepEqual(pressed(h, ranges), ['range-week']);
  assert.equal(h.el('chart').getAttribute('aria-valuemax'), '2');
  h.load(other);
  await h.reply('overview?', {...view, address: other, series: {...view.series, changes: {day: {pnl: null, since: 999999}}}});
  assert.deepEqual(pressed(h, ranges), ['range-all'], 'A new wallet starts with its whole history');
  for (const name of ['range-day', 'range-month']) {
    h.el(name).onclick();
    assert.equal(h.el('plot').hidden, true);
    assert.equal(h.el('controls').hidden, false, 'Another period must stay within reach');
    assert.equal(h.read('read') + h.read('chartNote'), 'No readable profit history for this period.');
    h.el('as-steps').onclick();
  }
  h.el('range-all').onclick();
  assert.equal(h.el('plot').hidden, false);
}

async function testReading() {
  const h = await loaded();
  assert.match(html, /<svg id="chart"[^>]*role="slider" tabindex="0" aria-label="[^"]+" aria-describedby="chartNote" aria-valuemin="0">/);
  const chart = h.el('chart');
  const reading = () => {
    assert.equal(chart.getAttribute('aria-valuetext'), h.read('read'), 'The reading must be announced');
    return chart.getAttribute('aria-valuenow') + ' ' + h.read('read');
  };
  function key(name, held = {}) {
    let kept = true;
    chart.onkeydown({key: name, preventDefault() { kept = false; }, ...held});
    return kept;
  }
  assert.equal(reading(), '2 1970-01-05 00:00 · $15.00', 'The chart starts at the latest point');
  assert.equal(d(h, 'mark'), 'M480 0V220');
  assert.equal(key('ArrowRight'), false);
  assert.equal(reading(), '2 1970-01-05 00:00 · $15.00', 'The last point is the end');
  key('ArrowLeft');
  assert.equal(reading(), '1 1970-01-03 00:00 · $10.00');
  assert.equal(d(h, 'dot'), 'M160 58h.01');
  h.el('as-bars').onclick();
  assert.equal(reading(), '1 1970-01-03 00:00 · $10.00', 'Another style keeps the point');
  key('Home');
  assert.equal(reading(), '0 1970-01-02 00:00 · -$5.00');
  key('End');
  assert.match(reading(), /^2 /);
  key('PageDown');
  assert.match(reading(), /^0 /);
  assert.equal(key('ArrowRight', {altKey: true}), true, 'The browser keeps its own keys');
  assert.equal(key('Tab'), true);
  assert.match(reading(), /^0 /);
  // 380 on the screen is 140 in the drawing: nearest in time to the second point.
  chart.onpointerdown({clientX: 380});
  assert.match(reading(), /^1 /);
  chart.onpointermove({clientX: 1060, pointerType: 'touch', buttons: 0});
  assert.match(reading(), /^1 /);
  chart.onpointermove({clientX: 1060, pointerType: 'mouse', buttons: 0});
  assert.match(reading(), /^2 /);
}

async function testMissing() {
  const none = Object.fromEntries(Object.keys(stats).map(name => [name, null]));
  const nothing = {board: null, volume: null, pnl_rank: null, volume_rank: null};
  const h = await loaded({
    ...view, profile: {name: null, bio: null, joined: null, tier: null, picture: null}, stats: none, value: null,
    periods: {day: nothing, week: nothing, month: nothing, all: nothing}, series: {points: [], skipped: 0}
  }, {...empty, rows: [{token_id: null, title: null, event_slug: null, outcome: null, size: null, average: null, price: null, value: null, pnl: null, fees: null}]});
  for (const id of ['portfolio', 'pnl', 'pnlRank', 'volumeRank', 'fees', 'rewards']) assert.equal(h.read(id), 'Not available', id);
  assert.equal(h.read('name'), '0x0000…abcd');
  for (const card of h.el('periods').children) {
    assert.equal(card.children[0].children[1].textContent, 'Not available');
    assert.ok(card.children[1].children.every(found => found.textContent.endsWith(' Not available')));
  }
  assert.deepEqual(facts(h), ['Tier', 'Joined', 'Markets traded', 'Trades', 'Views'].map(word => word + ' Not available'));
  assert.deepEqual(lines(h)[0], ['Unnamed market', ...Array(7).fill('Not available')]);
  for (const value of [undefined, NaN, Infinity, '5', true]) {
    assert.equal((await loaded({...view, value})).read('portfolio'), 'Not available', String(value));
  }
}

async function testParts() {
  const failed = 'Polymarket did not return this part.';
  const errors = Object.fromEntries(['profile', 'stats', 'value', 'day', 'all', 'series'].map(name => [name, failed]));
  const h = await loaded({...view, profile: null, stats: null, value: null, series: null,
    periods: {...view.periods, day: null, all: null}, errors});
  assert.equal(h.read('status'), 'Official Polymarket data. Some parts did not load.');
  assert.equal(h.read('bio'), 'Profile: ' + failed);
  for (const id of ['portfolioNote', 'pnlNote', 'pnlRankNote', 'volumeRankNote', 'chartNote', 'feesNote', 'rebatesNote', 'rewardsNote']) {
    assert.equal(h.read(id), failed, id);
  }
  const cards = h.el('periods').children;
  assert.deepEqual(cards.map(card => card.children[0].children[2].textContent), Array(4).fill(failed));
  assert.equal(cards[0].children[1].textContent, failed);
  assert.match(cards[1].children[1].textContent, /^Board PnL -\$230,238/);

  const down = boot();
  await down.reply('mode?', {demo: false});
  const done = down.load(typed);
  await down.reply('overview?', {error: 'Polymarket returned no part of this wallet. Try again.'}, 502);
  await done;
  assert.equal(down.read('status'), 'Polymarket returned no part of this wallet. Try again.');
  assert.equal(down.read('emptyNote'), 'No wallet is loaded.', 'A failed load must not look unfinished');
  assert.equal(down.el('board').hidden, true);
  assert.equal(down.pending.length, 0);
}

async function testRows() {
  const h = await loaded();
  assert.deepEqual(heads(h), ['Market', 'Outcome', 'Size', 'Avg', 'Now', 'Value', 'uPnL', 'Fees']);
  assert.ok(table(h).children[0].children[0].children.every(th => th.getAttribute('scope') === 'col'));
  assert.deepEqual(lines(h), [['Rain by noon?', 'Rain', '10.00', '0.400', '0.550', '$5.50', '$1.50', '$0.20']]);
  assert.equal(h.read('rowsNote'), '1 row.');

  let done = h.el('closed').onclick();
  assert.equal(h.el('closed').getAttribute('aria-pressed'), 'true');
  assert.equal(h.el('open').getAttribute('aria-pressed'), 'false');
  await h.reply('overview/rows?kind=closed', {...empty, excluded: 2,
    rows: [{token_id: '2', title: 'Snow?', outcome: 'Yes', bought: 1600, average: 0.4, pnl: -3}]});
  await done;
  assert.deepEqual(heads(h), ['Market', 'Outcome', 'Bought', 'Avg', 'Realized']);
  assert.deepEqual(lines(h), [['Snow?', 'Yes', '$1,600', '0.400', '-$3.00']]);
  assert.equal(h.read('rowsNote'), '1 row. 2 for another wallet left out.');

  done = h.el('activity').onclick();
  await h.reply('overview/rows?kind=activity', {...empty, rows: [
    {...trade, type: 'TRADE', cash: 2}, {title: 'Snow?', type: 'REDEEM', side: null, cash: 7, size: 7, timestamp: null}]});
  await done;
  assert.deepEqual(heads(h), ['When', 'Type', 'Side', 'Market', 'USDC', 'Size']);
  assert.deepEqual(lines(h), [['2023-11-14 22:13:20', 'TRADE', 'BUY', 'Rain by noon?', '$2.00', '5.00'],
    ['Not available', 'REDEEM', '', 'Snow?', '$7.00', '7.00']]);

  done = h.el('trades').onclick();
  await h.reply('overview/rows?kind=trades', empty);
  await done;
  assert.equal(h.read('rows'), 'None');

  // An answer for the tab that was left must not replace the chosen one.
  done = h.el('refresh').onclick();
  await h.reply('overview?', view);
  await answer(h);
  await done;
  h.el('open').onclick();
  const late = h.take('overview/rows?kind=open');
  done = h.el('trades').onclick();
  await h.reply('overview/rows?kind=trades', {...empty, rows: [trade]});
  late.send({...empty, rows: [position]});
  await done;
  await tick();
  assert.deepEqual(heads(h), ['When', 'Side', 'Market', 'Outcome', 'Px', 'Size']);
  assert.equal(lines(h).length, 1);
  h.el('open').onclick();
  await tick();
  assert.equal(h.pending.length, 0, 'The late answer was kept for its own tab');
  assert.deepEqual([heads(h)[1], lines(h).length], ['Outcome', 1]);
}

const readAt = /\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.$/;
async function testKeptRows() {
  const site = 'hyperliquid', ask = 'overview/rows?kind=fills';
  const fills = (rows, next = null) => ({rows, next, capped: false});
  let h = await onSite(site, hyper);
  const first = h.el('fills').onclick();
  await h.reply(ask, fills([fillRow], 'f.50'), 200, site);
  await first;
  let done = h.el('more').onclick();
  await h.reply(ask + '&cursor=f.50', fills([{...fillRow, coin: 'ETH'}], 'f.100'), 200, site);
  await done;
  assert.equal(h.read('rowsNote'), '2 rows so far.');
  const before = JSON.stringify(lines(h)), spent = h.read('spent');
  h.el('positions').onclick();
  await tick();
  assert.deepEqual([h.pending.length, lines(h).length], [0, 2]);
  h.el('fills').onclick();
  await tick();
  assert.equal(h.pending.length, 0, 'Rows that were read are not asked for again');
  assert.equal(JSON.stringify(lines(h)), before);
  assert.equal(h.read('spent'), spent, 'Kept fills must not count twice');
  assert.match(h.read('rowsNote'), /^2 rows so far\. First read /);
  assert.match(h.read('rowsNote'), readAt, 'Kept rows say when they were read');
  assert.equal(h.el('more').hidden, false);
  done = h.el('more').onclick();
  await h.reply(ask + '&cursor=f.100', fills([fillRow]), 200, site);
  await done;
  assert.equal(lines(h).length, 3, 'The list goes on where it stopped');
  h.el('positions').onclick();
  await tick();
  h.el('fills').onclick();
  await tick();
  assert.deepEqual([lines(h).length, h.el('more').hidden, h.pending.length], [3, true, 0]);

  // Each exchange has its own rows.
  const pick = name => { h.el('exchange').value = name; return h.el('exchange').onchange(); };
  done = h.el('orders').onclick();
  await h.reply('overview/rows?kind=orders', {rows: [orderRow], next: null, exchange: 'default'}, 200, site);
  await done;
  done = pick('xyz');
  await h.reply('overview/rows?kind=orders&exchange=xyz', {rows: [], next: null, exchange: 'xyz'}, 200, site);
  await done;
  pick('default');
  await tick();
  assert.deepEqual([h.pending.length, lines(h).length], [0, 1]);
  assert.match(h.read('rowsNote'), /^1 row\. Default exchange only\. Other exchanges are not read\. Read /);
  pick('xyz');
  await tick();
  assert.match(h.read('rowsNote'), /^0 rows\. Exchange xyz only\. Read /);
  pick('default');
  await tick();
  // A refresh reads again, but leaves the open list. A failed one changes nothing.
  done = h.el('refresh').onclick();
  await h.reply('overview?', {error: 'x'}, 502, site);
  await done;
  h.el('fills').onclick();
  await tick();
  assert.equal(h.pending.length, 0);
  done = h.el('refresh').onclick();
  await h.reply('overview?', hyper, 200, site);
  await h.reply('overview/rows?kind=positions', names, 200, site);
  await done;
  assert.equal(lines(h).length, 3, 'The open list stays');
  done = h.el('fills').onclick();
  assert.equal(h.pending.length, 1, 'After a refresh a tab reads again');
  await h.reply(ask, fills([fillRow]), 200, site);
  await done;
  assert.equal(h.read('rowsNote'), '1 row.');

  // A tab that is opened again while it loads waits for the same answer.
  done = h.el('refresh').onclick();
  await h.reply('overview?', hyper, 200, site);
  await h.reply('overview/rows?kind=positions', names, 200, site);
  await done;
  h.el('fills').onclick();
  const slow = h.take(ask, site);
  h.el('positions').onclick();
  await tick();
  h.el('fills').onclick();
  assert.deepEqual([h.pending.length, h.read('rowsNote')], [0, 'Loading…']);
  slow.send(fills([fillRow]));
  await tick();
  assert.equal(h.read('rowsNote'), '1 row.');

  // A failure and a refused page are never kept.
  done = h.el('refresh').onclick();
  await h.reply('overview?', hyper, 200, site);
  await h.reply('overview/rows?kind=positions', names, 200, site);
  await done;
  for (const [data, status] of [[{error: 'x'}, 502], [{rows: [null], next: null}, 200], [fills([fillRow], 'old'), 200]]) {
    done = h.el('fills').onclick();
    await h.reply(ask, data, status, site);
    await done;
  }
  done = h.el('more').onclick();
  await h.reply(ask + '&cursor=old', {error: 'Load the wallet again.', reason: 'cursor_refused'}, 409, site);
  await done;
  h.el('fills').onclick();
  const unreadable = h.take(ask, site);
  h.el('positions').onclick();
  await tick();
  unreadable.send({rows: [null], next: null});
  await tick();
  h.el('fills').onclick();
  assert.equal(h.pending.length, 1, 'Rows that cannot be shown are read again');

  // Nothing is kept for another load, wallet or site.
  for (const change of [h => h.load(typed), h => h.load(other), h => { h.choose('polymarket'); h.choose(site); return h.load(typed); }]) {
    h = await onSite(site, hyper);
    done = h.el('fills').onclick();
    await h.reply(ask, fills([fillRow]), 200, site);
    await done;
    change(h);
    await h.reply('overview?', hyper, 200, site);
    if (h.el('fills').getAttribute('aria-pressed') !== 'true') {
      await h.reply('overview/rows?kind=positions', names, 200, site);
      h.el('fills').onclick();
    }
    assert.equal(h.pending.length, 1, 'Another load must read its own rows');
    assert.equal(h.read('rows'), '');
  }
  // Trades that took long to read stay too.
  h = await onSite('pumpfun', pump);
  h.el('swaps').onclick();
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=trades', {rows: [], read: 2, unread: 1, failed: 0, next: 'c'}, 200, 'pumpfun');
  await done;
  h.el('coins').onclick();
  await tick();
  h.el('swaps').onclick();
  await tick();
  assert.match(h.read('rowsNote'), /^0 rows so far\. 2 transactions read, 1 unread, 0 failed\./);
  assert.deepEqual([h.read('more'), h.el('more').hidden, h.pending.length], ['Read more', false, 0]);
}

async function testLinks() {
  let h = await loaded();
  const a = link(h);
  assert.equal(a?.href, 'https://polymarket.com/event/rain-by-noon');
  assert.equal(a.rel, 'noopener noreferrer');
  for (const slug of ['../login', 'Rain', 'rain?x=1', 'a/b', '', 'rain\n', null, ['rain']]) {
    h = await loaded(view, {...empty, rows: [{...position, event_slug: slug}]});
    assert.equal(link(h), undefined, 'No link for ' + JSON.stringify(slug));
    assert.equal(lines(h)[0][0], 'Rain by noon?');
  }
  // Without an event or a title, the row's own market and outcome still say what it is.
  h = await loaded(view, {...empty, rows: [{...position, event_slug: null, slug: 'rain-market', title: null}]});
  assert.equal(link(h)?.href, 'https://polymarket.com/event/rain-market');
  assert.equal(lines(h)[0][0], 'Rain');
  h = await loaded(view, {...empty, rows: [{...position, slug: '../login', event_slug: null}]});
  assert.equal(link(h), undefined);
}

async function testMore() {
  let h = await loaded(view, {...empty, rows: [position, {...position, token_id: '2'}], next: 'page+1='});
  assert.equal(h.el('more').hidden, false);
  assert.equal(h.read('rowsNote'), '2 rows so far.');
  let done = h.el('more').onclick();
  h.el('more').onclick();
  h.page.document.activeElement = h.el('more');
  await h.reply('overview/rows?kind=open&cursor=page%2B1%3D', {...empty, rows: [{...position, token_id: '2'}, {...position, token_id: '3'}]});
  await done;
  assert.equal(h.pending.length, 0, 'A second press must wait for the first page');
  assert.equal(lines(h).length, 3, 'A position already shown must not repeat');
  assert.equal(h.read('rowsNote'), '3 rows.');
  assert.equal(h.el('more').hidden, true);
  assert.equal(h.el('rows').focused, true, 'The focus must not disappear with the button');

  // Repeated trades are separate fills.
  done = h.el('trades').onclick();
  await h.reply('overview/rows?kind=trades', {...empty, rows: [trade, trade], next: 'b'});
  await done;
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=trades&cursor=b', {error: 'HTTP 500 upstream words'}, 502);
  await done;
  assert.equal(lines(h).length, 2);
  assert.equal(h.read('rowsNote'), 'These rows did not load. Choose Load more to try again.');
  assert.equal(h.el('more').hidden, false);
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=trades&cursor=b', {...empty, rows: [trade]});
  await done;
  assert.equal(lines(h).length, 3);

  h = await loaded(view, {...empty, rows: [position], next: 'old'});
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=open&cursor=old', {error: 'Load the wallet again.', reason: 'cursor_refused'}, 409);
  await done;
  assert.equal(h.read('rowsNote'), 'Load the wallet again.');
  assert.equal(h.el('more').hidden, true);
  assert.equal(lines(h).length, 1);
}

const cardLines = ['fees', 'feesNote', 'feesOpen', 'rebates', 'maker', 'taker', 'rebatesNote', 'redeems', 'redeemsNote', 'ready', 'rewards', 'rewardsCount', 'rewardsNote'];
const cards = h => Object.fromEntries(cardLines.map(id => [id, h.read(id)]));

async function testCards() {
  const where = id => html.indexOf('id="' + id + '"');
  const order = ['chartCard', 'paymentsCard', ...cardLines, 'refresh', 'recordsCard', 'periodsCard'].map(where);
  assert.deepEqual(order, [...order].sort((a, b) => a - b), 'The cards stand between the chart and the records');
  assert.match(css, /\n\.payments \{ display: grid; grid-template-columns: repeat\(4,/);
  assert.match(css, /max-width: 1200px\) \{\n  \.payments \{ grid-template-columns: repeat\(2,/);
  assert.match(css, /max-width: 740px\)[^@]*\n  \.payments \{ grid-template-columns: minmax\(0, 1fr\);/);
  let h = await loaded({...view, stats: {...stats, taker_rebate: 0.5}});
  const official = 'All time, reported by Polymarket.';
  assert.deepEqual(cards(h), {
    fees: '$65.50', feesNote: 'Paid, after refunds of $14.50.' + official,
    feesOpen: 'Open positions: $1.25 entry fees on 5 positions, implied $1.50 (total cost less entry cost).',
    rebates: '$3.75', maker: 'Maker $3.25 from 3 payments.', taker: 'Taker $0.50 from 0 payments.', rebatesNote: official,
    redeems: '$40.00', redeemsNote: '3 redeem events.', ready: '2 open positions ready to redeem, worth $7.00 (1 of them worth $0).',
    rewards: '$12.00', rewardsCount: '1 reward event.', rewardsNote: 'Yield $0.50 · Referrals Not available' + official
  });
  assert.match(h.read('extrasNote'), /^Redeems, counts and open positions read 2\d{3}-\d\d-\d\d \d\d:\d\d:\d\d\.$/);

  // A part of a list is never shown as the whole.
  const newest = {count: 500, total: 40, complete: false, excluded: 0};
  h = await loaded(view, empty, {parts: {redeems: {...newest, excluded: 1}, rewards: newest, maker: newest, taker: {...newest, excluded: 2},
    open: {...opened, count: 1000, complete: false, redeemable: {count: 900, worthless: 0, value: 7}}}});
  assert.equal(h.read('rebates'), 'Not available', 'One unknown rebate leaves the sum unknown');
  assert.equal(h.read('maker'), 'Maker $3.25. Counted: the newest 500 payments.');
  assert.equal(h.read('taker'), 'Taker Not available. Counted: the newest 500 payments. 2 for another wallet left out.');
  assert.equal(h.read('redeemsNote'), 'Sum of the newest 500 redeem events only. 1 for another wallet left out.');
  assert.equal(h.read('rewardsCount'), 'Counted: the newest 500 reward events.');
  const largest = ' Counted: the 1,000 largest open positions.';
  assert.equal(h.read('feesOpen'), 'Open positions: $1.25 entry fees on 1,000 positions, implied $1.50 (total cost less entry cost).' + largest);
  assert.equal(h.read('ready'), '900 open positions ready to redeem, worth $7.00.' + largest);

  const unknown = {count: null, worthless: null, value: null};
  h = await loaded(view, empty, {parts: {redeems: {...paid, total: null}, open: {...opened, fees: null, implied: null, redeemable: unknown}}});
  assert.equal(h.read('redeems'), 'Not available');
  assert.equal(h.read('feesOpen'), 'Open positions: Not available entry fees on 5 positions, implied Not available (total cost less entry cost).');
  assert.equal(h.read('ready'), 'Open positions ready to redeem: Not available.');
}

async function testExtras() {
  const h = boot();
  await h.reply('mode?', {demo: false});
  let done = h.load(typed);
  await h.reply('overview?', view);
  const loading = {feesOpen: 'Loading the open positions…', maker: 'Maker $3.25. Loading the payments…', redeems: '', redeemsNote: 'Loading…',
    ready: 'Loading the open positions…', rewardsCount: 'Loading the reward events…'};
  const shows = expected => { for (const [id, value] of Object.entries(expected)) assert.equal(h.read(id), value, id); };
  shows(loading);
  await h.reply('overview/rows?kind=open', {error: 'busy'}, 503);
  assert.equal(h.read('rowsNote'), 'These rows did not load. Choose the tab to try again.');
  // One failed or unreadable part leaves the others alone.
  assert.equal(h.pending.length, 1, 'The parts are asked for one after another');
  await answer(h, {open: [{error: 'HTTP 500 upstream words'}, 502], rewards: [null], maker: [{error: 'busy'}, 503]});
  await done;
  shows({feesOpen: 'The open positions did not load.', ready: 'The open positions did not load.', redeems: '$40.00', redeemsNote: '3 redeem events.',
    rewards: '$12.00', rewardsCount: 'The reward events did not load.', maker: 'Maker $3.25. The payments did not load.',
    taker: 'Taker Not available from 0 payments.', extrasNote: 'Some of this did not load. Choose Refresh to try again.'});

  const older = ['rebates', 'maker', 'redeems', 'fees'].map(h.read);
  done = h.el('refresh').onclick();
  h.el('range-week').onclick();
  h.el('refresh').onclick();
  assert.equal(h.pending.length, 1, 'A second press must wait for the first');
  assert.deepEqual(['rebates', 'maker', 'redeems', 'fees'].map(h.read), older, 'The older figures stay together until the new totals are here');
  const renewed = {...view, stats: {...stats, maker_rebate: 9, fees_paid: 70}};
  await h.reply('overview?', renewed);
  shows({...loading, maker: 'Maker $9.00. Loading the payments…', fees: '$70.00', extrasNote: 'Loading…'});
  await answer(h, {redeems: [{error: 'x'}, 502]});
  await done;
  assert.equal(h.pending.length, 0);
  shows({redeems: 'Not available', redeemsNote: 'The redeems did not load.', maker: 'Maker $9.00 from 3 payments.'});
  assert.equal(h.read('rowsNote'), 'These rows did not load. Choose the tab to try again.', 'The open list stays as it is');
  // Without new totals nothing changes.
  done = h.el('refresh').onclick();
  await h.reply('overview?', {error: 'x'}, 502);
  await done;
  assert.equal(h.pending.length, 0);
  shows({fees: '$70.00', maker: 'Maker $9.00 from 3 payments.', extrasNote: 'Nothing was refreshed. Choose Refresh to try again.'});
  h.el('range-week').onclick();
  done = h.el('refresh').onclick();
  await h.reply('overview?', view);
  assert.deepEqual(pressed(h, ranges), ['range-week'], 'Refresh keeps the chosen part of the history');
  await answer(h);
  await done;
  shows({redeems: '$40.00'});
  assert.match(h.read('extrasNote'), /^Redeems, counts/);
  done = h.el('refresh').onclick();
  await h.reply('overview?', view);
  await answer(h, {rewards: [null]});
  await done;
  shows({rewardsCount: 'The reward events did not load.', extrasNote: 'Some of this did not load. Choose Refresh to try again.'});

  // A refresh of the wallet before must not touch the next one.
  h.el('refresh').onclick();
  const late = h.take('overview?');
  h.load(other);
  late.send({...view, stats: {...stats, pnl: 77}});
  await tick();
  assert.equal(h.read('pnl'), '');
  assert.equal(h.pending.length, 1);
}

async function testRemember() {
  const key = 'polywitness.wallet', kept = (address, site = 'polymarket') => JSON.stringify({site, address});
  assert.match(html, /<label class="check"><input id="remember" type="checkbox" autocomplete="off">Remember this wallet<\/label>/);
  // Storage holds the ticked address and the one handed to the audit page, nothing else.
  assert.deepEqual(html.match(/localStorage.*?[,)]/g).sort(), ['localStorage.getItem(storageKey)', 'localStorage.removeItem(storageKey)', 'localStorage.setItem(storageKey,']);
  assert.deepEqual(html.match(/sessionStorage.*?[,)]/g), ["sessionStorage.setItem('inspect',"]);
  let h = await loaded();
  assert.equal(h.el('remember').checked, false, 'Nothing is kept unless it is asked for');
  assert.equal(h.stored.size, 0);
  const tick = on => { h.el('remember').checked = on; h.el('remember').onchange(); };
  tick(true);
  assert.deepEqual([...h.stored], [[key, kept(typed)]]);
  h.load(other);
  assert.equal(h.stored.get(key), kept(other), 'The last wallet is the one to keep');
  h.load('walker');
  assert.equal(h.stored.get(key), kept(other), 'Only an address is kept');
  tick(false);
  assert.equal(h.stored.size, 0, 'Unticked means forgotten at once');
  assert.equal(h.page.address, undefined);

  h = boot({saved: {[key]: kept(other)}});
  assert.equal(h.el('remember').checked, true);
  await h.reply('mode?', {demo: false});
  assert.equal(h.el('address').value, other);
  assert.equal(h.take('overview?').headers['X-Wallet'], other, 'The kept wallet loads by itself');
  // A wallet loaded in the meantime wins.
  h = boot({saved: {[key]: kept(other)}});
  const mode = h.take('mode?');
  h.load(typed);
  assert.equal(h.take('overview?').headers['X-Wallet'], typed);
  mode.send({demo: false});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.pending.length, 0);
  // So do an address typed in the meantime and a box unticked in the meantime.
  for (const act of [() => { h.el('address').value = typed; }, () => tick(false)]) {
    h = boot({saved: {[key]: kept(other)}});
    act();
    await h.reply('mode?', {demo: false});
    assert.equal(h.pending.length, 0, 'The kept wallet must not load any more');
  }
  for (const wrong of ['example', 'null', kept('example'), kept(other, 'pumpfun'), kept(sun), kept(other, 'elsewhere'), kept(other, 'toString')]) {
    h = boot({saved: {[key]: wrong}});
    await h.reply('mode?', {demo: false});
    assert.equal(h.pending.length, 0, 'Only an address of a known site is used');
    assert.equal(h.el('address').value + h.el('remember').checked, 'false');
  }
  // The site is kept with the address, so an address never goes to another site.
  h = boot({saved: {[key]: kept(sun, 'pumpfun')}});
  await h.reply('mode?', {demo: false});
  assert.equal(h.el('site').value, 'pumpfun');
  assert.equal(h.take('overview?', 'pumpfun').headers['X-Wallet'], sun);
  h.choose('hyperliquid');
  assert.equal(h.stored.get(key), kept(sun, 'pumpfun'), 'Looking at the menu does not change what is kept');
  h.load(other);
  assert.equal(h.stored.get(key), kept(other, 'hyperliquid'));
  h = boot({saved: {[key]: kept(other)}});
  h.choose('hyperliquid');
  await h.reply('mode?', {demo: false});
  assert.equal(h.pending.length, 0, 'A kept wallet must not load after the site has changed');

  // After a site change there is no wallet to keep until one is loaded.
  for (const next of ['hyperliquid', 'pumpfun']) {
    h = await loaded();
    h.choose(next);
    tick(true);
    assert.equal(h.stored.size, 0, 'The wallet of the site before must not be kept for this one');
  }

  // The demo has no box, uses nothing that was kept and leaves it alone.
  for (const [address, site] of [[other, 'polymarket'], [other, 'hyperliquid'], [sun, 'pumpfun']]) {
    h = boot({saved: {[key]: kept(address, site)}});
    assert.equal(h.el('address').value + h.el('site').value, 'polymarket', 'Nothing is used before the mode is known');
    await h.reply('mode?', {demo: true});
    assert.equal(h.take('overview?').headers['X-Wallet'], undefined);
    assert.deepEqual([h.el('site').value, h.el('address').value, h.el('remember').checked], ['polymarket', '', false]);
    assert.equal(h.page.document.title, 'Polywitness · Wallet overview');
    assert.equal(h.stored.get(key), kept(address, site));
  }
  assert.ok(html.indexOf('<form class="search"') < html.indexOf('id="remember"') && html.indexOf('id="remember"') < html.indexOf('</form>'));

  h = await loaded(view, empty, {blocked: true});
  assert.equal(h.read('name'), 'walker', 'Blocked storage must not break the page');
  tick(true);
  assert.equal(h.el('remember').checked, false);
  assert.match(h.read('rememberNote'), /The wallet is not remembered\.$/);
  tick(false);
  assert.match(h.read('rememberNote'), /may still be there\.$/);
}

async function testNewerLoad() {
  const h = await loaded();
  h.load(typed);
  const first = h.take('overview?');
  assert.equal(h.el('board').hidden, true, 'The previous wallet must not stay on screen');
  h.load(other);
  const second = h.take('overview?');
  assert.equal(second.headers['X-Wallet'], other);
  second.send({...view, address: other, profile: {...view.profile, name: 'second'}});
  await tick();
  first.send(view);
  await tick();
  assert.equal(h.read('name'), 'second', 'A newer Load must cancel older answers');
  const rows = h.take('overview/rows?kind=open');
  assert.equal(h.pending.length, 0);
  h.load(typed);
  rows.send({...empty, rows: [position]});
  await tick();
  assert.equal(h.pending.length, 1, 'Older rows must not start the extras');
  await h.reply('overview?', view);
  await h.reply('overview/rows?kind=open', empty);
  const redeems = h.take('overview/extras?part=open');
  assert.equal(h.pending.length, 0, 'The older load must not ask for extras');
  h.load(other);
  redeems.send({...opened, fees: 77});
  await tick();
  assert.doesNotMatch(h.read('feesOpen'), /\$77/, 'An older part must not be shown');
  h.take('overview?').send({...view, address: other});
  await tick();
  await h.reply('overview/rows?kind=open', empty);
  h.take('overview/extras?part=open').reject(Error('down'));
  await tick();
  const late = h.take('overview/extras?part=redeems');
  h.load(typed);
  late.send({error: 'late'}, 502);
  await tick();
  assert.equal(h.read('redeemsNote'), 'Loading…', 'An older failure must not be shown');
  h.load(typed);
  h.take('overview?').send({error: 'late error'}, 502);
  await tick();
  assert.equal(h.read('status'), 'Reading public data…', 'An older failure must not be shown');
}

async function testPicture() {
  const h = await loaded({...view, profile: {...view.profile, picture: 'a token'}});
  assert.equal(h.read('avatar'), 'W', 'The initial stays until the picture has loaded');
  const made = [];
  const create = h.page.document.createElement;
  h.page.document.createElement = tag => { const n = create(tag); if (tag === 'img') made.push(n); return n; };
  h.load(typed);
  await h.reply('overview?', {...view, profile: {...view.profile, picture: 'a+token'}});
  assert.equal(made[0].src, '/api/overview/picture?site=polymarket&t=a%2Btoken');
  made[0].onload();
  assert.equal(h.el('avatar').children[0], made[0]);
  h.load(other);
  h.take('overview/rows?kind=open');
  await h.reply('overview?', {...view, profile: {...view.profile, picture: null}});
  made[0].onload();
  assert.equal(h.read('avatar'), 'W', 'An older picture must not return');
}

async function testAddress() {
  const h = boot();
  await h.reply('mode?', {demo: false});
  for (const wrong of ['  ', 'walker', typed + '\u200b', typed.slice(0, -1), typed + '0']) {
    h.load(wrong);
    assert.equal(h.pending.length, 0, 'A wrong address must not be sent');
    assert.match(h.read('status'), /^Enter a wallet address/);
    assert.equal(h.read('emptyNote'), 'No wallet is loaded.');
  }
}

async function testUnexpectedReply() {
  for (const answer of [null, {status: 'computing'}]) {
    const h = boot();
    await h.reply('mode?', {demo: false});
    const done = h.load(typed);
    await h.reply('overview?', answer);
    await done;
    assert.equal(h.read('status'), 'The dashboard returned an unreadable reply.');
    assert.equal(h.el('board').hidden, true);
  }
}

async function testLateDemo() {
  const h = boot();
  await h.reply('mode?', {error: 'busy'}, 503);
  assert.equal(h.read('status'), 'The dashboard is busy. Try again in a moment.');
  h.load(typed);
  await h.reply('overview?', {...view, demo: true});
  assert.equal(h.read('status'), '', 'Made-up figures must never be called official');
  assert.equal(h.el('sample').hidden, false);
}

async function testHandover() {
  const h = await loaded({...view, address: other});
  h.el('audit').onclick();
  assert.deepEqual([...h.kept], [['inspect', typed]], 'The audit gets the address that was typed');
  assert.equal(h.page.address, '/');
  const blocked = boot({blocked: true});
  blocked.el('audit').onclick();
  assert.equal(blocked.page.address, undefined);
  assert.match(blocked.read('status'), /Copy the address/);
}

async function testDemo() {
  const h = boot();
  await h.reply('mode?', {demo: true});
  assert.equal(h.el('search').hidden, true);
  assert.equal(h.el('audit').hidden, true);
  assert.equal(h.el('sample').hidden, false);
  assert.match(html, /<p id="sample" hidden>Synthetic demo\./);
  const request = await h.reply('overview?', view);
  assert.equal(request.headers['X-Wallet'], undefined);
  assert.equal(h.read('status'), '', 'One line says that it is a demo');
  assert.equal(html.match(/synthetic/gi).length, 1);
}

async function testNames() {
  // Polymarket's automatic name is the address again.
  let h = await loaded({...view, profile: {...view.profile, name: other + '-1773782287927', tier: 'Tier 0'}});
  assert.equal(h.read('name'), '0x0000…abcd');
  assert.equal(h.read('tier'), 'Tier 0');
  h = await loaded({...view, profile: {...view.profile, name: '0xWalker'}});
  assert.equal(h.read('name'), '0xWalker');
  const row = table(h).children[1].children[0].children;
  assert.deepEqual(row.map(td => td.className), ['name', 'words', ...Array(6).fill('mono')]);
  assert.match(css, /th, td\.mono \{ white-space: nowrap; \}/, 'Numbers must not break into letters');
  h = await loaded({...view, stats: {...stats, pnl: -123456789012}});
  assert.equal(h.read('pnl'), '-$123,456,789,012');
  assert.equal(h.el('pnl').className, 'value neg long', 'A long result needs smaller figures');
  for (const box of ['.stats > div', '.period > button', '.period > .detail', '.detail small']) {
    assert.match(css.split('\n' + box + ' {')[1] || '', /^[^}]*min-width: auto;/, box + ' must move to its own line before a figure breaks');
  }
}

// A phone stacks the rows, so every cell carries its heading and the table its roles.
async function testStackedRows() {
  const h = await loaded();
  assert.equal(table(h).getAttribute('role'), 'table');
  assert.equal(table(h).getAttribute('aria-label'), 'Open positions');
  assert.deepEqual(table(h).children.map(part => part.getAttribute('role')), ['rowgroup', 'rowgroup']);
  const [head, row] = table(h).children.map(part => part.children[0]);
  assert.deepEqual([head, row].map(tr => tr.getAttribute('role')), ['row', 'row']);
  assert.ok(head.children.every(th => th.getAttribute('role') === 'columnheader'));
  assert.ok(row.children.every(td => td.getAttribute('role') === 'cell'));
  assert.deepEqual(row.children.map(td => td.getAttribute('data-label')), heads(h));
  assert.match(css, /td::before \{ content: attr\(data-label\);/);
}

const swing = {pnl: 25, volume: 900, since: 172800};
const hyper = {site: 'hyperliquid', address: typed.toLowerCase(), value: 5100.5,
  periods: {day: swing, week: {...swing, pnl: -4, since: 86400}, month: swing, all: {pnl: 164.5, volume: 10640, since: 86400}},
  series: {day: {points: [[172800, 0], [259200, 30], [345600, 25]], skipped: 1}, week: {points: [[86400, 0], [345600, -4]], skipped: 0},
    month: {points: [], skipped: 3}, all: {points: [[86400, 0], [172800, 139.5], [345600, 164.5]], skipped: 0}},
  positions: [{coin: 'BTC', side: 'long', size: 0.06, entry: 40000, value: 2490, unrealized: 90, leverage: 10, liquidation: null, funding: 1.2},
    {coin: 'ETH', side: 'short', size: 2, entry: 0.00001234, value: 4960, unrealized: -40, leverage: null, liquidation: 4870, funding: -0.5}],
  balances: [{coin: 'USDC', total: 5164.512, hold: 745}, {coin: 'HYPE', total: null, hold: 0}], mode: 'unifiedAccount', errors: {}, demo: false};
const pump = {site: 'pumpfun', address: sun, sol: '1234567.000000001', tokens: [{mint: moon, amount: '9007199254740993' + '1234.5', decimals: 6},
  {mint: 'So' + '1'.repeat(40) + '2', amount: '2', decimals: 9}], tokens_total: 2, errors: {}, demo: false};
const names = {rows: [], next: null, exchange: 'default', exchanges: ['xyz', 'abc']};
const orderRow = {time: 172800, coin: 'BTC', side: 'sell', type: 'Limit', price: 45000, size: 0.06, trigger: null, reduce_only: true};
const fillRow = {time: 172800, coin: 'BTC', side: 'sell', direction: 'Close Long', price: 41000, size: 0.04, closed_pnl: 40, fee: 0.1, fee_token: 'USDC'};
const swap = {time: 172800, program: 'curve', side: 'buy', coin_mint: moon, coin_amount: '1000', quote_mint: '1'.repeat(32), quote_amount: '1.5',
  fee: '0.0125', fee_mint: '1'.repeat(32), pump_coin: true, signature: 'a'};

async function onSite(site, data, options = {}) {
  const h = boot(options);
  await h.reply('mode?', {demo: false});
  h.choose(site);
  const done = h.load(site === 'pumpfun' ? sun : typed);
  await h.reply('overview?', data, 200, site);
  if (site === 'hyperliquid') await h.reply('overview/rows?kind=positions', ...(options.names || [names, 200]), site);
  await done;
  return h;
}

async function testMenu() {
  assert.match(html, /<header>[^]*<label class="choice">Site <select id="site"[^]*<\/header>/, 'The menu needs a label');
  assert.deepEqual([...html.matchAll(/<option value="(\w+)">([^<]+)</g)].map(found => found[1] + ' ' + found[2]),
    ['polymarket Polymarket', 'hyperliquid Hyperliquid', 'pumpfun Pump.fun']);
  assert.match(css, /\nselect \{[^}]*min-height: 44px/);
  const ids = ['tier', 'bio', 'joined', 'facts', 'pnlRankBox', 'volumeRankBox', 'chartCard', 'periodsCard', 'paymentsCard', 'feesCard', 'rebatesCard', 'redeemsCard',
    'rewardsCard', 'balancesCard', 'spentCard', 'accountCard', 'open', 'closed', 'activity', 'trades', 'positions', 'orders', 'fills', 'coins', 'swaps', 'see-chart', 'see-payments'];
  assert.ok(html.split('id="facts"')[1].split('</div>')[0].includes('id="audit"'), 'The audit button goes with the facts');
  const h = boot(), shownIds = () => ids.filter(id => !h.el(id).hidden).join(' ');
  await h.reply('mode?', {demo: false});
  assert.equal(shownIds(), 'tier bio joined facts pnlRankBox volumeRankBox chartCard periodsCard paymentsCard feesCard rebatesCard redeemsCard rewardsCard open closed activity trades see-chart see-payments');
  h.el('address').value = 'half typed';
  const words = ['emptyTitle', 'emptyNote', 'about', 'owner', 'resultTitle', 'periodsNote'];
  for (const [name, title, hint, parts, kind] of [
    ['hyperliquid', 'Hyperliquid wallet', '0x wallet on Hyperliquid', 'chartCard periodsCard paymentsCard balancesCard spentCard accountCard positions orders fills see-chart see-payments', 'positions'],
    ['pumpfun', 'Pump.fun wallet', 'Solana wallet address', 'coins swaps', 'coins']]) {
    h.choose(name);
    assert.equal(h.pending.length, 0, 'Choosing a site sends nothing');
    assert.equal(shownIds(), parts);
    assert.equal(h.page.document.title, 'Polywitness · ' + title);
    assert.equal(h.read('emptyTitle'), title);
    assert.equal(h.el('address').getAttribute('placeholder'), hint);
    assert.equal(h.el('address').value, '', 'Each site has its own address');
    assert.equal(h.el(kind).getAttribute('aria-pressed'), 'true');
    assert.doesNotMatch(words.map(h.read).join(), /Polymarket|leaderboard/, name);
    h.el('address').value = name;
  }
  h.choose('hyperliquid');
  assert.equal(h.el('address').value, 'hyperliquid');
  h.choose('polymarket');
  assert.equal(h.el('address').value, 'half typed');
  assert.equal(h.page.document.title, 'Polywitness · Wallet overview');
  assert.equal(h.pending.length, 0);
}

// Everything on the page that can hold a figure, a row or a name.
const figures = ['name', 'shown', 'pnl', 'pnlNote', 'portfolio', 'portfolioNote', 'rows', 'rowsNote', 'periods', 'balances', 'balancesNote', 'account', 'accountNote', 'status', 'copied', 'extrasNote'];

async function testLeavingASite() {
  const boards = {polymarket: () => loaded(), hyperliquid: () => onSite('hyperliquid', hyper), pumpfun: () => onSite('pumpfun', pump)};
  for (const [from, start] of Object.entries(boards)) {
    for (const to of Object.keys(boards)) {
      if (from === to) continue;
      const h = await start();
      h.choose(to);
      assert.equal(h.el('board').hidden && h.el('parts').hidden && h.el('plot').hidden && h.el('more').hidden, true, from + ' to ' + to);
      for (const id of figures) assert.equal(h.read(id), '', id + ' of ' + from + ' under ' + to);
      assert.equal(h.read('spent'), 'Not read yet');
      assert.equal(h.el('exchange').children.length, 1);
      // Neither a tab nor Refresh can ask for the wallet before.
      for (const id of ['refresh', 'open', 'fills', 'swaps']) h.el(id).onclick();
      h.el('exchange').onchange();
      assert.equal(h.pending.length, 0);
    }
  }
  // Late replies of every kind end nowhere.
  const requests = {
    polymarket: [h => h.load(typed), h => h.el('refresh').onclick(), h => h.el('closed').onclick()],
    hyperliquid: [h => h.load(typed), h => h.el('refresh').onclick(), h => h.el('fills').onclick(), h => h.el('orders').onclick()],
    pumpfun: [h => h.load(sun), async h => { h.el('swaps').onclick(); h.el('more').onclick(); }]
  };
  const replies = [view, hyper, pump, {...empty, rows: [position]}, {rows: [fillRow], next: 'x', capped: true}, {rows: [swap], next: 'x', read: 1, unread: 0, failed: 0}];
  for (const [from, starts] of Object.entries(requests)) {
    for (const begin of starts) {
      for (const [data, status] of [...replies.map(found => [found, 200]), [{error: 'late words'}, 502], [{error: 'late words', reason: 'busy'}, 503], [{error: 'late words', reason: 'cursor_refused'}, 409]]) {
        const to = from === 'pumpfun' ? 'hyperliquid' : 'pumpfun';
        const h = await boards[from]();
        begin(h);
        const [late] = h.pending.splice(0);
        assert.ok(late, 'The step sends a request');
        h.choose(to);
        late.send(data, status);
        await tick();
        for (const id of figures) assert.equal(h.read(id), '', id + ' of ' + from + ' under ' + to);
        assert.equal(h.read('spent'), 'Not read yet');
        assert.equal(h.pending.length, 0, 'A late reply must not start another request');
        assert.equal(h.el('board').hidden, true);
        assert.equal(h.read('emptyNote'), to === 'pumpfun' ? 'Enter a public Solana address to see its SOL, its coins and its Pump.fun trades.' :
          'Enter a public wallet address to see the figures Hyperliquid reports for it.');
        // The next wallet starts with nothing of the one before.
        const done = h.load(to === 'pumpfun' ? sun : typed);
        await h.reply('overview?', to === 'pumpfun' ? pump : hyper, 200, to);
        if (to === 'hyperliquid') await h.reply('overview/rows?kind=positions', names, 200, to);
        await done;
        assert.equal(lines(h).length, 2);
      }
    }
  }
}

async function testSiteAddresses() {
  const h = boot();
  await h.reply('mode?', {demo: false});
  const refused = (site, address, message) => {
    h.choose(site);
    h.load(address);
    assert.equal(h.pending.length, 0, address + ' must not go to ' + site);
    assert.match(h.read('status'), message);
  };
  for (const site of ['polymarket', 'hyperliquid']) {
    refused(site, sun, /looks like a Solana address\. Choose Pump\.fun/);
    refused(site, 'walker', /^Enter a wallet address: 0x/);
  }
  refused('pumpfun', typed, /looks like a Polymarket or Hyperliquid address/);
  for (const wrong of ['walker', sun.slice(0, 31), sun + 'UpUpU', sun.replace('M', '0'), sun.replace('M', 'l')]) refused('pumpfun', wrong, /^Enter a Solana address/);
  h.load(sun);
  assert.equal(h.take('overview?', 'pumpfun').headers['X-Wallet'], sun, 'Upper and lower case are part of the address');
}

async function testHyperliquid() {
  let h = await onSite('hyperliquid', hyper);
  assert.equal(h.read('status'), 'Official Hyperliquid data');
  assert.deepEqual(['name', 'shown', 'pnl', 'pnlNote', 'portfolioTitle', 'portfolio', 'portfolioNote'].map(h.read),
    ['0x0000…abcd', typed.toLowerCase(), '$164.50', 'After fees and funding.', 'Account value', '$5,101', 'Includes vault deposits.']);
  assert.equal(h.el('pnl').className, 'value pos');
  assert.match(h.read('chartNote'), /^After fees and funding\. 1970-01-02 to 1970-01-05, latest \$164\.50/);
  assert.deepEqual(h.el('periods').children.map(card => card.textContent), ['Day$25.00Since 1970-01-03 00:00Volume $900.00', 'Week-$4.00Since 1970-01-02 00:00Volume $900.00',
    'Month$25.00Since 1970-01-03 00:00Volume $900.00', 'All time$164.50Since 1970-01-02 00:00Volume $10,640']);
  assert.equal(h.read('chartTitle'), 'PnL history');
  h.el('range-day').onclick();
  assert.deepEqual(['from', 'to', 'chartTitle'].map(h.read), ['1970-01-03', '1970-01-05', 'Profit since 1970-01-03 00:00']);
  assert.equal(h.el('chart').getAttribute('aria-label'), 'Profit since 1970-01-03 00:00, one point at a time');
  assert.equal(h.el('chart').getAttribute('aria-valuemax'), '2', 'Each period draws its own points');
  assert.equal(h.read('read'), '1970-01-05 00:00 · $25.00', 'The last point is the figure of the card');
  assert.equal(h.read('chartNote'), 'Counted from zero at the start of this period. After fees and funding. 1970-01-03 to 1970-01-05, latest $25.00, range $0.00 to $30.00. 1 unreadable points left out.');
  h.el('range-week').onclick();
  assert.deepEqual([h.read('chartTitle'), h.read('read')], ['Profit since 1970-01-02 00:00', '1970-01-05 00:00 · -$4.00']);
  h.el('range-month').onclick();
  assert.deepEqual([h.el('plot').hidden, h.read('chartNote'), h.read('chartTitle')], [true, 'No readable profit history for this period.', 'PnL history']);
  h.el('range-all').onclick();
  assert.deepEqual([h.read('chartTitle'), h.read('read')], ['PnL history', '1970-01-05 00:00 · $164.50']);
  assert.doesNotMatch(h.read('chartNote'), /this period/);
  const own = await onSite('hyperliquid', {...hyper, series: {...hyper.series, all: {points: [], skipped: 2}}});
  assert.equal(own.el('controls').hidden, false, 'One readable period is enough for the chart');
  own.el('range-day').onclick();
  const again = own.el('refresh').onclick();
  await own.reply('overview?', {...hyper, series: {...hyper.series, all: {points: [], skipped: 2}}}, 200, 'hyperliquid');
  await own.reply('overview/rows?kind=positions', names, 200, 'hyperliquid');
  await again;
  assert.equal(own.read('chartTitle'), 'Profit since 1970-01-03 00:00', 'Refresh keeps the chosen period');
  own.choose('polymarket');
  assert.equal(own.read('chartTitle'), 'PnL history');
  assert.deepEqual(h.el('balances').children.map(row => row.textContent), ['5,164.512 USDC745.00 on hold', 'Not available HYPE0.00 on hold']);
  assert.equal(h.read('balancesNote'), 'Never added to the account value.');
  assert.deepEqual(['account', 'accountNote'].map(h.read), ['Unified account', 'Hyperliquid calls this unifiedAccount.']);
  assert.deepEqual(heads(h), ['Coin', 'Side', 'Size', 'Entry', 'Value', 'uPnL', 'Leverage', 'Liquidation', 'Funding']);
  assert.deepEqual(lines(h), [['BTC', 'Long', '0.06', '40,000.00', '$2,490', '$90.00', '10x', 'Not available', 'Paid $1.20'],
    ['ETH', 'Short', '2.00', '0.00001234', '$4,960', '-$40.00', 'Not available', '4,870.00', 'Received $0.50']]);
  assert.match(h.read('extrasNote'), /^Balances, account mode and exchanges read 2/);

  const nothing = {pnl: null, volume: null, since: null}, failed = 'Hyperliquid did not return this part.';
  h = await onSite('hyperliquid', {...hyper, value: null, periods: {day: nothing, week: nothing, month: nothing, all: nothing}, series: null, positions: null, balances: null, mode: null,
    errors: {portfolio: failed, positions: failed, balances: failed}});
  assert.deepEqual(['pnl', 'portfolio', 'account'].map(h.read), Array(3).fill('Not available'));
  assert.equal(h.read('pnlNote') + h.read('chartNote'), failed + failed);
  assert.ok(h.read('balancesNote').startsWith(failed));
  assert.equal(h.read('status'), 'Official Hyperliquid data. Some parts did not load.');
  assert.equal(h.read('rowsNote'), 'These rows did not load. Load the wallet again to retry.', 'Unread positions are not an empty list');
  assert.equal(h.read('extrasNote'), 'Some of this did not load. Choose Refresh to try again.');
  h = await onSite('hyperliquid', {...hyper, positions: [], balances: []});
  assert.equal(h.read('rows'), 'None');
  assert.match(h.read('balancesNote'), /^None\./);
}

async function testExchanges() {
  const site = 'hyperliquid', only = 'Default exchange only. Other exchanges are not read.';
  let h = await onSite(site, hyper);
  assert.match(html, /<label for="exchange">Exchange<\/label><select id="exchange"/);
  assert.equal(h.el('picker').hidden, false);
  assert.deepEqual(h.el('exchange').children.map(option => option.value + ' ' + option.textContent), ['default Default exchange', 'xyz xyz', 'abc abc']);
  assert.equal(h.read('rowsNote'), '2 rows. ' + only);
  const pick = name => { h.el('exchange').value = name; return h.el('exchange').onchange(); };
  let done = pick('xyz');
  assert.equal(h.read('rows'), '', 'The rows of the exchange before must go at once');
  await h.reply('overview/rows?kind=positions&exchange=xyz', {...names, exchange: 'xyz', rows: [{...hyper.positions[0], coin: 'xyz:GOLD'}]}, 200, site);
  await done;
  assert.equal(lines(h)[0][0], 'xyz:GOLD');
  assert.equal(h.read('rowsNote'), '1 row. Exchange xyz only.');
  // A late answer for one exchange, or an answer that names another, must not show.
  pick('abc');
  const late = h.take('overview/rows?kind=positions&exchange=abc', site);
  done = pick('default');
  late.send({...names, exchange: 'abc', rows: [hyper.positions[0]]});
  await done;
  await tick();
  assert.equal(lines(h).length, 2);
  for (const wrong of ['abc', 'default', null, undefined]) {
    h = await onSite(site, hyper);
    done = pick('xyz');
    await h.reply('overview/rows?kind=positions&exchange=xyz', {...names, exchange: wrong, rows: [hyper.positions[0]]}, 200, site);
    await done;
    assert.equal(h.read('rows'), '');
    assert.match(h.read('rowsNote'), /^These rows did not load/);
  }
  pick('default');
  done = h.el('orders').onclick();
  await h.reply('overview/rows?kind=orders', {rows: [orderRow, {...orderRow, type: 'Stop Market', reduce_only: null}, {...orderRow, trigger: 4e4, type: 'Take Profit Limit'}], next: 'o.50', exchange: 'default'}, 200, site);
  await done;
  assert.deepEqual(lines(h).map(row => row.slice(3).join()), ['Limit,45,000.00,0.06,,Yes', 'Stop Market,45,000.00,0.06,Not available,Not available', 'Take Profit Limit,45,000.00,0.06,40,000.00,Yes']);
  assert.equal(h.read('rowsNote'), '3 rows so far. ' + only);
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=orders&cursor=o.50', {rows: [orderRow], next: null, exchange: 'default'}, 200, site);
  await done;
  done = pick('xyz');
  await h.reply('overview/rows?kind=orders&exchange=xyz', {rows: [], next: null, exchange: 'xyz'}, 200, site);
  await done;
  assert.equal(h.read('rowsNote'), '0 rows. Exchange xyz only.');
  h.load(other);
  await h.reply('overview?', hyper, 200, site);
  assert.equal(h.el('exchange').value, 'default', 'Another wallet starts with the default exchange');
  assert.equal(h.pending.length, 1);

  h = await onSite(site, hyper, {names: [{error: 'x'}, 502]});
  const unlisted = () => {
    assert.equal(h.read('exchangeNote'), 'The other exchanges could not be listed. Choose Refresh to try again.');
    assert.equal(h.el('exchangeNote').hidden, false);
    assert.equal(h.read('extrasNote'), 'Some of this did not load. Choose Refresh to try again.');
    assert.equal(lines(h).length, 2, 'The default exchange stays');
  };
  unlisted();
  assert.equal(h.el('picker').hidden, true, 'Nothing to choose from');
  h = await onSite(site, hyper, {names: [{...names, rows: hyper.positions, exchanges: null}, 200]});
  unlisted();
  assert.equal(h.el('picker').hidden, true, 'Nothing to choose from');
  assert.equal(h.read('rowsNote'), '2 rows. ' + only);
  done = h.el('fills').onclick();
  assert.equal(h.el('exchangeNote').hidden, true, 'Fills come from every exchange');
  assert.equal(h.pending[0].url, '/api/overview/rows?site=hyperliquid&kind=fills', 'Fills never name an exchange');
  await h.reply('overview/rows?kind=fills', {rows: [], next: null, capped: false}, 200, site);
  await done;
  done = h.el('orders').onclick();
  assert.deepEqual([h.el('picker').hidden, h.el('exchangeNote').hidden], [true, false]);
  await h.reply('overview/rows?kind=orders', {rows: [], next: null, exchange: 'default'}, 200, site);
  await done;
  // A refresh finds the list.
  done = h.el('refresh').onclick();
  await h.reply('overview?', hyper, 200, site);
  await h.reply('overview/rows?kind=positions', names, 200, site);
  await done;
  assert.deepEqual([h.el('picker').hidden, h.el('exchangeNote').hidden, h.el('exchange').children.length], [false, true, 3]);
  // The next one does not: a chosen exchange, its rows and the way back stay.
  done = pick('xyz');
  await h.reply('overview/rows?kind=orders&exchange=xyz', {rows: [orderRow], next: null, exchange: 'xyz'}, 200, site);
  await done;
  done = h.el('fills').onclick();
  await h.reply('overview/rows?kind=fills', {rows: [], next: null, capped: false}, 200, site);
  await done;
  h.el('orders').onclick();
  await tick();
  for (const [answered, shown] of [[null, 3], [['abc'], 3], [['abc', 'new'], 4]]) {
    done = h.el('refresh').onclick();
    await h.reply('overview?', hyper, 200, site);
    await h.reply('overview/rows?kind=positions', {...names, exchanges: answered}, 200, site);
    await done;
    assert.deepEqual([h.el('picker').hidden, h.el('exchange').value, h.el('exchange').children.length], [false, 'xyz', shown]);
    assert.match(h.read('rowsNote'), /^1 row\. Exchange xyz only\. Read /);
  }
}

async function testFills() {
  const site = 'hyperliquid';
  let h = await onSite(site, hyper);
  assert.equal(h.read('spent'), 'Not read yet');
  const open = async (rows, extra = {}) => {
    h = await onSite(site, hyper);
    const done = h.el('fills').onclick();
    await h.reply('overview/rows?kind=fills', {rows, next: null, capped: false, ...extra}, 200, site);
    await done;
  };
  await open([fillRow, {...fillRow, fee: 0.2, time: 86400}], {next: 'f.50', capped: true});
  assert.equal(h.el('picker').hidden, true, 'Fills come from every exchange');
  assert.ok(heads(h).includes('Closed PnL, before fees'));
  assert.deepEqual(lines(h)[0], ['1970-01-03 00:00:00', 'BTC', 'Close Long', '41,000.00', '0.04', '$40.00', '0.10 USDC']);
  assert.equal(h.read('spent'), '0.30 USDC');
  assert.equal(h.read('spentNote'), 'Only from the 2 fills loaded, 1970-01-02 to 1970-01-03. Load more fills to add theirs.');
  assert.equal(h.read('rowsNote'), '2 rows so far. Hyperliquid returns only the newest 2,000 fills here. Older ones are not read.');
  const done = h.el('more').onclick();
  await h.reply('overview/rows?kind=fills&cursor=f.50', {rows: [{...fillRow, fee_token: 'HYPE', fee: 1}], next: null, capped: false}, 200, site);
  await done;
  assert.equal(h.read('spent'), '0.30 USDC + 1.00 HYPE', 'Different coins are never added up');
  assert.equal(h.read('spentNote'), 'Only from the 3 fills loaded, 1970-01-02 to 1970-01-03.');
  assert.equal(h.read('rowsNote'), '3 rows.');
  for (const wrong of [{fee: null}, {fee_token: null}]) {
    await open([fillRow, {...fillRow, ...wrong}]);
    assert.equal(h.read('spent'), 'Not available', 'One unreadable fee leaves the sum unknown');
  }
  await open([]);
  assert.equal(h.read('spent'), 'None');
  // Rebates can be larger than the fees.
  const only = 'Only from the 2 fills loaded, 1970-01-03 to 1970-01-03.';
  await open([{...fillRow, fee: -1.5}, {...fillRow, fee: 0.3}]);
  assert.deepEqual(['spent', 'spentNote'].map(h.read), ['Received 1.20 USDC', 'Received 1.20 USDC more in rebates than was paid in fees. ' + only]);
  await open([{...fillRow, fee: 1.5}, {...fillRow, fee: -0.3}]);
  assert.deepEqual(['spent', 'spentNote'].map(h.read), ['1.20 USDC', only]);
  await open([{...fillRow, fee: 0.5}, {...fillRow, fee: -2, fee_token: 'HYPE'}]);
  assert.deepEqual(['spent', 'spentNote'].map(h.read), ['0.50 USDC + Received 2.00 HYPE', 'Received 2.00 HYPE more in rebates than was paid in fees. ' + only]);
  await open([{...fillRow, fee: 0.1}, {...fillRow, fee: -0.1000000000001}]);
  assert.deepEqual(['spent', 'spentNote'].map(h.read), ['0.00 USDC', only]);
}

async function testPump() {
  const site = 'pumpfun', missing = 'Trades made through some trading services are recorded under the service\'s own account, so they may be missing here.';
  let h = await onSite(site, pump);
  assert.equal(h.read('status'), 'Data from a public Solana node');
  assert.deepEqual(['name', 'shown', 'resultTitle', 'pnl', 'portfolioTitle', 'portfolio'].map(h.read),
    [sun.slice(0, 6) + '…' + sun.slice(-4), sun, 'SOL balance', '1,234,567.000000001 SOL', 'Coins held', '2']);
  assert.match(h.read('pnlNote'), /^Profit, value and rank are not shown, because the free public data does not support a reliable profit figure\.$/);
  assert.equal(h.pending.length, 0, 'Trades wait for a press');
  assert.equal(table(h).children[1].children[0].children[1].className, 'mono whole', 'A long exact amount needs the whole line');
  assert.match(css, /max-width: 740px\)[^@]*\n  td\.whole \{ grid-column: 1 \/ -1; \}/);
  assert.deepEqual(lines(h), [[moon.slice(0, 6) + '…' + moon.slice(-4), '90,071,992,547,409,931,234.5'], ['SOL', '2']], 'Amounts are exact');
  const button = table(h).children[1].children[0].children[0].children[0];
  assert.equal(button.getAttribute('aria-label'), 'Copy coin address ' + moon);
  assert.equal(button.title, moon);
  await button.onclick();
  assert.deepEqual(h.page.copied, [moon]);
  assert.equal(h.read('copied'), 'Copied ' + moon);

  h.el('swaps').onclick();
  assert.equal(h.pending.length, 0, 'Opening the tab reads nothing');
  assert.deepEqual([h.el('more').hidden, h.read('more'), h.read('copied')], [false, 'Read trades', '']);
  assert.ok(h.read('rowsNote').startsWith('No trades are read until you choose Read trades. ' + missing + ' This is slow on purpose'));
  let done = h.el('more').onclick();
  assert.match(h.read('rowsNote'), /^Reading\. This is slow on purpose/);
  await h.reply('overview/rows?kind=trades', {error: 'The node is busy.', reason: 'busy'}, 503, site);
  await done;
  assert.equal(h.read('rowsNote'), 'The node is busy. Choose Read trades to try again.');
  assert.equal(h.el('more').hidden, false);
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=trades', {rows: [swap, {...swap, program: 'amm', side: 'sell', pump_coin: 'yes', quote_mint: 'So' + '1'.repeat(40) + '2'},
    {...swap, coin_mint: null, quote_mint: moon, quote_amount: null, fee_mint: null, coin_amount: null}, {...swap, fee_mint: moon, fee: null}, {...swap, fee_mint: moon, fee: '7'}], read: 2, unread: 1, failed: 4, next: 'c'}, 200, site);
  await done;
  const cell = moon.slice(0, 6) + '…' + moon.slice(-4);
  assert.deepEqual(lines(h), [['1970-01-03 00:00:00', 'Buy', cell + 'Pump.fun coin', '1,000', '1.5 SOLBefore the fee', '0.0125 SOLPaid on top', 'Bonding curve'],
    ['1970-01-03 00:00:00', 'Sell', cell, '1,000', '1.5 SOLBefore the fee', '0.0125 SOLTaken off what was received', 'PumpSwap'],
    ['1970-01-03 00:00:00', 'Buy', 'Unknown coinPump.fun coin', 'Not available', 'Not available', '0.0125 Unknown coinPaid on top', 'Bonding curve'],
    ['1970-01-03 00:00:00', 'Buy', cell + 'Pump.fun coin', '1,000', '1.5 SOL', 'Not available', 'Bonding curve'],
    ['1970-01-03 00:00:00', 'Buy', cell + 'Pump.fun coin', '1,000', '1.5 SOL', '7 ' + cell + 'Already in the amount', 'Bonding curve']], 'Repeated trades stay and every fee says how it counts');
  assert.ok(h.read('rowsNote').startsWith('5 rows so far. 2 transactions read, 1 unread, 4 failed. ' + missing + ' This is slow on purpose'));
  assert.equal(h.read('more'), 'Read more');
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=trades&cursor=c', {rows: [], read: 0, unread: 0, failed: 0, next: 'd'}, 200, site);
  await done;
  assert.equal(h.el('more').hidden, false, 'A page without trades is not the end');
  assert.equal(lines(h).length, 5);
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=trades&cursor=d', {rows: [], read: 3, unread: 0, failed: 1, next: null}, 200, site);
  await done;
  assert.equal(h.read('rowsNote'), '5 rows. 5 transactions read, 1 unread, 5 failed. ' + missing);
  assert.equal(h.el('more').hidden, true);
  h = await onSite(site, pump);
  h.el('swaps').onclick();
  done = h.el('more').onclick();
  await h.reply('overview/rows?kind=trades', {error: 'Load the wallet again.', reason: 'cursor_refused'}, 409, site);
  await done;
  assert.equal(h.read('rowsNote') + h.el('more').hidden, 'Load the wallet again.true');

  h = await onSite(site, {...pump, sol: null, tokens: null, tokens_total: null, errors: {sol: 'No answer.', tokens: 'No answer.'}});
  assert.deepEqual(['pnl', 'portfolio', 'portfolioNote'].map(h.read), ['Not available', 'Not available', 'No answer.']);
  assert.match(h.read('pnlNote'), /^No answer\. Profit/);
  assert.match(h.read('rowsNote'), /^These rows did not load/);
  h = await onSite(site, {...pump, tokens_total: 1234});
  assert.equal(h.read('rowsNote'), '2 rows. The wallet holds 1,234 coins. Only these are listed.');
  h = await onSite(site, pump, {blocked: true});
  await table(h).children[1].children[0].children[0].children[0].onclick();
  assert.equal(h.read('copied'), 'This browser blocked copying. The address is ' + moon);
}

async function testDemoSites() {
  const h = boot();
  await h.reply('mode?', {demo: true});
  h.take('overview?');
  h.choose('pumpfun');
  const request = await h.reply('overview?', {...pump, demo: true}, 200, 'pumpfun');
  assert.equal(request.headers['X-Wallet'], undefined, 'The server chooses the made-up wallet');
  assert.equal(h.read('shown'), sun);
  h.choose('hyperliquid');
  await h.reply('overview?', {...hyper, demo: true}, 200, 'hyperliquid');
  assert.equal(h.read('status'), '');
}

function testTheme() {
  const h = boot();
  assert.match(html, /<button class="edged" id="mode" type="button">Light mode<\/button>/);
  h.el('mode').onclick();
  assert.equal(h.el('root').getAttribute('data-theme'), 'light');
  assert.equal(h.read('mode'), 'Dark mode');
  h.el('mode').onclick();
  assert.equal(h.el('root').getAttribute('data-theme'), 'dark');
  assert.equal(h.read('mode'), 'Light mode');
}

async function testServerGone() {
  const h = boot();
  h.take('mode?').reject(Error('down'));
  await tick();
  assert.equal(h.read('status'), 'The dashboard server could not be reached.');
  const done = h.load(typed);
  await h.reply('overview?', 'not json');
  await done;
  assert.equal(h.read('status'), 'The dashboard returned an unreadable reply.');
}

async function run() {
  testMarkup();
  testContrast();
  testTheme();
  for (const test of [testOverview, testChart, testStyles, testRanges, testReading, testViews, testMissing, testParts, testRows, testLinks, testMore, testCards, testExtras, testRemember,
    testMenu, testLeavingASite, testSiteAddresses, testHyperliquid, testExchanges, testFills, testKeptRows, testPump, testDemoSites, testNewerLoad, testNames, testStackedRows, testPicture, testAddress, testUnexpectedReply, testLateDemo, testHandover, testDemo, testServerGone]) await test();
}

const timer = setTimeout(() => { throw Error('Unanswered synthetic request'); }, 30000);
run().then(() => { clearTimeout(timer); console.log('Overview behavior passed'); })
     .catch(error => { clearTimeout(timer); console.error(error); process.exitCode = 1; });
