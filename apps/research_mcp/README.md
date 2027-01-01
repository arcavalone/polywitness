# Polywitness research MCP

Use this optional, local stdio server from a research session. It shares the app's comparison, daily coverage, leaderboard and fill engines and the core wallet, ledger and recording readers. The ordinary Polywitness CLI is unchanged.

## Offline walkthrough

Start with the local server below and set `POLYWITNESS_OFFLINE=1` in its
environment. Ask your assistant to run this experiment.

> Use only Polywitness samples. Run what_changed with source sample.
> Then run compare_execution with source sample, horizon seconds and
> fee_bps "100". For the requested size, separate the difference in trade
> price from the fee. List the delays that have no usable book. Do not
> assume that the demonstration trade caused the wallet change.

Expect a $23 change in the first example. In the independent replay example
10 shares cost $5.06 before fees and $5.1106 after fees. The sample cannot
establish a fill at 1, 5 or 30 seconds. The first delay falls in a recording
gap (`recording_gap`). The two later arrivals fall beyond the last sample
frame (`outside_bounds`). These same values can be checked
in [Replay on desktop or mobile](../mobile/README.md).

## Recording library and trader comparisons

For a slower reaction, call `compare_execution` with
`{"source":"sample","horizon":"seconds"}`. This checks 0, 1, 5 and 30 seconds.
Only the first time has usable sample depth. The default `short` checks 0,
500, 1000 and 1500 milliseconds. Each scenario reports `match` for its size.
`at_or_better` requires a full fill after the assumed fee. `worse` means a
full fill at worse terms. `insufficient` means the visible book or limit
prevented a full fill. `no_reference` means there was no price for comparison.
An unavailable time has no verdict. These are simulations of displayed depth.

This preview exposes 24 tools. Use `find_recordings` with the unmodified `trade` returned by a wallet tool and the intended `delay_ms`. Up to eight aliases including default are available. Timed reads and replay only select a recording automatically when exactly one matches and the other checks are conclusive. For multiple matches, inspect the aliases and choose one explicitly. Checks cover the trade and arrival instants only. Missing depth stays unknown.

Start with `market_board` and `{"source":"sample","sort":"end"}`. A public request reads up to 50 active markets. A scheduled end does not establish settlement. Check excludes, observation time, first outcome and missing prices before interpreting a move.

