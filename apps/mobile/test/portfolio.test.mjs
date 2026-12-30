import test from 'node:test';
import assert from 'node:assert/strict';
import {compareDelays,runPortfolio} from '../src/insights/portfolio.mjs';
import {sampleHistory,laterSample} from '../src/insights/archive.mjs';

const policy={cash:'100',size:'10',sizing:'fixed',marketCap:'30',orderCap:'10',fees:'recorded'};
const seed=()=>JSON.parse(sampleHistory());
function trial(edit,options={}){
  const data=seed();
  edit(data);
  return runPortfolio(JSON.stringify(data),{...policy,...options});
}
const free={fees:'bps',bps:'0'};
function binary(){
  const x=seed();
  x.instruments[1].market=x.instruments[0].market;
  x.orders=[
    {id:'open',key:'2',t:1000,side:'buy',shares:'10'},
    {id:'exit',key:'2',t:2000,side:'sell',shares:'10'},
    {id:'other',key:'1',t:2000,side:'buy',shares:'10'},
  ];
  const point=(key,at,price,buy=true)=>({...x.points[0],key,at,receivedUs:at*1000,sourceUs:at*1000,
    bids:buy?[]:[[price,'10']],asks:buy?[[price,'10']]:[]});
  x.points=[point('2',2000,'0.61'),point('2',3000,'0.60',false),point('1',3000,'0.4')];
  return x;
}
test('F2 the same resting shares cannot fill both a NO sale and a complementary YES buy',()=>{
  for(const reverse of [false,true]){
    const x=binary();
    if(reverse)x.instruments.reverse();
    const r=runPortfolio(JSON.stringify(x),{...policy,...free},true);
    assert.deepEqual(r.lines.map(l=>l.filled),['10','10','0']);
    assert.equal(r.lines[2].reason,'depth');
    assert.equal(r.sizeTrials.find(t=>t.factor==='half').filled,3);
    assert.equal(r.endingCash,'99.9');
    x.points[2].asks=[['0.40','13'],['0.41','2']];
    const extra=runPortfolio(JSON.stringify(x),{...policy,...free});
    assert.equal(extra.lines[2].filled,'5');
    x.instruments[1].market='independent';
    assert.equal(runPortfolio(JSON.stringify(x),{...policy,...free}).filled,3);
  }
});
test('F2 local recording tokens do not imply pairing and disclose possible overlap',()=>{
  const x=binary();
  x.source='Local recording';
  x.points=x.points.map(({key,at,bids,asks})=>({key,at,state:'ok',journal:true,bids,asks}));
  const r=runPortfolio(JSON.stringify(x),{...policy,...free});
  assert.equal(r.filled,3);
  assert.ok(r.scope.some(t=>t.includes('pairing')&&t.includes('twice')));
});
test('F3 report late settlements without using them unless requested, including delay comparisons',()=>{
  const x=binary();
  x.orders=[x.orders[2]];
  x.settlements=[{key:'1',t:5000,payout:'0'}];
  const text=JSON.stringify(x),opts={...policy,...free};
  const r=runPortfolio(text,opts);
  assert.equal(r.settlementsAfterCutoff,1);
  assert.deepEqual([r.end,r.lower,r.upper],[3000,'-4','6']);
  const through={...opts,includeSettlements:true};
  const a=runPortfolio(text,through);
  assert.deepEqual([a.end,a.settlementsAfterCutoff,a.lower,a.upper,a.realized],[5000,0,'-4','-4','-4']);
  assert.throws(()=>runPortfolio(text,{...through,endMs:3000}));
  assert.throws(()=>runPortfolio(text,{...opts,includeSettlements:'false'}));
  x.delayMs=1500;
  const second=JSON.stringify(x);
  assert.equal(compareDelays(text,second,opts).delayTrial.settlementsAfterCutoff,1);
  assert.equal(compareDelays(text,second,through).delayTrial.end,5000);
  x.delayMs=4000;
  assert.equal(compareDelays(text,JSON.stringify(x),through).delayTrial.end,6000);
});
test('C2 a known binary payout settles the held opposite once at the same instant',()=>{
  const x=binary();
  x.orders=x.orders.slice(0,1);
  const run=()=>runPortfolio(JSON.stringify(x),{...policy,...free,endMs:4000});
  for(const payout of ['1','0']){
    x.settlements=[{key:'1',t:4000,payout}];
    const r=run();
    assert.equal(r.positions.length,0);
    assert.equal(r.settled,payout==='1'?'0':'10');
    assert.equal(r.lower,r.upper);
    assert.match(r.lines.find(l=>l.side==='settle'&&l.key==='2').reason,/complement/);
    x.settlements.push({key:'2',t:4000,payout:payout==='1'?'0':'1'});
    const explicit=run();
    assert.equal(explicit.lines.filter(l=>l.side==='settle').length,2);
    assert.equal(explicit.endingCash,r.endingCash);
  }
});
test('a complementary payout for an unheld token creates no phantom tie',()=>{
  const x=binary();
  x.orders=x.orders.slice(0,1);
  x.settlements=[{key:'2',t:4000,payout:'1'}];
  const r=runPortfolio(JSON.stringify(x),{...policy,...free,endMs:4000});
  assert.deepEqual([r.lines.length,r.tied,r.settled],[2,0,'10']);
});
test('F2 mirrored buying first leaves only the unused quantity for a later sale',()=>{
  const x=binary();
  x.orders[1].t=2200;
  x.orders[2].shares='6';
  x.points[1].at=3200;
  x.points[1].bids=[['0.600000000001','10']];
  x.points[2].asks=[['0.399999999999','10']];
  const report=()=>runPortfolio(JSON.stringify(x),{...policy,...free,sizing:'percent',size:'100'});
  assert.deepEqual(report().lines.map(l=>l.filled),['10','6','4']);
  x.points[1].bids=[['0.60','10']];
  assert.deepEqual(report().lines.map(l=>l.filled),['10','6','10']);
});
test('two delays use the same selections, one horizon and only equal fills for signed cost',()=>{
  const {delayTrial:p}=compareDelays(sampleHistory(),laterSample(),policy);
  assert.deepEqual([p.end,p.first.delayMs,p.second.delayMs],[6500,1000,1500]);
  assert.deepEqual([p.bothKnown,p.bothFilled,p.equalFills,p.extraCost],[4,4,2,'0.20128']);
  assert.equal(p.second.endingCash,'100.56187');
  const shuffled=JSON.parse(laterSample());
  shuffled.orders.reverse();shuffled.instruments.reverse();shuffled.points.reverse();
  assert.deepEqual(compareDelays(sampleHistory(),JSON.stringify(shuffled),policy).delayTrial,p);
  assert.equal(compareDelays(laterSample(),sampleHistory(),policy).delayTrial.extraCost,'-0.20128');
  const empty=compareDelays(sampleHistory(),laterSample(),{...policy,cash:'0.01'}).delayTrial;
  assert.equal(empty.extraCost,null);
  assert.equal(empty.equalFills,0);
  const guarded=compareDelays(sampleHistory(),laterSample(),{...policy,adverseCents:'1'}).delayTrial;
  assert.ok(guarded.firstOnly>0);
  assert.equal(guarded.bothKnown,4);
  assert.equal(guarded.second.missing,1);
});

