# Architecture

## Optional Insights client

The Expo client under `apps/mobile` shares its screens and calculations between the
native build and the optional desktop web export. Desktop adds `/insights` only with
`apps/desktop.py --insights`. The existing dashboard, command-line and paired routes
keep their contracts. The regular Python package does not ship the Expo export.

The client stores one current and one earlier reading per retained wallet, alongside
local groups, thresholds and the last 100 crossings. Native builds use SQLite key-value
storage. The browser uses local storage. Samples have a different storage key in demo mode.
No group, alert history or comparison baseline goes to a venue. A requested public lookup
does send the chosen wallet address. Local data can appear in device backups.

Public desktop reads use the existing request budget. The adapter constructs four fixed
Polymarket URLs and forwards numeric text without changing its precision. It accepts
no arbitrary destination. Hyperliquid and Pump.fun use the existing overview handlers.
Only the exported page, its single script and its icon are added to the server.
The build map and third-party notices are outside the browser routes.

When a recording is selected at desktop startup, the existing tape reader uses manual
index mode. The client checks the start and arrival against the recorded time range
and requests the outcome at arrival. Only a clean book at that time is eligible.
The depth walk uses integer arithmetic and charges the specified fee only on filled
value. Pasted books are unverified and cover one instant.

## Configuration

The optional `polywitness.toml` is read from the current directory. Explicit flags override environment values, which override TOML, which overrides defaults. Environment names use the section path in uppercase, such as `POLYWITNESS_TAPE_DISCOVERY_TOP_N`. Lists use comma separators. Set `POLYWITNESS_OFFLINE=1` for loopback-only transport.

```toml
[tape]
bind = "127.0.0.1"
port = 8711
max_assets_per_conn = 12
max_conns = 8
new_conn_spacing_s = 5
ws_max_queue = 4096
bba_grace_ms = 1000
ring_min = 20
ring_bytes = 134217728
disk_floor_bytes = 2000000000
disk_resume_margin_bytes = 1000000000
recorder_fallback = true
http_slots = 8
replay_timeout_s = 2
replay_index = ""
replay_index_mode = "auto"

[tape.discovery]
top_n = 20
watch_slugs = []
watch_tokens = []

[wallet]
page_size = 1000
max_pages = 1000
# default_fee_rate is unset. Supply a fractional rate only if justified.

[web]
bind = "127.0.0.1"
port = 8710
```

`POLYWITNESS_HOME` selects the data root. Windows otherwise uses the local application data directory under `polywitness`. The next choices are the XDG data directory and `~/.local/share/polywitness`.

The tape and dashboard accept a non-loopback bind only on Linux with `POLYWITNESS_CONTAINER=1` and either `/.dockerenv` or `/run/.containerenv` present as a file. Apart from collection, HTTP has no authentication. Keep published ports on loopback.

## Receive-time model

Discovery refreshes active markets by 24-hour volume every minute. Ended markets age out ten minutes after their end. Resolved assets retire on refresh. A bounded least-recently-used set keeps idle subscriptions temporarily. Requests for identical upstream resources share an in-flight future. Budget exhaustion and upstream backoff produce explicit errors.

A reader queues frames with a receive timestamp. The FIFO worker also sequences session changes, timers and checkpoints. Venue timestamps are diagnostic. A reversal exceeding five seconds dirties the book. Crossed levels are dirty immediately. A disagreement with the reported best bid or ask can clear within the configured grace interval. A trade without a following snapshot becomes pending after 250 ms. Only healthy, synced books in the ok state expose levels. A reconnect changes the session and resets synchronization.

Journal version 2 stores normalized events, checkpoints, gaps and watermarks in UTC `YYYY/MM/DD/HH/tape.jsonl.gz` segments. Every row carries `"v":2`. The writer seals each batch. Queue drops and disk pauses produce explicit intervals. Archival moves closed segments into `archive` under the recording directory. Retain that hierarchy when copying a recording.

Rows can wait up to half a second in a batch before reaching disk and are invisible to recording lookups until written. A backlog or slow disk can add delay. An abrupt process stop can lose the last half second of batched rows, plus rows still queued. The recorder seals a gzip member in memory and writes it once. Start and gap markers trigger an immediate write; a clean stop drains the queue. When a batch write fails, the recorder attempts to preserve any newly written bytes before rolling back to the preceding sealed size. If preservation fails, it leaves the file intact for later repair.

