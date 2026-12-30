/* Hallmark v2.0.0 | shape: app screen | scope: app | theme: Polywitness (docs/DESIGN.md)
   Critique: distinguish explained amounts from transactions merely observed. Use system type and tabular digits.
   Signature: the PnL breakdown and historical depth ladder, with source times next to figures. */
import React from 'react';
import {Alert,Platform,useWindowDimensions,View,type TextInputProps} from 'react-native';
import {Field,Panel,s,T,Tap,useColors} from './controls';
import {amount} from './history';

export function confirmRemove(title:string,detail:string,action:()=>void) {
  if(Platform.OS==='web') {if(window.confirm(title+'\n'+detail))action();}
  else Alert.alert(title,detail,[{text:'Cancel',style:'cancel'},{text:'Remove',style:'destructive',onPress:action}]);
}
export function asTime(ms:number) {
  return new Date(ms).toLocaleString('en-US',{month:'short',day:'numeric',year:'numeric',
    hour:'numeric',minute:'2-digit',second:'2-digit'});
}
export function signed(n:number|null,unit='USD') {
  if(n===null)return 'Unknown';
  if(unit==='USD' && Math.abs(n)>0 && Math.abs(n)<0.005) {
    const value=Math.abs(n)<0.000001?'<0.000001':Math.abs(n).toFixed(6);
    return (n>0?'+':'−')+'$'+value;
  }
  return (n>0?'+':'')+amount(n,unit);
}
export function ink(n:number|null) {
  return n===null || n===0?'text':n<0?'red':'green';
}
export function useWide() {
  const {width,fontScale}=useWindowDimensions();
  return width/Math.max(1,fontScale)>=920;
}
export function Pair({left,right,ratio=1}:{left:React.ReactNode;right:React.ReactNode;ratio?:number}) {
  const wide=useWide();
  return <View style={{gap:20,flexDirection:wide?'row':'column',alignItems:'stretch'}}>
    <View style={[wide&&s.grow,{gap:16}]}>{left}</View>
    <View style={[wide&&{flex:ratio,minWidth:0},{gap:16}]}>{right}</View>
  </View>;
}
export function Labeled({label,hint,...props}:TextInputProps & {label:string;hint?:string}) {
  return <View style={{gap:5,minWidth:0}}>
    <T small style={s.strong}>{label}</T>
    <Field {...props} accessibilityLabel={label}/>
    {hint && <T small>{hint}</T>}
  </View>;
}
type ActionProps={label:string;onPress:()=>void;disabled?:boolean;remove?:boolean};
export function Link({label,onPress,disabled=false,remove=false}:ActionProps){
  return <Tap disabled={disabled} onPress={onPress} style={{alignSelf:'flex-start',paddingHorizontal:3}}>
    <T tone={remove?'red':'blue'} style={s.strong}>{label}</T>
  </Tap>;
}
export function Action({label,onPress,disabled=false}:ActionProps){
  return <Tap primary disabled={disabled} onPress={onPress}><T tone="white" style={s.strong}>{label}</T></Tap>;
}
export function Subhead({title,detail}:{title:string;detail?:string}) {
  return <View style={{gap:5}}>
    <T accessibilityRole="header" style={s.title}>{title}</T>
    {detail&&<T small>{detail}</T>}
  </View>;
}
export function Problem({text}:{text:string}) {
  return text ? <T accessibilityRole="alert" accessibilityLiveRegion="polite" tone="red">{text}</T> : null;
}
export function ChoiceRow({label,detail,selected,choose,disabled}:{label:string;detail?:string;selected:boolean;choose:()=>void;disabled?:boolean}) {
  const c=useColors();
  return <Tap accessibilityState={{selected}} onPress={choose} disabled={disabled}
    style={{...s.row,paddingVertical:8,paddingHorizontal:12,backgroundColor:selected?c.chosen:c.raised}}>
    <View style={s.grow}>
      <T tone={selected?'blue':'text'} style={s.strong}>{label}</T>
      {!!detail && <T small>{detail}</T>}
    </View>
    <T small tone={selected?'blue':'muted'}>{selected?'Selected':'Choose'}</T>
  </Tap>;
}
export function DataLine({label,value}:{label:string;value:string}) {
  return <View style={s.split}><T tone="muted">{label}</T><T selectable style={[s.right,s.strong]}>{value}</T></View>;
}
export function Reading({label}:{label:string}) {
  const c=useColors();
  return <Panel><T accessibilityLiveRegion="polite">{label}</T>
    {[0,1,2].map(i=><View key={i} style={{height:32,borderRadius:6,backgroundColor:c.raised}}/>)}
  </Panel>;
}
