// One self-financed, long-only account. Prices, rates and shares have 12
// decimal places each. Cash retains all 48 places of q * rate * p * (1-p).
import {readHistory} from './archive.mjs';
import {decimalField,integer,shape} from './portable.mjs';

const S=10n**12n;
const perShare=S*S*S;
const min=(a,b)=>a<b?a:b;
const max=(a,b)=>a>b?a:b;
function exact(s,limit){
  decimalField(s,limit);
  const [whole,fraction='']=s.split('.');
  return BigInt(whole)*S+BigInt(fraction.padEnd(12,'0'));
}
function display(x,digits=48){
  const str=(x<0n?-x:x).toString().padStart(digits+1,'0');
  const f=str.slice(-digits).replace(/0+$/,'');
  return (x<0n?'-':'')+str.slice(0,-digits)+(f?'.'+f:'');
}
const usd=x=>display(x);
function settings(x,defaultDelay){
  shape(x,['cash','size','sizing','marketCap','orderCap','fees'],
    ['bps','delayMs','minShares','minBuy','adverseCents','endMs','maxAgeMs','includeSettlements']);
  const start=exact(x.cash)*perShare,cap=exact(x.marketCap)*perShare;
  const order=exact(x.orderCap)*perShare;
  const size=exact(x.size,x.sizing==='percent'?100:1e12);
  if(!start||!size||!cap||!order||!['fixed','percent'].includes(x.sizing))
    throw Error('Use positive funds, limits and size. A percentage cannot exceed 100.');
  if(!['recorded','bps'].includes(x.fees)||(x.fees==='recorded'&&x.bps!==undefined))
    throw Error('Choose recorded terms or an explicit fee assumption.');
  const delay=integer(x.delayMs??defaultDelay,86400000);
  const bps=x.fees==='bps'?exact(x.bps,10000):null;
  const adverse=x.adverseCents===undefined?null:exact(x.adverseCents,100);
  const minimum=exact(x.minShares??'0'),minBuy=exact(x.minBuy??'0')*perShare;
  const age=integer(x.maxAgeMs??3000,3000);
  if(!age)throw Error('Select a positive freshness limit.');
  return {start,cap,order,size,delay,bps,adverse,minimum,minBuy,age};
}

// Only the two distinct outcome tokens bound to the same binary market
// share liquidity. A journal's combined cost cap is not a market binding.
function complements(x){
  const groups=new Map(),other=new Map();
  if(x.source==='Local recording')return other;
  for(const {market,key} of x.instruments){
    if(!groups.has(market))groups.set(market,[]);
    groups.get(market).push(key);
  }
  for(const keys of groups.values()){
    if(keys.length!==2)continue;
    other.set(keys[0],keys[1]);
    other.set(keys[1],keys[0]);
  }
  return other;
}

function horizon(x,options,last){
  if(options.includeSettlements!==undefined&&typeof options.includeSettlements!=='boolean')
    throw Error('Choose whether to include recorded settlements.');
  if(options.includeSettlements){
    if(options.endMs!==undefined)throw Error('Choose one cutoff for recorded settlements.');
    return Math.max(last,...(x.settlements??[]).map(s=>s.t));
  }
  return integer(options.endMs??last);
}

function sweep({p,buy,wanted,budget,used,order,cfg,opposite}){
  const rate=cfg.bps===null?exact(p.feeRate,.25):null;
  const ref=order.price===undefined?null:exact(order.price);
  let notional=0n,fees=0n,taken=0n,reason='depth';
  const consumed=[];
  for(const [quote,displayed] of buy?p.asks:p.bids){
    const price=exact(quote);
    const adverse=ref===null?null:buy?price-ref:ref-price;
    if(cfg.adverse!==null&&adverse*100n>cfg.adverse){reason='price limit';break;}
    // Use the lexically first token for both views of one resting level.
    const id=opposite&&opposite<order.key
      ? opposite+':'+(buy?'sell':'buy')+':'+(S-price)
      : order.key+':'+order.side+':'+price;
    // No inferred replenishment. Across the run, the quantity taken at this
    // price and side cannot exceed the largest displayed quantity observed.
    const available=exact(displayed)-(used.get(id)??0n);
    if(available<=0n)continue;
    const unit=price*S*S;
    const fee=rate===null?price*cfg.bps*(S/10000n):price*(S-price)*rate;
    const request=min(available,wanted-taken);
    const qty=buy?min(request,budget/(unit+fee)):request;
    if(qty){
      consumed.push([id,qty]);
      taken+=qty;
      notional+=qty*unit;
      fees+=qty*fee;
      if(buy)budget-=qty*(unit+fee);
    }
    if(taken===wanted)break;
    if(qty<request){reason='capital limit';break;}
  }
  const cost=buy?notional+fees:fees-notional;
  const benchmark=ref===null?null:ref*taken*S*S;
  const worse=benchmark===null?null:cost-(buy?benchmark:-benchmark);
  return {cost,taken,fees,notional,worse,consumed,reason};
}

