import {test} from 'node:test';
import assert from 'node:assert/strict';
import {
  demoRecording, parseSnapshot, selectBook, serializeSnapshot, simulateFill,
} from '../src/insights/fills.mjs';

const book = demoRecording[0];
const request = {asset: '1', t: 1000, side: 'buy', shares: '10', feeBps: '25'};
const run = (changes, recording = demoRecording) => simulateFill(recording, {...request, ...changes});

test('pasted books use timestamps that a receipt can display',()=>{
  const text=t=>JSON.stringify({asset:'1',t,state:'ok',bids:[],asks:[]});
  assert.equal(parseSnapshot(text(8640000000000000)).t,8640000000000000);
  for(const t of [8640000000000001,Number.MAX_SAFE_INTEGER])assert.throws(()=>parseSnapshot(text(t)));
});
test('buy walks asks and charges fees on consumed notional only', () => {
  const fill = run({});
  assert.deepEqual(fill.levels, [
    {price: '0.5', shares: '4', notional: '2'},
    {price: '0.51', shares: '6', notional: '3.06'},
  ]);
  assert.equal(fill.status, 'full');
  assert.equal(fill.reason, null);
  assert.equal(fill.best, '0.5');
  assert.equal(fill.spread, '0.02');
  assert.equal(fill.vwap, '0.506');
  assert.equal(fill.slippage, '0.006');
  assert.equal(fill.notional, '5.06');
  assert.equal(fill.fee, '0.01265');
  assert.equal(fill.cash, '-5.07265');
  assert.equal(fill.remaining, '0');
  assert.deepEqual(run({}), fill);
});

test('sell takes highest bids first, deducts the fee and reports adverse slippage', () => {
  const fill = run({side: 'sell', feeBps: '12.5', limit: '0.47'});
  assert.equal(fill.best, '0.48');
  assert.equal(fill.vwap, '0.476');
  assert.equal(fill.slippage, '0.004');
  assert.equal(fill.fee, '0.00595');
  assert.equal(fill.cash, '4.75405');
  assert.equal(fill.status, 'full');
  assert.equal(fill.levels[1].shares, '4');
});

test('inclusive limits on both sides leave unfilled shares and can prevent any fill', () => {
  for (const [side, limit, filled, remaining, miss] of [
    ['buy', '.50', '4', '6', '.49'], ['sell', '.48', '6', '4', '.49'],
  ]) {
    const partial = run({side, limit});
    assert.equal(partial.status, 'partial');
    assert.equal(partial.reason, 'limit');
    assert.equal(partial.filled, filled);
    assert.equal(partial.remaining, remaining);
    assert.equal(partial.slippage, '0');
    const none = run({side, limit: miss});
    assert.equal(none.status, 'none');
    assert.equal(none.reason, 'limit');
    assert.equal(none.vwap, null);
    assert.equal(none.slippage, null);
    assert.equal(none.cash, '0');
    assert.equal(none.fee, '0');
    assert.deepEqual(none.levels, []);
  }
});

test('visible depth is finite, one-sided and empty books remain one-sided and empty', () => {
  const partial = run({shares: 31, feeBps: 0});
  assert.equal(partial.status, 'partial');
  assert.equal(partial.filled, '27');
  assert.equal(partial.remaining, '4');
  assert.equal(partial.reason, 'depth');
  assert.match(partial.assumptions.join(' '), /zero fee/i);
  const one = [{...book, asks: []}];
  assert.equal(run({side: 'sell'}, one).spread, null);
  for (const bids of [book.bids, []]) {
    const empty = run({}, [{...book, bids, asks: []}]);
    assert.equal(empty.status, 'none');
    assert.equal(empty.reason, 'depth');
    assert.equal(empty.best, null);
    assert.equal(empty.remaining, '10');
  }
});

test('arrival selects the preceding frame, never looks ahead or through gaps', () => {
  assert.equal(selectBook(demoRecording, '1', 1499).t, 1000);
  const delayed = run({delayMs: 500});
  assert.equal(delayed.t, 1000);
  assert.equal(delayed.arrivalMs, 1500);
  assert.equal(delayed.bookMs, 1500);
  assert.notEqual(delayed.best, run({}).best);
  for (const t of [999, 2000, 2499, 3001]) assert.throws(() => run({t}), /coverage|gap/i);
  assert.throws(() => run({delayMs: 1000}), /gap/i);
  assert.equal(run({t: 2500}).bookMs, 2500);
  assert.equal(run({t: 3000}).bookMs, 3000);
  const sparse = [book, {...book, t: 3000}];
  assert.equal(run({t: 1500}, sparse).bookMs, 1000);
  assert.throws(() => run({t: 1501}, sparse), /stale/i);
});