test('delay comparison rejects a changed sample, cutoff, receipt or binding',()=>{
  for(const edit of [
    x=>{x.orders[0].t+=1;}, x=>{x.orders[0].side='sell';}, x=>{x.orders.reverse();x.orders.pop();},
    x=>{x.orders[0].price='0.34';}, x=>{x.orders[0].shares='2';}, x=>{x.instruments[0].outcome='no';},
    x=>{x.source='Meridian';}, x=>{x.settlements=[{key:'1',payout:'1',t:7900}];},
    x=>{x.points.push({...seed().points[0],asks:[['0.53','20']]});},
  ]){
    const x=JSON.parse(laterSample());edit(x);
    assert.throws(()=>compareDelays(sampleHistory(),JSON.stringify(x),policy));
  }
  assert.throws(()=>compareDelays(sampleHistory(),sampleHistory(),policy));
  assert.throws(()=>compareDelays(sampleHistory(),laterSample(),{...policy,endMs:6000}));
  assert.throws(()=>compareDelays(sampleHistory(),laterSample(),{...policy,delayMs:77}));
});

test('a supplied payout between the last arrivals uses one common comparison horizon',()=>{
  const io=[seed(),JSON.parse(laterSample())].map(x=>{
    x.orders=x.orders.slice(0,1);
    x.settlements=[{key:'1',payout:'1',t:2300}];
    return JSON.stringify(x);
  });
  const {delayTrial:p}=compareDelays(io[0],io[1],{...policy,...free});
  assert.equal(p.first.endingCash,'105.18');
  assert.equal(p.second.endingCash,'100');
  assert.equal(p.firstOnly,1);
  assert.equal(p.extraCost,null);
});
test('size comparisons hold the cohort constant and reset capital and depth',()=>{
  const sample=sampleHistory();
  const report=runPortfolio(sample,policy,true);
  assert.deepEqual(report.sizeTrials.map(r=>r.size),['5','10','20']);
  for(const trial of report.sizeTrials){
    const single=runPortfolio(sample,{...policy,size:trial.size});
    for(const key of ['orders','endingCash','lower','upper','fees','filled','partial','missing','skipped','peakBasis']){
      assert.equal(trial[key],single[key]);
    }
    assert.equal(trial.positions,single.positions.length);
    assert.equal(trial.missing,1);
  }
  assert.deepEqual(runPortfolio(sample,{...policy,size:'60',sizing:'percent'},true).sizeTrials.map(r=>r.size),['30','60']);
  assert.deepEqual(runPortfolio(sample,{...policy,size:'0.000000000001'},true).sizeTrials.map(r=>r.factor),['base','double']);
});
test('recorded outcome fees, partial inventory and missing coverage are distinct',()=>{
  const r=runPortfolio(sampleHistory(),policy);
  assert.deepEqual([r.orders,r.filled,r.partial,r.skipped,r.missing],[5,2,2,0,1]);
  assert.deepEqual(r.lines.map(l=>l.filled),['10','6','0','10','6']);
  assert.equal(r.lines.at(-1).reason,'inventory cap');
  assert.equal(r.lines[2].reason,'stale');
  assert.equal(r.fees,'0.38252');
  assert.equal(r.endingCash,'100.57748');
  assert.equal(r.adverse,'0.72252');
  assert.equal(r.peakBasis,'7.4774');
  assert.deepEqual(r.positions,[]);
  assert.equal(r.lower,r.upper);
  assert.deepEqual(trial(x=>{x.orders.reverse();x.points.reverse();}),r);
});