export function runPortfolio(text,options,compareSizes=false){
  const x=readHistory(text);
  const base=account(x,options);
  if(!compareSizes)return base;
  const size=exact(options.size),cap=(options.sizing==='percent'?100n:10n**12n)*S;
  const trials=[];
  for(const quantity of [size%2n===0n?size/2n:0n,size,size*2n]){
    if(!quantity||quantity>cap)continue;
    const factor=quantity===size?'base':quantity<size?'half':'double';
    const policy={...options,size:display(quantity,12)};
    // A separate cash balance and depth budget for each counterfactual.
    const r=quantity===size?base:account(x,policy);
    trials.push({factor,size:policy.size,sizing:policy.sizing,orders:r.orders,filled:r.filled,
      partial:r.partial,skipped:r.skipped,missing:r.missing,fees:r.fees,peakBasis:r.peakBasis,
      capitalLimited:r.lines.filter(l=>l.reason==='capital limit').length,
      endingCash:r.endingCash,positions:r.positions.length,lower:r.lower,upper:r.upper});
  }
  return {...base,sizeTrials:trials};
}

// Only compare two observations of the same choices, including payout evidence.
// Explicit fields make this independent of JSON object and row ordering.
function cohort(x){
  const ordered=(rows,fields)=>rows.map(r=>JSON.stringify(fields.map(k=>r[k]))).sort();
  return JSON.stringify([x.source,
    ordered(x.instruments,['key','market','asset','outcome']),
    ordered(x.orders,['id','key','t','side','shares','price']),
    ordered(x.settlements??[],['key','t','payout'])]);
}

function compatiblePoints(a,b){
  const evidence=new Map(),arrivals=new Map();
  for(const p of [...a.points,...b.points]){
    const receipt=p.key+':'+(p.journal?p.at:p.receivedUs);
    const id=p.key+':'+p.at;
    const detail=JSON.stringify([p.state,p.sourceUs,p.receivedUs,p.bids,p.asks,p.feeRate,p.minShares]);
    if(arrivals.has(id)&&arrivals.get(id)!==detail)return false;
    arrivals.set(id,detail);
    if(p.state!=='ok')continue;
    if(evidence.has(receipt)&&evidence.get(receipt)!==detail)return false;
    evidence.set(receipt,detail);
  }
  return true;
}

// Cost fields originate in display() and may contain a full 48-place product.
function amountUnits(text){
  const [whole,fraction='']=text.replace(/^-/,'').split('.');
  return (text[0]==='-'?-1n:1n)*BigInt(whole+fraction.padEnd(48,'0'));
}
function totals(r){
  const {delayMs,orders,covered,filled,partial,skipped,missing,fees,endingCash,lower,upper}=r;
  return {delayMs,orders,covered,filled,partial,skipped,missing,fees,endingCash,lower,upper,
    positions:r.positions.length};
}
export function compareDelays(first,second,options){
  const a=readHistory(first), b=readHistory(second);
  const one=a.delayMs??0,two=b.delayMs??0;
  if(!a.orders.length||cohort(a)!==cohort(b))
    throw Error('Use the same source, tokens, orders and settlements at both delays.');
  if(one===two||options?.delayMs!==undefined&&options.delayMs!==one)
    throw Error('Use two different arrival delays. Keep the first delay unchanged.');
  if(!compatiblePoints(a,b))throw Error('The histories disagree on a shared book observation.');
  const last=Math.max(...a.orders.map(o=>o.t))+Math.max(one,two);
  const end=horizon(a,options,last);
  if(end<last)throw Error('Include all orders at both delays before comparing.');
  const r=account(a,{...options,delayMs:one},end);
  const other=account(b,{...options,delayMs:two},end);
  const later=new Map(other.lines.filter(l=>l.side!=='settle').map(l=>[l.id,l]));
  let bothKnown=0,bothFilled=0,equalFills=0,cost=0n,firstOnly=0,secondOnly=0;
  for(const x of r.lines){
    if(x.side==='settle')continue;
    const y=later.get(x.id);
    if(x.state==='unknown'||y.state==='unknown')continue;
    bothKnown++;
    if(x.filled==='0'||y.filled==='0'){
      if(x.filled!=='0')firstOnly++;
      if(y.filled!=='0')secondOnly++;
      continue;
    }
    bothFilled++;
    if(x.filled===y.filled){
      equalFills++;
      cost+=amountUnits(y.cost)-amountUnits(x.cost);
    }
  }
  const delayTrial={end,settlementsAfterCutoff:r.settlementsAfterCutoff,first:totals(r),second:totals(other),bothKnown,bothFilled,
    firstOnly,secondOnly,equalFills,extraCost:equalFills?usd(cost):null};
  return {...r,delayTrial,scope:[...r.scope,
    'Common end and selection. Extra cost is the second run less the first, including fees, for identical nonzero quantities only. Gaps affect subsequent inventory.']};
}

