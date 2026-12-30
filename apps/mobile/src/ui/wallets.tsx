import React, { useState } from 'react';
import { useWindowDimensions, View } from 'react-native';
import { Bookmark, ChevronDown, ChevronRight, RefreshCw } from 'lucide-react-native';
import type { Site, Wallet } from '../types';
import type { MainProps } from './index';
import {BehaviorComparison} from './TraderDNA';
import {forComparison} from '../library';
import { Choices, Field, Panel, Rule, s, T, Tap, useColors } from './controls';
import { key, movement, meetsThreshold } from '../library';
import { amount, Trend } from './history';

export const sites: Record<Site, string> = {
  polymarket: 'Polymarket', hyperliquid: 'Hyperliquid', pumpfun: 'Pump.fun',
};
export const walletKey = key;
const stamp = (w: Wallet) => w.demo ? 'Sample' : new Date(w.asOf).toLocaleString();

function Identity({ wallet: w }: { wallet: Wallet }) {
  return <View style={{ gap: 3 }}>
    <T small>{sites[w.site]}{w.demo ? ' sample' : ''}</T>
    <T style={s.title} selectable>{w.name}</T>
    {!w.demo && w.name !== w.address && <T small selectable>{w.address}</T>}
    {!w.demo && <T small>Snapshot from {stamp(w)}</T>}
  </View>;
}

export function Profile({ app, detail, children }: React.PropsWithChildren<{ app: MainProps; detail?: () => void }>) {
  const c = useColors();
  const { wallet, saved, onLookup, onSave, busy } = app;
  const pinned = saved.find(w => walletKey(w) === walletKey(wallet));
  return <Panel>
    <View style={s.row}>
      <View style={s.grow}><Identity wallet={wallet} /></View>
      {!wallet.demo && <Tap disabled={busy} accessibilityLabel="Refresh wallet"
        onPress={() => onLookup(wallet.site, wallet.address)}>
        <RefreshCw size={20} color={c.blue} />
      </Tap>}
      <Tap accessibilityLabel={pinned ? 'Remove from watchlist' : 'Add to watchlist'}
        style={{ backgroundColor: c.chosen }} onPress={() => onSave(wallet)}>
        <Bookmark size={22} color={c.blue} fill={pinned ? c.blue : 'none'} />
      </Tap>
    </View>
    {pinned&&pinned.asOf>wallet.asOf&&!wallet.demo&&
      <T small>A newer reading is saved. Refresh this wallet to replace the activity pages shown here.</T>}
    <Rule />
    {children}
    {wallet.notes.map((note, i) => <T small key={i}>{note}</T>)}
    {detail && <Tap onPress={detail} style={{ backgroundColor: c.raised, ...s.row }}>
      <T tone="blue" style={s.strong}>Wallet details</T><ChevronRight size={18} color={c.blue} />
    </Tap>}
  </Panel>;
}

export function WalletRows({ wallets, select, disabled, period }: {
  wallets: Wallet[]; select: (w: Wallet) => void; disabled: boolean; period?: keyof Wallet["series"];
}) {
  const c = useColors();
  const { width, fontScale } = useWindowDimensions();
  return <View>{wallets.map((w, i) => <React.Fragment key={walletKey(w)}>
    {i > 0 && <Rule />}
    <Tap disabled={disabled} onPress={() => select(w)} style={{ ...s.row, paddingVertical: 12 }}>
      <View style={s.grow}>
        <T numberOfLines={1} ellipsizeMode="middle" style={s.strong}>{w.name}</T>
        <T small>{sites[w.site]}{w.demo ? ' sample' : ''}</T>
      </View>
      {width / fontScale >= 375 && <Trend values={w.series.all ?? []} mini />}
      <View style={{ maxWidth: '40%' }}>
        <T small style={s.right}>{w.metric}</T>
        <T style={[s.right, s.strong]} adjustsFontSizeToFit numberOfLines={1}>{amount(w.value, w.unit)}</T>
      </View>
      <ChevronRight size={16} color={c.muted} />
    </Tap>
    {!w.demo && <T small>Saved {stamp(w)}</T>}
    {period && <Movement wallet={w} period={period} />}
  </React.Fragment>)}</View>;
}

export function Records({ app,replay }: { app: MainProps; replay:(trade:Wallet['activity'][number])=>void }) {
  const w = app.wallet;
  return <>
    {w.stats.length > 0 && <Panel>
      <T accessibilityRole="header" style={s.title}>Wallet figures</T>
      {w.stats.map(({ label, value }, i) => <View key={i} style={s.split}>
        <T tone="muted">{label}</T><T style={s.strong}>{value}</T>
      </View>)}
    </Panel>}
    <Panel>
      <T accessibilityRole="header" style={s.title}>Activity</T>
      {!w.activity.length && <T small>{w.site==='pumpfun'&&w.notes.some(n=>n.startsWith('Latest scan checked '))
        ? 'No recognized trades in the rows read so far.' : w.cursor ? 'Activity has yet to load.' : 'No activity in this snapshot.'}</T>}
      <View>{w.activity.map((row, i) => <React.Fragment key={row.id + '-' + i}>
        {i > 0 && <Rule />}
        <View style={s.item}>
          <View style={s.split}>
            <T style={s.strong}>{row.title}</T><T style={s.strong}>{row.amount}</T>
          </View>
          <T small>{row.detail}</T>
          {!!row.time && <T small>{row.time}</T>}
          {!w.demo&&row.replay&&<Tap onPress={()=>replay(row)}><T tone="blue" style={s.strong}>Simulate this trade</T></Tap>}
        </View>
      </React.Fragment>)}</View>
      {!!w.cursor && <Tap onPress={app.onMore} disabled={app.busy}>
        <T tone="blue" style={s.strong}>{app.busy ? 'Loading…' : w.activity.length ? 'Load more' : 'Load activity'}</T>
      </Tap>}
    </Panel>
  </>;
}

