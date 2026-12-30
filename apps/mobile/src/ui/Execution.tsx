import React from 'react';
import {View} from 'react-native';
import {usd} from '../data/common';
import {T,s} from './controls';

export const cash=(v:string)=>Number(v)!==0&&Math.abs(Number(v))<.01?
  (Number(v)<0?'−':'')+'<$0.01':usd(Number(v));

type Counts={filled:number;partial:number;skipped:number;missing:number};
export function FillCounts({row}:{row:Counts}){
  const counts=[['Full',row.filled],['Partial',row.partial],['Skipped',row.skipped],['Unknown',row.missing]] as const;
  return <View accessible accessibilityLabel={counts.map(([k,v])=>v+' '+k.toLowerCase()).join(', ')}
      style={{flexDirection:'row',gap:6,flexWrap:'wrap'}}>
    {counts.map(([k,v])=><View key={k} style={{flexGrow:1,gap:2}}>
      <T small>{k}</T><T style={[s.strong,{fontVariant:['tabular-nums']}]}>{v}</T>
    </View>)}
  </View>;
}
