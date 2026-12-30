import type { Wallet } from '../types';
import {check, date, list, read, refuse, row, short} from './common';
import {decode58, scaled, trades} from './events';

const host = 'api.mainnet-beta.solana.com';
async function rpc(method: 'getBalance'|'getTransaction'|'getSignaturesForAddress', params: unknown[], signal?: AbortSignal) {
  const reply = row(await read('https://' + host + '/', signal, {jsonrpc:'2.0',id:1,method,params},
    method === 'getTransaction' ? 2001 : 501));
  if (reply.error && Number(row(reply.error).code) === 429) refuse(host);
  if (reply.error || reply.id !== '1' || reply.jsonrpc !== '2.0' || reply.result == null)
    throw Error('Solana read unavailable.');
  return reply.result;
}

export async function pump(w: Wallet, signal?: AbortSignal) {
  const value = row(await rpc('getBalance',[w.address],signal)).value;
  if (typeof value !== 'string' || !/^\d{1,20}$/.test(value) || BigInt(value) >= 1n << 64n)
    throw Error('Solana balance unavailable.');
  const sol = scaled(BigInt(value),9);
  w.value = Number(sol);
  w.exact = sol;
  w.stats.push({label:'Exact balance (SOL)',value:sol});
  w.notes.push('Solana wallet balance. No Pump.fun profit history. Load activity to scan up to three transactions per page.');
  w.cursor = 'start';
}

export async function pumpPage(w: Wallet, signal?: AbortSignal) {
  const before = w.cursor === 'start' ? undefined : w.cursor;
  const entries = list(await rpc('getSignaturesForAddress',[w.address,{limit:100,before}],signal),100);
  let count = 0, skipped = 0, failed = 0;
  const seen = new Set([before]);
  let last = before;
  let more = entries.length === 100;
  for (const entry of entries) {
    const {signature,err} = row(entry);
    if (typeof signature !== 'string' || signature.length > 88 || decode58(signature).length !== 64 ||
        seen.has(signature) || err === undefined) throw Error('Invalid Solana signature page.');
    seen.add(signature);
    if (err !== null) { failed++; last = signature; continue; }
    if (count === 3) { more = true; break; }
    let tx;
    try {
      tx = row(await rpc('getTransaction',[signature,{encoding:'jsonParsed',maxSupportedTransactionVersion:1}],signal));
    } catch (e) {
      check(signal);
      if (!count) throw e;
      more = true;
      w.notes.push('Scan interrupted. Load more to retry.');
      break;
    }
    count++;
    try {
      if (list(row(tx.transaction).signatures,256)[0] !== signature) throw Error();
      const events = trades(tx,w.address).map((trade,index) => ({
        id:signature + ':' + index, title:trade.side + ' · ' + short(trade.mint),
        detail:'Token quantity',amount:trade.quantity,time:date(trade.ms), ms:trade.ms,
      }));
      w.activity.push(...events);
    } catch { skipped++; }
    last = signature;
  }
  w.cursor = more ? last : undefined;
  w.notes.push('Latest scan checked ' + count + ' transactions. Unreadable ' + skipped + ', failed ' + failed +
    '. Only recognized Pump.fun events appear.');
}
