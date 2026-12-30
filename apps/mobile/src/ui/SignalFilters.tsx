import React from 'react';
import {View} from 'react-native';
import {Choices,s,T,Tap,useColors} from './controls';
import {Labeled,Link,Problem} from './layout';
import type {Check,Level,Signal} from '../insights/marketSignals.mjs';

type Props={
  checks:Check[];signal?:Signal;choose:(v:Signal|undefined)=>void;
  cents:string;edit:(v:string)=>void;direction:Level['direction'];setDirection:(v:Level['direction'])=>void;
};
export function SignalFilters({checks,signal,choose,cents,edit,direction,setDirection}:Props){
  const c=useColors();
  const price=signal==='price';
  const priceValid=/^[1-9]\d?$/.test(cents);
  return <>
    <T small>Pick a row to narrow this page. Counts show matches out of markets with enough data.</T>
    {checks.map(({key,label,matched,known})=>{
      if(key==='price')return null;
      const selected=key===signal;
      return <Tap key={key} accessibilityState={{selected}} accessibilityLabel={label+', '+matched+' of '+known+' checked'}
        onPress={()=>choose(selected?undefined:key)}
        style={{padding:10,gap:6,alignItems:'stretch',backgroundColor:selected?c.chosen:c.raised}}>
        <View style={s.split}>
          <T tone={selected?'blue':'text'} style={s.strong}>{label}</T>
          <T small tone={selected?'blue':'muted'}>{known?matched+' of '+known:'No data'}</T>
        </View>
        {known>0&&<View style={{height:4,backgroundColor:c.line}}>
          <View style={{height:4,width:`${100*matched/known}%`,backgroundColor:selected?c.blue:c.muted}}/>
        </View>}
      </Tap>;
    })}
    <Tap accessibilityState={{expanded:price}} onPress={()=>choose(price?undefined:'price')}
      style={{padding:10,backgroundColor:price?c.chosen:c.raised}}>
      <T tone="blue" style={s.strong}>First outcome price</T>
    </Tap>
    {price&&<>
      <Choices options={[[ 'above','At or above' ],['below','At or below']]} value={direction} change={setDirection}/>
      <Labeled label="Price in cents" value={cents} onChangeText={edit} keyboardType="number-pad" maxLength={3}/>
      {!priceValid&&<Problem text="Enter a whole number from 1 to 99."/>}
    </>}
    {signal&&<Link label="Clear signal" onPress={()=>choose(undefined)}/>}
    <T small>One observation. Use the counts to inspect the evidence. They do not measure the chance of a win.</T>
  </>;
}