Version 1 could hide an interruption after a forced stop. The recorder checks the first row of each live and archived segment before creating or taking `.recorder.guard`, so a refused older folder remains unchanged. If damage prevents that initial check, it logs a warning. Only one recorder holds the folder lock. Stopping or closing the recorder releases it. Record into a new folder or move the old recording and its archive aside.

With the guard held, startup checks the newest live gzip hour and resumes pending repairs. The writer also checks a changed append target. Repair scans gzip members and validates their rows. It can remove an incomplete final member once a complete current-version row is readable, including a torn member followed by zero-filled bytes or an entirely zero-filled suffix. Complete checksum failures, invalid complete rows, unknown versions, and damage before a later complete valid member prevent trimming. Readers and archive operations never repair archived or copied journals. A plain or archived hour cannot be shadowed by a new compressed hour.

Before truncating, the recorder saves the exact suffix as a unique `saved-tail-*.bin`, flushes it to disk and publishes `.repair-pending.json` in the hour folder. The receipt identifies the saved bytes, length, prefix boundary and digests. Restart verifies those bytes before resuming any interrupted cut or gap append. The marker is cleared only after the gap is sealed. An interrupted gap append is itself preserved before retrying. Archiving checks for a pending marker and coordinates its move with the writer. The saved tails remain in the original hour folder.

The repair gap carries `reason: write_error` and `repair: true`. Its start is the last sealed row, or the hour's start if none exists, clamped to the hour. Its end is the repair time clamped between that start and the hour's last millisecond. Replay leaves earlier intact history available. For a repair gap, a subsequent fresh snapshot or synced checkpoint in journal order restores depth for that asset, even when receive times tie or the clock rolls back. Ordinary gaps retain their existing checkpoint and receive-time rules. Pending evidence is read from the exact marker bytes captured with the hour's source identity. A loss interval starting before the last sealed row may itself have been in the discarded bytes and cannot be reconstructed. Analysis reports `incomplete` for `write_error` gaps and pending repairs.

Replay checks all rows it reads, including those in a preceding hour needed for a checkpoint and a following hour needed for gaps. An incompatible version gives `unavailable` with reason `format_version`. The catalogue and analyzer read the whole recording, so an older hour anywhere in the folder prevents a complete result. The analyzer reports the error without publishing partial statistics. If damage stops the scan first, it reports that damage and does not probe later hours for versions.

The recorder timestamps a `start` row before discovery. If writes pause, it holds the marker and writes it before any gap or data from that process. It prefers the marker's original UTC hour; if that hour cannot be appended to, it writes the original marker in a later writable hour, followed by the loss interval and new rows. If a connection was still open, replay stops trusting its book after the last row before the start. Replay returns `unavailable` with reason `recording_gap` until a fresh checkpoint or snapshot restores the book. The analyzer counts the missing interval once, closes all old connection times at the same boundary and marks the report incomplete. With no later row, replay returns `beyond_recording` and the analyzer measures only through the end of the file.

A version 2 hour can lack a `start` row when the recorder started earlier. Partial recordings and older writers can also omit the marker. Watermarks during a quiet period look just like those written by a new process waiting for discovery. Initial checkpoints and metadata for newly tracked assets also lack a session. If a slot comes online again without a disconnect or a checkpoint replaces an active session without a subscription change, the exact stop time is unknowable. Replay and analysis treat the interval after the last session evidence through that conflict as missing. Each affected asset needs a new snapshot or synced checkpoint. The following-hour scan retains a leading start marker and opening slot and checkpoint identities so that evidence after an hour boundary also applies to the preceding hour. These checks cannot recover evidence outside the hours read.

Even a quiet market gets watermarks. The loop sleeps 200 ms between iterations and schedules checkpoints every ten seconds. Both use receive times assigned before disk writes. Waiting for the state worker, checkpointing and archival can delay the next iteration without a fixed upper bound. With an open session, more than 30 seconds of unexplained silence (three nominal checkpoint periods) also breaks continuity. A long stall can therefore make replay unavailable. Explicit loss intervals keep their own reasons.

An archived hour has a version 2 gap index beside its journal. It lists gaps whose start falls before the hour, so a prior-hour query can account for a later disconnect. Replay verifies the journal itself and rebuilds a missing, stale or incompatible index in memory. Recording directories can remain read-only during playback.

The ring and disk readers apply the same book transitions. Disk fallback serializes replay. Its deadline covers waiting, bounded reads of up to 64 KiB and JSON decoding. Only completed answers enter the 64-entry cache, and their source checks include pending repair evidence. Missing data, expired deadlines and incompatible formats produce unavailable responses. The live ring continues to serve current in-memory history while disk writes or repairs are pending.

