# ![Polywitness. Polymarket Wallet Audits and Order Book Replay](https://github.com/arcavalone/polywitness/raw/main/docs/images/header.png)

> Polywitness is an independent, open-source project for analyzing public Polymarket data. It is not affiliated with, endorsed by, or sponsored by Polymarket.

[![CI](https://github.com/arcavalone/polywitness/actions/workflows/ci.yml/badge.svg)](https://github.com/arcavalone/polywitness/actions/workflows/ci.yml)

Polywitness records a public Polymarket order book and reconciles public wallet activity. Use it to ask what depth was visible at a particular receive time, or how much of a wallet's result depends on open inventory. The project never trades or signs anything. No account credentials are needed.

**Optional Insights preview.** Compare wallet readings, follow a trader into a market and replay a portfolio against recorded depth. It is experimental, off by default and built from a source checkout. The Windows download and the dashboard installed by pip do not include it. [Insights guide](https://github.com/arcavalone/polywitness/blob/main/apps/mobile/README.md), [history files](https://github.com/arcavalone/polywitness/blob/main/apps/HISTORY.md), [research MCP server](https://github.com/arcavalone/polywitness/blob/main/apps/research_mcp/README.md)

## Could you match that trade?

Try a synthetic buy order for **20 shares** at a reference price of **50¢**. The same order gets three different answers depending on when it arrives.

| Arrival delay | Shares filled | Cost with a 1% fee |
| --- | ---: | ---: |
| At the start | 20 of 20 | $10.5040 |
| Half a second | 12 of 20 | $6.3731 |
| One second | Unknown | Unknown |

At half a second, only 12 shares were visible. The cost covers those shares alone. At one second, the recording has a gap, so we can't say how many shares would have filled.

[Set up the research MCP](https://github.com/arcavalone/polywitness/blob/main/apps/research_mcp/README.md#start-and-verify) from the source checkout with Python 3.14 and Node.js 22.18 or later. Try this prompt.

> Use Polywitness `compare_execution` with `source` set to `sample` and `fee_bps` set to `"100"`. Compare the 20-share results at 0, 500 and 1,000 ms. Show what filled, what it cost and where the evidence runs out.

The sample works offline. Actual trades require matching recorded depth. A simulation cannot establish queue position or guarantee execution.

![Dashboard in dark mode with the order book beside the wallet result, the cash behind it, a claim check, results by market and the activity ledger](https://github.com/arcavalone/polywitness/raw/main/docs/images/dashboard.png)

*The built-in demo. All data shown is synthetic.*

## Can you trust it?

See what review found, run the same checks locally and find out how to report a vulnerability. [Changelog](https://github.com/arcavalone/polywitness/blob/main/CHANGELOG.md), [verification guide](https://github.com/arcavalone/polywitness/blob/main/docs/VERIFICATION.md), [security policy](https://github.com/arcavalone/polywitness/blob/main/SECURITY.md), [roadmap](https://github.com/arcavalone/polywitness/blob/main/docs/ROADMAP.md)

## Windows desktop app

Download the Windows ZIP from [GitHub Releases](https://github.com/arcavalone/polywitness/releases), extract the whole folder and open `Demo.cmd` for an offline sample or `Polywitness.exe` for public wallet lookups. The build is unsigned. Check the published checksum before running it. See the [app installation guide](https://github.com/arcavalone/polywitness/blob/main/docs/INSTALL-APPS.md).

The ZIP includes Python for the desktop app. It does not include `polywitness phone`. To pair a phone, install from a source checkout with the `connect` extra as described below.

## 15-second offline demo

Use Python 3.14 or newer. The Python import and the command-line program are both named `polywitness`. The package is not on PyPI, so install it from this repository.

```sh
pip install https://github.com/arcavalone/polywitness/archive/refs/heads/main.zip
```

To install from a source checkout instead, run `pip install .` in the project directory.

After installation, run each command separately. The dashboard stays open at http://127.0.0.1:8710 until you interrupt it. The demo generates synthetic data in a temporary directory. Select a market and try receive times 200, 1600 and 6000 milliseconds to see how a depth disagreement affects serving.

<!-- demo -->
```sh
polywitness dash --demo
```

<!-- demo -->
```sh
polywitness wallet verify --demo
```

<!-- demo -->
```sh
polywitness tape analyze --demo
```

The book disappears when recorded depth disagrees or the feed drops, and returns once there is fresh evidence. On a phone, each panel gets its own tab.

<p>
<img src="https://github.com/arcavalone/polywitness/raw/main/docs/images/replay.gif" width="480" alt="Dragging the replay slider in the demo: the order book disappears during a depth disagreement and a feed gap, then returns">
<img src="https://github.com/arcavalone/polywitness/raw/main/docs/images/phone.png" width="240" alt="The Tape tab on a phone in light mode, showing the demo order book">
</p>

Verification prints JSON. Add `--out results` to keep both audit receipts. Analysis writes `validation_report.json` and `validation_report.md` to the current directory by default. Choose an output directory outside the recording to keep a report if analysis stops partway, for example because of damage, an unsupported version or the CPU budget.

## How the pieces fit

```text
Gamma discovery ---> WebSocket shards ---> ordered worker ---> memory ring
                                                 |                 |
                                         hourly journal      tape HTTP 8711
                                                 |                 |
                                          offline replay ---------+
                                                 |                 |
Public wallet APIs ---> collector ---> snapshots + audit ---> CLI / MCP / dashboard 8710
```

The dashboard polls the tape server from a separate process. Recording playback works without a running feed. The dashboard sends the wallet address in a request header and stores no address in the browser, apart from the single handover from the [overview](#wallet-overview) to the audit and the wallet you ask the overview to remember. A result page that you save does contain the address. Looking up an address without a local snapshot requests its public summary. Collection runs from the command line, or from the page if you [allow it](#collect-from-the-page).

A large local audit may take longer than a dashboard request. The wallet route replies with HTTP 202 while the audit runs, and the page retries automatically. Marked net leads the local results and carries a notice when the estimate is incomplete. The cash-flow chart uses recorded buys and sells from the full saved activity, including trades older than the ledger rows on screen. The ledger opens on the newest 200 rows with UTC times. Page back to the first saved row, choose an action, or search every row by market, outcome, transaction, condition or token. **Download CSV** saves the rows that match, up to the whole history. If a very large download times out, use `polywitness wallet ledger`. Import the token column as text, because a spreadsheet can round long numbers. The dashboard rechecks the wallet folder and fee setting before reusing a response. Pages and downloads come from the rows read for the audit on screen, so a collection running at the same time cannot mix two histories. If those rows have left memory, the page asks you to inspect the wallet again. The dashboard keeps up to eight recent responses in memory, with at most two local audit workers and one computation per folder.

### Wallet overview

Open http://127.0.0.1:8710/overview, or choose **Wallet overview** at the top of the page, to see the figures a site itself reports for a wallet. The **Site** menu offers Polymarket, Hyperliquid and Pump.fun. The figures need no saved snapshot and are not audited here. Changing the site clears the page and requests nothing until you choose **Load**. The recorder and the audit work with Polymarket only.

**Not available** means that the site did not report a value. It never means zero. The address goes to the dashboard in a request header, and the dashboard asks the chosen site. The page itself contacts no other website. It keeps the site and the address only if you tick **Remember this wallet**. The browser then stores both and the page loads them at the next start. Clear the box to remove them. **Refresh** reads the totals again together with the cards, and leaves the open list as it is. A list you open again shows the rows already read, with the time. After a refresh, opening it reads them again.

For Polymarket:

- Profit or loss counts realized results and open positions at current prices, after fees and before rebates and rewards. The two parts are listed below the all-time total.
- The day, week and month cards show the change in Polymarket's profit history since the date on the card, which is the newest point at least that old. A shorter history counts from its start. The line below gives Polymarket's leaderboard figure, which can be far off for a wallet that splits shares.
- Fees, rebates and rewards are Polymarket's all-time totals. Redeems, and the number of payments, cover at most the newest 500. Entry fees and positions ready to redeem cover at most the 1,000 largest open positions. The cards say when there may be more. Combo positions, and activity that Polymarket lists only in its combo feed, are not in the tables or redeems.
- **Audit this wallet** hands the address to the audit page, which reads it once and removes it.
- The dashboard fetches the profile picture for the page.

For Hyperliquid:

- The account value includes vault deposits. Spot balances have their own card and are never added to it. Profit is after fees and funding, and each period says since when it counts.
- Positions and orders cover one exchange at a time. The page starts with the default exchange and lets you choose another. Fills cover every exchange, but only the newest 2,000 exist here. Their closed PnL is before fees.
- **Fees paid** adds up only the fills you have loaded, and says how many and from which days.
- Sub-accounts, staking and the trades of a vault are not covered. Hyperliquid has its own [terms of use](https://app.hyperliquid.xyz/terms). Check that they allow your use before you load a wallet.

For Pump.fun:

- The page shows the SOL balance, the coins held and the trades. It shows no profit, value or rank, because the free public data does not support a reliable profit figure.
- Trades are read from a public Solana node when you choose **Read trades**. This is slow on purpose, because the node refuses faster reads. The page says how many transactions it read, could not read, or found failed.
- Trades made through some trading services are recorded under the service's own account, so they may be missing.
- Coins appear by address, because anyone can give a coin any name. A row says **Pump.fun coin** only when the trade itself proves it.

### Kalshi markets

Choose **Kalshi markets** at the top of the audit page, or enter
`http://127.0.0.1:8710/kalshi` in your browser. The dashboard asks Kalshi for nothing
until you choose **Load markets**. You can narrow the list by event or series ticker.
The list shows open markets, up to 50 markets per page, newest first as Kalshi lists them.
This is not a ranking. Combination markets are left out.

Compare the Yes bid and ask, last price, 24-hour volume and closing time. Open a market
to read its primary rules, see both sides of the order book and inspect anonymous trades.
Kalshi's secondary rules are not shown here.
The page works out asks for $1 yes/no markets from bids on the opposite side.
Figures can lag the exchange by several seconds. Choose **Refresh** for another reading.

Polywitness writes nothing from Kalshi to disk and offers no export. These markets are
absent from the recorder, the MCP server and the paired phone. The Insights desktop
program serves the standard page beside Insights. It is not part of the Insights feature.

Polywitness is not affiliated with or endorsed by Kalshi. Kalshi's own terms apply to its
data, so read them on its website before you load markets.

### Collect from the page

Start the dashboard with `polywitness dash --allow-collect` and open the private link it prints. Inspect a wallet, then choose **Collect history**. The files are the ones `polywitness wallet collect` writes, and either can continue the other's work.

- **Stop** takes effect before the next request to the venue. Finished history pages are saved. **Resume** continues the activity and trade histories from there. On a retry or refresh, stopping discards staged snapshot pages and keeps earlier positions. A section retained from an earlier run is excluded from the current audit.
- Closing the page does not stop a collection. Pressing Ctrl+C in the terminal does, also when the page cannot reach the dashboard.
- One run reads up to the same number of new pages as the command. A busy wallet can need several runs.
- **Collect again** reads the whole history again. The saved result shows as incomplete until that finishes.
- If the venue's data has not changed, stopping and resuming gives the same files and totals as one uninterrupted run. If it has, each history ends at the time its own reading began, while positions and prices are from the last run. Collect again after a long pause.
- Collection from the page stops when less than 1 GB of disk space is free. On Windows, another program reading the wallet's files can end a run. Close that program, then press the button the page shows.

The link holds a random key that changes each time the dashboard starts. Do not share it. The key stays in that browser tab, and the page removes it from the address bar. Without the key, nobody can start or stop a collection or read its progress. Another program on this computer that already knows the address can tell that it is being collected. The option does not work with `--demo`, in a container or on a non-loopback address.

### See it on your phone

`polywitness phone` lets your own phone open the wallet page from this computer for a limited time. The phone can look up public wallets on all three sites. By default it can only read.

A paired, unlocked phone can open any audit saved on this computer in a window started without `--demo`. The connection and saved audits were tried on an iPhone. Android is untested. **Saved audit** is available after the public Polymarket wallet overview loads. Choose it to read saved totals and activity. If there is no audit, collect it on the computer first.

It is off unless you start it, and it ends after 15 minutes, or after the time you give with `--for 1h` or `--for 8h`. Pressing Ctrl+C ends it sooner. Both devices need Tailscale, signed in to your own network, with HTTPS certificates turned on. **Those certificates put your computer's full Tailscale name in public logs.** The page stays private, but the name does not, so rename the computer first if its name says too much. It also needs one more Python package. In the project directory, run `pip install ".[connect]"`.

1. The first time, open the private address on the phone and type the code your computer shows. The phone asks for your face, fingerprint or PIN.
2. The phone then shows 8 characters. Type them on the computer to confirm that phone.
3. Choose **Unlock to finish** on the phone within 90 seconds. If you do not, the pairing is dropped.

After that the phone needs only its own unlock. The page locks and clears every figure after 30 seconds out of sight or when you choose **Lock**. When the computer stops, the phone can read nothing new, and it clears what it shows within about 45 seconds. Nothing is stored in the phone's browser. The phone cannot download reports. It can replay a recording or start a collection only if you allow that on the computer. Profile pictures stay off the phone. `polywitness phone --forget` forgets the paired phone, and `--demo` shows made-up wallets.

Two options add more for one window. `--recording DIR` shares one closed, indexed recording. `--allow-collect ADDRESS` lets the phone start one collection of that Polymarket wallet, saved on the computer. Locking the phone leaves a running collection going. Choose **Stop** on the phone or end the window to stop it. These two options were tested in a browser with a simulated phone unlock, not yet on a real phone. [Details](https://github.com/arcavalone/polywitness/blob/main/docs/paired-v5.md)

### Explain a result

**Where the total comes from** lists each kind of recorded cash, the cash floor, the value of open shares and the marked net. Choose a line to see the saved rows behind it. Rewards, rebates and similar cash are listed apart because no total includes them, and so are rows the audit left out.

**Result by market** splits the marked net by market. Choose a market to see its rows. Cash released by a conversion belongs to a whole event, so it has its own line.

**Check a claimed result** compares the marked net with an amount someone reported at a given time.

| Answer | Meaning |
|---|---|
| Consistent | The claim matches the marked net within the audit tolerance. Open shares count at the prices saved when the wallet was collected, so a match does not show what they were worth at the time of the claim. |
| Different | No price from 0 to 1 USDC for the open shares could produce the claim. |
| Cannot tell | The audit is incomplete or raised a warning, a price or time is missing, shares left without a recorded source, the venue's balance does not match the recorded activity, the claim has no time or is later than the snapshot, the wallet was active or a converted balance changed after the claim, or the claim does not match but some share prices could explain it. |

A claim can be earlier than the end of the snapshot if the wallet had no recorded activity in between. The check covers recorded cash and shares. It says nothing about who made the claim or how they calculated it.

**Save result as a page** writes one HTML file with the totals, markets, claim check, data time, coverage and warnings. It holds no scripts and loads nothing. It shows the wallet address, and anyone can edit a saved page, so treat one from someone else as a claim too.

### Replay a book

Choose an outcome to see its book. Leave the receive time blank for the latest book, or enter whole Unix milliseconds for a historical lookup. The page displays receive times in UTC and shows a range when both bounds are already known. With `--recording`, the page follows a recording that is still growing. New rows usually appear within a few seconds, later on a very large recording. A failed tape refresh clears the old book and leaves wallet messages visible. Drag the replay slider to move through a recording when both bounds are known. The dashboard follows the system light or dark setting until you choose Light or Dark for the open page. [Design notes](https://github.com/arcavalone/polywitness/blob/main/docs/DESIGN.md)

## Command reference

Use `polywitness --config path.toml` before a subcommand to choose settings. See [architecture](https://github.com/arcavalone/polywitness/blob/main/docs/ARCHITECTURE.md) for configuration, routes, capture format and limitations.

| Command | Purpose |
|---|---|
| `polywitness tape run [--top-n N] [--slug SLUG] [--token ID] [--recording DIR] [--replay-index-mode MODE]` | Record the highest-volume active markets and repeatable watch lists. Zero disables top-N discovery. |
| `polywitness tape analyze [DIR] [--cpu-budget-s N] [--out DIR] [--demo]` | Audit a local recording. Incomplete analyses and folders without recorded rows exit with code 2. If the recording was not read to the end, writes reports only outside its folder. If no rows were analyzed, writes none unless it found damage or an unsupported version. |
| `polywitness wallet summary ADDRESS` | Fetch the profile, market count, ranks, top 25 positions by value and v2 PnL series. |
| `polywitness wallet collect ADDRESS [--max-pages N] [--page-size N]` | Resume activity and trades by cursor. Each history defaults to 1,000 new pages per call and 1,000 rows per page (range 1–1,000). The head check and position snapshots have separate limits. |
| `polywitness wallet verify ADDRESS [--claimed-pnl USD] [--claim-timestamp SECONDS] [--out DIR]` | Check the saved files offline. Each difference is reconstructed value minus claim. Excluded combos, converted events and unsupported conditions leave the mark incomplete. Only a difference beyond the audit tolerance on a complete snapshot with a complete mark adds `claim_difference`. |
| `polywitness wallet report ADDRESS --out FILE [--claimed-pnl USD] [--claim-timestamp SECONDS]` | Save the result as one HTML page, with a claim check if you pass a claim. The page shows the address. |
| `polywitness wallet ledger ADDRESS --out FILE [--action ACTION] [--search TEXT] [--market CONDITION_ID]` | Write the saved activity to a CSV file, newest first. Every row carries a ledger ID and whether the history is complete. The address is not written as a column. |
| `polywitness mcp [--tape-url URL \| --recording DIR]` | Start the stdio tool server. |
| `polywitness dash [--demo \| --tape-url URL \| --recording DIR] [--allow-collect]` | Serve the local dashboard. `--allow-collect` lets the page collect wallets. Use **Load demo** to explore synthetic data. |
| `polywitness phone [--for 15m\|1h\|8h] [--demo] [--forget]` | Show the wallet page on your own paired phone for a limited time. View only. Needs Tailscale on both devices. |

All wallet commands also accept `--demo` in place of the address. Both HTTP servers accept `--bind` and `--port`. For a live local setup run `polywitness tape run` and `polywitness dash --tape-url http://127.0.0.1:8711` in separate terminals. The optional Compose stack publishes both services on loopback.

Tape recordings require **journal version 2**. Version 1 could hide an outage after a forced stop. Polywitness refuses those recordings and leaves the files unchanged. Use `polywitness tape run --recording DIR` with a new folder or move the old recording, including its archive, aside.

Rows can wait up to half a second in a batch before reaching disk; a recording lookup cannot see them until then. A backlog or slow disk can add delay. An abrupt process stop can lose the last half second of batched rows, plus rows still queued. Each batch is compressed before its single file write. At startup, one recorder holds a folder lock and checks the newest live hour. It also checks a changed hour before appending. When it finds an incomplete final gzip member or a torn member followed by zero-filled bytes, it saves the entire damaged suffix in a unique `saved-tail-*.bin` beside the hour before trimming. It needs a readable version 2 row and valid preceding members. A partial batch that can be rolled back is also saved before truncation.

A repair records a `write_error` gap from the last sealed row to the repair time, bounded to that UTC hour. If the clock rolls back, the gap ends no earlier than its start. Intact history before the gap remains readable. From the gap's start, depth needs a subsequent fresh snapshot or synced checkpoint to become available. Analysis reports `incomplete` for any `write_error` gap. Existing gap and replay rules otherwise stay the same. Keep saved tails with the recording, including after archiving the journal. Complete checksum failures, malformed rows, damage before a later valid member and first members torn before a readable version row are left intact. Only the recorder repairs live gzip journals.

### Faster replay of live and closed hours

The replay index speeds up historical book lookups. Set `replay_index_mode` under `[tape]` in `polywitness.toml` or use `POLYWITNESS_TAPE_REPLAY_INDEX_MODE`. The recorder also accepts `--replay-index-mode`, which overrides the environment and configuration file.

| Mode | Behavior |
|---|---|
| `auto` (default) | Indexes complete batches of the current UTC hour as it grows. Builds the final index after queued writes for that hour have drained. |
| `manual` | Uses existing matching indexes, including saved prefixes. Only an explicit `tape index build` creates indexes, for closed hours only. |
| `off` | Reads recordings directly and disables index builds. |

**Automatic indexing uses processor time and disk space.** Builds run separately at low priority. The cache has a size limit. The oldest index files are removed when it is reached. Recordings are never removed. Use `polywitness tape run --replay-index-mode manual` or `polywitness tape run --replay-index-mode off` to switch.

By default each recording has a cache under the product home's `replay-index` directory. The recorder, dashboard and MCP find the same cache for a given recording. Set `replay_index` under `[tape]` or `POLYWITNESS_TAPE_REPLAY_INDEX` to choose a dedicated cache outside the recording and its archive, including linked directories. Give each recording its own cache. A builder that finds another recording's publications there will skip the build. For `--tape-url`, configure the tape server. `tape index mode` shows the configured mode and cache.

`polywitness tape run` records to the `tape` folder of the product home unless you pass `--recording`. The commands below take the recording folder explicitly, here `tapes`.

For an explicit build, include the following hour if it is closed. A later disconnect can change the answer for an earlier book.

```sh
polywitness tape index mode --recording tapes
polywitness tape index build --recording tapes --hour 2026-01-15T13 --hour 2026-01-15T14
polywitness tape index verify --recording tapes
polywitness tape index inspect --cache CACHE_DIR
polywitness tape index remove --cache CACHE_DIR --hour 2026-01-15T13
```

Build and verify use the configured cache by default and accept `--cache` to override it. Pass the path from `tape index mode` to inspect or remove the default cache. Omit `--hour` to build all closed version 2 hours or remove all local generations. Build prints an estimate and progress to standard error. Discovery names and skips invalid date folders, continues building eligible hours, and returns exit status 2 if any hours were skipped. An explicit `--hour` must be valid. Inspect lists closed hours, any live prefixes under `partial`, and total bytes. Verify checks the selected recording against published closed hours. A prefix is checked at lookup time. Removal leaves unrecognized files in place.

Each cache is limited to 512 MiB including staging and previous generations. Automatic builds skip the hour when the free-space reserve would be crossed. Explicit builds also decline at the size limit. Health reports `replay_index.mode`, the last automatic build, index use and fallback counts, and what this recorder run has done so far: built, skipped and evicted hours, partial publications (`partial`) and skipped live work (`partial_skipped`).

The recorder indexes complete gzip members in a separate process. A lookup checks the indexed bytes, seeks to a checkpoint, then reads all remaining captured rows for later evidence such as a backdated gap. The next hour can supply loss and restart evidence even to a fresh reader. Before the first checkpoint of an hour, replay can continue the previous hour's book and apply early price changes. This works while the hour is live and after its final index replaces the live one. An interval with no coverage still returns `recording_gap` when the recording demonstrates an interruption.

After a restart, recording and live books start at once, and a prefix published before the restart is used right away. If the current hour has none, the indexer publishes one after the first new writes. Until then, a lookup in the recording of a large current hour can time out. `replay_index.partial` in health rises above zero at the first publication.

The two-second default deadline covers index checks, the remaining rows and any ordinary replay needed. Large reads can still time out if no prefix is published yet, publication fails, the writer outpaces the index, or the source is stale, damaged or unsupported. A lookup in the current hour for a market that the recorder dropped in the previous hour, or before its first checkpoint in the current one, reads the current hour from its start, with or without an index. It can time out once that hour is large. The index targets at most 64 MiB of extra working memory per lookup. After the recorder moves an hour into its archive at 14 days, the old index becomes stale. Use an explicit build to index the archived hour. [Replay index details](https://github.com/arcavalone/polywitness/blob/main/docs/REPLAY-INDEX.md)

The presence and contents of a pending repair also invalidate cached replay answers and indexes. Builds skip an hour while its repair is pending. A repaired hour needs a new generation, and affected queries at or after its repair gap use the ordinary scanner for recovery evidence in journal order.

## Wallet coverage

Wallet summaries and audits display floating-point values to ten decimal places in JSON. Rounding happens after the accounting checks and claim comparisons.

A complete history is one descending read of a fixed window, from the first record to an end pinned five minutes before the walk began, followed by a matching read at a different page size that includes at least the newest full second with wallet activity. The re-read budget is the walk's page count times its page size, divided by the re-read page size and rounded up, plus one page per attempt. A repeated cursor gives `history_shifted`. Coverage shows the pinned end of the receipt.

Check `coverage.activity.end` and `coverage.trades.end` in Unix seconds. The histories certify independently. Positions and market prices are read when both finish. If you spread `--max-pages` calls over several days, the marks can be days newer than the ledger. The check cannot detect late indexing after the second read, changes deep in the history or a fault repeated by both reads.

The current format is **walk 5**. The first collection of any older folder starts a full re-walk, even if a history was unfinished. Recovery preserves the old bytes under `recovery/` before replacing them. Until then, a complete older receipt reads as `legacy_receipt` and cannot certify the new figures.

After both histories finish, the collector reads open and closed positions, then saves `combo_activity.json` and `combo_positions.json`. Each combo feed gets one cursor walk to a null cursor, with **no head re-read**. Activity runs newest first by block and log index, up to 500 rows per page. Positions run oldest update first, up to 100 rows per page, including redeemed positions. Both feeds include changes after the pinned end. Each new collection repeats both walks from the beginning.

The collector then fetches each distinct conversion event slug once and stores the questions in `events.json`. It refetches events on every collection that reaches this stage. All three files have counts, byte lengths and SHA-256 digests even when empty. A missing or malformed event appears in `events.missing` in the collection receipt and leaves event coverage incomplete. Market collection still runs. Verification checks the files each calculation uses, so a missing ordinary quote need not block a converted event or combo.

| What you see | What to do |
|---|---|
| An unfinished history | Run `collect` again to resume. A refused cursor triggers a reread from the last stored second. Repeated refusals can stall a timestamp group larger than one call’s page budget. Increase the budget if needed. |
| `history_shifted` | Run `collect` again. The affected history starts a new window. Rows still being indexed after five minutes can cause this warning. |
| `legacy_receipt` | Run `collect` to build a fresh snapshot. Old files are preserved under `recovery/` before promotion. |
| `all_rows_excluded` | Check the address. The feed contained activity only for other wallets of the same account. The collector counts excluded rows in `excluded`. An unknown row address also stops certification. |
| `snapshot_shifted` or a refused snapshot cursor | Rerun `collect` to refresh all position and combo snapshots. Check for reversed ordering, a repeated activity ID or an empty continuation page. The certified histories are retained. |
| `event_limit` | More than 1,000 distinct event slugs. No event requests were made and no conversions can be certified. |
| `snapshot_page_limit` | Each snapshot has a 1,000-page ceiling. At maximum page sizes this covers up to 1,000,000 rows per ordinary status, 500,000 combo activity rows or 100,000 combo positions. |

Collecting a complete folder starts two fresh histories. Each prior history stays readable until its replacement passes. The folder remains incomplete until the snapshots and histories verify together.

### Reading the figures

- `wallet summary` reports distinct markets in `stats.markets_traded` and the venue’s user-stats figure in `stats.all_time_pnl`. `pnl_series` and `pnl_series_1m` contain the original v2 points. Zero ranks appear as null.
- Activity supplies shares and cash. `trades.jsonl` records maker and taker fills of at least 0.01 share as a separate observation. The ledger never adds these fills a second time.
- Conversions are accounted per event using the cash on activity rows and the venue's open and closed position rows. Failed events are excluded and listed with their checks. If a conversion lacks a condition, slug, event record or certified inputs, its scope is unknown and the reconstructed wallet totals are unusable.
- Combo positions are accounted per token. The audit uses main-feed trade cash, checks redemptions against the combo feed and counts each payout once. See the share test and mark rules below.
- For converted wallets, the reconstructed total can differ materially from the venue even when all conservation checks pass. The venue's `user-stats` figure `position_pnl` excludes rewards, rebates and yield. Use it as a reference only. Agreement cannot certify an audit, and the venue's per-position results are not comparable inside converted events.
- The dashboard, command line and MCP server accept a claim. To compare a saved summary, pass its `stats.all_time_pnl.position_pnl` as `--claimed-pnl` and the corresponding `timestamp` as `--claim-timestamp` in Unix seconds. The MCP `audit_wallet` arguments are `claimed_pnl` and `claim_timestamp`. The receipt flags events after either cutoff. An event time cannot establish when a price was sampled.
- `cash_by_market` splits the marked net by market and lists the cash behind each line. `agrees` is false if a line or the markets do not add up to the audited totals. `inferred` counts payouts that only the combo feed shows, which have no saved activity row. `uncovered` counts holdings that sold, merged or redeemed more shares than they had received by then, and `balances_differ` counts tokens where the venue's balance does not match.
- When you supply a claim, `claim_check` holds a verdict of `consistent`, `different` or `cannot_tell`. When it cannot tell, `reason` names the obstacle. The range of possible results is given once the data can be compared. It accounts for the claim time and the unknown prices of open shares. `claim_differs` is true if the marked estimate differs beyond tolerance on a complete snapshot with a complete mark. That difference appears as `claim_difference` in `reasons`. `incomplete_walk_warning` tracks other reasons, including an invalid claim value.
- The experimental `venue_estimate` uses reported position PnL, an inferred conversion settlement adjustment and resolved combo payouts less entry costs. Its `basis` field explains why it cannot confirm a claim. The allocation rule was developed using very few wallets, and its general accuracy is unconfirmed. Fee treatment and event membership can differ from the venue. The estimate is withheld for late events, unknown clocks or unsupported data. Only matching cutoffs permit a direct estimate-to-claim difference. Existing cash totals and claim warnings remain independent.
- Explicit fees, rebates, rewards, deposits, withdrawals, yield, referral rewards and incoming tips appear outside every net. Other tips, `MIGRATION`, `DIRECTIONAL_SPLIT`, `DIRECTIONAL_MERGE`, `THRESHOLD_COMPOSE`, `THRESHOLD_DECOMPOSE` and unknown types trigger a warning and exclude position rows on the affected condition. A row without a condition is excluded individually.
- For ordinary lots, open positions supply labels and prices. In either position snapshot, a token seen again at a strictly later change time replaces its earlier row. Other repeats stop the snapshot. A row that appears behind the cursor or is silently omitted can be missed. Inactive markets and holdings below 0.1 share are absent from the position feed. In each case the audit uses the market price when available, otherwise it reports unpriced shares and sets `mark_incomplete`.

Amounts and share counts above 1e15 per row are excluded and listed in the warnings. The same magnitude limit applies to claims. Venue marks must be between 0 and 1. A malformed fee price can leave recorded trade cash usable while the fee estimate remains unavailable. The uncomputable count includes trades on excluded conditions. The receipt lists this subset separately when present. Arithmetic overflow produces a warning and unavailable values appear as null in JSON.

#### Converted events

A conversion of *a* shares burns No on *k* questions, mints Yes on each other active question and releases *(k − 1) × a* USDC. Let **A** be total converted shares and **R** the recorded release. For each question, start with shares bought or split and subtract sales, merges and redemptions. Subtract No held from this No flow to find No burned. Subtract Yes flow from Yes held to find Yes minted.

| Check | Required evidence |
|---|---|
| C1 | One conversion market ID matches the event and each active question. No other slug uses it. |
| C2 | At least two active questions with outcomes Yes then No. |
| C3 | Each positive conversion size implies a whole *k* between 1 and the active question count. The cash must fit within `max(0.01, 0.000001 × a)` USDC. |
| C4 | For each question, No burned plus Yes minted equals A within `max(0.2, 0.000001 × A)` shares. |
| C5 | Both amounts fall between zero and A within the same tolerance. |
| C6 | Total No burned minus A equals R within `max(0.5, 0.000001 × (A + R))` USDC. |
| C7 | Inactive placeholders have no position activity or positive holdings. Questions and rows agree on event membership. |
| C8 | Trades, redemptions and holdings have valid outcome indices. Trades have a side and holdings are finite and nonnegative. The latest position wins. Equal clocks cannot disagree by more than 1e-9 share. |
| C9 | Only trades, splits, merges, redemptions and separate cash lines occur on questions. Invalid position activity blocks accounting. |

`conversion_releases` enters the floor. The mark uses current position prices, with zero for redeemable positions of zero current value. Unpriced shares stay out of the mark. The public rows do not establish a per-outcome cost basis across a conversion. With any accounted event, wallet realized and unrealized PnL and the share-weighted total are unknown. `ordinary_reconciliation` compares cash with average cost on the remaining lots, including accounted combos.

**What the position rows cannot detect**

The conservation checks use per-question and per-event totals. Offsetting errors across individual conversions can pass.

An error in `current_size` on a question's No offset by an equal error on its Yes; equal and opposite errors on two questions (the event sum is unchanged, the mark is not); a missing BUY-No + CONVERSION + SELL-Yes triple; any error common to the venue's holdings and its activity; holdings under 0.1 share; per-question errors under 0.2 share and event errors under 0.5 USDC; Yes shares minted on inactive placeholders (invisible, valued at 0). Inside converted events there is no activity-only share check and no cash-against-average-cost check.

Activity after the pinned end stays outside the audit. If it changes the positions enough to break conservation, the event fails. Rerun `collect` to obtain a fresh window. Offsetting changes and changes within tolerance can go undetected.

#### Combo positions

Only verified combo feeds establish which tokens belong to combos on shared conditions. Other tokens on those conditions keep their own quotes. A blank main redemption matching a combo payout on condition and transaction is ambiguous. The audit excludes it and reports the missing token. Both activity feeds must contain the token. Trade cost comes from main-feed BUY cash including the fee. The combo feed's SPLIT rows describe the mint behind those buys and add no shares or cash. Other combo-feed verbs besides SPLIT and REDEEM, or any combo-feed row after the pinned end, exclude the token.

Redemptions match by transaction and token. Counts must match and payouts must agree within 0.01 USDC. A redemption seen only in the main feed fails. For a positive payout seen only in the combo feed, the audit infers one share per USDC, as observed for winners. A losing or unsized feed-only redemption cannot establish shares and is excluded. **Bought minus sold minus all redeemed shares** must match current holdings within `max(0.2, 0.000001 × bought)` shares. A missing position counts as zero. `combo_excluded` lists failures and the excluded main rows' recorded cash paid and received.

Only status supplies a mark. Held `RESOLVED_WIN` shares are worth 1 USDC each and `RESOLVED_LOSS` shares zero. Open, redeemable, partial and unknown states stay unpriced even if all leg prices are visible. The remaining basis of unpriced combos appears as `combo_summary.open_entry_cost` outside every net.

## Six accounting traps

1. Redemption asset identifiers can change. The ledger groups cash and shares by normalized condition and outcome label.
2. Splits produce every leg. Merges consume every leg. A first pass discovers labels even when events arrive newest first.
3. A redemption can be worthless. Only positive payments establish winners. Blank labels require allocation across residual positions at the observed payout per share.
4. A floor assigns zero to residual shares. The marked estimate uses venue prices. Missing prices leave the estimate incomplete. A redeemable position with zero current value is worthless.
5. For lots with a cost basis, cash movements plus marks and average-cost realized plus unrealized results should reconcile. Oversold shares, converted events that fail their checks, missing pages and discrepancies require review. Rewards, rebates and fees appear separately.
6. Fee inference is provisional. Fills before April 28, 2026 at 12:00 UTC are excluded. For recognized markets the audit uses [historical fee rates](https://github.com/arcavalone/polywitness/blob/main/docs/ARCHITECTURE.md) before the November 20 change and checks charges against the schedule. Uncertain or conflicting fills stay unclassified. A positive rate and a scheduled fee of at least ten quanta are required. Compare count and dollar shares because small and large fills can have different behavior.

## Sharding and connection health

The default cap is 12 assets per connection across up to eight connections. A slow consumer can receive close code 1013. Readers hand off frames to one ordered worker. Starts are spaced five seconds apart, reconnects use jittered exponential backoff and each subscription needs a fresh snapshot. The analyzer reports closes per connection-hour. Gaps can also reflect local disk pressure or queue overflow.

In the local WebSocket tests, 13 subscriptions split across two connections, with 12 assets on one and one on the other. A separate test injected one 1013 close and recorded one gap with that code before the feed reconnected. These loopback checks measure routing and recovery. Live disconnect rates depend on the market and the receiving host.

## Stdio MCP setup

Install the console script in a location the client can run. Use the same data directory as the collector. Wallet audits require a local snapshot. Tape queries require a source, and recording analysis requires a directory.

The wallet page tools `get_activity`, `get_trades`, `get_positions` and `get_closed_positions` accept `address`, optional `limit` (50 by default, capped at 200) and optional `cursor`. Pass the returned `next_cursor` back as `cursor` until it is null. Position pages show the oldest changes first. These tools return venue rows, including their `proxy_wallet`, without the collector’s wallet filter or pinned end.

`get_saved_ledger` reads the audited rows of a local snapshot, newest first. It accepts `address`, `limit` (capped at 200), and the filters `action`, `search`, `market` (a condition ID) and `line` (a name from `cash_by_market.lines` such as `buys`, `sells` or `payouts`, or `left_out`). Each row names the line that counted it in `counted_as`. To read on, pass the returned `next_offset` as `offset` together with the returned `ledger`, and repeat the same filters. If the audit has changed since the first page, the tool asks you to start again.

### Claude Desktop

```json
{"mcpServers":{"polywitness":{"command":"polywitness","args":["mcp","--tape-url","http://127.0.0.1:8711"]}}}
```

### Claude Code

```sh
claude mcp add --transport stdio polywitness -- polywitness mcp --tape-url http://127.0.0.1:8711
```

### Codex

```toml
[mcp_servers.polywitness]
command = "polywitness"
args = ["mcp", "--tape-url", "http://127.0.0.1:8711"]
```

Licensed under the [MIT License](https://github.com/arcavalone/polywitness/blob/main/LICENSE).
