import assert from 'node:assert/strict';
import test from 'node:test';
import {emptyStudy,saveNote,validateStudy} from '../src/study.ts';
import {restore,encode,blank} from '../src/library.ts';
import {
  emptyDocument,readDocument,validateDocument,localResearch,combine,additions,importDocument,verifyVersions,count,
} from '../src/insights/research.ts';

const cedar={site:'polymarket',demo:true,address:'Sample A',name:'Cedar',value:164.05,asOf:5,unit:'USD',metric:'All-time position PnL'};
const pub={...cedar,demo:false,address:'0x'+'a'.repeat(40),value:-0.00000025,name:'Example'};
const market='0x'+'c'.repeat(64);
const base=saveNote(saveNote({...emptyStudy,markets:['sample:'+market,'public:'+market]},cedar,'Hello 👋',100),pub,'Private note',101);
const saved=[cedar,pub];
const local=localResearch(base,saved,true);
const real=localResearch(base,saved,false);
const parse=(d,demo=true)=>readDocument(JSON.stringify(d),demo);

test('C4: a full library can send either wallet group or leave both copies in place',()=>{
  const address=i=>'0x'+(i+1).toString(16).padStart(40,'0');
  const saved=Array.from({length:30},(_,i)=>({...pub,address:address(i)}));
  const references=Array.from({length:60},(_,i)=>({wallet:'public:polymarket:'+address(30+i),name:'Watch '+i}));
  const state=validateStudy({...base,references},saved);
  const select=scope=>localResearch(state,saved,false,undefined,scope);
  const full=select('all');
  assert.equal(full.wallets.length,90);
  assert.throws(()=>validateDocument(full,false),/60 wallet/);
  const pinned=parse(select('saved'),false),imports=parse(select('references'),false);
  assert.equal(pinned.wallets.length,30);
  assert.deepEqual(imports.wallets,references);
  assert.deepEqual([...pinned.wallets,...imports.wallets],full.wallets);
  const notes=parse(select('none'),false);
  assert.deepEqual(notes.wallets,[]);
  assert.deepEqual(notes.notes,full.notes);
  assert.deepEqual(combine(imports,notes).wallets,references);
  assert.deepEqual(select('all'),full);
});

test('C5: only complete Unicode notes can be saved or edited, old notes stay repairable',()=>{
  const fresh=saveNote(emptyStudy,cedar,'Check 👋 this',1);
  for(const damaged of ['A\ud800B','\udc00','\ud83d👋']){
    assert.throws(()=>saveNote(emptyStudy,cedar,damaged,2));
    assert.throws(()=>saveNote(fresh,cedar,damaged,2,1));
  }
  const legacy={...fresh,notes:[{...fresh.notes[0],text:'Old \ud800'}]};
  const study=restore(encode({...blank,study:legacy})).study;
  assert.deepEqual(study,legacy);
  const draft=localResearch(study,[],true);
  assert.throws(()=>validateDocument(draft,true));
  const edited=saveNote(study,cedar,'Repaired 👋',2,1);
  assert.equal(parse(localResearch(edited,[],true)).notes[0].text,'Repaired 👋');
});

test('device exports scope names, addresses, messages and passive market pins independently',()=>{
  assert.deepEqual(parse(local),local);
  assert.deepEqual(parse(real,false),real);
  assert.equal(local.wallets[0].wallet,'demo:polymarket:sample a');
  assert.equal(real.notes[0].value,'-2.5e-7');
  assert.equal(count(real),3);
  assert.doesNotMatch(JSON.stringify(local),/Private note|public:/);
  assert.doesNotMatch(JSON.stringify(real),/Hello|Sample A/);
  assert.deepEqual(localResearch(base,saved,true,{notes:false,markets:false,wallets:false}),emptyDocument(true));
  assert.throws(()=>parse(local,false));
  assert.throws(()=>parse(real));
  assert.throws(()=>combine(local,real));
  assert.throws(()=>importDocument(base,saved,real,true));
  for(const site of ['polymarket','hyperliquid','pumpfun']){
    const sample={...cedar,site,unit:site==='pumpfun'?'SOL':'USD',address:'Sample B'};
    const doc=localResearch(saveNote(emptyStudy,sample,'Tiny',10),[sample],true);
    assert.deepEqual(parse(doc),doc);
  }
});