Ordinary replay scans the whole hour for interruptions and backdated gaps. It recognizes short, flat price changes by matching the entire row, including its version and session. These rows advance the continuity checks even for other assets and times after the query. For the requested book, replay can defer up to 4,096 changes of at most 1,024 bytes each: at most 4,194,304 bytes of row payload, plus Python object overhead. A later checkpoint at or before the query replaces that work. Otherwise replay applies the changes in order before the next event or final answer. Longer rows and unrecognized layouts take the full JSON path.

### Following a growing recording

The dashboard and MCP server keep one catalogue of a local recording: its markets, resolutions, trades, book states and the earliest and latest receive times. A request checks the size, modification time and identity of every hour file, at most every two seconds. If only the newest file grew or newer files appeared, the reader hashes the part of the newest file it has already read. If that part is unchanged, it reads only the rows after it. Only complete gzip members or lines are read, so a write in progress is not damage. An incomplete end of a file that is no longer changing is reported as damage.

Moving an hour into the archive reads nothing again. Any other change to an older hour, a removed file or a different start of the newest file makes the reader read the whole recording again. A row that arrives for the previous hour after the next one has started has the same effect. The change check cannot see an older file rewritten in place with its size and modification time restored. Replay reads the files itself and does not rely on this check.

One thread reads at a time. The next check waits at least four times as long as the last one took, up to a minute. Another full read waits at least four times as long as the last full read took. Until then the reader keeps the rows it has. After damage it looks again as soon as a file changes. A dashboard request waits up to one second for new rows and then answers from the catalogue it has. An MCP call waits for new rows, but not for a full read. The latest book of a growing recording is replayed again each time, so the recorder's automatic index matters most there.

A row can carry a time that does not belong to its hour folder, if someone moved it there. The range includes that time, but replay looks for it in the folder of its own hour.

### Optional local replay index

`polywitness tape index build --recording DIR --cache CACHE` selects closed UTC hours using the reader's live/archive and gzip/raw precedence. Repeat `--hour YYYY-MM-DDTHH` to narrow the selection. `tape index inspect --cache CACHE` lists the published generations and space used. `tape index verify --recording DIR --cache CACHE` checks the closed hours against their sources. A live prefix is checked by each lookup instead. `tape index remove --cache CACHE` accepts the same hour selection and removes old generations as well. The writer guard remains. Use an owner-controlled directory outside the recording and archive. Directory aliases and linked cache files cannot be used to write into the recording. Never import a cache from a recording supplier. Checksums cannot authenticate a pair of files replaced by someone controlling the account.

The automatic builder follows only hours written or repaired by this recorder run. After each flush, the recorder makes the newest such hour available to its coordinator. One low-priority child folds complete gzip members without taking the journal writer lock. After the watermark and any pending start row clear an hour, the coordinator stops the live child before starting its final build. An explicit build accepts closed hours only. Neither build depends on the hours beside its own, so the next hour can keep growing.

One cache writer holds the guard. Estimates and per-write checks cover the 512 MiB cache, including old and staged files, and the free-space floor plus resume margin. Only automatic builds may evict other hours. The current prefix stays available until its replacement is complete. A `.part` publication identifies a generation, the live path, file identity, byte boundary and SHA-256. A `.ref` publication identifies the final generation. A different publication kind, a changed source, a pending repair or invalid data prevents reuse. Readers recheck a final publication if an open raced its retirement of the prefix.

The directory records whole-line block boundaries, receive times, ordinals and checkpoint recovery points. Raw ranges and groups of small gzip members reuse the journal. A gzip member that decodes to about 4 MiB or less is normally read in place. The builder saves independently compressed blocks of about 1 MiB for larger ones. It records all gaps, opening evidence, inferred interruptions, starts, final sessions, slots, coverage and last confirmation. This lets replay seek to the last eligible checkpoint, apply same-time changes in order and still account for losses discovered after the cutoff.

Readers validate both the generation and its source under the same deadline as ordinary replay. A partial lookup reconstructs checkpoint state and restores continuity at the indexed boundary. It reads every remaining captured row, even after the requested instant. A following-hour scan accepts a verified prefix only once opening evidence is complete. Where earlier state matters, replay can seed from the preceding hour and then read the current file from its beginning. No query builds an index or changes the book response format.