function account(x,options,commonEnd){
  if(!x.orders.length)throw Error('This history has no identified orders to replay.');
  if(x.source==='Local recording'&&options?.maxAgeMs!==undefined)
    throw Error('This journal has no individual quote times to filter.');
  const cfg=settings(options,x.delayMs??0);
  const markets=new Map(x.instruments.map(i=>[i.key,i.market]));
  const opposite=complements(x);
  const points=new Map(x.points.map(p=>[p.key+':'+p.at,p]));
  const orders=x.orders.map(o=>({...o,arrival:integer(o.t+cfg.delay)}));
  const end=commonEnd??horizon(x,options,Math.max(...orders.map(o=>o.arrival)));
  const events=orders.filter(o=>o.arrival<=end);
  if(!events.length)throw Error('No orders arrived by the selected cutoff.');
  const count=events.length;
  const recorded=new Set((x.settlements??[]).map(s=>s.key));
  let settlementsAfterCutoff=0;
  for(const s of x.settlements??[]){
    if(s.t>end){settlementsAfterCutoff++;continue;}
    events.push({...s,id:'settled-'+s.key,side:'settle',arrival:s.t});
    const mate=opposite.get(s.key);
    if(mate&&!recorded.has(mate)){
      events.push({key:mate,id:'settled-'+mate,side:'settle',arrival:s.t,
        payout:s.payout==='1'?'0':'1',complement:true});
    }
  }
  // For tied clocks, pre-existing sales precede buying. New proceeds cannot
  // finance another order at that same time. IDs break any remaining ties.
  const priority={settle:0,sell:1,buy:2};
  events.sort((a,b)=>a.arrival-b.arrival||priority[a.side]-priority[b.side]||
    (a.id===b.id?0:a.id<b.id?-1:1));
  const used=new Map(),holdings=new Map(),byMarket=new Map(),closed=new Set();
  const lines=[];
  let cash=cfg.start,available=cash,basis=0n,peak=0n,lowest=cash;
  let fees=0n,realized=0n,worse=0n,benchmarked=0,covered=0,tied=0,clock=-1;
  let buyOut=0n,saleIn=0n,paidOut=0n;
  for(const o of events){
    const {key,side,arrival,id}=o,market=markets.get(key);
    const held=holdings.get(key)??{qty:0n,basis:0n};
    const committed=byMarket.get(market)??0n;
    const row={key,market,id,side,arrival};
    const skip=(reason,missing=false)=>lines.push({...row,state:missing?'unknown':'skipped',reason,
      filled:'0',cash:usd(cash),cost:'0',fees:'0',realized:'0',adverse:null});
    if(side==='settle'){
      closed.add(key);
      if(o.complement&&!held.qty)continue;
    }
    if(clock!==arrival){clock=arrival;available=cash;}else tied++;
    if(side==='settle'){
      const proceeds=held.qty*exact(o.payout)*S*S;
      cash+=proceeds;paidOut+=proceeds;
      realized+=proceeds-held.basis;
      basis-=held.basis;byMarket.set(market,committed-held.basis);
      holdings.delete(key);
      lines.push({...row,state:'settled',reason:o.complement?'complement of recorded payout':null,filled:display(held.qty,12),cash:usd(cash),
        cost:usd(-proceeds),fees:'0',realized:usd(proceeds-held.basis),adverse:null});
      continue;
    }
    const buy=side==='buy';
    const size=options.sizing==='fixed'?cfg.size:exact(o.shares)*cfg.size/(100n*S);
    row.requested=display(size,12);
    if(closed.has(key)){skip('closed market');continue;}
    if(!size){skip('below precision');continue;}
    const p=points.get(key+':'+arrival);
    if(!p||p.state==='gap'){skip(p?.reason??'missing time',true);continue;}
    if(!p.journal&&p.sourceUs<(arrival-cfg.age)*1000){skip('stale',true);continue;}
    covered++;
    if(cfg.bps===null&&p.feeRate===undefined){skip('unknown fee',true);continue;}
    if(cfg.adverse!==null&&o.price===undefined){skip('missing reference',true);continue;}
    const wanted=buy?size:min(size,held.qty);
    const budget=min(available,min(cfg.order,cfg.cap-committed));
    if(!wanted){skip('no inventory');continue;}
    if(buy&&!budget){skip('capital limit');continue;}
    const limit=max(cfg.minimum,exact(p.minShares??'0'));
    if(wanted<limit){skip('minimum shares');continue;}
    const f=sweep({p,buy,wanted,budget,used,order:o,cfg,opposite:opposite.get(key)});
    if(!f.taken){skip(f.reason);continue;}
    if(f.taken<limit||buy&&f.notional<cfg.minBuy){skip(f.taken<limit?'minimum shares':'minimum spend');continue;}
    for(const [price,qty] of f.consumed)used.set(price,(used.get(price)??0n)+qty);
    cash-=f.cost;
    fees+=f.fees;
    if(f.worse!==null){worse+=f.worse;benchmarked++;}
    const released=buy?0n:held.basis*f.taken/held.qty;
    const gain=buy?0n:-f.cost-released;
    realized+=gain;
    const change=buy?f.cost:-released;
    if(buy){available-=f.cost;buyOut+=f.cost;}else saleIn-=f.cost;
    basis+=change;peak=max(basis,peak);lowest=min(cash,lowest);
    byMarket.set(market,committed+change);
    holdings.set(key,{qty:held.qty+(buy?f.taken:-f.taken),basis:held.basis+change});
    if(cash<0n||available<0n||basis<0n||committed+change>cfg.cap||cash+basis!==cfg.start+realized)
      throw Error('Account invariant failed. Results withheld.');
    lines.push({...row,state:f.taken===size?'filled':'partial',
      reason:f.taken===size?null:f.taken<wanted?f.reason:'inventory cap',
      filled:display(f.taken,12),cash:usd(cash),cost:usd(f.cost),fees:usd(f.fees),
      realized:usd(gain),adverse:f.worse===null?null:usd(f.worse)});
  }
  let open=0n,heldBasis=0n;
  const positions=[];
  for(const [key,v] of holdings){
    open+=v.qty;heldBasis+=v.basis;
    if(v.qty)positions.push({key,shares:display(v.qty,12),basis:usd(v.basis)});
  }
  if(heldBasis!==basis||cash+basis!==cfg.start+realized||cash!==cfg.start-buyOut+saleIn+paidOut)
    throw Error('Cash or holdings did not balance. Results withheld.');
  const lower=cash-cfg.start;
  return {source:x.source,delayMs:cfg.delay,end,orders:count,afterCutoff:x.orders.length-count,settlementsAfterCutoff,
    covered,tied,filled:lines.filter(l=>l.state==='filled').length,
    partial:lines.filter(l=>l.state==='partial').length,skipped:lines.filter(l=>l.state==='skipped').length,
    missing:lines.filter(l=>l.state==='unknown').length,startingCash:usd(cfg.start),endingCash:usd(cash),
    peakBasis:usd(peak),lowestCash:usd(lowest),basis:usd(basis),fees:usd(fees),
    purchases:usd(buyOut),sales:usd(saleIn),settled:usd(paidOut),realized:usd(realized),
    benchmarked,adverse:benchmarked?usd(worse):null,positions,lower:usd(lower),upper:usd(lower+open*perShare),
    lines,scope:[
      'Only the supplied selections are replayed. Missing orders have no simulated cash effect. Results are conditional on coverage.',
      'No starting inventory or borrowing. Average cost includes buy fees. The cap applies to remaining basis across outcomes in a market.',
      'Price levels are consumed across the run. Only observed size above prior consumption is available again.',
      ...(x.source==='Local recording'?['Outcome pairing is unknown in this recording. Opposite tokens may count the same liquidity twice.']:[]),
      ...(opposite.size?['Two tokens bound to the same binary market share complementary depth and payouts.']:[]),
      ...(settlementsAfterCutoff?['Recorded payouts after the cutoff excluded from the ledger · '+settlementsAfterCutoff]:[]),
      'Same-time sales use existing inventory. Proceeds are available at the next timestamp. Reference cost compares only executed shares.',
      'The range values each open share at zero or one dollar. No future resolution, queue position or exit liquidity is inferred.',
    ]};
}
