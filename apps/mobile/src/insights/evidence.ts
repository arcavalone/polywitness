import type {Evidence, Wallet} from '../types';

export type Baseline = Pick<Wallet,'address'|'demo'|'site'|'metric'|'unit'|'asOf'|'value'|'exact'|'evidence'|'failedParts'>
  & {comparedAt?:number;venueAsOf?:number};
export const factors = ['realized','unrealized','paid','refund','maker','taker','reward','balance'] as const;
export type Factor = typeof factors[number];
export const labels:Record<Factor,string> = {
  realized:'Realized PnL', unrealized:'Open position PnL', paid:'Fees paid', refund:'Fee refunds',
  maker:'Maker rebates', taker:'Taker rebates',reward:'Rewards',balance:'Account value incl. vaults',
};

export function identity(w:Pick<Wallet,'address'|'site'|'demo'>) {
  const address=w.site==='pumpfun'?w.address:w.address.toLowerCase();
  return [w.demo?'demo':'public',w.site,address].join(':');
}
export function baseline(w:Wallet):Baseline {
  const {site,address,demo,asOf,metric,unit,value,exact,evidence,failedParts}=w;
  return {site,address,demo,asOf,metric,unit,value,exact,evidence,failedParts,
    ...(w.venueAsOf!==undefined?{venueAsOf:w.venueAsOf}:{})};
}