The 64 MiB additional working-memory budget uses bounded reads and conservative eligibility limits. The directory is capped at 2 MiB and 140,000 items, gap and opening evidence at 32 KiB, individual indexed rows at 128 KiB and each book at 16,384 combined bid and ask levels and 128 KiB of metadata, measured on the books the indexer rebuilds. Ordinary replay retains the journal's 8 MiB row rule. Old formats, the catalogue, analyzer and evidence reports get no acceleration. No component builds or refreshes an index during a read.

The offline analyzer streams rows. If it stops before reading the recording to the end, it writes reports only outside the recording folder. If it analyzed no rows, it leaves earlier reports in place unless it found damage or an unsupported version. If it finds that an hour moved or changed during the read, the reason is `recording_changed`. If a file cannot be opened or read, it is `unreadable_file`. Neither counts as damage. Completeness is the share of checkpoint rows per state. Its false-dirty estimate compares dirty depth with the next snapshot. Mirrored prints are complementary prices of equal size on different assets in one market within a second. These checks are diagnostics and do not establish venue completeness.

## HTTP and stdio

Every HTTP client here refuses a reply above 64 MiB. A known length is refused before the body is read.

Both servers require one Host header containing an IPv4 address, a bracketed IPv6 address, `localhost`, a name ending in `.localhost` or a single-label name such as `tape`, each with an optional port.

The tape exposes GET routes `/health`, `/markets`, `/resolved`, `/book?asset=1`, `/book_at?asset=1&t=200`, `/trades` and `/states`. Times are Unix milliseconds. Depth accepts `levels`. Use `from` and `to` for a receive-time interval. The dashboard forwards known routes under `/api/tape/` and serves wallet data at `/api/wallet`. The wallet address goes in the X-Wallet header. `/api/ledger` pages through the audited rows and `/api/ledger.csv` exports them. Both take the ledger `key` from the wallet response as `id` (the ledger `id` also works), with optional `action`, `q`, `market` and `line` filters; paging adds `offset`. `/api/claim` takes the `key` only, as `id`, with `claimed` and an optional `at` in Unix seconds. `/api/result.html` also takes the `key` and returns the saved result page, with a claim check when `claimed` is given. It is served as plain text so that it never runs as part of the dashboard. The key names one audit, including its prices, so a claim is always checked against the result on screen. The ledger ID in downloads is a digest of the exported fields of every saved row, their order and whether the history is complete. It names the full ledger, so filtered downloads of one ledger share it. The dashboard holds at most eight ledgers and drops the least recently used above 500,000 rows in total, always keeping the newest. A dropped ID gives HTTP 410 with reason `ledger_gone`. In the CSV, text that a spreadsheet would run as a formula starts with an apostrophe. With `--allow-collect`, `GET /api/collect` returns the current job, POST `/api/collect/start` takes `expected` (`new`, `resume`, `retry`, `refresh` or `rebuild`) and POST `/api/collect/stop` ends the job. They answer 403 without the `X-Collect-Key` header or if the Host is not this computer. A POST also needs an `Origin` equal to the page's own address and must have no body. Start answers 409 if a job is running or the saved files no longer match `expected`, so an old tab cannot begin a full refresh by accident. The job runs in one thread of the dashboard with its own limit of three requests a second. It waits for a running audit of the same wallet. Meanwhile `/api/wallet` answers 202 with `collecting` for that wallet. Both servers answer 403 when `Sec-Fetch-Site` is `cross-site` or `same-site`, except for the two pages, `/` and `/overview`. The synchronous MCP server processes one JSON-RPC message per line.

Stored recording rows have an 8 MiB limit including the newline, measured after gzip decompression. Replay rejects longer rows as `invalid_recording` and checks the caller's deadline while reading a large row and before decoding JSON.

The overview page has its own routes with the same workers, deadline and X-Wallet header as `/api/wallet`. They always read the public service and never a local snapshot. Each takes `site`: `polymarket` (the default), `hyperliquid` or `pumpfun`. The descriptions below are for Polymarket unless they name another site.

