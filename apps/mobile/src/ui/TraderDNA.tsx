import React,{useState} from 'react';
import {View} from 'react-native';
import {compareTrades,profileTrades,type TradeProfile,type TradeRow} from '../insights/dna.mjs';
import {Choices,Panel,Rule,T,s,useColors} from './controls';
import {performanceReport} from '../insights/discovery.mjs';
import {DataLine,Link,Pair,Subhead} from './layout';
import {amount} from './history';
import type {MainProps} from './index';
import type {Wallet,Period} from '../types';

function rows(w:Wallet):TradeRow[]{
  const fills:TradeRow[]=[];
  for(const event of w.activity){
    if(event.replay && event.ms!==undefined){
      const {asset,side,shares,price,condition}=event.replay;
      fills.push({ms:event.ms,asset,side,shares,price,condition,title:event.title});
      if(fills.length===10000)break;
    }
  }
  return fills;
}

function money(n:string|null){
  if(n===null)return 'Unknown';
  return Number(n)>0&&Number(n)<0.01?'Under $0.01':amount(Number(n),'USD');
}
const hour=(h:number)=>String(h).padStart(2,'0');
function span(a:number,b:number){
  const day=(n:number)=>new Date(n).toISOString().slice(0,10);
  const time=(n:number)=>new Date(n).toISOString().slice(11,19);
  return day(a)+' '+time(a)+' – '+(day(a)===day(b)?'':day(b)+' ')+time(b)+' UTC';
}

function Hours({profile:p}:{profile:TradeProfile}){
  const c=useColors();
  const peaks=p.hourlyUtc.flatMap((count,h)=>count===p.peakHourCount?[hour(h)]:[]);
  return <Panel>
    <Subhead title="Trading hours" detail="Fills by hour of day in UTC"/>
    <View accessible accessibilityLabel={p.hourlyUtc.map((n,h)=>hour(h)+' hours, '+n+' fills').join('. ')}
      style={{flexDirection:'row',gap:3,height:86,alignItems:'flex-end'}}>
      {p.hourlyUtc.map((n,h)=><View key={h} style={{flex:1,minWidth:0,borderRadius:2,
        height:n?Math.max(3,n*86/p.peakHourCount):1,backgroundColor:!n?c.line:n===p.peakHourCount?c.blue:c.muted}}/>)}
    </View>
    <View style={s.split}>{['00','06','12','18','23'].map(h=><T key={h} small>{h}</T>)}</View>
    <T>{peaks.length===1?'Most active from '+peaks[0]+':00 to '+peaks[0]+':59 UTC':
      peaks.length+' hours tied for most active'} ({p.peakHourCount} {p.peakHourCount===1?'fill':'fills'})</T>
  </Panel>;
}

function Flow({p}:{p:TradeProfile}){
  const c=useColors();
  return <Panel>
    <Subhead title={p.count+' priced '+(p.count===1?'fill':'fills')} detail={span(p.startMs!,p.endMs!)}/>
    <View style={s.split}>
      <T tone="blue" style={s.strong}>{p.buys} buys</T>
      <T tone="muted" style={s.strong}>{p.sells} sells</T>
    </View>
    <View style={{height:9,borderRadius:4,flexDirection:'row',overflow:'hidden'}}>
      {p.buys>0&&<View style={{flex:p.buys,backgroundColor:c.blue}}/>}
      {p.sells>0&&<View style={{flex:p.sells,backgroundColor:c.muted}}/>}
    </View>
    <DataLine label="Volume before fees" value={money(p.notionalUsd)}/>
    <DataLine label="Median trade" value={money(p.medianUsd)}/>
    <DataLine label="Median shares" value={p.medianShares??'Unknown'}/>
    <DataLine label="Mean trade" value={money(p.meanUsd)}/>
    <T small>Volume counts purchases and sales. It does not measure profit.</T>
  </Panel>;
}

