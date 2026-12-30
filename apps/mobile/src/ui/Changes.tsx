import React,{useState} from 'react';
import {View} from 'react-native';
import {ChevronDown,ChevronUp} from 'lucide-react-native';
import {explain,identity,sampleBaseline} from '../insights/evidence';
import type {MainProps} from './index';
import type {Wallet} from '../types';
import {Panel,Rule,s,T,Tap,useColors} from './controls';
import {Link,Subhead,Pair,ink,signed,asTime} from './layout';
import {amount} from './history';
import {sites} from './wallets';
import {checkReading} from '../insights/evidence';
import type {Baseline} from '../insights/evidence';

export function ReadingCheck({points}:{points:Baseline[]}) {
  return <Panel>
    <Subhead title="Check the totals" detail="Reported position PnL less realized and open PnL, in USD."/>
    {points.map(point=>{
      const check=checkReading(point);
      return <View key={point.asOf} style={{gap:4}}>
        <View style={s.split}>
          <T small>{asTime(point.asOf)}</T>
          <T selectable style={s.strong}>{check?.gap??'Unknown'}</T>
        </View>
        {!point.demo&&<T small>{point.venueAsOf?'Venue cutoff '+asTime(point.venueAsOf):'Venue cutoff unavailable. Time above is when the device received this reading.'}</T>}
        <T small>{check?.status==='consistent'?'Components agree to six decimals.':
          check?.status==='partial'?'Components agree. Other data is missing.':
          check?.status==='mismatch'?'The reported components leave a gap.':'The source omitted at least one figure.'}</T>
      </View>;
    })}
    <T small>This only checks the venue figures. To verify cash flows, compare a saved ledger and a claim with the same cutoff. Fees already include refunds.</T>
  </Panel>;
}

