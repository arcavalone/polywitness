import {priceDifference} from './marketSignals.mjs';

export const marketUrl='https://gamma-api.polymarket.com/markets?active=true&closed=false&order=volume24hr&ascending=false&limit=50';

function price(value,min=0,max=1){
  if(typeof value!=='number'&&(typeof value!=='string'||!/^-?\d{1,16}(\.\d{1,32})?$/.test(value)))return null;
  const n=Number(value);
  return Number.isFinite(n)&&min<=n&&n<=max?n:null;
}
function pair(raw){
  let items=raw;
  if(typeof raw==='string'&&raw.length<=2000){
    try{items=JSON.parse(raw);}catch{return null;}
  }
  return Array.isArray(items)&&items.length===2?items:null;
}
function label(value){
  if(typeof value!=='string')return '';
  const clean=value.replace(/[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\u{e0000}-\u{e007f}]/gu,'');
  return clean.trim().slice(0,160).replace(/[\ud800-\udfff]/gu,'');
}
function date(text){
  if(typeof text!=='string'||!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$/.test(text))return null;
  const t=Date.parse(text);
  return Number.isFinite(t)&&new Date(t).toISOString().slice(0,19)===text.slice(0,19)?t:null;
}
export function normalizeMarkets(items,at){
  if(!Array.isArray(items)||items.length>50||!Number.isSafeInteger(at)||at<=0||at>8640000000000000)
    throw Error('Expected a bounded market page and observation time.');
  const byId=new Map(),duplicates=new Set(),seen=new Set();
  for(const r of items){
    if(typeof r?.conditionId!=='string'||
      !/^0x[a-f0-9]{64}$/i.test(r.conditionId))continue;
    const id=r.conditionId.toLowerCase();
    if(seen.has(id)){duplicates.add(id);continue;}
    seen.add(id);
    if(r.active!==true||r.closed!==false)continue;
    const title=label(r.question),outcomes=pair(r.outcomes)?.map(label),prices=pair(r.outcomePrices);
    if(!title||!outcomes?.every(Boolean)||outcomes[0]===outcomes[1])continue;
    const bid=price(r.bestBid),ask=price(r.bestAsk);
    const spread=bid!==null&&ask!==null&&bid>0&&ask<1&&ask>bid?priceDifference(ask,bid):null;
    const p=price(prices?.[0]);
    const q=price(prices?.[1]);
    const good=p!==null&&q!==null&&Math.abs(p+q-1)<=.01;
    const change=value=>{
      const d=price(value,-1,1);
      return good&&d!==null&&p-d>=-1e-8&&p-d<=1.00000001?d:null;
    };
    const end=date(r.endDate);
    byId.set(id,{id,title,outcome:outcomes[0],price:good?p:null,
      move:change(r.oneDayPriceChange),hour:change(r.oneHourPriceChange),
      start:date(r.startDate),week:price(r.volume1wk,0,1e15),
      volume:price(r.volume24hr,0,1e15),liquidity:price(r.liquidityNum,0,1e15),
      spread,end,overdue:end!==null&&end<at});
  }
  for(const id of duplicates)byId.delete(id);
  return {at,rows:[...byId.values()],received:items.length,excluded:items.length-byId.size};
}
export function orderMarkets(board,{view='move',search='',minVolume=0,favorites}={}){
  if(!['end','move','volume','spread'].includes(view)||!Number.isFinite(minVolume)||minVolume<0)
    throw Error('Check the market filters.');
  const value=v=>view==='move'&&v.move!==null?Math.abs(v.move):v[view];
  const rows=board.rows.filter(v=>(!minVolume||(v.volume!==null&&v.volume>=minVolume))&&
    (!favorites||favorites.includes(v.id))&&v.title.toLowerCase().includes(search.trim().toLowerCase())&&
    (view!=='end'||(v.end!==null&&!v.overdue)));
  return rows.sort((a,b)=>{
    const x=value(a),y=value(b);
    if(x===null||y===null)return Number(x===null)-Number(y===null);
    return view==='end'?x-y:y-x;
  });
}
export function sampleMarkets(){
  const at=Date.UTC(2026,4,11,12);
  return normalizeMarkets([
    ['Will the city approve transit funding?',.62,.14,210500,1],
    ['Will the harbor reopen in June?',.31,-.09,138000,23],
    ['Will the solar park break ground this year?',.75,.04,41000,216],
    ['Will the library open on Sundays?',.52,null,24400,5],
  ].map(([question,p,oneDayPriceChange,volume24hr,n],i)=>({
    active:true,closed:false,conditionId:'0x'+String(i?i+4:1).repeat(64),question,
    outcomes:['Yes','No'],outcomePrices:[p,1-p],oneDayPriceChange,volume24hr,
    oneHourPriceChange:[.06,.04,-.02,null][i],
    startDate:new Date(at-(i===3?2:15)*86400000).toISOString(),
    volume1wk:[520000,800000,390000,26000][i],
    bestBid:p-.01,bestAsk:p+.01*(i+1),liquidityNum:volume24hr/4,
    endDate:new Date(at+n*86400000).toISOString(),
  })),at);
}

// The profile can have observations later than the market page. Do not
// attribute those to the earlier page, or join by similar question text.
export function marketActivity(board,wallets,demo){
  const linked=new Map(board.rows.map(m=>[m.id,[]]));
  for(const w of wallets){
    if(w.demo!==demo||w.site!=='polymarket'||!Number.isSafeInteger(w.asOf))continue;
    for(const e of w.activity){
      const f=e.replay;
      if(!f||typeof f.condition!=='string'||!Number.isSafeInteger(e.ms)||e.ms<=0||
        e.ms>w.asOf||e.ms>board.at||!['buy','sell'].includes(f.side))continue;
      const list=linked.get(f.condition.toLowerCase());
      if(!list)continue;
      const shares=price(f.shares,0,1e12),p=price(f.price);
      list.push({wallet:w,at:e.ms,side:f.side,detail:e.detail,
        size:shares>0&&p>0&&p<1?shares*p:null});
    }
  }
  for(const list of linked.values())list.sort((a,b)=>b.at-a.at);
  return linked;
}
