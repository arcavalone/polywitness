import json

from ..config import load
from ..tape.core import Tape
from ..tape.recorder import append, segment


def recording(root):
    class Journal:
        def put(self, row):
            lines.append(row)

    lines = []
    tape = Tape(load(env={})["tape"], Journal())

    def emit(t, session, kind, asset="1", **extra):
        tape.frame(
            t,
            0,
            session,
            json.dumps(dict(event_type=kind, asset_id=asset, market="demo-rain", **extra)),
        )

    assets = ["1", "2"]
    for asset in assets:
        tape.track(
            0,
            asset,
            {
                "market": "demo-rain",
                "title": "Rain by noon?",
                "slug": "demo-rain",
                "outcome": "Rain" if asset == "1" else "Dry",
            },
        )
    tape.up(0, 0, "first", assets)

    def books(t, session):
        for asset in assets:
            emit(
                t,
                session,
                "book",
                asset,
                bids=[[0.43, 60], [0.42, 90], [0.40, 124]],
                asks=[[0.57, 43], [0.58, 91], [0.59, 32]],
            )

    books(100, "first")
    tape.checkpoint(200)
    emit(300, "first", "best_bid_ask", best_bid=0.49)
    emit(400, "first", "best_bid_ask", best_bid=0.43)
    emit(500, "first", "best_bid_ask", best_ask=0.52)
    tape.tick(1500)
    tape.checkpoint(1600)
    books(2000, "first")
    for asset in assets:
        emit(
            2500,
            "first",
            "last_trade_price",
            asset,
            price=0.5,
            size=4,
            transaction_hash="0x" + "0" * 63 + "1",
        )
    books(2600, "first")
    tape.down(4000, 0, "first", 1013)
    tape.up(5000, 0, "second", assets)
    books(5100, "second")
    tape.checkpoint(6000)
    tape.tick(10000)
    append(segment(root, 0), lines)
    return root


def wallet(home):
    from ..wallet.collector import (
        FILES,
        HISTORIES,
        WALK_VERSION,
        directory,
        file_for,
        fingerprint,
        publish,
        save,
    )
    from ..wallet.forensics import FEE_ERA

    address = "0x" + "0" * 39 + "1"
    cid = "0x" + "0" * 63 + "2"
    root = directory(home, address)
    rows = []
    for i, (side, name, size, price, fee) in enumerate(
        [
            ("BUY", "Rain", 100, 0.37, 0),
            ("BUY", "Dry", 40, 0.51, 0),
            ("SELL", "Rain", 25, 0.58, 0.03),
            ("BUY", "Rain", 30, 0.46, 0.02),
            ("SELL", "Dry", 10, 0.49, 0),
        ]
    ):
        rows.append(
            dict(
                condition_id=cid,
                proxy_wallet=address,
                token_id="1" if name == "Rain" else "2",
                type="TRADE",
                timestamp=FEE_ERA + i * 3600,
                title="Rain by noon?",
                outcome=name,
                side=side,
                size=size,
                price=price,
                usdc_size=round(price * size + (fee if side == "BUY" else -fee), 5),
            )
        )
    markets = {
        cid: dict(
            outcomes=["Rain", "Dry"],
            outcomePrices=[0.55, 0.45],
            fee_rate=0.02,
            question="Rain by noon?",
        )
    }
    rows.reverse()
    data = dict(
        activity=rows,
        trades=rows,
        positions=[
            dict(
                condition_id=cid,
                outcome=name,
                proxy_wallet=address,
                token_id="1" if name == "Rain" else "2",
                current_price=price,
            )
            for name, price in zip(["Rain", "Dry"], [0.55, 0.45])
        ],
        closed_positions=[],
        combo_activity=[],
        combo_positions=[],
        events={},
        markets=markets,
    )
    signatures = {key: save(root, key, value) for key, value in data.items()}
    publish(
        root,
        {
            "walk": WALK_VERSION,
            "complete": True,
            **{
                k: dict(
                    pages=0 if k == "events" else 1,
                    complete=True,
                    **(
                        dict(
                            fingerprint(file_for(root, k)), end=rows[0]["timestamp"], excluded=0
                        )
                        if k in HISTORIES
                        else signatures[k]
                        if k in ("markets", "events")
                        else dict(
                            signatures[k], excluded=0, repeated=0, zero_clock=len(data[k])
                        )
                    ),
                )
                for k in FILES
            },
        },
    )
    return address
