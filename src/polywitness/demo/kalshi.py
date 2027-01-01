"""Made-up public markets, in the same wire format as the four reads."""

from ..kalshi import PAGE, KalshiClient


def samples():
    for index in range(60):
        series = "DEMOWX" if index < 30 else "DEMOBALL"
        event = series + "-27JAN01"
        ticker = f"{event}-T{50 + index}"
        price = "0.0001" if index == 0 else "0.4200"
        yes = [] if index == 2 else [[price, "2.50"]]
        no = [] if index in (1, 2) else [["0.5600", "17.00"]]
        row = dict(
            event_ticker=event,
            ticker=ticker,
            title=f"Made-up market {index + 1}",
            yes_sub_title=f"Above {50 + index} points",
            rules_primary="The final score in the example decides this market.",
            status="closed" if index == 2 else "active",
            market_type="scalar" if index == 3 else "binary",
            notional_value_dollars="1.00",
            open_time="2027-01-01T00:00:00Z",
            close_time="2027-01-01T12:00:00Z" if index == 2 else "2027-01-02T00:00:00Z",
            yes_bid_dollars=price if yes else "0",
            yes_bid_size_fp="2.50" if yes else "0.00",
            yes_ask_dollars="0.4400" if no else "1",
            yes_ask_size_fp="17.00" if no else "0.00",
            last_price_dollars=price,
            volume_fp="1250.00",
            volume_24h_fp="25.00",
            open_interest_fp="100.00",
        )
        trade = dict(
            ticker=ticker,
            created_time="2027-01-01T11:02:51Z",
            yes_price_dollars=price,
            count_fp="2.50",
            taker_outcome_side="yes",
            is_block_trade=index == 0,
        )
        yield series, row, dict(yes_dollars=yes, no_dollars=no), trade


class DemoKalshi(KalshiClient):
    def read_at(self):
        return "2027-01-01 12:00:00"

    def get(self, kind, ticker=None, **query):
        if kind == "markets":
            rows = [
                row
                for series, row, _, _ in samples()
                if query.get("series_ticker", series).upper() == series
                and query.get("event_ticker", row["event_ticker"]).upper()
                == row["event_ticker"]
            ]
            if query.get("cursor") == "demo.50":
                rows = rows[PAGE:]
            return dict(markets=rows[:PAGE], cursor="demo.50" if len(rows) > PAGE else "")
        for _, row, orders, trade in samples():
            if row["ticker"] == ticker:
                if kind == "market":
                    return dict(market=row)
                if kind == "book":
                    return dict(orderbook_fp=orders)
                if kind == "trades":
                    return dict(trades=[trade], cursor="")
                raise ValueError
        return None