export type Trade = Wallet['activity'][number];
export function changesFor(app:MainProps) {
  const w=app.wallet;
  const base=app.previous.find(item=>identity(item)===identity(w))??sampleBaseline(w);
  return explain(base,w);
}
export function Changes({app,replay,refresh}:{app:MainProps;replay:(t:Trade)=>void;refresh:()=>void}) {
  const {wallet:w}=app;
  const [context,show]=useState(false);
  const c=useColors();
  const x=changesFor(app);
  const source=sites[w.site]+(w.demo?' sample':'');
  if(!x)return <Panel>
    <Subhead title="One snapshot so far" detail={w.name+' on '+source}/>
    <T>Refresh this wallet after its next change to compare two readings. Older snapshots without dates cannot supply a baseline.</T>
    {w.demo?<Link label="Load updated sample" onPress={app.onNewExample}/>:
      <Link label="Open wallet" onPress={refresh}/>}
    {w.site==='polymarket'&&<ReadingCheck points={[w]}/>}
  </Panel>;
  const bridge=w.site==='polymarket';
  const parts=x.rows.filter(r=>r.k==='realized'||r.k==='unrealized');
  const rest=x.rows.filter(r=>r.k!=='realized'&&r.k!=='unrealized');
  const scale=Math.max(...parts.map(r=>Math.abs(r.delta??0)),0.000001);
  const summary=<>
    <Panel>
      <Subhead title={w.name} detail={source+' / '+w.metric}/>
      <T tone={ink(x.delta)} style={{fontSize:36,fontWeight:'700'}}>{signed(x.delta,w.unit)}</T>
      <View style={{gap:8}}>
        {[x.old,w].map(point=><View style={s.split} key={point.asOf}>
          <T small>{asTime(point.asOf)}</T>
          <T selectable style={s.strong}>{amount(point.value,w.unit)}</T>
        </View>)}
      </View>
      {!w.demo&&<T small>Refreshing again within an hour keeps the same starting point.</T>}
      {x.incomplete&&<T small>One reading is incomplete. Missing figures stay unknown.</T>}
      {bridge&&<>
        <Rule/>
        <Subhead title="What moved"/>
        {parts.map(r=><View key={r.k} style={{gap:5}}>
          <View style={s.split}>
            <T>{r.label}</T>
            <T style={s.strong} tone={ink(r.delta)}>{signed(r.delta)}</T>
          </View>
          {r.delta!==null&&<View accessible={false} style={{backgroundColor:c.raised,height:8,borderRadius:4}}>
            <View style={{width:`${Math.abs(r.delta)/scale*100}%`,height:8,borderRadius:4,backgroundColor:c[ink(r.delta)]}}/>
          </View>}
          <T small>{amount(r.from,'USD')} to {amount(r.to,'USD')}</T>
        </View>)}
        <Rule/>
        <View style={s.split}><T>Unexplained difference</T><T style={s.strong}>{signed(x.remainder)}</T></View>
        <T small>{x.clock==='unordered'?'The venue clock repeated or went backwards. Check the two source readings before inferring any change.':
          x.mismatched?'At least one reading has a gap. The change alone can hide equal accounting errors.':
          x.remainder===null ? 'A component is missing. The change cannot be fully reconciled.' :
          x.remainder===0 ? 'Realized and open position changes account for the full change to six decimals.' :
          'The components do not add up to the reported change. Check the source dates and data.'}</T>
      </>}
      {w.site==='hyperliquid'&&<T small>The portfolio includes funding and fees. A change in account value can also reflect transfers. Fills alone cannot explain the full change.</T>}
      {w.site==='pumpfun'&&<T small>Transfers and other Solana activity affect this balance. It cannot be read as trading profit.</T>}
      {w.demo && bridge && w.evidence && <Link label="Advance sample by one day" disabled={app.busy} onPress={app.onAdvance}/>}
    </Panel>
    {bridge&&<ReadingCheck points={[x.old,w]}/>}
    {rest.length>0 && <Panel>
      <Tap accessibilityState={{expanded:context}} onPress={()=>show(!context)} style={s.split}>
        <T style={s.title}>{bridge?'Fees and rewards':'Account value'}</T>
        {context?<ChevronUp color={c.blue}/>:<ChevronDown color={c.blue}/>}
      </Tap>
      {context && <>
        <T small>{bridge?'Changes in cumulative disclosures. Net fees already include refunds. None of these amounts are added to position PnL here.':'Includes vaults.'}</T>
        {rest.map(r=><View key={r.k} style={s.list}>
          <View style={s.split}><T>{r.label}</T><T style={s.strong}>{signed(r.delta)}</T></View>
          <T small>{amount(r.from,'USD')} to {amount(r.to,'USD')}</T>
        </View>)}
      </>}
    </Panel>}
  </>;
  return <Pair left={summary} right={<Panel>
    <Subhead title="Activity in the interval" detail={x.clock==='unordered'?'No ordered venue interval. Activity withheld.':
      x.clock==='venue'?'From just after the first venue cutoff through the second. Transactions in the same second may be unordered.':
      'Using local receipt times. Activity can fall outside the reporting period.'}/>
    {x.clock!=='unordered'&&<T small>{asTime(x.begin)} to {asTime(x.end)} · Loaded rows only. Trade size alone cannot explain profit.</T>}
    {!x.events.length&&x.clock!=='unordered'&&<T>No dated activity in the loaded rows for this interval.</T>}
    {x.events.slice(0,25).map((e,i)=><View key={e.id+'-'+i} style={s.list}>
      <Rule/>
      <View style={s.split}><T style={s.strong}>{e.title}</T><T>{e.amount}</T></View>
      <T small>{e.detail}</T>
      <T small>{asTime(e.ms!)}</T>
      {!w.demo&&e.replay&&<Link label="Simulate this trade" onPress={()=>replay(e)}/>}
    </View>)}
    {x.events.length>25&&<T small>Showing the newest 25 of {x.events.length} loaded matches.</T>}
    <Link label="Open wallet records" onPress={refresh}/>
  </Panel>}/>;
}
