// Use apps/check_insights.py. Each URL belongs to its temporary synthetic server.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');
const [demo, local, output, workspace, large] = process.argv.slice(2);
for (const url of [demo,local,workspace,large]) assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/insights$/);
if (output) fs.mkdirSync(output,{recursive:true});

const failures=[];
let checks=0;
async function inspect(browser,url,width,height,scheme,run) {
  const origin = new URL(url).origin;
  const context=await browser.newContext({
    viewport:{width,height},colorScheme:scheme,timezoneId:'America/Chicago',
    locale:'en-US', serviceWorkers:'block',
  });
  const page=await context.newPage();
  const errors=[];
  const reads=[];
  const prefix = width+'-'+scheme;
  // Use a corrupt sentinel in the other storage area. A mix-up must never
  // open it, stop normal loading or replace it with the active library.
  const sentinel=url!==local&&url!==large?'polywitness-library-v1':'polywitness-samples-v1';
  const desktopSpace=url===workspace||url===large;
  await context.addInitScript(key=>{
    if(localStorage.getItem(key)===null)localStorage.setItem(key,'fixture');
  },sentinel);
  page.setDefaultTimeout(4500);
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',msg=>{
    if(msg.text().includes('status of 409')&&msg.location().url.startsWith(origin+'/api/insights/library/book?'))return;
    if (msg.type()==='error' && !msg.text().includes('status of 502')) errors.push(msg.text().slice(0,200));
  });
  await context.route('**/*',r=>{
    const req=r.request(), u=new URL(req.url());
    const operation=desktopSpace&&req.method()==='POST'&&u.pathname==='/api/insights/workspace'&&!u.search;
    if(u.origin!==origin || (req.method()!=='GET'&&!operation)) {
      errors.push('Unexpected request outside the local GET fixture');
      return r.abort();
    }
    if(u.pathname.startsWith('/api/'))reads.push(u.pathname);
    return r.continue();
  });
  const label=(s)=>page.getByText(s,{exact:typeof s==='string'}).first();
  const field=(s)=>page.getByLabel(s,{exact:true});
  const see=async s=>{await label(s).waitFor();checks++;};
  const missing=async s=>{assert.equal(await label(s).count(),0,String(s));checks++;};
  const click=async s=>{await label(s).click();};
  const button=async name=>page.getByRole('button',{name,exact:true}).click();
  const tab=async name=>page.getByRole('tab',{name,exact:true}).click();
  const fill=async (s,v)=>field(s).fill(v);
  const dialog=async (action,accept)=>{
    const next=page.waitForEvent('dialog');
    const press=action();
    const pop=await next;
    assert.equal(pop.type(),'confirm');
    await (accept?pop.accept():pop.dismiss());
    await press;
  };
  const shot=async (name,top=true)=>{
    if(top)await page.evaluate(()=>{for(const n of document.querySelectorAll('div'))if(n.scrollTop>0)n.scrollTop=0;});
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const info=await page.evaluate(()=>{
      const controls=[...document.querySelectorAll('input,textarea,[role="button"],[role="tab"],[role="checkbox"]')];
      const tiny=[],over=[];
      for(const el of controls) {
        const r=el.getBoundingClientRect();
        const name=el.getAttribute('aria-label')||el.innerText?.slice(0,35);
        if(!r.height||!r.width)continue;
        if(r.width<43.9||r.height<43.9)tiny.push([name,Math.round(r.width),Math.round(r.height)]);
        if(r.left<-.5||r.right>innerWidth+.5)over.push(name);
      }
      return {tiny,over,bodyWidth:document.body.scrollWidth,count:controls.length};
    });
    if(info.over.length || info.tiny.length || info.bodyWidth>width) {
      failures.push({prefix,name,...info});
    }
    if(output)await page.screenshot({path:path.join(output,prefix+'-'+name+'.png')});
  };
  try {
    await page.goto(url);
    await see('Rankings');
    await run({page,click,button,tab,field,fill,see,missing,shot,dialog,reads});
    assert.equal(await page.evaluate(key=>localStorage.getItem(key),sentinel),'fixture');
    if(url===demo)assert(reads.every(u=>u==='/api/mode'), 'Demo tried to read from a venue or tape');
    if(desktopSpace)assert(reads.every(u=>['/api/mode','/api/insights/workspace'].includes(u)),'Unexpected workspace read');
    assert.deepEqual(errors,[]);
    console.log(prefix,run.name,checks,'checks so far');
  } catch(err) {
    if(output)await page.screenshot({path:path.join(output,prefix+'-failure.png')}).catch(()=>{});
    const body=await page.locator('body').innerText().catch(()=>'');
    console.error(run.name, errors, reads.slice(-15),body.slice(-1400));
    throw err;
  } finally {await context.close();}
}