test('transferred content cannot run actions or damage other device settings',()=>{
  const before={...emptyStudy,minutes:15,hideGuide:true,checked:101};
  const loaded=importDocument(before,[],local,true);
  assert.equal(loaded.target,null);
  assert.equal(loaded.notes[0].transferred,true);
  assert.equal(loaded.notes[0].value,164.05);
  assert.equal(loaded.minutes,15);
  assert.equal(loaded.hideGuide,true);
  assert.equal(loaded.checked,101);
  assert.equal(loaded.references.length,1);
  assert.equal(loaded.next,2);
  assert.deepEqual(restore(encode({...blank,study:loaded})).study,loaded);
  assert.equal(importDocument(loaded,[],local,true),loaded);
  assert.equal(importDocument(base,saved,local,true),base);
  assert.throws(()=>validateStudy({...loaded,references:[{...loaded.references[0],open:true}]},[]));
  assert.equal(count(additions(local,parse(local))),0);
});

test('versions of a note survive without clobbering edits or assigning colliding IDs',()=>{
  const revised=localResearch(saveNote(base,cedar,'Changed locally',102,1),saved,true);
  const both=combine(revised,local);
  assert.equal(both.notes.length,2);
  assert.equal(both.wallets.length,1);
  const imported=importDocument(base,saved,both,true);
  assert.equal(imported.notes.length,3);
  assert.deepEqual(imported.notes.map(n=>n.id),[3,2,1]);
  assert.deepEqual(imported.notes.slice(1),base.notes);
  assert.equal(imported.references.length,0);
  assert.equal(count(additions(both,local)),0);
  assert.equal(count(additions(local,both)),1);
  const full={...base,next:101,notes:Array.from({length:100},(_,i)=>({...base.notes[0],id:i+1,written:i}))};
  assert.throws(()=>importDocument(validateStudy(full,[]),[],local,true),/enough room/);
  assert.equal(full.next,101);
});

test('fail closed on malformed documents or fields which imply authority',()=>{
  const a=local.notes[0];
  for(const n of [{wallet:real.notes[0].wallet},{text:"\ud800"},{text:'\u202eHello'},{name:'👋'.repeat(257)},
    {value:'1e999'},{value:24},{unit:'SOL'},{value:'100.00000000000000001'},{onRead:'alert'},{written:false}]){
    assert.throws(()=>parse({...local,notes:[{...a,...n}]}));
  }
  for(const d of [{rules:[]},{format:'pw-research/2'},{next:1},{markets:[market,market]},
    {wallets:[{...local.wallets[0],address:'bad'}]},{notes:[a,a]},{wallets:[real.wallets[0]]}]){
    assert.throws(()=>parse({...local,...d}));
  }
  assert.throws(()=>readDocument(JSON.stringify(local).replace('"notes":','"not\\u0065s":[],"notes":'),true));
  const many=Array.from({length:100},(_,i)=>({...a,written:i,text:'本'.repeat(1500)}));
  assert.throws(()=>validateDocument({...local,notes:many},true),/320 KB/);
});

test('reload is scoped to the same local process and persistent workspace',()=>{
  const id={demo:true,space:'a'.repeat(32),instance:'b'.repeat(32)};
  const reply={...id,current:local,previous:null,generation:1};
  assert.deepEqual(verifyVersions(reply,id),reply);
  for(const wrong of [{space:'other'},{instance:'bad'},{demo:false},{generation:-1},{generation:0},
    {previous:real},{current:null,previous:local},{active:true}]){
    assert.throws(()=>verifyVersions({...reply,...wrong},id));
  }
});