function Performance({wallet}:{wallet:Wallet}){
  const [window,choose]=useState<Period>('week');
  const r=performanceReport(wallet,window);
  return <Panel>
    <Subhead title="How much hinged on one move?" detail="Changes between consecutive PnL observations. Each interval can include many trades."/>
    <Choices options={[[ 'day','Day' ],['week','Week'],['month','Month'],['all','All time']]} value={window} change={choose}/>
    {r?<>
      <DataLine label="Total change" value={amount(r.change,'USD')}/>
      <DataLine label="Without the best gain" value={amount(r.withoutBest,'USD')}/>
      <T small>Across {r.points-1} intervals, PnL rose in {r.up}, fell in {r.down} and held steady in {r.flat}.</T>
      <Rule/>
      <DataLine label="Best interval" value={amount(r.best,'USD')}/>
      <DataLine label="Worst interval" value={amount(r.worst,'USD')}/>
      <DataLine label="Largest peak drop" value={amount(r.drawdown,'USD')}/>
      <DataLine label="Below the peak now" value={amount(r.belowPeak,'USD')}/>
      {r.drawdown>0&&<T small>{r.recoveredAt===null?'The largest drop had no observed recovery.':
        'That peak was reached again '+(r.recoveredAt-r.to)+' intervals after the low.'}</T>}
      <T small>Removing one gain shows sensitivity. Finer observations could reveal larger drops. Rising intervals are not winning trades.</T>
    </>:<T>No complete PnL series for this period. Try another period or refresh the wallet.</T>}
  </Panel>;
}

function Distribution({p}:{p:TradeProfile}){
  const a=p.activity;
  const seconds=a.medianGapMs===null?null:a.medianGapMs/1000;
  const duration=seconds===null?'Unknown':seconds>=3600?(seconds/3600).toFixed(1)+' h':
    seconds>=60?(seconds/60).toFixed(1)+' min':seconds+' s';
  const c=useColors();
  return <Panel>
    <Subhead title="Where the volume went" detail="Share of gross USD volume in the loaded fills."/>
    {a.topByVolume.map(row=><View key={row.condition} style={{gap:5}}>
      <T selectable>{row.title||row.condition}</T>
      <View style={{backgroundColor:c.raised,height:6,borderRadius:3}}>
        <View style={{width:(row.pct+'%') as `${number}%`,height:6,borderRadius:3,backgroundColor:c.blue}}/>
      </View>
      <DataLine label={row.pct+'% · '+row.count+' fills'} value={money(row.volumeUsd)}/>
    </View>)}
    <T small>{a.identifiedVolumePct}% of total volume has a market ID. The list shows up to three markets.</T>
    <Rule/>
    <DataLine label="Bought" value={money(a.buyUsd)}/>
    <DataLine label="Sold" value={money(a.sellUsd)}/>
    <DataLine label="Largest fill" value={money(a.largestFillUsd)+' · '+a.largestFillPct+'%'}/>
    <DataLine label="Active UTC days" value={String(a.activeDays)}/>
    <DataLine label="Median gap" value={duration}/>
    {!!a.sameTimeGaps&&<T small>{a.sameTimeGaps} consecutive fills share a timestamp. Their order is unknown.</T>}
    <Rule/>
    <Subhead title="Price paid or received"/>
    <DataLine label="Below 20¢" value={String(a.priceCounts.below20)}/>
    <DataLine label="20¢ through 80¢" value={String(a.priceCounts.from20to80)}/>
    <DataLine label="Above 80¢" value={String(a.priceCounts.above80)}/>
  </Panel>;
}

export function TraderDNA({app,compare}:{app:MainProps;compare:()=>void}){
  const w=app.wallet;
  const p=profileTrades(rows(w));
  const top=p.topMarket;
  const limited=w.cursor||w.notes.some(n=>/preview only|excluded/i.test(n))||p.input===10000||p.excluded>0;
  return <>
    <View style={s.split}>
      <T style={s.title} selectable>{w.name}</T>
      <T small>{w.demo?'Sample data':'Public Polymarket activity'}</T>
    </View>
    {!!p.excluded&&<T small>{p.excluded} of {p.input} trade rows excluded for missing or invalid fields.</T>}
    {p.count?<Pair left={<>
      <Flow p={p}/>
      <Distribution p={p}/>
      <Hours profile={p}/>
    </>} right={<>
      <Performance wallet={w}/>
      <Panel>
        <Subhead title="Market concentration" detail={p.marketCount+' identified markets across '+p.outcomeCount+' outcome tokens'}/>
        {top&&<>
          <T style={s.strong} selectable>{top.title||top.condition}</T>
          <T>{top.count} of {p.count} fills ({Math.round(100*top.count/p.count)}%) in this market</T>
        </>}
        {!!p.unknownMarket&&<T small>{p.unknownMarket} fills lacked a market ID.</T>}
        <Rule/>
        <DataLine label="Tokens bought and sold" value={String(p.bothSides)}/>
        <T small>A buy and a sale can belong to different positions. Holding time and maker or taker status are unknown.</T>
      </Panel>
      <Panel>
        <Subhead title="Coverage" detail={limited?'Partial activity. Results may change as more rows load.':'Only the activity shown in this wallet is included.'}/>
        <T>{p.count} priced fills from {w.activity.length} loaded activity rows.</T>
        {p.input===10000&&<T small>Limited to the first 10,000 trade rows.</T>}
        {w.cursor&&p.input<10000&&<Link label="Load more activity" disabled={app.busy} onPress={app.onMore}/>}
        <Link label="Compare trading patterns" onPress={compare}/>
      </Panel>
    </>}/>:<><Performance wallet={w}/><Panel>
      <Subhead title="No priced fills in this sample" detail="A trade needs an outcome, direction, price, share count and time. Earlier snapshots may lack these fields."/>
      {w.demo&&<Link label="Restart with updated sample" onPress={app.onNewExample}/>}
      {w.cursor&&<Link label="Load more activity" disabled={app.busy} onPress={app.onMore}/>}
    </Panel></>}
    {app.error!==''&&<T tone="red" accessibilityRole="alert">{app.error}</T>}
  </>;
}