async function examples({page,button,click,tab,fill,see,missing,shot,dialog}) {
  await shot('home');
  const list=page.getByRole('main').getByRole('tablist',{name:'Polywitness sections'});
  const selected=list.getByRole('tab',{selected:true});
  assert.equal(await list.getByRole('tab').count(),5);
  await selected.focus();
  for(const [key,name] of [['ArrowLeft','Library'],['ArrowRight','Home'],['End','Library'],['Home','Home']]){
    await page.keyboard.press(key);
    const panel=page.getByRole('tabpanel',{name,exact:true});
    await panel.waitFor();
    assert.equal(await selected.innerText(),name);
    assert.equal(await selected.getAttribute('aria-controls'),await panel.getAttribute('id'));
    assert.equal(await list.locator('[tabindex="0"]').count(),1);
    assert(await selected.evaluate(el=>el===document.activeElement));
    checks++;
  }
  await page.keyboard.press('Tab');
  assert(await page.getByRole('tabpanel').evaluate(el=>el===document.activeElement));
  checks++;
  await click('Trader DNA');
  await see('Market concentration');
  await shot('dna');
  await tab('Analyze');
  await click('Compare wallets');
  await see('Trading patterns');
  await page.getByText('Trading patterns',{exact:true}).scrollIntoViewIfNeeded();
  await shot('comparison',false);
  await tab('Home');
  await page.keyboard.press('Tab');
  assert(await page.evaluate(()=>getComputedStyle(document.activeElement).outlineStyle!=='none'));
  await click('What changed?');
  await see('+$23.00');
  await shot('changes');
  await click('Advance sample by one day');
  await see('+$42.00');
  await see('Sample settlement');
  const fees=page.getByRole('button',{name:'Fees and rewards'});
  assert.equal(await fees.getAttribute('aria-expanded'),'false');
  await click('Fees and rewards');
  assert.equal(await fees.getAttribute('aria-expanded'),'true');
  checks++;
  await see('Rewards');
  await tab('Home');
  await button('Add to watchlist');
  await button('Remove from watchlist');
  await page.reload();
  await see('$206.00');
  await button('Add to watchlist');
  await page.reload();
  await see('$206.00');
  await click('Rankings');
  await click('Save both samples');
  await click('Watchlist');
  await see(/Sample dates differ.*Birch/);
  await click('Sample');
  await button('Open sample Birch');
  await click('What changed?');
  await click('Advance sample by one day');
  await see('Sample settlement');
  await tab('Home');
  await click('Rankings');
  await click('Watchlist');
  await see('1. Cedar');
  await tab('Library');
  await click('Settings');
  await dialog(()=>click('Clear local data'),false);
  await dialog(()=>click('Clear local data'),true);
  await see('Save both samples');
  await page.reload();
  await see('$164.00');
  await see('Save both samples');
  await missing('$206.00');
}

async function standalone({page,tab,button,click,fill,see,missing,shot,reads}) {
  // Serve the same assets at the ordinary Expo web root without a desktop API.
  await page.route(new URL('/',demo).href,async route=>{
    const response=await route.fetch({url:demo});
    await route.fulfill({response});
  });
  reads.length=0;
  await page.goto(new URL('/',demo).href);
  await tab('Analyze');
  await see('Try sample');
  await missing('Look up');
  await click('Hyperliquid');
  await click('Second sample');
  await see('Hyperliquid sample');
  await click('Pump.fun');
  await click('Try sample');
  await see('Pump.fun sample');
  await tab('Library');
  await click('Connect to desktop');
  await see('Sample preview');
  await missing('Open in browser');
  await click('Trade replay');
  await click('Simulate fill');
  await see('10 of 10 shares');
  await shot('standalone');
  await tab('Home');
  await click('Rankings');
  await click('Polymarket');
  await missing('Load rankings');
  await see(/Public rankings are off/);
  await missing(/Load the board/);
  await missing('Market category');
  await missing('Filter wallets');
  await shot('preview');
  await click('View sample rankings');
  await see('Open Cedar');
  await click('Watchlist');
  await missing('Public wallets');
  await see('Sample wallets only');
  // Identical names on two venues need distinct group actions and matches.
  await click('Save both samples');
  await tab('Analyze');
  await click('Hyperliquid');
  await click('Try sample');
  await button('Add to watchlist');
  await tab('Home');
  await click('Groups');
  await fill('Group name','Two sites');
  await click('Create group');
  await button('Add Cedar on Polymarket');
  await button('Add Cedar on Hyperliquid');
  await click('Add group alert');
  await click('All time');
  await fill('Threshold in USD','100');
  await click('Save alert');
  await see('Cedar on Polymarket matches at $164.00');
  await see('Cedar on Hyperliquid matches at $164.00');
  await see('No new crossings yet.');
  await shot('two-sites');
  assert.deepEqual(reads,[]);
}

