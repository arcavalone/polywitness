import type {Wallet} from '../types';
import {catalogue,matchedFrame} from './desktop.ts';
import {readHistory,type HistoryPoint,type Order} from './archive.mjs';
import {savedPrice} from './dna.mjs';

function normalized(text:string) {
  if(!/^\d{1,13}(?:\.\d{1,12})?$/.test(text))throw Error('Unsupported quantity in this trade sample.');
  const [whole,fraction='']=text.split('.');
  const digits=fraction.replace(/0+$/,'');
  return whole.replace(/^0+(?=\d)/,'')+(digits?'.'+digits:'');
}

export function loadedOrders(wallet:Wallet,excluded?:()=>void){
  if(wallet.demo||wallet.site!=='polymarket')return [];
  const orders:Order[]=[];
  const ids=new Set<string>();
  const signatures=new Set<string>();
  const conditions=new Map<string,string>();
  for(const event of wallet.activity){
    const f=event.replay;
    if(!f||!Number.isSafeInteger(event.ms)||!event.ms||event.ms<0||event.ms>wallet.asOf||
      !['buy','sell'].includes(f.side)||!/^[1-9]\d{0,77}$/.test(f.asset))continue;
    const shares=normalized(f.shares);
    if(shares==='0'||Number(shares)>1e12)throw Error('Unsupported quantity in this trade sample.');
    const reference=savedPrice(f.price);
    if(reference===null){excluded?.();continue;}
    const price=f.price===undefined?undefined:reference??normalized(f.price);
    if(price!==undefined&&Number(price)>1)
      throw Error('Unsupported quantity in this trade sample.');
    // Activity pages number rows locally. Different row IDs alone do not
    // establish two fills with identical economic fields in the same second.
    const signature=JSON.stringify([f.asset,event.ms,f.side,shares,price]);
    if(signatures.has(signature)||ids.has(event.id))
      throw Error('Indistinguishable trades in the selected rows. Resolve the overlap before replaying.');
    signatures.add(signature);ids.add(event.id);
    if(f.condition){
      const old=conditions.get(f.asset);
      if(old&&old!==f.condition)throw Error('One outcome token has conflicting market identifiers.');
      conditions.set(f.asset,f.condition);
    }
    orders.push({id:'local-'+String(orders.length).padStart(3,'0'),t:event.ms,key:f.asset,side:f.side,shares,price});
    if(orders.length===16)break;
  }
  return orders;
}

export async function walletHistory(wallet:Wallet,library:boolean,delayMs:number,signal:AbortSignal,excluded?:()=>void){
  const orders=loadedOrders(wallet,excluded);
  if(!orders.length||!Number.isSafeInteger(delayMs)||delayMs<0||delayMs>86400000)
    throw Error('Choose loaded Polymarket trades and a delay of up to one day.');
  const fixed=library?undefined:await catalogue(signal);
  const points:HistoryPoint[]=[];
  const seen=new Set<string>();
  for(const {t,key} of orders){
    const at=t+delayMs,id=key+':'+at;
    if(seen.has(id))continue;
    seen.add(id);
    try{
      const book=await matchedFrame(fixed,key,t,delayMs,signal);
      const bids=book.bids.slice(0,100).map(([p,n]):[string,string]=>[p,n]);
      const asks=book.asks.slice(0,100).map(([p,n]):[string,string]=>[p,n]);
      points.push(bids.length||asks.length?{key,at,state:'ok',journal:true,bids,asks}:
        {key,at,state:'gap',reason:'empty'});
    }catch{
      if(signal.aborted)throw Error('Journal read stopped. No partial export was retained.');
      points.push({key,at,state:'gap',reason:'unavailable'});
    }
  }
  if(signal.aborted)throw Error('Journal read stopped.');
  const instruments=[...new Set(orders.map(o=>o.key))].map(key=>({key,market:'combined',asset:key,outcome:key}));
  const raw=JSON.stringify({format:'pw-history/1',source:'Local recording',orders,instruments,points,delayMs});
  readHistory(raw);
  return raw;
}
