"""Compare phone reads with the actual desktop readers. No network required."""

import json
import subprocess
import unittest
from pathlib import Path

from polywitness.demo.overview import DemoVenue
from polywitness.demo.sites import DemoHyperliquid
from polywitness.wallet import hyperliquid as hl
from polywitness.wallet import pumpfun as pump
from polywitness.wallet.overview import Pictures, overview
from tests import test_sites as fixtures


def run_js(body, data):
    script = (
        """
const fs=require('fs'),vm=require('vm');
for (const name of ['data','venues','pump'])
  vm.runInThisContext(fs.readFileSync(name+'.js','utf8'));
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const assert=require('node:assert/strict');
(async()=>{"""
        + body
        + """
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    )
    subprocess.run(
        ["node", "-e", script],
        cwd=Path(__file__).parent / "phone",
        input=json.dumps(data).encode(),
        check=True,
    )


class Venues(unittest.TestCase):
    def test_leaderboard(self):
        cases = []
        for item in [
            {},
            {"data": None},
            {"data": {}},
            {"data": []},
            {"data": "bad"},
            {"data": [1]},
        ]:

            class Client(DemoVenue):
                def get(self, url, **params):
                    if params.get("time_period") == "day":
                        return item
                    return super().get(url, **params)

            result = overview(Client(), DemoHyperliquid.address, Pictures(), DemoVenue.now)
            cases.append([item, result["errors"]])
        run_js(
            """
for(const [reply,want] of input){
 const errors={};
 try{assert.deepEqual(partData(reply),{})}catch(e){if(e.code)throw e;errors.day='Polymarket did not return this part.'}
 assert.deepEqual(errors,want);
}
""",
            cases,
        )

    def test_hyperliquid(self):
        client = DemoHyperliquid()
        user = client.address
        raw = {kind: client.read(kind, user) for kind in hl.WEIGHTS}
        data = dict(
            raw=raw,
            view=hl.overview(client, user),
            pages={
                kind: hl.rows(client, user, kind, None)
                for kind in ["positions", "orders", "fills"]
            },
        )
        run_js(
            """
const reader=hyperReader(async(k,dex)=>{if(k==="userFills")assert.equal(dex,undefined);return input.raw[k]});
const display=obj=>JSON.parse(JSON.stringify(obj,(k,v)=>typeof v==='string'&&/^-?[0-9]+[.]?[0-9]*$/.test(v)?Number(v):v));
assert.deepEqual(display({...await reader({}),address:input.view.address}),input.view);
for(const [kind,want] of Object.entries(input.pages))assert.deepEqual(display(await reader({kind})),want);
input.raw.perpDexs=null;
const page=await reader({kind:'positions'});
assert.equal(page.exchanges,null);
assert.equal(page.rows.length,2);
await assert.rejects(()=>reader({kind:'orders',exchange:'unknown'}));
input.raw.userFills=Array(2000).fill(input.raw.userFills[0]);
const first=await reader({kind:'fills'});
assert(first.capped && first.rows.length===50);
assert.equal((await reader({kind:'fills',cursor:first.next})).rows.length,50);
""",
            data,
        )

    def test_pump(self):
        f = fixtures
        outer = f.call(
            f.AMM, f.BUY + bytes(16), 1, [f.POOL, f.WALLET, f.OTHER, f.WRAPPED, f.COIN]
        )
        cases = [
            f.transaction(f.call(f.CURVE, f.curve_event()), f.call(f.CURVE, f.rest_event())),
            f.transaction(
                f.call(f.AMM, f.swap_event(quote=24691356, trader=25000000)), outer=outer
            ),
            f.transaction(f.call(f.CURVE, f.curve_event(user=f.OTHER))),
            f.transaction(err="failed"),
        ]
        expected = [pump.trades(tx, f.WALLET) for tx in cases]
        self.assertEqual(len(expected[0]), 2)
        self.assertEqual(expected[1][0]["fee_mint"], f.COIN)
        run_js(
            """
for(const [tx,expected] of input.cases)assert.deepEqual(pumpTrades(tx,input.user),expected);
let reads=0;
const result=await pumpHistory(input.user,null,async(method,args)=>{
 if(method==='getSignaturesForAddress')return input.signatures.map(signature=>({signature,err:null}));
 assert.equal(method,'getTransaction');
 reads++;return input.cases[2][0];
});
assert.equal(reads,3);assert.equal(result.rows.length,0);assert.equal(result.next,input.signatures[2]);
""",
            dict(
                user=f.WALLET,
                cases=list(zip(cases, expected)),
                signatures=[f.name(str(i), 64) for i in range(5)],
            ),
        )