test('refuses wrong assets, ambiguous frame ordering, and changed single-snapshot arrival', () => {
  assert.throws(() => run({asset: '2'}), /asset/i);
  assert.throws(() => run({}, [book, {...book, asset: '2', t: 1100}]), /asset/i);
  for (const t of [1000, 900]) assert.throws(() => run({}, [book, {...book, t}]), /time/i);
  assert.throws(() => run({delayMs: 1}, [book]), /coverage/i);
  assert.equal(run({t: 990, delayMs: 10}, [book]).bookMs, 1000);
});

test('fractional shares, fees and per-level costs retain decimal precision', () => {
  const asks = [['.1', '.1'], ['.2', '.2']];
  const fill = run({shares: '.3', feeBps: '0.01'}, [{...book, bids: [], asks}]);
  assert.equal(fill.status, 'full');
  assert.equal(fill.vwap, '0.166666666667');
  assert.equal(fill.slippage, '0.066666666667');
  assert.equal(fill.cash, '-0.05000005');
  assert.equal(fill.fee, '0.00000005');
  const tiny = run({shares: '0.000000000001', feeBps: '1'}, [{...book, bids: [], asks: [[1e-12, 1]]}]);
  assert.equal(tiny.notional, '0.' + '0'.repeat(23) + '1');
  assert.equal(tiny.fee, '0.' + '0'.repeat(27) + '1');
});

test('single snapshot round trip removes unrelated fields and preserves raw decimals', () => {
  const encoded = serializeSnapshot({...book, meta: {label: 'demo-label'}, hash: null, reasons: []});
  assert.deepEqual(Object.keys(JSON.parse(encoded)).sort(), ['asks', 'asset', 'bids', 'state', 't']);
  const restored = parseSnapshot(encoded);
  assert.equal(serializeSnapshot(restored), encoded);
  assert.deepEqual(run({}, [restored]), run({}, [book]));
  const raw = JSON.stringify({...book, asks: [[0.6, 9]]}).replace(',9]', ',123456789012.123456789012]');
  assert.equal(parseSnapshot(raw).asks[0][1], '123456789012.123456789012');
});

test('snapshot import rejects malformed, conflicting or visibly unusable depth', () => {
  for (const text of ['', '{', '[]', 'null', ' '.repeat(2_000_001)]) assert.throws(() => parseSnapshot(text));
  for (const bad of [
    {asset: 1}, {asset: ''}, {asset: 'a'}, {t: -1}, {t: 1.2}, {t: null}, {state: 'dirty'},
    {state: 'resolved'}, {reasons: ['crossed']}, {reason: 'aged_out'}, {bids: undefined},
    {asks: null}, {asks: [0.6]}, {asks: [[0.6, 1, 2]]}, {asks: [[0.6, 0]]},
    {asks: [[0.6, 1], ['0.600', 1]]}, {asks: [[0.6, 1], [0.5, 1]]}, {asks: [[1.1, 1]]},
    {bids: [[0.5, 1]]}, {bids: [[0.6, 1]]}, {bids: [[0.1, 2], [0.2, 2]]},
    {bids: [[0.1, 'NaN']]}, {bids: [[null, 1]]}, {bids: Array(10001).fill([0.1, 1])},
  ]) {
    assert.throws(() => parseSnapshot(JSON.stringify({...book, ...bad})));
    assert.throws(() => serializeSnapshot({...book, ...bad}));
  }
});

test('invalid inputs do not become defaults', () => {
  for (const bad of [
    {side: 'long'}, {t: NaN}, {t: Number.MAX_SAFE_INTEGER, delayMs: 1}, {t: ''},
    {delayMs: -1}, {delayMs: 0.1}, {shares: '0'}, {shares: 1e-13}, {shares: 'Infinity'},
    {shares: '+4'}, {shares: []}, {shares: '1e999999'}, {shares: true},
    {limit: '-1'}, {limit: 1.001}, {feeBps: undefined}, {feeBps: null},
    {feeBps: ''}, {feeBps: 10001}, {feeBps: -0.01}, {feeBps: false},
  ]) assert.throws(() => run(bad));
});

test('ambiguous book identity or time is rejected before simulation', () => {
  const sample = serializeSnapshot(book);
  for (const prefix of ['"t":900,', '"asset":"2",', '"st\\u0061te":"dirty",'])
    assert.throws(() => parseSnapshot('{' + prefix + sample.slice(1)), /duplicate/i);
  assert.throws(() => parseSnapshot(sample.replace('1000', '1000.00000000000001')), /time/i);
  assert.throws(() => parseSnapshot(sample.replace('1000', '"1000"')), /time/i);
});

test('a zero quote is different from missing depth', () => {
  const endpoints = [{...book, bids: [[0, 1]], asks: [[1, 1]]}];
  const sell = run({side: 'sell', limit: '0', shares: 1}, endpoints);
  assert.equal(sell.vwap, '0');
  assert.equal(sell.status, 'full');
  assert.equal(sell.cash, '0');
  assert.equal(run({limit: '0'}, endpoints).status, 'none');
  assert.equal(run({limit: '1'}, endpoints).filled, '1');
  assert.match(run({}, endpoints).assumptions.join(' '), /beyond.*unknown/);
});
