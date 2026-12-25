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
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return this.attributes[name]; }
  };
}

function boot({blocked = false} = {}) {
  const nodes = new Map();
  function el(id) {
    assert.ok(html.includes('id="' + id + '"') || id === 'root', 'The page has no element ' + id);
    if (!nodes.has(id)) nodes.set(id, element('div'));
    return nodes.get(id);
  }
  for (const id of ['board', 'sample', 'more', 'plot']) el(id).hidden = true;
  const pending = [];
  const kept = new Map();
  const page = {
    URLSearchParams,
    document: {documentElement: el('root'), getElementById: el, createElement: element},
    location: {assign(url) { page.address = url; }},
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
  vm.runInNewContext(script, page, {timeout: 10000});
  function take(url) {
    const request = pending.shift();
    assert.equal(request?.url, '/api/' + url, 'Unexpected overview request');
    return request;
  }
  return {
    el, page, take, pending, kept, read: id => el(id).textContent,
    load(address) {
      el('address').value = address;
      return el('search').onsubmit({preventDefault() {}});
    },
    async reply(url, data, status) {
      const request = take(url);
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

const table = h => h.el('rows').children[0];
const heads = h => table(h).children[0].children[0].children.map(th => th.textContent);
const lines = h => table(h).children[1].children.map(tr => tr.children.map(td => td.textContent));
const link = h => table(h).children[1].children[0].children.find(td => td.children[0]?.tagName === 'a')?.children[0];

async function loaded(data = view, rows = {...empty, rows: [position]}) {
  const h = boot();
  await h.reply('mode?', {demo: false});
  const done = h.load(typed);
  await h.reply('overview?', data);
  await h.reply('overview/rows?kind=open', rows);
  await h.reply('overview/redeems?', paid);
  await done;
  return h;
}

function testMarkup() {
  assert.match(html, /<html lang="en" data-theme="dark">/, 'The page is dark by default');
  assert.match(html, /<div class="mark"><\/div>POLYWITNESS<\/div>/);
  assert.match(html, /<a href="\/overview" aria-current="page">Wallet overview<\/a><a href="\/">Audit and replay<\/a>/);
  assert.match(html, /<label for="address">/);
  assert.match(html, /id="status" role="status"/);
  assert.match(html, /id="rowsNote" role="status"/);
  assert.match(html, /id="rows" role="region"[^>]*tabindex="0"/);
  for (const [id, pressed] of [['open', true], ['closed', false], ['activity', false], ['trades', false]]) {
    assert.ok(html.includes('<button id="' + id + '" type="button" aria-pressed="' + pressed + '">'));
  }
  for (const word of ['Portfolio value', 'All-time PnL', 'PnL rank', 'Volume rank', 'Fees', 'Redeems', 'Rewards']) {
    assert.ok(html.includes('>' + word + '<'), 'The page lost ' + word);
  }
  assert.match(css, /header\s*\{[^}]*position:\s*sticky/);
  assert.match(css, /@media \(max-width: 980px\) \{\s*\.hero, \.kpis, \.periods, \.totals \{ grid-template-columns: minmax\(0, 1fr\)/);
  assert.match(css, /\.scroll\s*\{[^}]*overflow:\s*auto/, 'A wide table must scroll inside its card');
  assert.match(css, /:focus-visible\s*\{[^}]*outline:\s*3px solid var\(--focus\)/);
  for (const target of ['button', 'input', '\\.pages a', 'td a']) {
    assert.match(css, new RegExp('\\n' + target + ' \\{[^}]*min-height: 44px'), target + ' is too small to press');
  }
  assert.doesNotMatch(html, /\u2014|localStorage|innerHTML|insertAdjacent|@import|url\(|preset/);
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
    ['on-button', 'button', 4.5], ['on-chosen', 'chosen', 4.5], ['focus', 'bg', 3], ['focus', 'panel', 3]];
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
  const request = await h.reply('overview?', view);
  assert.equal(request.headers['X-Wallet'], typed, 'The address belongs in the header');
  assert.equal(h.el('board').hidden, false);
  assert.equal(h.el('empty').hidden, true);
  assert.equal(h.pending.length, 1, 'Rows come before redeems');
  const rows = await h.reply('overview/rows?kind=open', {...empty, rows: [position]});
  assert.equal(rows.headers['X-Wallet'], typed);
  await h.reply('overview/redeems?', paid);
  await done;
  assert.equal(h.read('status'), 'Official Polymarket data');
  assert.equal(h.read('name'), 'walker');
  assert.equal(h.read('avatar'), 'W');
  assert.equal(h.read('shown'), typed.toLowerCase());
  assert.equal(h.read('meta'), 'Joined 2024-05-05 · Views 1,200 · Markets traded 45 · Trades 4,321 · Tier Gold');
  assert.deepEqual(['portfolio', 'pnl', 'pnlRank', 'volumeRank'].map(h.read), ['$88.50', '$1,235', '#1,234', 'Not available']);
  assert.equal(h.el('pnl').className, 'value pos');
  assert.equal(h.read('pnlNote'), 'Realized $1,300 · Open -$65.44. After fees, before rebates and rewards.');
  const cards = h.el('periods').children;
  assert.deepEqual(cards.map(card => card.children[0].textContent), ['day window', 'week window', 'month window', 'All time']);
  assert.deepEqual(cards.map(card => card.children[1].textContent), ['$0.00', '-$12.50', '$40.00', '$1,235'],
    'A loss that rounds to zero has no sign');
  assert.deepEqual(cards.map(card => card.children[1].className.trim()), ['value', 'value neg', 'value pos', 'value pos']);
  assert.deepEqual(cards.map(card => card.children[2].textContent),
    ['Since 1970-01-03', 'Since 1970-01-02', 'Since 1970-01-02', 'Realized and open']);
  assert.equal(cards[1].children[3].textContent,
    'Leaderboard: PnL -$230,238 · Vol $100.00 · PnL rank #1,234 · Vol rank Not available');
  assert.equal(h.read('fees'), '$65.50');
  assert.equal(h.read('feesNote'), 'Paid, after refunds of $14.50.Maker rebates $3.25 · Taker rebates Not available' +
    'All time, reported by Polymarket.');
  assert.equal(h.read('rewards'), '$12.00');
  assert.equal(h.read('rewardsNote'), 'Yield $0.50 · Referrals Not availableAll time, reported by Polymarket.');
  assert.equal(h.read('redeems'), '$40.00');
  assert.equal(h.read('redeemsNote'), 'All 3 redeems.');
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
  const unknown = h.el('periods').children[0].children[1];
  assert.equal(unknown.textContent, 'Not available', 'an unknown result is not zero');
  assert.equal(unknown.className.trim(), 'value');
  h = await loaded({...view, series: {points: [], skipped: 7}});
  assert.equal(h.read('chartNote'), 'The profit history could not be read.');
  h = await loaded({...view, series: {points: [], skipped: 0}});
  assert.equal(h.el('plot').hidden, true);
  assert.equal(h.read('chartNote'), 'No profit history is available.');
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
  for (const card of h.el('periods').children) assert.equal(card.children[1].textContent, 'Not available');
  assert.equal(h.read('meta'), 'Joined Not available · Views Not available · Markets traded Not available · Trades Not available · Tier Not available');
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
  for (const id of ['portfolioNote', 'pnlNote', 'pnlRankNote', 'volumeRankNote', 'chartNote', 'feesNote', 'rewardsNote']) {
    assert.equal(h.read(id), failed, id);
  }
  const cards = h.el('periods').children;
  assert.deepEqual(cards.map(card => card.children[2].textContent), Array(4).fill(failed));
  assert.equal(cards[0].children[3].textContent, failed);
  assert.match(cards[1].children[3].textContent, /^Leaderboard: /);

  const down = boot();
  await down.reply('mode?', {demo: false});
  const done = down.load(typed);
  await down.reply('overview?', {error: 'Polymarket returned no part of this wallet. Try again.'}, 502);
  await done;
  assert.equal(down.read('status'), 'Polymarket returned no part of this wallet. Try again.');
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
  h.el('open').onclick();
  const late = h.take('overview/rows?kind=open');
  done = h.el('trades').onclick();
  await h.reply('overview/rows?kind=trades', {...empty, rows: [trade]});
  late.send({...empty, rows: [position]});
  await done;
  await tick();
  assert.deepEqual(heads(h), ['When', 'Side', 'Market', 'Outcome', 'Px', 'Size']);
  assert.equal(lines(h).length, 1);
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

async function testRedeems() {
  const h = boot();
  await h.reply('mode?', {demo: false});
  let done = h.load(typed);
  await h.reply('overview?', view);
  assert.equal(h.read('redeems') + h.read('redeemsNote'), 'Loading…');
  await h.reply('overview/rows?kind=open', {error: 'busy'}, 503);
  assert.equal(h.read('rowsNote'), 'These rows did not load. Choose the tab to try again.');
  await h.reply('overview/redeems?', {count: 500, total: 40, complete: false, excluded: 1});
  await done;
  assert.equal(h.read('redeemsNote'), 'Newest 500 redeems. 1 for another wallet left out.');
  done = h.load(typed);
  await h.reply('overview?', view);
  await h.reply('overview/rows?kind=open', empty);
  await h.reply('overview/redeems?', {error: 'HTTP 500 upstream words'}, 502);
  await done;
  assert.equal(h.read('redeems'), 'Not available');
  assert.equal(h.read('redeemsNote'), 'The redeems did not load. Load the wallet again to retry.');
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
  await h.reply('overview?', view);
  await h.reply('overview/rows?kind=open', empty);
  const redeems = h.take('overview/redeems?');
  assert.equal(h.pending.length, 0, 'The older load must not ask for redeems');
  h.load(other);
  redeems.send({...paid, total: 77});
  await tick();
  assert.notEqual(h.read('redeems'), '$77.00');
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
  assert.equal(made[0].src, '/api/overview/picture?t=a%2Btoken');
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
  assert.equal(h.read('status'), 'Synthetic demo data', 'Made-up figures must never be called official');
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
  assert.equal(h.read('status'), 'Synthetic demo data');
}

async function testNames() {
  // Polymarket's automatic name is the address again.
  let h = await loaded({...view, profile: {...view.profile, name: other + '-1773782287927', tier: 'Tier 0'}});
  assert.equal(h.read('name'), '0x0000…abcd');
  assert.match(h.read('meta'), /· Tier 0$/);
  h = await loaded({...view, profile: {...view.profile, name: '0xWalker'}});
  assert.equal(h.read('name'), '0xWalker');
  const row = table(h).children[1].children[0].children;
  assert.deepEqual(row.slice(0, 3).map(td => td.className), ['', 'mono', 'mono']);
  assert.match(css, /th, td\.mono \{ white-space: nowrap; \}/, 'Numbers must not break into letters on a phone');
}

function testTheme() {
  const h = boot();
  h.el('light').onclick();
  assert.equal(h.el('root').getAttribute('data-theme'), 'light');
  assert.equal(h.el('light').getAttribute('aria-pressed') + h.el('dark').getAttribute('aria-pressed'), 'truefalse');
  h.el('dark').onclick();
  assert.equal(h.el('root').getAttribute('data-theme'), 'dark');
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
  for (const test of [testOverview, testChart, testMissing, testParts, testRows, testLinks, testMore, testRedeems,
    testNewerLoad, testNames, testPicture, testAddress, testUnexpectedReply, testLateDemo, testHandover, testDemo, testServerGone]) await test();
}

const timer = setTimeout(() => { throw Error('Unanswered synthetic request'); }, 30000);
run().then(() => { clearTimeout(timer); console.log('Overview behavior passed'); })
     .catch(error => { clearTimeout(timer); console.error(error); process.exitCode = 1; });
