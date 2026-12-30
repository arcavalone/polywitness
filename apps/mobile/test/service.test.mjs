import {test} from 'node:test';
import assert from 'node:assert/strict';
import {threshold,validateStatus,watchRequest} from '../src/insights/service.ts';

const rule={key:'Sample A',direction:'above',threshold:18000};
const state={space:'a'.repeat(32),instance:'b'.repeat(32),demo:true,revision:1,active:true,
  busy:false,permitted:true,issue:null,cooldown:0,minutes:5,nextDue:500000,
  rules:[rule],latest:{'Sample A':{state:'ready',checked:201,asOf:200,met:true,value:20600}},
  alerts:[{...rule,id:1,asOf:200,previousAt:100,value:20600,previous:16400,read:false,received:201}]};

test('workspace thresholds are signed whole cents with an explicit limit',()=>{
  assert.equal(threshold(' 0.01 '),1);
  assert.equal(threshold('-1000000000000.00'),-1e14);
  assert.equal(threshold('-10.4'),-1040);
  for(const t of ['+1','1e-3','0.009','1000000000000.01','NaN','1,000.0','', '1.']){
    assert.equal(threshold(t),null);
  }
});

test('wrong scope, partial observations and inconsistent notifications cannot enter the UI',()=>{
  assert.deepEqual(validateStatus(state,true),state);
  assert.throws(()=>validateStatus(state,false));
  for(const invalid of [{space:'x'},{minutes:1},{rules:[rule,rule]},
    {rules:[{...rule,key:'0x'+'a'.repeat(40)}]},
    {latest:{'Sample A':{state:'ready',checked:201}}},{latest:{bad:{state:'stale',checked:1}}},
    {alerts:[state.alerts[0],state.alerts[0]]},{alerts:[{...state.alerts[0],previousAt:200}]},
    {alerts:[{...state.alerts[0],value:17900}]},{alerts:[{...state.alerts[0],received:199}]},
    {rules:[{...rule,threshold:true}]},{nextDue:null},{active:false}]){
    assert.throws(()=>validateStatus({...state,...invalid},true));
  }
});

test('standalone mode cannot contact a server or arm a workspace',async()=>{
  const signal=new AbortController().signal;
  await assert.rejects(watchRequest(true,signal),/desktop app/);
  await assert.rejects(watchRequest(true,signal,{action:'pause'}),/Reload/);
});
