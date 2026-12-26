"""Run the phone conversion against the same synthetic venue as the dashboard."""

import hashlib
import json
import subprocess
import unittest
from pathlib import Path

from polywitness.demo.overview import DemoVenue
from polywitness.wallet.client import DATA
from polywitness.wallet.overview import PAYMENTS, Pictures, extras, overview, rows

PHONE = Path(__file__).parent / "phone"


class Phone(unittest.TestCase):
    def test_figures(self):
        client = DemoVenue()
        address = "0x" + "0" * 39 + "1"
        expected = overview(client, address, Pictures(), client.now)

        def get(route, **kw):
            return client.get(DATA + "/" + route, user=address, **kw)["data"]

        source = dict(stats=get("user-stats"), value=get("value"), series=get("user-pnl"))
        for k in expected["periods"]:
            source[k] = get("leaderboard", time_period=k)
        cases = {}
        for kind in ("open", "closed", "activity", "trades"):
            route = "positions" if kind in ("open", "closed") else kind
            cases[kind] = client.get(DATA + "/" + route, user=address, status=kind.upper())
        script = (
            (PHONE / "data.js").read_text(encoding="utf8")
            + """
const assert=require('node:assert/strict');
const input=JSON.parse(require('fs').readFileSync(0,'utf8'));
const result=summary(input.source,input.now);
for(const [k,c] of Object.entries(input.cases)) result[k]=records(c,input.address,k).rows;
const nativeParse=JSON.parse;
JSON.parse=(text,revive)=>nativeParse(text,(k,v)=>revive(k,v));
assert.deepEqual(parseReply('[19.75,-0.125,1e400,null]'),['19.75','-0.125',null,null]);
JSON.parse=nativeParse;
assert.equal(amount(false),null);
assert.equal(amount(''),null);
assert.equal(whole(-1),null);
assert.equal(records({data:[{proxy_wallet:'other'}],pagination:{has_more:false,next_cursor:null}},input.address,'open').excluded,1);
input.source.series.points.at(-1).position_pnl=null;
assert.equal(summary(input.source,input.now).series.changes.day.pnl,null);
assert.equal(summary({},0).stats.pnl,null);
assert.equal(subtract('1000000000000000','999999999999999.99'),'0.01');
assert.equal(amount('1000000000000000.001'),null);
assert.equal(parseReply('{"n":123456789012345.67}').n,'123456789012345.67');
assert.equal(subtract('0','0'),'0');
assert.throws(()=>pagination({data:[{}],pagination:{has_more:true,next_cursor:'again'}},50,new Set(['again'])));
assert.throws(()=>pagination({data:[],pagination:{has_more:false,next_cursor:'again'}},50,new Set()));
assert.equal(payment({data:[{proxy_wallet:input.address,usdc_size:'0.1'},{proxy_wallet:input.address,usdc_size:'0.2'}],pagination:{has_more:false,next_cursor:null}},input.address,'redeems').total,'0.3');
console.log(JSON.stringify(result,(k,v)=>typeof v==='string'&&/^-?[0-9]+[.]?[0-9]*$/.test(v)?Number(v):v));
"""
        )
        found = json.loads(
            subprocess.check_output(
                ["node", "-e", script],
                input=json.dumps(
                    dict(source=source, now=client.now(), cases=cases, address=address)
                ).encode(),
            )
        )
        for k, v in found["stats"].items():
            self.assertEqual(v, expected["stats"][k], k)
        for key in ("value", "series", "periods"):
            if key == "series":
                for k in found[key]["changes"]:
                    self.assertAlmostEqual(
                        found[key]["changes"][k]["pnl"], expected[key]["changes"][k]["pnl"]
                    )
                    self.assertEqual(
                        found[key]["changes"][k]["since"], expected[key]["changes"][k]["since"]
                    )
                self.assertEqual(
                    found[key]["points"], json.loads(json.dumps(expected[key]["points"]))
                )
            else:
                self.assertEqual(found[key], json.loads(json.dumps(expected[key])), key)
        for kind in cases:
            want = rows(client, address, kind, None)["rows"]
            self.assertEqual(len(want), len(found[kind]))
            for r, w in zip(found[kind], want, strict=True):
                for k, v in w.items():
                    if k not in ("event_slug", "token_id"):
                        self.assertEqual(r[k], v, k)

    def test_edge_cases(self):
        address = "0x" + "0" * 39 + "1"
        cases = [
            (False, {}, None, 1),
            ("-12.75", "-1.25", 7, None),
            ("1000000000000000", "0", 1, 0),
            ("1000000000000001", None, 1, "bad"),
            (None, None, None, None),
        ]
        for value, fee, timestamp, profit in cases:
            with self.subTest(value=value):
                source = {
                    "value": {"value": value},
                    "stats": {"all_time_pnl": {"fees_paid": fee}},
                    "series": {
                        "points": [
                            {"timestamp": timestamp, "position_pnl": profit},
                            {"timestamp": 100000, "position_pnl": "0.25"},
                        ]
                    },
                }
                raw = [
                    dict(proxy_wallet="other", title="wrong"),
                    dict(proxy_wallet=address, title="right", current_value=value),
                ]

                class Fixture(DemoVenue):
                    def figures(self, route, params):
                        return source.get(
                            {"user-stats": "stats", "user-pnl": "series"}.get(route, route), {}
                        )

                    def rows(self, route, params):
                        return raw

                client = Fixture()
                expected = overview(client, address, Pictures(), lambda: 100000)
                page = rows(client, address, "open", None)
                script = (
                    (PHONE / "data.js").read_text(encoding="utf8")
                    + """
const input=parseReply(require('fs').readFileSync(0,'utf8'));
const s=summary(input.source,100000);
const page=records({data:input.raw,pagination:{has_more:false,next_cursor:null}},input.address,'open');
console.log(JSON.stringify([s.value,s.stats.fees_paid,s.series.changes.day.pnl,s.series.skipped,page.excluded,page.rows[0].value]));
"""
                )
                actual = json.loads(
                    subprocess.check_output(
                        ["node", "-e", script],
                        input=json.dumps(
                            dict(address=address, raw=raw, source=source)
                        ).encode(),
                    )
                )
                self.assertEqual(
                    [float(x) if isinstance(x, str) else x for x in actual],
                    [
                        expected["value"],
                        expected["stats"]["fees_paid"],
                        expected["series"]["changes"]["day"]["pnl"],
                        expected["series"]["skipped"],
                        page["excluded"],
                        page["rows"][0]["value"],
                    ],
                )

    def test_card_contract(self):
        address = "0x" + "0" * 39 + "1"
        cases = []
        for part in ["open", *PAYMENTS]:

            class Capture(DemoVenue):
                def page(self, *args, **kwargs):
                    self.rows_read, self.cursor = super().page(*args, **kwargs)
                    return self.rows_read, self.cursor

            client = Capture()
            expected = extras(client, address, part)
            cases.append((part, client.rows_read, client.cursor, expected))
        for part, data in [
            (
                "open",
                [
                    dict(
                        proxy_wallet=address,
                        redeemable=True,
                        current_value="0",
                        entry_fees_usdc="0.123",
                        total_cost_usdc="12.1",
                        entry_cost_usdc="12",
                    )
                ],
            ),
            ("open", [dict(proxy_wallet=address, redeemable="true", entry_fees_usdc=False)]),
            ("rewards", [dict(proxy_wallet="other", usdc_size="9")]),
            ("redeems", [dict(proxy_wallet=address, usdc_size="-1")]),
            (
                "maker",
                [
                    dict(proxy_wallet=address, usdc_size="0.01"),
                    dict(proxy_wallet="other", usdc_size="1"),
                ],
            ),
        ]:

            class Partial:
                def page(self, *args, **kwargs):
                    return data, "more"

            cases.append((part, data, "more", extras(Partial(), address, part)))
        script = (
            (PHONE / "data.js").read_text(encoding="utf8")
            + """
const assert=require('node:assert/strict');
const input=JSON.parse(require('fs').readFileSync(0,'utf8'));
for(const [part,data,cursor,want] of input.cases){
 const got=payment({data,pagination:{has_more:cursor!==null,next_cursor:cursor}},input.address,part);
 assert.deepEqual(JSON.parse(JSON.stringify(got,(_,v)=>typeof v==='string'?Number(v):v)),want);
}
"""
        )
        subprocess.run(
            ["node", "-e", script],
            input=json.dumps(dict(address=address, cases=cases)).encode(),
            check=True,
        )

    def test_worker_version(self):
        files = sorted(p for p in PHONE.iterdir() if p.name != "sw.js")
        worker = (PHONE / "sw.js").read_text(encoding="utf8")
        digest = hashlib.sha256()
        for path in files:
            self.assertIn('"' + path.name + '"', worker)
            digest.update(
                path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n")
            )
        self.assertIn('prefix + "' + digest.hexdigest()[:16] + '"', worker)

    def test_assets(self):
        manifest = json.loads((PHONE / "manifest.webmanifest").read_text())
        self.assertEqual(manifest["display"], "standalone")
        for icon in manifest["icons"]:
            self.assertEqual(
                int.from_bytes((PHONE / icon["src"]).read_bytes()[16:20]),
                int(icon["sizes"].split("x")[0]),
            )
        for file in PHONE.glob("*.js"):
            subprocess.run(["node", "--check", file], check=True)
