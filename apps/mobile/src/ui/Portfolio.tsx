import React,{useState} from 'react';
import {Keyboard,View} from 'react-native';
import {runPortfolio,type PortfolioOptions,type PortfolioReport} from '../insights/portfolio.mjs';
import {type History} from '../insights/archive.mjs';
import {Panel,Choices,Rule,T,s} from './controls';
import {Action,asTime,DataLine,Labeled,Link,Pair,Problem,Subhead} from './layout';
import {short} from '../data/common';
import {Arrival,type DelayReader} from './Arrival';
import {cash,FillCounts} from './Execution';

const units=(v:string)=>v.includes('.')&&v.split('.')[1].length>6?v:Number(v).toLocaleString('en-US',{maximumFractionDigits:6});
function Ledger({r,top}:{r:PortfolioReport;top:()=>void}){
  const [n,select]=useState(0);
  const row=r.lines[n];
  return <Panel>
    <Subhead title={'Ledger · '+(n+1)+' of '+r.lines.length} detail={r.source==='Sample'?row.arrival/1000+' s':asTime(row.arrival)}/>
    <T style={s.strong}>{row.market==='combined'?'Outcome '+short(row.key):row.market}</T>
    <T>{row.side} · {row.state}{row.reason?' · '+row.reason:''}</T>
    <DataLine label="Shares" value={units(row.filled)+(row.requested?' of '+units(row.requested):'')}/>
    <DataLine label="Fees" value={cash(row.fees)}/>
    <DataLine label="Realized change" value={cash(row.realized)}/>
    <DataLine label="Remaining cash" value={cash(row.cash)}/>
    {row.adverse!==null&&<DataLine label="Extra cost vs. reported" value={cash(row.adverse)}/>}
    <View style={s.split}>
      <Link label="Previous entry" disabled={!n} onPress={()=>select(n-1)}/>
      <Link label="Next entry" disabled={n===r.lines.length-1} onPress={()=>select(n+1)}/>
    </View>
    <Rule/>
    <Subhead title="How to read this"/>
    {r.scope.map(t=><T key={t} small>{t}</T>)}
    <Link label="Back to summary" onPress={top}/>
  </Panel>;
}

function Sensitivity({r}:{r:PortfolioReport}){
  const [show,toggle]=useState(false);
  if(!r.sizeTrials)return null;
  return <Panel>
    <Subhead title="Order size" detail="Same starting funds, delay, prices and fees. Each run starts with fresh depth."/>
    <Link label={show?'Hide size comparison':'Compare order sizes'} onPress={()=>toggle(!show)}/>
    {show&&<>
      {r.sizeTrials.map(row=><View key={row.factor} style={s.list}>
        <Rule/>
        <T tone={row.factor==='base'?'blue':'text'} style={s.strong}>
          {row.factor==='base'?'Selected':row.factor==='half'?'Half size':'Double size'} · {units(row.size)}{row.sizing==='percent'?'%':' shares'}
        </T>
        <FillCounts row={row}/>
        <DataLine label="Limited by capital" value={String(row.capitalLimited)}/>
        <DataLine label="Fees" value={cash(row.fees)}/>
        <DataLine label="Ending cash" value={cash(row.endingCash)}/>
        {row.filled+row.partial?<DataLine label={row.positions?'PnL bounds':'Realized PnL'} value={row.positions?cash(row.lower)+' to '+cash(row.upper):cash(row.lower)}/>:<T small>No simulated fills</T>}
      </View>)}
      <T small>Open shares are valued at $0 and $1 for the bounds. Missing orders can change later results.</T>
      {r.sizeTrials.length<3&&<T small>Only sizes within the 100% limit, supported quantity and 12 decimal places are shown.</T>}
    </>}
  </Panel>;
}

function Results({r,edit,top,provided,comparison}:{r:PortfolioReport;edit:()=>void;top:()=>void;provided:boolean;comparison:React.ReactNode}){
  const open=r.positions.length;
  const any=r.filled+r.partial>0;
  return <>
    <Link label="Edit portfolio assumptions" onPress={edit}/>
    <Pair left={<>
      <Panel>
        <Subhead title={r.source==='Sample'?'Sample portfolio':'Portfolio simulation'}
          detail={(provided?'Imported · ':'')+r.source+' · '+r.delayMs+' ms delay · '+r.orders+(r.orders===1?' order':' orders')}/>
        <T style={s.title} accessibilityLiveRegion="polite">{any?
          open?cash(r.lower)+' to '+cash(r.upper):cash(r.realized)+' realized':'No simulated fills'}</T>
        {open>0&&<T>{open} open {open===1?'outcome':'outcomes'}. The range values each remaining share at $0 and $1.</T>}
        <T small>{r.covered} {r.covered===1?'order':'orders'} with depth · {r.missing} missing {r.missing===1?'input':'inputs'}</T>
        <FillCounts row={r}/>
        {!!r.missing&&<T small>Unobserved orders could change later inventory and every result that follows.</T>}
        <Rule/>
        <DataLine label="Starting cash" value={cash(r.startingCash)}/>
        <DataLine label="Buys including fees" value={cash(r.purchases)}/>
        <DataLine label="Sales after fees" value={cash(r.sales)}/>
        <DataLine label="Settlement proceeds" value={cash(r.settled)}/>
        {r.settlementsAfterCutoff>0&&<T small>{r.settlementsAfterCutoff} recorded {r.settlementsAfterCutoff===1?'payout falls':'payouts fall'} after the cutoff. Edit assumptions to include them.</T>}
        <DataLine label="Ending cash" value={cash(r.endingCash)}/>
        <DataLine label="Open cost basis" value={cash(r.basis)}/>
        {any&&<DataLine label="Realized PnL" value={cash(r.realized)}/>}
      </Panel>
      <Panel>
        <Subhead title="Execution costs" detail="Extra cost compares the same filled shares at the reported price, before the original trader’s fees."/>
        <DataLine label="Fees included" value={cash(r.fees)}/>
        <DataLine label="Extra cost" value={r.adverse===null?'Unknown':cash(r.adverse)}/>
        <T small>{r.benchmarked} {r.benchmarked===1?'fill has a reference price.':'fills have reference prices.'}</T>
        <DataLine label="Peak cost basis" value={cash(r.peakBasis)}/>
        <DataLine label="Lowest cash" value={cash(r.lowestCash)}/>
      </Panel>
    </>} right={<>
      <Ledger r={r} top={top}/>
      <Sensitivity r={r}/>
      {comparison}
      {!!open&&<Panel>
        <Subhead title="Open outcomes" detail="Remaining shares and average-cost basis at the cutoff."/>
        {r.positions.map(p=><View style={s.list} key={p.key}>
          <Rule/><T small selectable>{p.key}</T>
          <DataLine label={units(p.shares)+' shares'} value={cash(p.basis)}/>
        </View>)}
      </Panel>}
    </>}/>
  </>;
}