async function watch({page,button,click,tab,fill,see,missing,shot,dialog}) {
  await click('Rankings');
  await see('Open Cedar');
  await shot('discovery');
  if(page.viewportSize().width<920)await click('Filter wallets');
  await fill('Filter by name or address','No such sample');
  await see(/No usable rows/);
  await click('Clear filters');
  await click('Share volume');
  await click('Save both samples');
  await click('Watchlist');
  await see('1. Cedar');
  await see('2. Birch');
  await shot('rankings');
  await click('Smallest drop');
  await fill('Maximum peak drop in USD','1');
  await see(/hidden by filters/);
  await click('Clear filters');
  await click('Sample');
  await button('Open sample Cedar');
  await see('Explore wallets');
  await tab('Home');
  await click('Groups');
  await fill('Group name','Market lab');
  await click('Create group');
  await button('Add Cedar');
  await button('Add Birch');
  await fill('Rename group','My group');
  await click('Save name');
  await see('My group');
  await shot('groups');
  await click('Add group alert');
  await click('All time');
  await fill('Threshold in USD','0');
  await click('Save alert');
  await see(/positive amount/);
  await fill('Threshold in USD','180');
  await click('Save alert');
  await see('Active');
  await click('Pause');
  await see('Paused');
  await click('Resume');
  await see('Active');
  await tab('Home');
  await click('Wallet monitor');
  await see('Selected · Cedar (sample)');
  await page.clock.install();
  await click('Start monitor');
  await see('Every 5 minutes while open');
  await page.clock.fastForward(300100);
  await see('1 new alert for Cedar');
  await shot('monitor');
  await click('Pause monitor');
  await page.clock.fastForward(301000);
  await see('Start monitor');
  await tab('Home');
  await button('Open 1 unread alert');
  await see('New');
  await see(/^\$206\.00 on/);
  await click('Check now');
  await see('Cedar on Polymarket matches at $206.00');
  await see('Cedar on Polymarket (sample)');
  await shot('alerts');
  await click('Mark all read');
  await see('Read');
  await page.reload();
  await see('Alerts');
  await missing('Alerts (1)');
  await click('What changed?');
  await click('Advance sample by one day');
  await click('Advance sample by one day');
  await tab('Home');
  await click('Alerts (1)');
  await see('Read');
  await see('New');
  await dialog(()=>click('Remove rule'),false);
  await see('Active');
  await dialog(()=>click('Remove rule'),true);
  await see('No new crossings yet.');
  await tab('Home');
  await click('Groups');
  await dialog(()=>click('Remove group'),true);
  await see('No groups yet');
  await tab('Home');
  await missing('Save both samples');
  await shot('saved');
}

