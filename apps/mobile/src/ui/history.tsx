import React, { useId,useState } from 'react';
import { View } from 'react-native';
import Svg, { Circle, Defs, LinearGradient, Line, Path, Stop } from 'react-native-svg';
import type { Wallet, Period } from '../types';
import { Choices, s, T, useColors } from './controls';

const periods: [Period, string][] = [['day', '1D'], ['week', '1W'], ['month', '1M'], ['all', 'All']];
const usd = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const sol = new Intl.NumberFormat('en-US', { maximumFractionDigits: 9 });

export function amount(n: number | null, unit: string) {
  if (n == null || !Number.isFinite(n)) return 'Unavailable';
  if (unit === 'SOL') return sol.format(n) + ' SOL';
  return (n < 0 && Math.abs(n) >= 0.005 ? '−$' : '$') + usd.format(Math.abs(n));
}

export function Trend({ values, mini = false }: { values: number[]; mini?: boolean }) {
  const c = useColors();
  const id = 'area' + useId().replace(/[^a-zA-Z0-9]/g, '');
  const [width,measure]=useState(320);
  if (values.length < 2 || !values.every(Number.isFinite)) return null;
  const high = Math.max(...values);
  const low = Math.min(...values);
  const w = mini ? 62 : width;
  const h = mini ? 30 : 148;
  const pad = mini ? 2 : 8;
  const y = (n: number) => high === low ? h / 2 : pad + (high - n) / (high - low) * (h - 2 * pad);
  const path = values.map((n, i) =>
    (i ? 'L' : 'M') + (pad + (w - 2 * pad) * i / (values.length - 1)) + ',' + y(n)).join(' ');
  const lastY = y(values[values.length - 1]);
  return <View style={{ width: mini ? w : '100%' }}
    onLayout={mini?undefined:({nativeEvent})=>measure(Math.max(32,Math.round(nativeEvent.layout.width)))}>
    <Svg width="100%" height={h} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
      {!mini && <>
        <Defs>
          <LinearGradient id={id} x1="0%" y1="0%" x2="0%" y2="100%">
            <Stop offset="0" stopColor={c.blue} stopOpacity={0.2} />
            <Stop offset="1" stopColor={c.blue} stopOpacity={0} />
          </LinearGradient>
        </Defs>
        {[pad, h / 2, h - pad].map(row => <Line key={row} x1={pad} x2={w - pad}
          y1={row} y2={row} stroke={c.line} strokeDasharray="3 4" />)}
        <Path d={path + ` L${w - pad},${h} L${pad},${h} Z`} fill={`url(#${id})`} />
      </>}
      <Path d={path} fill="none" stroke={c.blue} strokeWidth={mini ? 1.8 : 2.6}
        strokeLinejoin="round" strokeLinecap="round" />
      {!mini && <Circle cx={w - pad} cy={lastY} r={5} fill={c.blue} stroke={c.panel} strokeWidth={2} />}
    </Svg>
    {!mini && <View style={s.split}>
      <T small>Low {amount(low, 'USD')}</T>
      <T small>High {amount(high, 'USD')}</T>
    </View>}
  </View>;
}

export function History({ wallet, period, choose }: {
  wallet: Wallet; period: Period; choose: (p: Period) => void;
}) {
  const available = periods.filter(([key]) => wallet.series[key]?.length);
  const chosen = available.find(([key]) => key === period)?.[0] ?? available[available.length - 1]?.[0] ?? 'all';
  const values = wallet.series[chosen] ?? [];
  const change = values[values.length - 1] - values[0];
  const flat = Math.abs(change) < 0.005;
  return <>
    <View style={{ gap: 4 }}>
      <T small>{wallet.metric}</T>
      <T adjustsFontSizeToFit numberOfLines={1} style={{ fontSize: 36, fontWeight: '700', letterSpacing: -1 }}>
        {amount(wallet.value, wallet.unit)}
      </T>
      {values.length > 1 && <T small tone={flat ? 'muted' : change > 0 ? 'green' : 'red'} style={s.strong}>
        {change > 0 && !flat ? '+' : ''}{amount(change, wallet.unit)} since first point shown
      </T>}
    </View>
    {wallet.site !== 'pumpfun' && <>
      {values.length > 1 ? <Trend values={values} /> : <T small>Too few samples for a chart.</T>}
      {available.length > 1 && <Choices options={available} value={chosen} change={choose} />}
    </>}
  </>;
}