// Work in integer units. Preserve the venue's original decimals until the last step.
function scaled(value:string|undefined, digits:number):bigint|null {
  if (value===undefined || value.length>90) return null;
  const m=/^([+-]?)(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i.exec(value);
  if(!m || Math.abs(Number(m[4]??0))>90) return null;
  const shift=digits+Number(m[4]??0)-(m[3]?.length??0);
  const raw=BigInt(m[2]+(m[3]??''));
  const divisor=10n**BigInt(Math.abs(shift));
  const n=shift>=0 ? raw*divisor : (raw+divisor/2n)/divisor;
  return m[1]==='-' ? -n : n;
}
export function validEvidence(w:Baseline) {
  if(w.venueAsOf!==undefined&&(w.site!=='polymarket'||w.demo||!Number.isSafeInteger(w.venueAsOf)||
    w.venueAsOf<1e12||w.venueAsOf>w.asOf))return false;
  if (w.exact!==undefined && (typeof w.exact!=='string' || scaled(w.exact,9)===null ||
      w.value===null || Number(w.exact)!==w.value)) return false;
  if(w.evidence===undefined)return true;
  if(!w.evidence || typeof w.evidence!=='object' || Array.isArray(w.evidence))return false;
  return Object.entries(w.evidence).every(([name,v])=>factors.some(k=>k===name) &&
    typeof v==='string' && scaled(v,9)!==null && Math.abs(Number(v))<=1e15);
}
function whole(w:Baseline, precision:number) {
  return w.value===null ? null : scaled(w.exact??String(w.value),precision);
}
function diff(left:bigint|null,right:bigint|null,precision:number) {
  if(left===null||right===null)return null;
  const change=right-left;
  return Number(change)/10**precision;
}
function component(w:Baseline,k:keyof Evidence) {
  const amount=scaled(w.evidence?.[k],6);
  // Polymarket reports fees as a signed debit. Display cost magnitudes consistently.
  return k==='paid'&&amount!==null ? -amount : amount;
}
// The components of two snapshots can be off by the same amount. A zero
// change residual alone would miss both discrepancies.
export function checkReading(w:Baseline) {
  if(w.site!=='polymarket'||!validEvidence(w))return null;
  const pnl=whole(w,6),realized=component(w,'realized'),open=component(w,'unrealized');
  const gap=pnl===null||realized===null||open===null?null:pnl-realized-open;
  const exact=(x:bigint|null)=>{
    if(x===null)return null;
    const n=x<0n?-x:x;
    return (x<0n?'-':'')+String(n/1000000n)+'.'+String(n%1000000n).padStart(6,'0');
  };
  return {gap:exact(gap),feeDebit:exact(component(w,'paid')),
    status:gap===null?'missing':gap!==0n?'mismatch':w.failedParts?.length?'partial':'consistent'};
}
export function explain(old:Baseline|undefined, fresh:Wallet) {
  if(!old || old.asOf>=fresh.asOf || old.metric!==fresh.metric || old.unit!==fresh.unit ||
    identity(old)!==identity(fresh) || !validEvidence(old) || !validEvidence(fresh))return null;
  const precision=fresh.unit==='SOL'?9:6;
  const first=whole(old,precision), last=whole(fresh,precision);
  const rows=factors.filter(k=>fresh.site==='polymarket'? k!=='balance':
    fresh.site==='hyperliquid' && k==='balance').map(k=>{
    const a=component(old,k), b=component(fresh,k);
    return {k,label:labels[k],from:a===null?null:Number(a)/1e6,to:b===null?null:Number(b)/1e6,
      delta:diff(a,b,6)};
  });
  const r0=component(old,'realized'),r1=component(fresh,'realized');
  const u0=component(old,'unrealized'),u1=component(fresh,'unrealized');
  const remainder=fresh.site==='polymarket' && first!==null && last!==null &&
    r0!==null && r1!==null && u0!==null && u1!==null ? Number(last-first-(r1-r0)-(u1-u0))/1e6 : null;
  const dated=old.venueAsOf!==undefined&&fresh.venueAsOf!==undefined;
  const begin=dated?old.venueAsOf!:old.asOf;
  const end=dated?fresh.venueAsOf!:fresh.asOf;
  const clock=dated?(begin<end?'venue':'unordered'):'device';
  const events=fresh.activity.filter(e=>e.ms!==undefined&&e.ms>begin&&e.ms<=end)
    .sort((a,b)=>b.ms!-a.ms!);
  const mismatched=fresh.site==='polymarket'&&[old,fresh].some(p=>checkReading(p)?.status==='mismatch');
  return {old, fresh, delta:diff(first,last,precision),rows,remainder,events,clock,begin,end,mismatched,
    incomplete:!!(old.failedParts?.length||fresh.failedParts?.length) || first===null || last===null};
}

export function sampleBaseline(w:Wallet):Baseline|undefined {
  if(!w.demo || w.asOf!==Date.UTC(2026,4,11,12) || w.exact===undefined ||
    !['Sample A','Sample B'].includes(w.address) || (w.site!=='pumpfun'&&!w.evidence))return;
  const first=w.address==='Sample A';
  const current=w.series.all;
  const value=current?.at(-2)??(first?12:8);
  const evidence=w.site==='polymarket' ? first ?
    {realized:'118',unrealized:'23',paid:'-3.20',refund:'0.20',maker:'1.04',taker:'0',reward:'1'} :
    {realized:'-45',unrealized:'27',paid:'-2.31',refund:'0',maker:'0.54',taker:'0.11',reward:'0.25'} :
    w.site==='hyperliquid'?{balance:first?'5141':'3056'}:undefined;
  return {...baseline(w), asOf:w.asOf-86400000, value, exact:String(value),evidence};
}

// Replace only a strictly older observation. Loading another activity page is not a refresh.
export function capture(previous:Baseline[],known:Wallet[],next:Wallet,retained:Wallet[]) {
  const id=identity(next);
  const still=new Set(retained.map(identity));
  const history=previous.filter(w=>still.has(identity(w)));
  const old=known.find(w=>identity(w)===id);
  if(!old||old.asOf===next.asOf)return history;
  if(old.asOf>next.asOf)return history.filter(w=>identity(w)!==id);
  // A quick second refresh should not erase the change since the last visit.
  // Use the first comparison time so repeated refreshes cannot pin it forever.
  const prior=history.find(w=>identity(w)===id);
  if(prior && next.asOf-(prior.comparedAt??old.asOf)<3600000)
    return history.map(w=>w===prior?{...prior,comparedAt:prior.comparedAt??old.asOf}:w);
  return [{...baseline(old),comparedAt:next.asOf},...history.filter(w=>identity(w)!==id)].slice(0,38);
}
