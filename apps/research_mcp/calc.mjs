// Private stdio adapter. All calculations come from the same modules as the app.
import {readFileSync} from 'node:fs';
import {checkReading, explain, sampleBaseline} from '../mobile/src/insights/evidence.ts';
import {demoRecording, parseSnapshot, simulateFill, compareSizes} from '../mobile/src/insights/fills.mjs';
import {profileTrades, compareTrades} from '../mobile/src/insights/dna.mjs';
import {covered} from '../mobile/src/insights/periods.mjs';
import {normalizeLeaderboard} from '../mobile/src/insights/discovery.mjs';
import {readHistory, inspectHistory, sampleHistory, laterSample} from '../mobile/src/insights/archive.mjs';
import {runPortfolio,compareDelays} from '../mobile/src/insights/portfolio.mjs';
import {normalizeMarkets,orderMarkets,sampleMarkets} from '../mobile/src/insights/markets.mjs';
import {screenMarkets} from '../mobile/src/insights/marketSignals.mjs';

function changes({old, fresh, times, window, asOf, sample}) {
  if (sample) {
    const asOf = Date.UTC(2026,4,11,12);
    fresh = {
      site:'polymarket', address:'Sample A', demo:true, asOf, metric:'Position PnL', unit:'USD',
      value:164, exact:'164', series:{all:[141,164]},
      evidence:{realized:'130',unrealized:'34',paid:'-4.35',refund:'0.20',maker:'1.26',taker:'0',reward:'1.13'},
      activity:[{title:'City transit vote',detail:'Buy · Yes',amount:'$48',ms:asOf-3600000}],
    };
    old = sampleBaseline(fresh);
  }
  if (times && !covered({site:'polymarket',asOf,seriesTimes:{[window]:times}},window,times.length))
    throw Error('Incomplete or stale daily coverage. No change was inferred. Try a shorter window or two readings.');
  const result = explain(old,fresh);
  if (!result) throw Error('Expected two ordered readings for the same wallet and metric.');
  const {delta, rows, remainder, events, incomplete} = result;
  return {from_ms:old.asOf,to_ms:fresh.asOf,from_usd:old.exact,to_usd:fresh.exact,
    delta_usd:delta,components:rows,unexplained_usd:remainder,events,incomplete,
    endpoint_checks:[checkReading(old),checkReading(fresh)]};
}

function calculate(job) {
  if (job.method==='portfolio'){
    if(job.compare==='delays')return compareDelays(job.history??sampleHistory(),
      job.history?job.other:laterSample(),job.options);
    return runPortfolio(job.history??sampleHistory(),job.options,job.compare==='sizes');
  }
  if (job.method === 'markets'){
    const data=job.sample?sampleMarkets():normalizeMarkets(job.items,job.at);
    const screen=screenMarkets(orderMarkets(data,{view:job.view}),data.at,job.target);
    const rows=job.signal?screen.rows.filter(m=>m.signals[job.signal]===true):screen.rows;
    return {...data,rows,checks:screen.checks,screened:screen.rows.length,
      filtered:data.rows.length-rows.length,sample:!!job.sample,
      scope:'One bounded page. Checks precede the signal filter. Null means unknown. First outcome prices. End times are scheduled, labels are untrusted and observations do not establish fills.'};
  }
  if (job.method === 'coverage') return inspectHistory(readHistory(job.history??sampleHistory()));
  if (job.method === 'profile') return profileTrades(job.rows);
  if (job.method === 'compare') return compareTrades(job.left,job.right);
  if (job.method === 'changes') return changes(job);
  if (job.method === 'leaders') return normalizeLeaderboard(job.result,job.query);
  if (job.method === 'copy') {
    if(job.sample){
      const arrival=job.request.t+job.request.delayMs;
      const frame=demoRecording.findLast(row=>row.t<=arrival);
      if(!frame||arrival>demoRecording.at(-1).t)return {unavailable:'outside_bounds'};
      if(frame.state!=='ok')return {unavailable:'recording_gap'};
    }
    return compareSizes(job.sample?demoRecording:[parseSnapshot(job.snapshot)],job.request,job.reference);
  }
  if (job.method === 'replay') {
    const {request, sample, snapshot} = job;
    if (sample && request.t < demoRecording[0].t)
      throw Error('Trade time is outside the sample recording.');
    const frames = sample ? demoRecording : [parseSnapshot(snapshot)];
    return simulateFill(frames,request);
  }
  throw Error('Unknown calculation.');
}

const job = JSON.parse(readFileSync(0,'utf8'));
try {
  process.stdout.write(JSON.stringify({ok:calculate(job)}));
} catch (err) {
  // Only short, fixed diagnostics from our pure calculation modules cross this boundary.
  const message = err instanceof Error && err.constructor === Error && err.message.length < 200
    ? err.message : 'Invalid calculation input.';
  process.stdout.write(JSON.stringify({error:message}));
}