- `/api/overview` makes eight requests: the profile, the statistics, the portfolio value, the leaderboard for four periods and the profit history. `series.changes` gives the profit since the newest history point at least 1, 7 or 30 days old. A part that fails is named in `errors`, without upstream text. A missed deadline fails the whole request. HTTP 502 means that no part except perhaps the profile answered.
- `/api/overview/rows` takes `kind` (`open`, `closed`, `activity` or `trades`) and an optional `cursor`, and returns one page of up to 50 rows. Open positions are sorted by current value and closed ones by their last event, newest first. A collection keeps its own sort. Rows of another wallet are dropped and counted in `excluded`. A refused cursor gives HTTP 409 with reason `cursor_refused`.
- `/api/overview/extras` takes `part` and makes one request. `redeems`, `rewards`, `maker` and `taker` read up to 500 payments and return `count`, `total`, `complete` and `excluded`. `open` reads the 1,000 open positions with the highest value and returns `fees`, `implied` (total cost less entry cost) and `redeemable` with `count`, `worthless` and `value` in place of `total`. It does not read the combo feed. `complete` is true only if there is no further page and no row was dropped. A sum is null if any amount in it is unreadable or no row was usable. Any other part gives HTTP 400.
- For `hyperliquid`, `/api/overview` returns the account value, `periods`, a profit `series` for each of the same four periods, default-exchange positions, balances and account mode. `/api/overview/rows` takes `kind` `positions`, `orders` or `fills`. The first two accept `exchange` and name the one they cover, and `positions` also lists the others in `exchanges`, or null when the list could not be read. The page rejects a reply that names another exchange.
- For `pumpfun`, `/api/overview` returns `sol` and up to 200 `tokens`, with amounts as exact decimal text, and their full number in `tokens_total`. `/api/overview/rows` takes `kind=trades`, reads at most three transactions and returns `read`, `unread` and `failed` with the rows. A page may have no rows and still have `next`. When `fee_mint` equals `coin_mint`, `coin_amount` already counts the fee. Otherwise `quote_amount` is before it.
- Each Hyperliquid series is the combined history of its own period, counted from zero at the start of that period, with `points` and `skipped`. Its last point is that period's `pnl`. Without that figure the series is empty. A history with more than 2,000 points is refused.
- The page keeps the rows it has read for the loaded wallet, by kind and exchange, and shows them again with the time they were read. **Load**, a successful **Refresh** and a change of site forget them.
- A busy site gives HTTP 503 with reason `busy`. So does the dashboard's own request limit, with a message that says so. Extras and pictures exist for Polymarket only.
- `/api/overview/picture` takes the random token that `/api/overview` returned for a picture on the listed host. The dashboard remembers at most 64 for ten minutes. It does not follow redirects, stops at 2 MiB and takes the image type from the first bytes. Anything else gives HTTP 404, and a missed request deadline gives HTTP 503.

The local `/kalshi` page uses two GET routes. Both accept `demo=1` for synthetic replies.

- `/api/kalshi/markets` accepts an optional `event` or `series` ticker and an optional
  opaque `cursor`. One read of `/markets` requests 50 open markets, excluding combinations.
- `/api/kalshi/market` requires `ticker`. It reads `/markets/{ticker}`, then
  `/markets/{ticker}/orderbook` at depth 20, then `/markets/trades` for the same ticker
  with a limit of 50. The three replies form one view. A failure stops the sequence.

The server keeps no market data between requests. Amounts travel as decimal strings.
For prices, `"none"` means there is no quote or last trade. A missing or unreadable value
is `null`. The two routes share a budget of three immediate reads, replenished at one
read every two seconds. On receipt of HTTP 429 headers, the Kalshi client pauses both
routes without reading the body, even if the deadline has just passed. It uses the
`Retry-After` delay or HTTP date, bounded to 1 through 86,400 seconds, or 60 seconds
if missing or invalid. A shorter pause cannot shorten an existing one. Other callers
keep the default cap of 900 seconds. The page never retries on its own.

A desktop shell can subclass `Page` and set `manifest` to a plain path on the same server. Each page then gets one manifest link, and the policy gains `manifest-src 'self'`. Without it, neither changes. A server refuses to start with any other value.

`polywitness phone` serves the wallet page to one paired phone through a separate loopback adapter. It needs Tailscale on both devices and is off unless started. Access is read only. A paired, unlocked phone can open any audit saved on this computer in a window started without `--demo`. The connection and saved audits were tried on an iPhone. Android is untested.

The adapter manages pairing, unlocking and the session. `phone_files()` builds two views from the desktop wallet and audit pages. Each script runs once. Switching views clears the outgoing page and keeps the session. The phone omits collection, downloads, claims and tape replay.

`Dashboard.reply()` accepts only the routes and parameters in `PHONE_PATHS`. The computer controls demo mode. The saved wallet route reads local files only and admits one audit at a time. The phone checks a pending result every three seconds up to twenty times. Each audit or ledger reply fits within 1 MiB or returns a fixed error. The audit shows up to 500 markets ranked by absolute result. Activity is paged separately.