export function Compare({ app, explore }: { app: MainProps; explore: () => void }) {
  const c = useColors();
  const [picker, setPicker] = useState<number>();
  const [pair, setPair] = useState<string[]>([]);
  const wallets = [app.wallet, ...app.saved, ...app.recent, app.alternate].filter(
    (w, i, list) => list.findIndex(item => walletKey(item) === walletKey(w)) === i);
  const a = wallets.find(w => walletKey(w) === pair[0]) ?? app.wallet;
  const b = wallets.find(w => walletKey(w) === pair[1] && w !== a)
    ?? wallets.find(w => w !== a && w.site === a.site && w.demo === a.demo)
    ?? wallets.find(w => w !== a && w.site === a.site)
    ?? wallets.find(w => w !== a);
  const comparable = b && a.site === b.site && a.metric === b.metric && a.unit === b.unit && a.demo === b.demo;
  return <>
    <T accessibilityRole="header" style={s.heading}>Compare wallets</T>
    <Panel>
      {[a, b].map((w, i) => <React.Fragment key={i}>
        {i > 0 && <Rule />}
        <Tap accessibilityState={{ expanded: picker === i }} onPress={() => setPicker(i === picker ? undefined : i)}
          style={s.row}>
          <View style={s.grow}>
            <T small tone="blue" style={s.strong}>Wallet {i === 0 ? 'A' : 'B'}</T>
            {w && <Identity wallet={w} />}
          </View>
          <ChevronDown color={c.blue} size={20} />
        </Tap>
        {picker === i && <>
          <WalletRows wallets={wallets.filter(item => item !== (i === 0 ? b : a) && item !== w)}
            disabled={app.busy} select={item => {
              setPair([walletKey(i === 0 ? item : a), walletKey(i === 1 ? item : b ?? app.alternate)]);
              setPicker(undefined);
            }} />
          <T small>Look up another wallet in Explore to add it to these choices.</T>
        </>}
      </React.Fragment>)}
    </Panel>
    {b && <Panel>
      {[a, b].map((w, i) => <View style={s.split} key={i}>
        <T tone="muted">{i === 0 ? 'A' : 'B'}  {w.metric}</T>
        <T style={s.title}>{amount(w.value, w.unit)}</T>
      </View>)}
      <Rule />
      {comparable && a.value != null && b.value != null ? <>
        <View style={s.split}>
          <T>Difference (A − B)</T><T style={s.title}>{amount(a.value - b.value, a.unit)}</T>
        </View>
        <T small>{a.demo ? 'Both wallets use sample data.' : 'Snapshots can have different dates.'}
          {a.site !== 'pumpfun' ? ' Wallet histories may cover different periods.' : ''}</T>
      </> : comparable ? <T small>A wallet value is unavailable. Refresh both wallets to compare.</T> : <T small>Choose two samples or two public wallets with the same venue and metric to see the difference.</T>}
    </Panel>}
    {b&&comparable&&a.site==='polymarket'&&<BehaviorComparison left={forComparison(app.pair,a)} right={forComparison(app.pair,b)}/>}
    <Tap onPress={explore}><T tone="blue" style={s.strong}>Explore another wallet</T></Tap>
  </>;
}

function Movement({wallet,period}:{wallet:Wallet;period:keyof Wallet['series']}) {
  const m=movement(wallet.series[period]);
  return m ? <T small>Change {amount(m.delta,wallet.unit)} · Largest drop {amount(m.drop,wallet.unit)} · {wallet.series[period]?.length} points</T>
    : <T small>Too few PnL points for this period.</T>;
}

export function Screen({wallets,select,disabled}:React.ComponentProps<typeof WalletRows>) {
  const [open,setOpen]=useState(false);
  const [venue,setVenue]=useState<'polymarket'|'hyperliquid'>('polymarket');
  const [period,setPeriod]=useState<'week'|'month'|'all'>('week');
  const [metric,setMetric]=useState<'move'|'drop'>('move');
  const [text,setText]=useState('');
  const limit=/^\d{1,10}(\.\d{0,2})?$/.test(text) ? Number(text) : text==='' ? 0 : NaN;
  const matches=wallets.filter(w=> {
    if(w.site!==venue) return false;
    return meetsThreshold(w.series[period],metric,limit);
  });
  return <>
    <Tap accessibilityState={{expanded:open}} onPress={()=>setOpen(!open)}>
      <T tone="blue" style={s.strong}>{open?'Show all wallets':'Filter PnL changes'}</T>
    </Tap>
    {open && <Panel>
      <Choices options={[['polymarket','Polymarket'],['hyperliquid','Hyperliquid']]} value={venue} change={setVenue}/>
      <Choices options={[['week','Week'],['month','Month'],['all','All']]} value={period} change={setPeriod}/>
      <Choices options={[['move','Up or down'],['drop','Largest drop']]} value={metric} change={setMetric}/>
      <T small>Minimum amount in USD</T>
      <Field accessibilityLabel="Minimum change in dollars" keyboardType="decimal-pad" placeholder="Minimum USD" value={text} onChangeText={setText}/>
      <T small>Saved points only. Change runs from first to last. Largest drop runs from a peak to a later low. Snapshots may cover different dates. Refresh each wallet to update.</T>
      {!Number.isFinite(limit) ? <T tone="red">Enter a positive dollar amount or zero, with up to two decimals.</T> :
        matches.length===0 && <T>No saved wallets match. A minimum above zero excludes missing histories.</T>}
    </Panel>}
    <WalletRows wallets={open?matches:wallets} period={open?period:undefined} select={select} disabled={disabled}/>
  </>;
}
