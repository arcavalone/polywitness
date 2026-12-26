// Launch from tests.connect_browser, with a disposable local origin and a fake phone.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const readline = require("node:readline");
(async()=>{
  const input=readline.createInterface({input:process.stdin})[Symbol.asyncIterator]();
  const {url,code}=JSON.parse((await input.next()).value);
  const browser=await chromium.launch({channel:"chrome"});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    await page.route("**/*",route=>new URL(route.request().url()).origin===url?route.continue():route.abort());
    const tools=await page.context().newCDPSession(page);
    await tools.send("WebAuthn.enable");
    await tools.send("WebAuthn.addVirtualAuthenticator",{options:{
      protocol:"ctap2",transport:"internal",hasResidentKey:true,
      hasUserVerification:true,isUserVerified:true,automaticPresenceSimulation:true
    }});
    await page.goto(url);
    assert.equal(await page.evaluate(()=>window.inlineRan),undefined);
    const match=await page.evaluate(async code=>{
      const encode=value=>btoa(String.fromCharCode(...new Uint8Array(value))).replaceAll("+","-").replaceAll("/","_").replace(/=+$/,"");
      const decode=value=>Uint8Array.from(atob(value.replaceAll("-","+").replaceAll("_","/")),x=>x.charCodeAt(0));
      let token;
      const post=async(path,data={})=>{
        const headers={"Content-Type":"application/json"};
        if(token)headers["X-Polywitness-Session"]=token;
        const response=await fetch(path,{method:"POST",headers,body:JSON.stringify(data)});
        if(!response.ok)throw Error(path+" failed "+response.status);
        if(response.status!==204)return response.json();
      };
      const o=await post("/options");
      const cred=await navigator.credentials.create({publicKey:{
        rp:{id:location.hostname,name:"Polywitness"},
        user:{name:"phone",displayName:"Phone",id:crypto.getRandomValues(new Uint8Array(16))},
        challenge:decode(o.challenge),pubKeyCredParams:[{type:"public-key",alg:-7}],
        authenticatorSelection:{userVerification:"required"},attestation:"none"
      }});
      const {match}=await post("/register",{code,id:encode(cred.rawId),client:encode(cred.response.clientDataJSON),
        auth:encode(cred.response.getAuthenticatorData()),spki:encode(cred.response.getPublicKey())});
      window.exercise=async()=>{
        const q=await post("/options");
        const g=await navigator.credentials.get({publicKey:{
          challenge:decode(q.challenge),rpId:location.hostname,userVerification:"required",
          allowCredentials:[{type:"public-key",id:decode(q.id)}]
        }});
        token=(await post("/unlock",{id:encode(g.rawId),challenge:q.challenge,client:encode(g.response.clientDataJSON),
          auth:encode(g.response.authenticatorData),sig:encode(g.response.signature)})).token;
        await post("/heartbeat");
        const views=[];
        for(const site of ["polymarket","hyperliquid","pumpfun"]){
          const data=await post("/call",{path:"/api/overview",params:{site},wallet:""});
          if(!data.demo || !data.address) throw Error("Expected a sample wallet");
          views.push(data.site || "polymarket");
        }
        await post("/close");
        token=undefined;
        return views;
      };
      return match;
    },code);
    console.log(match);
    assert.equal((await input.next()).value,"confirmed");
    for(let n=0;n<2;n++)assert.deepEqual(await page.evaluate(()=>window.exercise()),["polymarket","hyperliquid","pumpfun"]);
    assert.deepEqual(await page.evaluate(()=>[localStorage.length,sessionStorage.length,document.cookie]),[0,0,""]);
    console.log("passed");
  }finally{await browser.close();process.stdin.destroy()}
})().catch(e=>{console.error(e);process.exitCode=1});