On the phone, at most two calls run at once. When a session ends, waiting calls are dropped and late replies are ignored. After an unlock the page reads the same wallet again.

The dashboard reports when the configured tape server fails to answer. An explicit HTTP 503 from the tape server or a full dashboard worker pool still gives `busy`.

## Wallet snapshots and interpretation

### Data API v2

The wallet client reads `https://data-api.polymarket.com/v2`. For each page it checks that `data` is a list of objects and that the boolean `pagination.has_more` agrees with `next_cursor`. Only a null cursor ends the walk. An empty nonterminal page or a cursor that repeats immediately raises `PaginationError`. A dashboard request shares its deadline across bucket waits and all ten summary calls. Outside a deadline the client retries transient HTTP and connection failures with backoff. Offline refusals are final.

| Consumer | Request and interpretation |
|---|---|
| Activity | `/activity`, descending timestamp, all types including deposits and withdrawals. |
| Trades | `/trades` with `taker_only=false`. Maker and taker fills of at least 0.01 share go to `trades.jsonl` as an independent observation. |
| Position snapshots | `/positions` with `status=OPEN` or `CLOSED`, ascending timestamp, no time bounds. OPEN includes archived rows. |
| Combo snapshots | The combo activity and position feeds use separate cursors. A repeated cursor anywhere in a snapshot walk stops the walk with `snapshot_shifted`. |
| Conversion events | A conversion's event slug identifies the event record. The audit groups related trades by question ID, including those without a slug. |
| Summary | Public profile plus user-stats, value, a current-value preview of 25 positions, four leaderboard periods and two user-pnl series. `markets_traded` counts distinct markets. `all_time_pnl` comes from user-stats. Both series retain the v2 points. A zero rank is unranked. |
| MCP page tools | Pass `next_cursor` back as `cursor` until null. Pages default to 50 rows and cap at 200. They use the same sorts, with no pinned end and no local wallet filtering. |

### History and checkpoints

A complete history is one descending read of a fixed window, from the first record to an end pinned five minutes before the walk began, followed by a second read of its newest rows at a different page size that matched. Activity after the pinned end is not in the receipt; coverage shows the end.

Walk 5 pins an independent Unix-second end for activity and trades. Every request, including cursor pages, sends `start=1` and the current upper bound. Without the start, older rows drop out after three years. Each raw timestamp must be an integer in range and cannot increase across pages or calls. The history and snapshot walks validate order before checking `proxy_wallet`. Sibling rows increase `excluded` and contribute no conditions. An invalid address gives `row_wallet_unknown`. Activity with only siblings gives `all_rows_excluded`, while an empty trades file is allowed.

The first walk appends to the history JSON Lines file. A refresh writes a separate `.pending.jsonl` draft. After each flush, `meta.json` records the cursor, limit, end, current upper bound, last raw timestamp, counters, byte length and SHA-256. Resume checks the saved prefix and truncates any uncheckpointed tail. A refused cursor discards the boundary second and requests that whole second again using an inclusive upper bound. The restart subtracts that second's sibling count before replaying it. Repeated refusals can prevent progress through a tie larger than `max_pages × page_size` rows. With `cursor_refused`, retry collection with a larger page budget.

The head check requests 1,000 rows, or 999 for a 1,000-row walk. It follows sibling-only pages and costs no history page budget. Each attempt can fetch the number of rows the walk read, including excluded sibling rows, plus one head check page width. A repeated cursor or an exhausted budget gives `history_shifted`. For each timestamp it compares identity multiplicities, ignoring profile changes and tie order. If a cursor remains, the final group may be a subset of the stored group with matching multiplicities for the observed copies. At the end of the feed the two sequences must match in full. A mismatch gives `history_shifted`. Run collection again to start that history over, particularly if records arrive more than five minutes late. A late addition after the check, a deep insertion, removal or reorder, or a fault repeated by both reads can escape detection.

### Prices and publication

The call finishing both histories rereads positions and closed positions into JSON snapshots. With calls spread over time, the ledger can end well before the marks are read. Nonzero `last_event_at` values must be non-decreasing. Missing, null and zero clocks count as `zero_clock` and have no ordering requirement. Both OPEN and CLOSED require a nonempty string `token_id`. A strictly later copy replaces the prior row at the end of the file and increments `repeated`. Other repeats and decreasing clocks give `snapshot_shifted`. During a first collection, each page rewrites the growing snapshot. Retry and refresh stage replacement pages privately. At the end, the collector chooses each section and switches the saved set and its receipt together. See [paired collection](paired-v5.md) for the selection rules. A refused position cursor or more than 1,000 pages per status leaves the folder incomplete. The latter gives `snapshot_page_limit` above one million rows at the default width.