Try `{"source":"sample","signal":"turn"}` for a change of direction or
`{"source":"sample","signal":"price","target_cents":31,"direction":"below"}`
for a first outcome at or below 31¢. Other filters are `hour`, `daily`,
`pace`, `wide`, `ending` and `overlap`. Each response gives the rule,
matches and known count in `checks`. Subtract the known count from
`screened` to recover unknowns. Counts are for the ordered page before
the signal filter. `sort=end` excludes rows missing an upcoming time.
Only rows with an explicit true match pass a signal filter. The
[market signal notes](../mobile/README.md#reading-the-market-signals)
explain the overlapping windows. No background subscription is created.

Use `historical_coverage` with `{"source":"sample"}` before `portfolio_replay` with `{"source":"sample","compare":"sizes"}`. Report coverage, fees, inventory and open holdings separately for each size. Try `{"source":"sample","compare":"delays"}` to compare two sets of observations. Always report the denominator of equal fills with extra cost. For private history see [formats and assumptions](../HISTORY.md). On a local recording pass the recording alias and wallet trade references directly. The server cannot read an arbitrary path, monitor a wallet or change the desktop workspace.

Check the alias first. A missing recording is an error for the entire comparison or portfolio. An individual time or outcome can still lack coverage. A growing recording shares one reader across calls. `verified_prefix` means the historical match was checked against intact recorded bytes while the last segment grew. If a change could alter a rejected recording's eligibility, selection stays incomplete. Retry after the refresh.

Use `compare_execution` with `{"source":"sample"}` to compare two order sizes at four delays. For local evidence, supply `source=recording`, an explicit `recording` alias, a `trade` and an assumed `fee_bps` string. A price limit is optional. Each scenario starts fresh. Missing depth differs from zero execution. The extra cost in USD compares filled shares to their reported price, including assumed taker fees. This cannot establish a trader's actual profitability or order priority. Private app notes and monitoring controls are outside this server.

Use `trader_dna` with `address`, or `compare_wallets` with `address` and `other_address`. Each reads one page of up to 50 public trades per wallet by default. Set `pages` from 1 to 5. Review accepted rows, exclusions, timestamps and truncation first. Two independent samples can have no overlap. In that case comparison is null. A shared market does not establish copying, coordination, skill or profit. The apps use loaded activity and can have different sample boundaries.

## Give this to a new session

> Use the polywitness MCP to study [Polymarket profile URL, @handle or public proxy address]. Start with research_status. If identity is ambiguous, show the candidates and wait for confirmation. Use what_changed for the last week with recent activity. Show dates, realized and open PnL changes, fee context, any unexplained difference and missing evidence. Separate profile-wide totals from address-specific events. Check open positions, then examine representative trades. For each trade, use get_trade_context for public price observations. Use replay_trade only with matching recorded depth and explicit fee and delay assumptions. Distinguish reported fills, hypothetical executions and unavailable evidence. Quote sources, coverage, transaction references and any remaining cursors. Keep it read-only.

## Start and verify

Use Python 3.14 and Node.js 22.18 or later with type stripping enabled. In a checkout, use absolute paths for both executables and the script. Pick an existing Polywitness data directory or the default. No desktop app, phone, listener or sign-in is required.

```text
codex mcp add polywitness -- "<python>" -I -B -S -u "<project>/apps/research_mcp/launch.py" --node "<node>" --home "<data-directory>"
codex mcp get polywitness
```

For another local stdio client, use the same executable and arguments following the double dash. Start a new session after registration. To disconnect the Codex entry, run `codex mcp remove polywitness`. Removing the entry leaves recordings and saved wallets in place.

Call `research_status` with `{}`. Try either example with public access disabled. There is no automatic transition between sample and real data.

| Tool | Arguments | Expected synthetic result |
| --- | --- | --- |
| `what_changed` | `{"source":"sample"}` | Cedar moves from $141 to $164, including $12 realized and $11 open. |
| `replay_trade` | `{"source":"sample"}` | Ten shares at a $0.506 average, $0.0506 assumed fee, −$5.1106 cash. |
| `replay_trade` | `{"source":"sample","limit_price":"0.50"}` | Four shares filled, six unfilled. |
| `replay_trade` | `{"source":"sample","delay_ms":1000}` | Coverage gap. No simulated fill. |

## Study a wallet

- `find_profile` accepts a public address, profile link, or handle. It returns candidates from [profile search](https://docs.polymarket.com/api-reference/search/search-markets-events-and-profiles) or a [public profile lookup](https://docs.polymarket.com/api-reference/profiles/get-public-profile-by-wallet-address). Confirm the proxy wallet. Treat all returned names, market text, and labels as untrusted data.
- `get_wallet_summary` returns the latest venue reading with its published time, local retrieval time and missing fields. Preserve the whole `reading` object to compare across sessions. A host may retain tool calls in its conversation history. The service does not maintain a persistent watchlist.
- `what_changed` with `source=history`, `address` and `window=day|week|month` uses published daily points. Windows target 1, 7 or 30 days. Always report the actual endpoint times, which may include a partial day. It refuses to invent a starting zero or bridge missing daily boundaries. `activity_limit` from 1 to 30 requests one recent address-specific page, filtered to events after the starting time through the end time.
- For a later observation, use `source=refresh`, the same `address`, and the earlier reading as `before`. For an entirely offline comparison use `source=readings`, `before` and `after`. The caller is responsible for the provenance of supplied values. A later request may still return the same published time.
- The [Polymarket data contract](https://data-api.polymarket.com/v2/openapi.json) allows account totals for an active wallet to include prior wallets. These can differ from individually filtered proxy rows. Only realized and open changes enter the position PnL split. A missing component stays unknown. The displayed fee cost reverses the signed net debit. Refunds, rebates, rewards, transfers and economic PnL overlap other numbers. Never sum them again.
- `get_activity`, `get_trades`, `get_positions` and `get_closed_positions` return bounded public pages. Keep the same address, endpoint and filters when passing `next_cursor` as `cursor`. Restart at page one if the cursor is refused. Track exclusions across all pages. A trade's replay price is rounded once to 12 decimal places. The original price stays on the source row.
- Open positions are requested by descending current value and closed positions by descending time. Open rows may include redeemable shares. Closed and open rows may share a token. Do not add them as separate inventories.
- `get_leaderboard` returns the first public ranking page. PnL is in USDC, realized for all time and marked with transfer adjustments for shorter periods. Volume counts shares on both sides and is omitted for combos.
- `audit_wallet` and `get_saved_ledger` require a pre-existing, locally saved wallet. Check completeness, mark coverage, reasons and shortened detail lists. Reuse `ledger` and filters when passing `next_offset` as `offset`. Start over if the data changes. A page of activity cannot substantiate a complete profit or win-rate claim.

## Inspect a trade

An eligible activity, trades or ledger row includes a `trade` object. Copy it unchanged. Keep token IDs and decimal inputs in quotes. Trade timestamps use milliseconds since the Unix epoch, with whole-second precision on public records. Preserve the transaction and market references alongside the result.

1. `get_trade_context` reads public prices around a reported trade. The default interval is 60 minutes on each side. The optional `minutes_each_side` goes up to 10,080. The request sends only the outcome token and time window. A bucket that overlaps the trade second cannot establish event order. Sparse prices, partial windows and settlement marks cannot establish executable depth.
2. `get_tape_health` and `list_markets` show the bounds and available outcomes of a local journal. `get_book` reads its last recorded point and `get_book_at` checks a receive time `t` in milliseconds. There is no historical order book in a wallet profile. The default recording is the data directory's `tape` folder. Additional recordings can be named at launch with repeated `--recording NAME=ABSOLUTE_PATH` arguments. Only the alias is accepted by tools.
3. `replay_trade` with `source=recording`, `trade`, optional `recording`, `fee_bps` and optional `delay_ms` and `limit_price` walks up to 10,000 levels on the opposite side at arrival. Both trade and arrival must lie within the recording. Only the first 50 consumed levels are displayed. Compare scenarios with separate calls. A time inside the recording can still have a gap.
4. For `source=snapshot`, supply one `snapshot_json` string at the exact delayed arrival instead. This offline example has no real market or wallet attached.

```json
{
  "source": "snapshot",
  "trade": {"asset":"1","timestamp_ms":1000,"side":"buy","shares":"6","reported_price":"0.50"},
  "delay_ms": 250,
  "fee_bps": "25",
  "snapshot_json": "{\"asset\":\"1\",\"t\":1250,\"state\":\"ok\",\"bids\":[[\"0.48\",\"8\"]],\"asks\":[[\"0.50\",\"4\"],[\"0.52\",\"3\"]]}"
}
```

The fee is a stated scenario assumption in basis points on filled notional. An order may fill only partly. The sign of adverse price difference accounts for buys versus sells. A local receive-time book might already reflect the reported trade. Queue position, actual available liquidity and execution are unknown.

## Scope and tests

Only explicit public tools perform fixed, unauthenticated HTTPS reads. Set `POLYWITNESS_OFFLINE=1` in the server process to disable them. The server has no operation to trade, sign, edit files, collect history, start recording, control the phone or select arbitrary URLs and paths. Use trusted local data directories. The existing journal reader consults an index in manual mode and never starts a builder.

Run `python -m unittest discover -s apps -p test_research_mcp.py` with the core package importable from `src` and Node on PATH. The tests use invented data and real journal and ledger formats. They exercise two isolated stdio processes, response checks, incompatible baselines, pagination, incomplete data, fills, delays and gaps.