export function Portfolio({data,back,top,provided=false,readDelay}:{data:History;back:()=>void;top:()=>void;provided?:boolean;readDelay?:DelayReader}){
  const journal=data.source==='Local recording';
  const [sizing,sizeBy]=useState<'fixed'|'percent'>('fixed');
  const [fees,chooseFees]=useState<'recorded'|'bps'>(journal?'bps':'recorded');
  const [form,set]=useState({cash:'100',orderCap:'10',marketCap:'30',size:'10',bps:'',
    minBuy:'1',minShares:'0',adverseCents:''});
  const [age,chooseAge]=useState<'500'|'3000'>('500');
  const [cutoff,chooseCutoff]=useState<'last'|'all'>('last');
  const [result,show]=useState<{report:PortfolioReport;options:PortfolioOptions}>();
  const [error,fail]=useState('');
  const wider=data.points.some(p=>p.state==='ok'&&!p.journal&&p.maxAgeMs>500);
  function input(key:keyof typeof form,label:string,hint?:string){
    return <Labeled value={form[key]} label={label} hint={hint} maxLength={26} keyboardType="decimal-pad"
      onChangeText={value=>{set(prev=>({...prev,[key]:value}));fail('');}}/>;
  }
  function run(){
    Keyboard.dismiss();fail('');
    const {bps,adverseCents,...base}=form;
    const policy:PortfolioOptions={...base,fees,sizing,...(fees==='bps'?{bps}:{}),
      ...(cutoff==='all'?{includeSettlements:true}:{}),
      ...(adverseCents?{adverseCents}:{}),...(!journal?{maxAgeMs:Number(age)}:{})};
    try{show({report:runPortfolio(JSON.stringify(data),policy,true),options:policy});top();}
    catch(e){fail(e instanceof Error?e.message:'Invalid assumptions.');}
  }
  if(result)return <Results r={result.report} edit={()=>{show(undefined);top();}} top={top} provided={provided}
    comparison={<Arrival data={data} provided={provided} options={result.options} readDelay={readDelay}/>}/>;
  return <>
    <Link label="Back to coverage" onPress={back}/>
    <Pair left={<Panel>
      <Subhead title="Portfolio limits" detail={data.source+' · '+data.orders.length+(data.orders.length===1?' order':' orders')+' · '+(data.delayMs??0)+' ms delay'}/>
      {provided&&<T small>Imported history. Results depend on the supplied prices, clocks and outcome identities.</T>}
      {input('cash','Starting cash in USD')}
      <Choices options={[[ 'fixed','Fixed shares' ],['percent','Scale each trade']]} value={sizing} change={sizeBy}/>
      {input('size',sizing==='fixed'?'Shares per order':'Percent of observed size')}
      {input('orderCap','Maximum per buy in USD')}
      {input('marketCap',journal?'Total basis limit in USD':'Basis limit per market in USD')}
      <T small>Sales use existing inventory only. Each purchase limit includes fees. Changing delay requires observations at the new arrival times.</T>
    </Panel>} right={<Panel>
      <Subhead title="Execution assumptions" detail={journal?'Journal state at arrival. Individual quote ages are unknown. All tokens share one cap.':'Only observed levels can fill an order.'}/>
      {journal&&<T small>Token pairs are unknown. Opposite outcomes can count the same liquidity twice.</T>}
      {!!data.settlements?.length&&<>
        <T small>Stop at the last order or continue through the final recorded payout.</T>
        <Choices options={[[ 'last','Last arrival' ],['all','Include recorded settlements']]} value={cutoff} change={chooseCutoff}/>
      </>}
      {wider&&<>
        <T small>Oldest accepted observation</T>
        <Choices options={[[ '500','500 ms' ],['3000','Up to 3 seconds']]} value={age} change={chooseAge}/>
      </>}
      {!journal&&<Choices options={[[ 'recorded','Recorded fees' ],['bps','Assumed fees']]} value={fees} change={chooseFees}/>}
      {fees==='bps'?input('bps','Fee in basis points','Charged on filled value. Enter 0 to assume no fee.'):
        <T small>Each level uses shares × rate × price × (1 − price). A missing rate blocks that order.</T>}
      {input('minBuy','Minimum buy value in USD')}
      {input('minShares','Minimum filled shares','A larger recorded minimum takes precedence.')}
      {input('adverseCents','Maximum worse price in cents','Optional. Compare each level with the original price.')}
      <Problem text={error}/>
      <Action label="Run portfolio" onPress={run}/>
    </Panel>}/>
  </>;
}