Gamma markets are requested in batches of 25 conditions with a separate lookup for resolved markets. Saved quotes can support estimates during an interrupted refresh. Only current responses count toward completion. Positions supply prices and labels. A silently omitted position or a new row behind the cursor can be missed. Inactive markets and holdings under 0.1 share are absent. The audit falls back to market prices and flags unpriced residuals as `mark_incomplete`.

One collector at a time can write a wallet folder. The exclusive `collect.lock` records the process ID and start time. A persistent `.collect.guard` serializes stale lock replacement and is released by the OS on process exit. Offline verification takes no lock. It checks the row count, byte length and SHA-256 of each history and snapshot against the published metadata. Only a complete, verified receipt returns a generation identifier. A missing metadata file with local data is damage, as is an empty metadata object. A receipt from a walk before version 5 gives `legacy_receipt` and follows the same recovery path as damaged data. Collection stages a fresh repair in the wallet’s `recovery/draft` folder under the same exclusive lock. Before promotion it preserves the old files in a uniquely named folder under `recovery/`. An unfinished repair reports `recovery_pending` and inaccessible storage can report `recovery_failed`. Neither certifies a generation. A missing or changed history gives `stored_history_mismatch`.

The audit takes cash from activity. The trades file provides a separate observation. The cash floor adds payouts, sales, merge proceeds and conversion releases, then subtracts purchases and split costs. The marked estimate adds priced holdings. Unpriced shares are reported separately. The dashboard, command line and MCP server accept a claim. The optional claim comparison subtracts the claim from each estimate. The differences remain visible when the mark is incomplete, including when a combo, converted event or unsupported condition is excluded. On a complete snapshot with a complete mark, a marked difference greater than the larger of one cent and one millionth of gross volume adds `claim_difference` and sets `claim_differs` to true. All other supplied claims set `claim_differs` to false. `incomplete_walk_warning` tracks all reasons except `claim_difference`, including an invalid claim value. The comparison cannot establish that the two figures cover the same time period or use the same accounting method.

The audit notes where it counts each activity row as it does so, which gives the cash and row count of every line and market. Conversion releases have no single market and stay under their event. `cash_by_market.agrees` checks each line, the markets and the row counts against the audited totals within the audit tolerance.

`claim_check` answers `cannot_tell` unless the audit is complete, every open share has a price, and no recorded activity falls between the claim time and the pinned end. A claim within tolerance of the marked net is `consistent`. If shares were still open, a note says that their prices date from the collection. Share prices at the claim time are not saved, so other claims are tested against the range that prices from 0 to 1 USDC allow. Shares keep their settled value if their market closed by the claim time with every outcome at 0 or 1. In saved markets that time agrees with the recorded resolution time to within seconds. Combos never do, because their feed gives no payout time. Converted holdings come from the venue's balances, so a balance that is not empty must carry a time no later than the claim. In ordinary markets and combos, shares that left without a recorded source also give `cannot_tell`. Converted events rely on their conservation checks instead, which do not test the order of trades. For ordinary markets the venue's own balance must match the recorded activity to 0.0001 share, unless it changed after the snapshot. A holding that the venue does not list counts as none if it is at least 0.1 share, the feed's lower limit. Worthless shares may be missing, and extra ones are ignored while their number is within the audit tolerance, since a share costs at most one USDC. A claim outside the range is `different`. A claim inside it cannot be settled.

The offline verifier separately checks the observed times on activity, combo activity, market positions and combo positions against the pinned activity end and an optional claim time. Both cutoffs include the named UTC second. A later event or unreadable clock blocks the experimental venue estimate. Different cutoffs without a later event permit a position estimate with a warning. An undated claim or differing cutoffs suppress the direct estimate-to-claim difference. Marks have no verified common timestamp. No rows are rewound or dropped to approximate a historical snapshot.

The estimate sums reported market position PnL, subtracts estimated inactive outcome basis for settled converted events and adds reported resolved combo payouts less entry costs. Its `basis` field describes the reported position rows and inferred settlement allocation and states that the estimate cannot confirm a claim. Overlapping position feeds must agree on identity, event time, holdings, value, total PnL and open versus settled grouping. Any OPEN member keeps its entire converted event open. The venue estimate cannot validate its own inputs. It never replaces a ledger total or affects the audit verdict.