export function BehaviorComparison({left,right}:{left:Wallet;right:Wallet}){
  const match=compareTrades(rows(left),rows(right));
  const coverage=[left,right].map((w,i)=>{
    const preview=w.notes.some(n=>/preview only/i.test(n));
    const scope=preview?'saved preview':w.cursor||w.activity.length>=10000||w.notes.some(n=>/excluded/i.test(n))?'partial activity':'loaded activity';
    const p=i?match?.right:match?.left;
    return <T small key={i}>{i?'B':'A'} · {w.activity.length} rows · {scope}
      {p?.excluded?' · '+p.excluded+' trade rows outside the window or missing valid fields':''}</T>;
  });
  if(!match)return <Panel><Subhead title="No shared trading window"
    detail="Both wallets need priced fills in the same time range. Load more activity or choose another wallet."/>{coverage}</Panel>;
  const {left:a,right:b,commonMarkets,commonMarketCount}=match;
  const lines=[
    ['Priced fills',a.count,b.count],['Buys',a.buys,b.buys],['Sells',a.sells,b.sells],
    ['Active days',a.activity.activeDays,b.activity.activeDays],
    ['Largest fill',money(a.activity.largestFillUsd),money(b.activity.largestFillUsd)],
    ['Top 3 volume',a.activity.topThreePct===null?'Unknown':a.activity.topThreePct+'%',
      b.activity.topThreePct===null?'Unknown':b.activity.topThreePct+'%'],
    ['Median trade',money(a.medianUsd),money(b.medianUsd)],['Volume',money(a.notionalUsd),money(b.notionalUsd)],
    ['Markets',a.marketCount,b.marketCount],['Tokens bought and sold',a.bothSides,b.bothSides],
  ];
  return <Pair left={<Panel>
    <Subhead title="Trading patterns" detail={span(match.startMs,match.endMs)}/>
    {coverage}
    <T small>{left.demo?'Sample wallets. ':''}Only priced fills in the overlap of the two loaded histories count here.</T>
    <View style={s.row}><View style={{flex:1.3}}/><T style={[s.grow,s.right,s.strong]}>A</T><T style={[s.grow,s.right,s.strong]}>B</T></View>
    {lines.map(([label,x,y])=><View style={s.row} key={label}>
      <T tone="muted" style={{flex:1.3}}>{label}</T>
      <T style={[s.grow,s.right,s.strong]}>{x}</T><T style={[s.grow,s.right,s.strong]}>{y}</T>
    </View>)}
  </Panel>} right={<Panel>
    <Subhead title={commonMarketCount+' shared '+(commonMarketCount===1?'market':'markets')}
      detail="Matches use the same condition ID. Shared activity does not establish copying."/>
    {(a.unknownMarket+b.unknownMarket)>0&&<T small>{a.unknownMarket+b.unknownMarket} fills lacked market IDs.</T>}
    {commonMarkets.map(m=><View key={m.condition} style={{gap:5}}>
      <Rule/><T selectable style={s.strong}>{m.title||m.condition}</T>
      <T small>A {m.leftCount}   /   B {m.rightCount} fills</T>
    </View>)}
    {commonMarketCount>commonMarkets.length&&<T small>Showing the 20 most active shared markets.</T>}
  </Panel>}/>;
}