test('a point can never fill more than the observed depth, even if the timestamp changes',()=>{
  const r=trial(x=>{
    const [first]=x.orders;
    x.orders=[first,{...first,id:'b'},{...first,t:first.t+1,id:'c'}];
    x.points.push({...x.points[0],at:2001});
  },free);
  assert.equal(r.positions[0].shares,'14');
  assert.equal(r.purchases,'6.78');
  assert.equal(r.skipped,1);
  assert.equal(r.tied,1);
  assert.equal(r.lower,'-6.78');
  assert.equal(r.upper,'7.22');
});

test('cash, per-order and market caps include fees and apply across outcomes',()=>{
  const only=x=>{x.orders=x.orders.slice(0,2);};
  for(const limit of ['cash','orderCap','marketCap']){
    const r=trial(only,{[limit]:'1'});
    assert.ok(Number(r.lines[0].cost)<=1);
    assert.equal(r.lines[0].reason,'capital limit');
  }
  const r=trial(x=>{only(x);Object.assign(x.instruments[1],{market:'transit',outcome:'no'});},
    {...free,marketCap:'5'});
  assert.equal(r.lines[1].reason,'minimum shares');
  assert.equal(r.basis,'4.82');
  const t=trial(only,{...free,minBuy:'4'});
  assert.equal(t.positions.length,1);
  assert.equal(t.lines[1].reason,'minimum spend');
  assert.equal(t.positions[0].basis,t.purchases);
});

