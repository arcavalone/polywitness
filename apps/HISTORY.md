# Bringing history to Replay

The optional local tool prints one bounded `pw-history/1` JSON document to standard output. Use an existing, trusted, frozen copy of a source. These commands do not fetch history or create an index. Run from the source checkout, choose a small slice and paste the result into Historical coverage on desktop or phone. On desktop you can also save the result as UTF-8 JSON and use **Open history file**. The browser reads up to 500 KB locally. The read-only research MCP takes the text through `historical_coverage` with source `export`. It accepts no filesystem paths.

```text
python apps/history.py pmxt CONDITION --file HOUR.json
python apps/history.py pmxt-top YYYY-MM-DDTHH CONDITION U --file HOURS.tar
python apps/history.py btc MARKET-SLUG --file PART.parquet --at-ms TIME_MS SECOND_TIME_MS
python apps/history.py meridian --file FROZEN.sqlite --selections SELECTIONS.csv --label STUDY_ID --delay-ms 1000
```

- PMXT / pmxt.dev (CC BY 4.0). Reduced hourly quotes have condition IDs and no token identity. The second adapter reads one direction (U or D) from the outcome-aware top-of-book mirror. It streams JSONL from one regular xz member. It counts trade prints separately. Neither export carries book sizes. The preview displays quotes only.
- Polymarket BTC Up/Down 5m Order Book Tick Data by mileswangs, Hugging Face dataset `mileswangs/polymarket-btc-updown-5m-orderbook-tick-data` (CC BY 4.0). Requires an existing local DuckDB Python package with Parquet support. Changes include reconstruction, sampling by receive time, validity checks and retention of the nearest 20 levels per side. No outcome token is asserted. A backwards receive clock, sequence anomaly, contradictory top or resolution invalidates evidence. A new intact snapshot can restore a dirty state before resolution. No data past the end. This adapter expects that dataset's specific schema.
- Meridian. Immutable SQLite with a `books(slug,t,source,data)` table and two hands in outcome-index order. The selection CSV must already identify the trade and outcome correctly. Required columns are id, timestamp (UTC seconds), transaction_hash, token_id, outcome_index, slug, side, price and original_size. If there are paired lag rows, the label's lag=1 membership fixes the selection for all delays. The reader ignores recorded results and reads the latest observed depth by arrival. The same transaction and token may contain many fills, so ambiguous identities stop the import. Summary data excludes names and addresses, but can still identify a strategy. Keep it private.
- Use 500 ms freshness by default. Meridian can explicitly reproduce a wider observation window with `--age-ms 3000`. Compare coverage and economic results separately. Reported trade times may have only second resolution. An order may already affect the observed book. Ages are calculated from both the source and receive clocks. Unknown gaps and missing sides carry no inferred liquidity.

Supply a full hexadecimal transaction hash with the 0x prefix. Case is normalized before matching. Use unique column names and report trade times exactly to the millisecond or coarser. A source timestamp later than receipt disqualifies the book, even within one microsecond. Receipt time rounds up and source time rounds down to avoid understating age.

Exports are untrusted data and contain decimal strings, UTC millisecond decisions, microsecond evidence times, a list of market and token bindings, optional orders and selected arrival points. A point applies only at that exact arrival. No interpolation, implicit side swap, unknown-token binding or extrapolation. Maximum 256 points and 500,000 characters per export. The local calculations verify structure and timing. They cannot authenticate a supplied identity, guarantee a fill or establish archive completeness.

## Portfolio replay

In Replay choose Portfolio, try five sample orders, set limits and run. Public wallets on a desktop with a matching journal can use the first 16 loaded trade references and up to 100 levels per side. The journal has an as-of state rather than the original age of each quote. All journal outcomes share one cost cap. A gap is unknown. No hypothetical order can borrow money, go short, spend the same proceeds at the same instant or reuse already consumed depth at one price. Fills use displayed size, with any configured minimums applied to executed quantity. Cash uses fixed point, with 12 places per input and 48 for products. The screen rounds amounts for display.

Choose **Compare order sizes** to rerun the same orders at half, selected and double size. Each run starts with the same capital, caps, book and time bounds. Sizes outside the supported precision or percentage range stay unavailable.

In a sample or Meridian export, two tokens bound to one market must be complementary outcomes. A purchase at 40¢ and a sale of the opposite token at 60¢ share one depth limit. A recorded binary payout settles the opposite holding at one dollar minus that payout. Local recordings lack those market bindings. Opposing orders in a recording can count the same liquidity twice.

Choose **Include recorded settlements** to continue through the last recorded payout. Otherwise the report shows how many payouts fell after the cutoff. In MCP, set `options.endMs` to the desired UTC millisecond cutoff. An unresolved holding keeps its range.

Choose **Compare arrival delays** to hold selection and limits fixed across two sets of observations. On the sample it compares 1,000 and 1,500 ms. With a recording, enter another delay in milliseconds. For imported history, choose or paste a second file from the same source with the same orders, token bindings and settlement records. Row order may differ. Both runs finish at the later of their final arrivals unless you supply a later cutoff. Standalone results can use an earlier cutoff. Only matching orders with the same nonzero quantity filled at both delays count toward extra cost. The sign is the second cash outlay less the first, net of sales and including fees. A skipped order and an unknown observation stay distinct. Even equal fills can occur after earlier gaps. Check whether fee schedules, quote freshness and coverage differed before attributing a difference to delay.

The development MCP offers `portfolio_replay`. Try `{"source":"sample","compare":"sizes"}` first. For `source=export` supply `history_json` and `options`. For `source=recording` supply the recording alias, one through 16 trades in the existing replay_trade format and explicit assumed fees. Use the offset on both the ledger and holdings to read all rows.

For `compare=delays`, the sample needs no further arguments. Supply `other_history_json` for exports or `other_delay_ms` for a named recording. The two encoded history strings and request envelope together must fit within the 1 MiB stdio line limit. The main ledger is the first run at the common cutoff. `delayTrial` gives both summaries and the matched cost.

```json
{"cash":"100","size":"5","sizing":"fixed","orderCap":"5","marketCap":"10","minBuy":"1","fees":"bps","bps":"25","delayMs":1000}
```

Use `sizing=percent` to scale observed shares, through 100%. Only choose `fees=recorded` without bps when a snapshot supplies a per-level rate. That formula is shares × rate × price × (1 − price). No inferred historical rate. For an exported study `maxAgeMs` can tighten the existing freshness test. Optional `adverseCents` limits worse prices at each level. An optional `settlements` list in the input carries key, dated t in ms, and a quoted binary payout. The default horizon ends at the last arrival. Only known payouts through the horizon can release capital. Results for incomplete selections are conditional on the orders observed. Supply no later outcome or payout when constructing the original selection.