async function replay({page,click,tab,fill,see,missing,shot}) {
  const edit=async()=>{if(page.viewportSize().width<920)await click('Edit simulation');};
  await click('Trade replay');
  await see('Trade simulation');
  await click('Compare sizes and delays');
  await see('3 of 4 arrival times have usable depth.');
  await see('12 of 20 shares');
  await see(/Coverage gap/);
  await see('Could not fill the whole order');
  await shot('scenarios');
  await edit();
  await click('1, 5, 30 s');
  await click('Compare sizes and delays');
  await see('1 of 4 arrival times have usable depth.');
  await see('30 s later');
  await see('Full fill at a worse price after fees');
  await edit();
  await click('0.5, 1, 1.5 s');
  await fill('Delay in ms','250');
  await fill('Fee in bps','100');
  await click('Simulate fill');
  await see('10 of 10 shares');
  await see('$0.506');
  await see('−$5.1106');
  await see('Arrival 1250 ms');
  await see('Book 1000 ms');
  await shot('replay');
  await click('Show snapshot to copy');
  const snapshot=await page.getByText(/^\{"asset":/).innerText();
  assert.equal(JSON.parse(snapshot).t,1000);
  await edit();
  await fill('Price limit','0.50');
  await missing('Hypothetical fill');
  await click('Simulate fill');
  await see('4 of 10 shares');
  await see(/next ask exceeded/);
  await edit();
  await click('Sell');
  await fill('Price limit','0.48');
  await click('Simulate fill');
  await see('6 of 10 shares');
  await see(/next bid fell below/);
  await edit();
  await fill('Delay in ms','1000');
  await click('Simulate fill');
  await see(/Coverage gap/);
  await missing('Hypothetical fill');
  await shot('gap');
  await click('Paste book');
  await click('Use a sample snapshot');
  await fill('Price limit','');
  await click('Compare two sizes');
  await see('Pasted snapshot · source unverified');
  await see('Full fill without a reference price');
  await missing('30 s later');
  await edit();
  await fill('Price limit','0.48');
  await fill('Book snapshot JSON',JSON.stringify({...JSON.parse(snapshot),t:8640000000000001}));
  await click('Simulate fill');
  await see(/nonnegative milliseconds/);
  await missing('Hypothetical fill');
  await fill('Book snapshot JSON',snapshot);
  await click('Simulate fill');
  await see('6 of 10 shares');
  await see(/source and coverage are unverified/);
  await tab('Library');
  await click('Settings');
  await click('Dark');
  await page.reload();
  await see('Rankings');
  await shot('night');
}

async function recoverPoll({page,tab,click,see}) {
  await page.clock.install();
  await page.reload();
  await tab('Library');
  await click('Research workspace');
  await see('Paused on this computer');
  const endpoint=new URL('/api/insights/workspace',page.url()).href;
  const missOnce=()=>page.route(endpoint,route=>route.fulfill({json:{}}),{times:1});
  await missOnce();
  await page.clock.fastForward(31000);
  const error=page.getByText('Unexpected workspace status. Reopen the desktop app.',{exact:true});
  await error.waitFor();
  await page.clock.fastForward(31000);
  await error.waitFor({state:'detached'});
  checks++;
  await missOnce();
  await page.reload();
  await see('Check desktop status · 0 unread');
  await page.clock.fastForward(31000);
  await tab('Library');
  await click('Research workspace');
  await see('Paused on this computer');
}

async function watchedPages({page,click,button,tab,fill,see,missing,shot}) {
  const address='0x'+'d'.repeat(40);
  const api=new URL('/api/insights/',page.url()).href;
  let stats=0,activity=0;
  for(const part of ['user-stats','user-pnl','activity']){
    await page.route(api+part+'*',async route=>{
      assert.equal(route.request().headers()['x-wallet'],address);
      if(part==='user-stats')return route.fulfill({json:{data:{all_time_pnl:{position_pnl:101+stats++}}}});
      if(part==='user-pnl')return route.fulfill({json:{data:{points:[{timestamp:4,position_pnl:100}]}}});
      const title=['Original page','Second page','Watch reading','Third page','Manual reading'][activity++];
      const cursor=activity<=2?'next-'+activity:null;
      return route.fulfill({json:{data:[{type:'TRADE',timestamp:8-activity,proxy_wallet:address,
        token_id:'1',side:'BUY',size:10,price:'0.5',title}],pagination:{has_more:!!cursor,next_cursor:cursor}}});
    });
  }
  await tab('Analyze');
  await fill('Polymarket public wallet address',address);
  await click('Look up');
  await see('Original page');
  await button('Add to watchlist');
  await click('Load more');
  await see('Second page');
  await tab('Home');await click('Wallet monitor');await click('Start monitor');
  await click('Refresh now');
  await see(/Updated .*No new crossings/);
  await tab('Analyze');
  await see('Second page');
  await missing('Watch reading');
  await see(/A newer reading is saved/);
  await click('Load more');await see('Third page');
  await see(/A newer reading is saved/);
  assert.equal(await page.evaluate(()=>JSON.parse(localStorage.getItem('polywitness-library-v1')).saved[0].value),102);
  await shot('watch-pages');
  await button('Refresh wallet');await see('Manual reading');await missing('Second page');
}

async function oldPrices({page,click,tab,fill,see,missing,shot}) {
  await page.evaluate(()=>{
    const activity=['0.9999999999999999','0.5','0.00000000000001'].map((price,i)=>({
      id:String(i),ms:2999+i,title:'Rain',time:'Noon',detail:'Buy',amount:'7',
      replay:{asset:'1',side:'buy',shares:'7',price}}));
    const sample={address:'0x'+'a'.repeat(40),name:'Legacy preview',site:'polymarket',asOf:4000,
      demo:false,metric:'Position PnL',value:10,unit:'USD',series:{},stats:[],activity,notes:[]};
    localStorage.setItem('polywitness-library-v1',JSON.stringify({version:2,saved:[sample],recent:[],previous:[],
      theme:'system',locked:false,signals:{version:1,nextId:1,groups:[],rules:[],history:[]},
      study:{next:1,notes:[],minutes:5,target:null,checked:null}}));
  });
  await page.reload();await tab('Home');await click('Legacy preview');
  await tab('Replay');await click('Portfolio');await fill('Arrival delay in ms','250');await click('Check wallet trades');
  await see('Depth available at arrival');
  await see('1 of 1');
  await see('Trades skipped because the saved price rounds to 0 or 1 at 12 decimals · 2');
  await shot('legacy-prices');
  await click('Clear history');
  await missing(/Trades skipped because/);
}

async function walletSwitch({page,click,tab,fill,see,missing,shot}) {
  const first='0x'+'a'.repeat(40),second='0x'+'b'.repeat(40);
  const release=Promise.withResolvers();
  const api=new URL('/api/insights/',page.url()).href;
  for(const part of ['user-stats','user-pnl','activity']){
    await page.route(api+part,async route=>{
      const address=route.request().headers()['x-wallet'];
      assert([first,second].includes(address));
      const entry={type:'TRADE',timestamp:3,proxy_wallet:address,title:'Rain by noon?',
        token_id:'1',size:7,side:'BUY',price:address===first?'0.49':'0.4985714285714286'};
      if(part==='user-stats'&&address===second)await release.promise;
      const json=part==='user-stats'?{data:{all_time_pnl:{position_pnl:120}}}:
        part==='user-pnl'?{data:{points:[{timestamp:3,position_pnl:120}]}}:
        {data:address===first?[entry]:[entry,{...entry,timestamp:2,size:10,price:'0.50'},
          {...entry,timestamp:1,price:null}],pagination:{has_more:false,next_cursor:null}};
      await route.fulfill({json});
    });
  }
  const lookup=async address=>{await fill('Polymarket public wallet address',address);await click('Look up');};
  await tab('Analyze');
  await lookup(first);
  await see('Rain by noon?');
  await Promise.all([page.waitForRequest(api+'user-stats'),lookup(second)]);
  try{
    await tab('Replay');
    await click('Portfolio');
    await see('From 0xaaaa…aaaa');
    await fill('Arrival delay in ms','250');
    await click('Check wallet trades');
    await see('Depth available at arrival');
  }finally{release.resolve();}
  await page.getByText('From 0xaaaa…aaaa',{exact:true}).waitFor({state:'detached'});
  await missing('Depth available at arrival');
  await click('Portfolio');
  await see('From 0xbbbb…bbbb');
  await missing('Set portfolio limits');
  await tab('Home');
  await click('Trader DNA');
  await see('$8.49');
  await see('1 of 3 trade rows excluded for missing or invalid fields.');
  await shot('trade-exclusions');
}

async function integrated({page,click,tab,button,fill,see,missing,shot,reads}) {
  await tab('Analyze');
  await see('Look up');
  await click('Rankings');
  await click('Polymarket');
  await see('Load rankings');
  for(const category of ['Sports','Politics','Crypto','Esports','Combos'])await click(category);
  await see('Combos rank by profit only.');
  await missing('Share volume');
  await click('Overall');
  await see('Share volume');
  await see(/Load the board/);
  assert(!reads.some(path=>path.startsWith('/api/insights/')));
  await click('Load rankings');
  await see('Example Rain');
  await shot('venue-fixture');
  await button('Look up Example Rain');
  await see('$120.00');
  await see('Rain by noon?');
  await button('Add to watchlist');
  await click('What changed?');
  await see('One snapshot so far');
  await click('Open wallet');
  await button('Refresh wallet');
  await see('$164.00');
  await click('What changed?');
  await see('+$44.00');
  await see('Unexplained difference');
  await see('$0.00');
  await tab('Analyze');
  await click('Simulate this trade');
  await see('Load recorded outcomes');
  await click('Load recorded outcomes');
  await see('Matched recording');
  assert(reads.includes('/api/insights/library/match'));
  await see(/Using Rain by noon/);
  await fill('Delay in ms','250');
  await click('Compare sizes and delays');
  await see('Could you match the trade?');
  await see('Recording · default');
  await click('Simulate fill');
  await see('50 of 50 shares');
  await see('$28.57');
  await see('Reported trade price');
  await shot('tape');
  await click('Selected / default');
  await see('Choose a recording');
  await see(/Using Rain by noon/);
  const gap=page.waitForResponse(r=>r.url().startsWith(new URL('/api/insights/library/book?',page.url()).href));
  await fill('Delay in ms','1500');
  await click('Simulate fill');
  assert.equal((await gap).status(),409);
  await see(/No reliable book/);
  await missing('Hypothetical fill');
  await fill('Delay in ms','30000');
  await click('Simulate fill');
  await see(/inside the recording/);
  await missing('Hypothetical fill');
  await click('Portfolio');
  await fill('Arrival delay in ms','250');
  await click('Check wallet trades');
  await see('Depth available at arrival');
  await missing('At most 500 ms old');
  await click('Set portfolio limits');
  await fill('Fee in basis points','0');
  await click('Run portfolio');
  await see('1 order with depth · 0 missing inputs');
  await click('Compare arrival delays');
  await fill('Second delay in ms','250');
  await click('Compare recorded delays');
  await see(/Choose a different delay/);
  await fill('Second delay in ms','0');
  await click('Compare recorded delays');
  await see('250 ms vs 0 ms');
  await shot('journal-comparison',false);
  await tab('Discover');
  await click('Markets');
  await click('Polymarket');
  await click('Watchlist activity');
  await click('Load markets');
  await see('A rainy morning?');
  await click('Show signal filters');
  await button('Volume pace, 0 of 0 checked');
  await see('0 matched · 0 outside the rule · 1 unknown');
  await missing('A rainy morning?');
  await click('Close signal filters');
  await button('Show details for A rainy morning?');
  await see('Open wallet');
  await see('Rain 57¢');
  await shot('market-fixture',false);
  await tab('Home');
  await click('Alerts');
  await click('Month');
  await fill('Threshold in USD','180');
  await click('Save alert');
  await see('Awaiting data');
  await see(/Incomplete reading for .* on Polymarket\./);
  await see(/Refresh when the full period is available/);
  await missing('No match in the available readings.');
  await click('Week');
  await fill('Threshold in USD','180');
  await click('Save alert');
  await see('Active');
  await see('No match in the available readings.');
  await shot('dated-check');
  await tab('Analyze');
  await button('Refresh wallet');
  await see(/Refresh incomplete/);
  await see('$164.00');
  await missing('$180.00');
  await click('Replace snapshot with partial result');
  await see('$180.00');
  await click('What changed?');
  await see(/One reading is incomplete/);
  await see('+$60.00');
  await missing('+$16.00');
  await tab('Home');
  await click('Alerts');
  await click('Check now');
  await see('Awaiting data');
  await missing('Active');
  await missing('No match in the available readings.');
  await shot('skipped-check');
}

async function study({page,click,tab,button,see,fill,missing,shot}){
  await see('Sample walkthrough');
  await click('Review the change');
  await see('Check the totals');
  await tab('Home');
  await click('Replay five sample orders');
  await see('Portfolio limits');
  await shot('limits');
  await click('Run portfolio');
  await page.getByLabel('2 full, 2 partial, 0 skipped, 1 unknown',{exact:true}).waitFor();
  checks++;
  await see('4 orders with depth · 1 missing input');
  await see('$100.58');
  await click('Compare order sizes');
  await see('Half size · 5 shares');
  await see('Double size · 20 shares');
  await page.getByText('Selected · 10 shares',{exact:true}).scrollIntoViewIfNeeded();
  await shot('size-comparison',false);
  await click('Compare arrival delays');
  await see('1000 ms vs 1500 ms');
  await see('Same quantity filled');
  await see('Extra cost at 1500 ms');
  await see('$0.20');
  await page.getByText('1500 ms delay',{exact:true}).scrollIntoViewIfNeeded();
  await shot('delay-comparison',false);
  await click('Close delay comparison');
  await click('Next entry');
  await see('buy · partial · depth');
  await click('Next entry');
  await see('buy · unknown · stale');
  await shot('portfolio');
  await click('Edit portfolio assumptions');
  await fill('Starting cash in USD','0');
  await click('Run portfolio');
  await see(/Use positive funds/);
  await click('Back to coverage');
  await see('4 of 5 times have depth');
  await see('At most 500 ms old');
  await click('Next point');
  await see('harbor / no');
  await shot('coverage');
  await fill('History export','{}');
  await click('Inspect coverage');
  await see(/Missing or unexpected/);
  await missing('Set portfolio limits');
    async function opened(text){
      const pick=page.waitForEvent('filechooser');
      await click('Open history file');
      await (await pick).setFiles({name:'evidence.json',mimeType:'application/json',buffer:Buffer.from(text)});
    }
    const {sampleHistory,laterSample}=await import('./mobile/src/insights/archive.mjs');
    await opened(sampleHistory());
    await see(/Imported history · Source labels/);
    await see('Set portfolio limits');
    await click('Set portfolio limits');
    await click('Run portfolio');
    await click('Compare arrival delays');
    await fill('Second history export',sampleHistory());
    await click('Compare pasted delays');
    await see(/Use two different arrival delays/);
    const second=page.waitForEvent('filechooser');
    await click('Open second history file');
    await (await second).setFiles({name:'later.json',mimeType:'application/json',buffer:Buffer.from(laterSample())});
    await see('1000 ms vs 1500 ms');
    await fill('Second history export','{}');
    await missing('1000 ms vs 1500 ms');
    await click('Edit portfolio assumptions');
    await click('Back to coverage');
    const late=JSON.parse(sampleHistory());
    late.orders=late.orders.slice(0,1);
    late.points=[{...late.points[0],feeRate:'0',bids:[],asks:[['0.4','10']]}];
    late.settlements=[{key:'1',t:5000,payout:'0'}];
    await opened(JSON.stringify(late));
    await see('Depth available at arrival');
    await click('Set portfolio limits');await click('Run portfolio');
    await see('−$4.00 to $6.00');
    await see(/1 recorded payout falls after the cutoff/);
    await click('Edit portfolio assumptions');await click('Include recorded settlements');
    await click('Run portfolio');await see('−$4.00 realized');
    await missing(/1 recorded payout falls after the cutoff/);
    await missing('Open outcomes');
    await click('Edit portfolio assumptions');await click('Back to coverage');
    await opened(' '.repeat(500001));
    await see(/up to 500 KB\.$/);
    await missing('Set portfolio limits');
    await opened(JSON.stringify({format:'pw-history/1',source:'PMXT top',instruments:[],points:[],orders:[],
      quotes:{market:'0x'+'a'.repeat(64),outcome:'U',prints:3,outside:1,total:2,usable:1,first:1,last:1,examples:[[1,'0.4','0.5']]}}));
    await see('1 two-sided quote out of 2');
    await missing('Set portfolio limits');
    await shot('quote-only');
  await tab('Discover');
  await click('Markets');
  await see('Will the harbor reopen in June?');
  await click('Show signal filters');
  await button('Change of direction, 1 of 3 checked');
  await see('1 matched · 2 outside the rule · 1 unknown');
  await see('Will the harbor reopen in June?');
  await see('-13¢');
  await missing('Will the city approve transit funding?');
  await page.getByText('Hourly move',{exact:true}).first().scrollIntoViewIfNeeded();
  await shot('market-signals',false);
  await button('Multiple signals, 2 of 3 checked');
  await see('2 matched · 1 outside the rule · 1 unknown');
  await see('Will the city approve transit funding?');
  await missing('Will the solar park break ground this year?');
  await click('First outcome price');
  await fill('Price in cents','0');
  await see('Enter a whole number from 1 to 99.');
  await missing('Will the harbor reopen in June?');
  await fill('Price in cents','31');
  await click('At or below');
  await see('1 matched · 3 outside the rule · 0 unknown');
  await see('Will the harbor reopen in June?');
  await missing('Will the city approve transit funding?');
  await click('Clear signal');
  await see('Will the library open on Sundays?');
  await click('Close signal filters');
  await button('Save Will the harbor reopen in June?');
  await click('Calendar');
  await click('Saved (1)');
  await see('Will the harbor reopen in June?');
  await missing('Will the city approve transit funding?');
  await shot('calendar');
  await tab('Home');
  await click('Dismiss');
  await page.reload();
  await see('Rankings');
  await missing('Sample walkthrough');
  await button('Add to watchlist');
  await tab('Discover');
  await click('Markets');
  await see('Saved (1)');
  await click('Watchlist activity');
  await button('Show details for Will the city approve transit funding?');
  await see('Open wallet');
  await missing('Will the harbor reopen in June?');
  await see(/fills matched by condition ID/);
  await shot('market-activity',false);
  await click('Open wallet');
  await see('Cedar');
  await tab('Discover');
  await click('Traders');
  if(page.viewportSize().width<920)await click('Filter wallets');
  await fill('Minimum PnL in USD','0');
  await missing('Open Birch');
  await click('Clear filters');
  await see('Open Birch');
  await tab('Library');
  await shot('library');
  await click('Open walkthrough');
  await see('Sample walkthrough');
}

async function notes({page,click,tab,fill,see,missing,shot,dialog}){
  await click('Research notebook');
  await fill('Research note','Check the settlement and price.');
  await click('Save note');
  await see('Check the settlement and price.');
  await page.reload();
  await click('Research notebook');
  await see('Check the settlement and price.');
  await click('Edit note');
  await fill('Research note','Check the settlement at noon.');
  await click('Save changes');
  await see('Check the settlement at noon.');
  await shot('notebook');
  await fill('Search notes','zzz');
  await see('No notes in this view.');
  await fill('Search notes','');
  await dialog(()=>click('Remove note'),true);
  await missing('Check the settlement at noon.');
  await tab('Home');
}

let portableCopy;
async function sendResearch({page,click,button,fill,field,tab,see,shot}){
  await button('Add to watchlist');
  await click('Research notebook');await fill('Research note','Compare this trade at noon.');
  await click('Save note');await see('Compare this trade at noon.');
  await tab('Discover');await click('Markets');await button('Save Will the harbor reopen in June?');
  await tab('Library');await click('Research workspace');
  await click('Transfer');
  const include=page.getByRole('button',{name:'Notes and readings'});
  assert.equal(await include.getAttribute('aria-pressed'),'true');
  await include.focus();await page.keyboard.press('Space');
  await see('0 notes · 1 wallet · 1 market');
  assert.equal(await include.getAttribute('aria-pressed'),'false');
  checks++;
  await click('Prepare transfer');
  assert.equal(JSON.parse(await field('Transfer text').inputValue()).notes.length,0);
  await include.click();await click('Prepare transfer');
  portableCopy=await field('Transfer text').inputValue();
  const data=JSON.parse(portableCopy);
  assert.equal(data.notes.length,1);assert.equal(data.wallets.length,1);assert.equal(data.markets.length,1);
  await shot('send');
  await click('Sync');await click('Compare with desktop');await see('There is no copy in this workspace yet.');
  await click('Sync both copies');await see('Both copies contain the same items.');
  await see(/Version 1$/);
}

async function receiveResearch({page,click,tab,fill,see,missing,shot}){
  await tab('Library');await click('Research workspace');
  await fill('Paste research text',portableCopy.replace('"sample"','"public"'));await click('Review incoming items');
  await see(/Invalid research data/);await missing('Add to this library');
  await fill('Paste research text',portableCopy);await click('Review incoming items');
  await see('Compare this trade at noon.');await shot('receive',false);
  await click('Add to this library');await see('Added to this library · 1 note · 1 wallet · 1 market');
  await fill('Paste research text',portableCopy);await click('Review incoming items');
  await see('Everything here is already in your library.');await missing('Add to this library');
  await page.reload();await tab('Library');await see('Wallet references');
  await click('Open example');await see('Cedar');
  await tab('Library');await click('Research notebook');await see('Transferred note · Reading unverified');
  await tab('Discover');await click('Markets');await see('Saved (1)');
}

async function largeLibrary({page,tab,click,field,see,missing,shot}){
  await page.evaluate(()=>{
    const address=i=>'0x'+(i+1).toString(16).padStart(40,'0');
    const saved=Array.from({length:30},(_,i)=>({address:address(i),name:'Saved '+i,site:'polymarket',
      asOf:1000,demo:false,metric:'All-time position PnL',value:10,unit:'USD',series:{},stats:[],activity:[],notes:[]}));
    const references=Array.from({length:60},(_,i)=>({wallet:'public:polymarket:'+address(i+30),name:'Imported '+i}));
    localStorage.setItem('polywitness-library-v1',JSON.stringify({version:2,saved,recent:[],previous:[],
      theme:'system',locked:false,signals:{version:1,nextId:1,groups:[],rules:[],history:[]},
      study:{next:1,notes:[],minutes:5,target:null,checked:null,references}}));
  });
  await page.reload();await tab('Library');await click('Research workspace');await click('Transfer');
  await click('Public wallets');
  await see('0 notes · 90 wallets · 0 markets');
  await click('Imported only');await see('0 notes · 60 wallets · 0 markets');
  await click('Prepare transfer');
  const imported=JSON.parse(await field('Transfer text').inputValue()).wallets;
  assert.equal(imported.length,60);
  await click('Saved only');
  assert.equal(await field('Transfer text').count(),0);
  await click('Prepare transfer');
  const saved=JSON.parse(await field('Transfer text').inputValue()).wallets;
  assert.equal(saved.length,30);
  assert.equal(new Set([...saved,...imported].map(w=>w.wallet)).size,90);
  await click('Sync');await click('Compare with desktop');
  await see(/This selection exceeds/);await click('Saved only');
  await shot('sync-selection');
  await click('Sync selected items');await see('Selected items synced. Other wallets stayed in place.');
  await see('No changes in the selected items.');
  await click('Imported only');await see(/This selection exceeds/);
  await missing('Replace desktop copy');
  await click('No wallets');await see('No changes in the selected items.');
  await click('Show desktop items');await see('Saved 29');await missing('Imported 0');
  assert.deepEqual(await page.evaluate(()=>{
    const s=JSON.parse(localStorage.getItem('polywitness-library-v1'));
    return [s.saved.length,s.study.references.length];
  }),[30,60]);
}

async function managed({page,click,tab,fill,see,shot,dialog,missing}){
  await click('Research notebook');await fill('Research note','A second observation');
  await click('Save note');await see('A second observation');
  await tab('Library');await click('Research workspace');await click('Sync');
  await click('Compare with desktop');await see('Add to desktop');await see('Add to device');
  await shot('sync');await click('Sync both copies');await see('Both copies contain the same items.');
  await see(/Version 2$/);await see('Previous version');
  await dialog(()=>click('Restore previous version'),true);await see(/Version 3$/);await see('Add to desktop');
  await dialog(()=>click('Remove desktop copies'),true);await see(/Version 4$/);
  await see('There is no copy in this workspace yet.');await missing('Restore previous version');
  await page.reload();await tab('Library');await click('Research notebook');
  await see('Compare this trade at noon.');await see('A second observation');
}

async function desktopWatch({page,click,button,tab,see,shot,dialog}){
  await tab('Library');await click('Research workspace');await see('Paused on this computer');
  await button('Watch Cedar');await button('Watch Birch');
  await click('Start sample watch');await see('Checks running');
  await click('Advance sample readings');await see('Notifications · 2 unread');
  await shot('desktop-watch');
  await page.reload();await see('Desktop watch running · 2 unread');
  await click('Desktop watch running · 2 unread');await see('Mark notices read');
  await click('Mark notices read');await see('Notifications · 0 unread');
  await click('Pause desktop watch');await see('Clear desktop watch');
  await dialog(()=>click('Clear desktop watch'),false);await see('Clear desktop watch');
  await dialog(()=>click('Clear desktop watch'),true);await see('No crossings recorded yet.');
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    await inspect(browser,large,320,790,'light',largeLibrary);
    await inspect(browser,local,390,844,'dark',watchedPages);
    await inspect(browser,workspace,900,820,'dark',recoverPoll);
    await inspect(browser,local,390,844,'light',walletSwitch);
    await inspect(browser,local,320,790,'dark',oldPrices);
    await inspect(browser,local,1280,900,'light',oldPrices);
    await inspect(browser,workspace,1260,900,'light',sendResearch);
    await inspect(browser,demo,320,760,'light',receiveResearch);
    await inspect(browser,workspace,1360,900,'dark',managed);
    await inspect(browser,workspace,320,760,'light',desktopWatch);
    await inspect(browser,workspace,1360,900,'dark',desktopWatch);
    await inspect(browser,demo,390,844,'light',examples);
    await inspect(browser,demo,320,740,'dark',study);
    await inspect(browser,demo,1320,900,'light',study);
    await inspect(browser,demo,320,700,'dark',notes);
    await inspect(browser,demo,1350,870,'light',notes);
    await inspect(browser,demo,1360,900,'dark',examples);
    await inspect(browser,demo,390,844,'dark',standalone);
    await inspect(browser,demo,390,844,'light',watch);
    await inspect(browser,demo,1280,880,'light',watch);
    await inspect(browser,demo,320,670,'dark',watch);
    await inspect(browser,demo,390,844,'light',replay);
    await inspect(browser,demo,1440,960,'dark',replay);
    await inspect(browser,local,1280,880,'dark',integrated);
    assert.deepEqual(failures,[]);
    console.log('Desktop and narrow web flows passed.');
  } finally {await browser.close();}
})().catch(e=>{console.error(e.stack.slice(0,1900));process.exitCode=1;});