Ordinary holdings must match the activity ledger to within 0.0001 shares, the observed reporting precision. A unique row may lack a current value, but a duplicate requires two agreeing values. Converted positions must match the reconciled Yes and No keys. Explicit zero average prices are unpriced. Missing prices on eligible single-input outputs leave the weights unknown and prevent an estimate. Each resolved combo needs both `realized_payout_usdc` and `entry_cost_usdc` for its matching position. Gross cost cannot substitute for the latter.

For an already reconciled event with M slots and A active questions, a conversion of x sets releasing positive cash contributes x times (M − A) / M of hypothetical missing basis. A zero-release conversion instead carries proportional average cost from a uniquely identifiable No position. The estimate shares that cost across inactive slots and visible minted Yes outputs with a positive reported average price. Ambiguous input ownership, missing terms and conflicting trade order prevent this estimate. This model assumes historical membership matches the snapshot. The allocation rule was developed using very few wallets, and its general accuracy is unconfirmed. It can be wrong even when all conservation checks pass.

Ordinary lots track shares in decimal units and compute average cost in chronological order. At least one microshare is required for a residual warning or blank redemption allocation. A separate reconciliation checks ordinary cash and marks against these lots before adding converted events. The tolerance uses the volume of those same lots.

Converted events use the activity cash, recorded releases and the latest open or closed position per question and outcome. The checks in the README cover event identity, aggregate share conservation and cash release. They cannot prove that the venue uses the same cost basis. A failed event is excluded. If the scope of a conversion is unknown, the wallet totals are unusable. A missing event record appears by slug in the warnings. Accounted conversions disable the wallet-wide realized and unrealized split.

Combo activity and positions require verified snapshots. A dedicated combo condition applies to the whole condition. On a condition shared with ordinary trades, a verified feed identifies combo tokens individually. Ordinary quotes remain available, and combo holdings cannot reprice ordinary or converted positions. The audit groups redemptions by token and transaction. It excludes a blank token that could duplicate a feed payout. The cent and share limits include their boundary values.

Explicit fees, rebates, rewards, deposits, withdrawals, yield, referral rewards and incoming tips appear outside all nets and gross volume. A non-incoming tip, `MIGRATION`, `DIRECTIONAL_SPLIT`, `DIRECTIONAL_MERGE`, `THRESHOLD_COMPOSE`, `THRESHOLD_DECOMPOSE` or an unknown type gives `unsupported_activity_type`. The audit excludes the entire condition and reports its types, row count and cash. Missing cash is unknown. The fee report identifies trades from excluded conditions within its uncomputable count. Without a condition it excludes just the unsupported row. Conversions retain the separate `unsupported_conversion` diagnostic.

For fee-era trades the scheduled fee is rate times price times one minus price times shares. The visibility floor is 0.0001 USDC. BUY implied fee is cash less price times shares. SELL reverses the subtraction. A visible implied fee of at least 0.00001 USDC is classified as taker. Missing rates or unusable values stay unclassified. These estimates depend on the public fields and are provisional.

Gamma's `feeSchedule.rate` is a snapshot. For fills from November 20, 2026 at 23:59 UTC the audit uses the market coefficient with the linear taker-only curve. For earlier fee-era fills with positive schedules it estimates historical coefficients by `feeType`. Politics including elections, Finance Prices and Tech use 0.04, Culture and Economics use 0.05 and Crypto v2 uses 0.07. Sports v2 and v3 move from 0.03 to 0.05 on July 10 at 00:00 UTC. The audit does not assume every Sports v2 fill moved on that date, so both coefficients are considered until the November change. Unrecognized historical families with positive rates are excluded. Zero and disabled schedules cannot establish a maker fill. See the [venue timeline](https://docs.polymarket.com/changelog/predictions) and the [fee formula](https://docs.polymarket.com/trading/fees).

The receipt counts rate sources before checking charges. Gamma charges of at least one quantum must match a candidate within one quantum. Material negative fees, unexplained charges and ambiguous visibility count as schedule conflicts within unclassifiable fills. This cannot establish every historical exemption or recover the exact schedule for an individual fill. Standalone flat `fee_rate` or `feeRate` inputs and the optional default for missing terms remain fixed visibility assumptions. The audit never subtracts these estimates from recorded cash.