test('sales cannot be short or fund a same-clock buy',()=>{
  const r=trial(x=>{
    x.orders=[x.orders[0],x.orders[3],{...x.orders[1],t:4000}];
    Object.assign(x.points[1],{at:5000,receivedUs:5000000,sourceUs:4999999});
  },{...free,cash:'4.82'});
  assert.equal(r.tied,1);
  assert.equal(r.lines[2].reason,'capital limit');
  assert.equal(r.endingCash,'6.2');
  const sold=trial(x=>{x.orders=x.orders.slice(-1);});
  assert.equal(sold.lines[0].reason,'no inventory');
  assert.equal(sold.endingCash,'100');
});

test('fixed and scaled share sizing, price bounds and a missing fee schedule',()=>{
  const r=trial(x=>{x.orders=x.orders.slice(0,1);},{...free,size:'50',sizing:'percent'});
  assert.equal(r.positions[0].shares,'5');
  const b=trial(x=>{x.orders=x.orders.slice(0,1);},{...free,adverseCents:'1'});
  assert.equal(b.positions[0].shares,'8');
  assert.equal(b.lines[0].reason,'price limit');
  const m=trial(x=>{delete x.points[0].feeRate;delete x.points[0].minShares;});
  assert.equal(m.lines[0].reason,'unknown fee');
  const q=trial(x=>{delete x.orders[0].price;},{adverseCents:'5'});
  assert.equal(q.lines[0].reason,'missing reference');
  const z=trial(x=>{x.orders=x.orders.slice(0,1);},{fees:'bps',bps:'100'});
  assert.equal(z.fees,'0.0482');
  assert.equal(z.purchases,'4.8682');
});

test('recorded settlements never leak across the selected horizon',()=>{
  const withResult=x=>{
    x.orders=x.orders.slice(0,1);
    x.settlements=[{key:'1',t:3000,payout:'1'}];
  };
  const before=trial(withResult,free),after=trial(withResult,{...free,endMs:3000});
  assert.equal(before.upper,'5.18');
  assert.equal(before.realized,'0');
  assert.equal(before.settled,'0');
  assert.equal(after.settled,'10');
  assert.equal(after.realized,'5.18');
  assert.equal(after.lower,after.upper);
  assert.throws(()=>trial(x=>{withResult(x);x.settlements.push(...x.settlements);}));
  const settled=trial(x=>{x.settlements=[{key:'1',t:5000,payout:'0'}];});
  assert.equal(settled.lines.find(l=>l.id==='fill3').reason,'closed market');
});

test('cutoffs, freshness, bounds and precision',()=>{
  const r=trial(()=>{},{...free,endMs:2000});
  assert.equal(r.afterCutoff,4);
  assert.equal(r.orders,1);
  assert.equal(r.fees,'0');
  assert.equal(trial(()=>{},{maxAgeMs:30}).missing,5);
  assert.equal(trial(()=>{},{delayMs:1}).missing,5);
  for(const invalid of [{cash:1},{cash:'0'},{size:'-1'},{sizing:'percent',size:'101'},
    {marketCap:'NaN'},{fees:'bps'},{bps:'10'},{fees:'bps',bps:'10001'},{delayMs:-1},
    {adverseCents:'100.1'},{endMs:0},{maxAgeMs:4000},{maxAgeMs:0}]){
    assert.throws(()=>trial(()=>{},invalid));
  }
  assert.throws(()=>trial(x=>{x.orders=[];}));
});
test('repeated partial exits release all remaining basis including rounding dust',()=>{
  const r=trial(x=>{
    x.orders=[x.orders[0],...Array.from({length:3},(_,i)=>({...x.orders[3],id:'p'+i,shares:'1'}))];
    x.orders[0].shares='3';x.points[0].asks=[['0.48','1'],['0.49','2']];
  },{sizing:'percent',size:'100'});
  assert.equal(r.basis,'0');
  assert.equal(r.positions.length,0);
  assert.equal(r.realized,r.lower);
  assert.equal(r.realized,r.upper);
});
