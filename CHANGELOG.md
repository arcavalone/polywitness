# Changelog

## 0.11.0

### Could you have matched that trade?

- In the optional Insights preview, compare the original order size and twice
  that size at short delays or after 1, 5 and 30 seconds. See whether the
  entire order could have matched the reference price after assumed fees.
- Compare two sizes on one pasted snapshot at its own timestamp. Its source
  is unverified and it supplies no independent reference price.
- The research MCP accepts `horizon="seconds"` on `compare_execution`. Omit it
  to keep the earlier delay grid. A gap in the sample and an arrival past the
  end of the sample now report separate reasons for an unknown result.
- Offline receipt checks retain fractional clock differences and reject
  precision beyond microseconds instead of silently treating clocks as equal.

These comparisons model visible liquidity. They cannot verify queue position,
actual fills or profitability. The preview still requires a source checkout.
This comparison does not change the standard dashboard, the recorder or the paired phone interface.

### Kalshi markets, read only

The local dashboard can show public Kalshi markets, bids and anonymous trades on request.
The list shows up to 50 markets per page. There is no login, trading or saving.
The page is unavailable on the phone and in MCP. The Insights desktop program serves
the standard page beside Insights. It is not part of the Insights feature.
Polywitness is not affiliated with Kalshi.

## 0.10.0

### Saved wallets are safer

- Fixed: stopping a **Retry** or a **Refresh** could leave fewer saved positions than before until a later run finished. A run that stops early now keeps the positions already saved.
- When a run ends, each part of a wallet that was read in full replaces the saved one. A part that failed keeps its earlier complete copy, which the page mentions and the audit leaves out.
- An interrupted save is put back on the next run. Files that cannot be used move to the wallet's `recovery` folder. None are deleted.
- On Windows, a file held open by another program is noticed before a repair downloads anything.

### More from your phone, if you allow it

- `polywitness phone --recording DIR` shares one closed, indexed recording with the paired phone.
- `polywitness phone --allow-collect ADDRESS` lets the phone start and stop one collection of that Polymarket wallet. Locking the phone leaves it running.
- Without these options the phone can only read. They are not yet tested on a real phone.

### Insights, an optional preview

- Compare saved wallets, see which part of a change is unexplained and set local alerts for gains, losses or drawdowns.
- Browse Polymarket traders and markets on request, and connect a trader's fills to a market.
- Replay a trade or a portfolio against sample prices, a pasted snapshot or your own recording, with several sizes and delays.
- An optional local workspace adds notes, wallet checks on the desktop and reviewed transfers between devices. Its files are not encrypted.
- A separate local MCP server gives an AI assistant the same read-only research tools.
- The preview is built from a source checkout. The Windows download and the dashboard installed by pip do not include it. The iPhone and Android client is experimental and is not in any app store.

## 0.9.0

### See it on your phone

- Run `polywitness phone` to open a read-only wallet page on your private Tailscale network. Access is off by default. Choose a window of 15 minutes, 1 hour or 8 hours.
- Pair with a code from the computer, confirm the characters shown on the phone and finish with your phone's unlock. Use your face, fingerprint or PIN for later visits.
- Locking clears the figures. The page also clears them after 30 seconds out of sight or within about 45 seconds of losing contact with the computer.
- Once the public Polymarket overview loads, choose **Saved audit** to see totals, markets and activity saved on the computer.
- Install the optional dependency from the checkout with `pip install ".[connect]"`. Read the README before setup. Tailscale HTTPS certificates put the computer's full Tailscale name in public certificate logs.

### Easier to start

- The unsigned Windows ZIP opens the wallet overview without a separate Python installation. Use `Demo.cmd` to try it offline.
- Run the desktop launcher from a source checkout on Windows, Linux or macOS.
- A separate web app for phones starts with sample data and can look up public wallets directly. To install it on a phone, provide your own HTTPS host.

## 0.8.0

### Wallets on Hyperliquid and Pump.fun

- A **Site** menu on the wallet overview switches between Polymarket, Hyperliquid and Pump.fun. Each site has its own address check, and nothing is requested until you choose **Load**. The recorder and the audit still work with Polymarket only.
- Hyperliquid shows the account value, profit after fees and funding with a chart, results by period, balances, account mode, positions, orders and the newest 2,000 fills. Positions and orders cover one exchange at a time, and the page names it.
- Pump.fun shows the SOL balance, the coins held and, when you ask for them, trades on the bonding curve and PumpSwap. It shows no profit, because the free public data does not support a reliable figure.
- Requests stay within limits for each service. A request body can go only to three listed read addresses.

### A new wallet overview

- The page has a new design, dark by default with a light switch, and a bar at the bottom on a phone. The profit chart follows real time and can show a line, steps or bars.
- Four cards show fees, rebates, redeems and rewards. They include maker and taker rebates, entry fees on open positions and positions ready to redeem. A card says when it counted only part of a list.
- **Refresh** reads the totals and the cards again. **Remember this wallet** is off by default and keeps the last site and address in your browser.

## 0.7.0

### Wallet overview

- A new page at `/overview` shows what Polymarket reports for a wallet: profile, portfolio value, all-time profit or loss with a chart, results for the last day, week and month, ranks, fees, redeems and rewards. Tables list open positions, closed positions, activity and trades, 50 rows at a time. Links at the top of both pages switch between the overview and the audit.
- Profit counts realized results and open positions together, after fees and before rebates and rewards, and lists both parts. The day, week and month results come from the profit history, because the leaderboard's own figures can be far off for a wallet that splits shares. A value that Polymarket does not report shows as "Not available", and a part that did not load says so in its own card.
- **Audit this wallet** opens the audit page with the same address.
- The page loads nothing from other websites. The dashboard fetches a profile picture itself, from one listed picture host, up to 2 MiB, and only if the file is a PNG, JPEG, WebP or GIF.
- `polywitness dash --demo` fills the page with synthetic figures and makes no requests.

## 0.6.0

### Longer recordings

- The dashboard and MCP tools follow a recording that is still growing. The end of the range, the latest book, new markets and trades appear without a restart. A time you chose stays where it is. Only new rows are read. If an older hour changes, everything is read again in the background while the page keeps showing the rows it has.
- The range of a recording runs from its earliest to its latest receive time. Before, it used the first and last rows, which could be wrong after a clock change or in a merged recording.
- `polywitness tape index build` can finish an hour while the next one is being recorded. Before, it skipped the hour with "source changed during build".
- One HTTP reply can hold at most 64 MiB. A larger one is refused instead of filling memory.

## 0.5.0

### Collect from the dashboard

- Start, stop and resume a wallet collection from the page. It is off unless you start the dashboard with `polywitness dash --allow-collect`, and it works only through the private link printed in the terminal. One collection runs at a time.
- A stop takes effect before the next request to the venue. Every page read so far is saved. If the venue's data has not changed, stopping and resuming gives the same files and totals as one uninterrupted run.
- The page shows the rows and requests of the run, says why a run ended, and offers a resume only when it can continue the history.
- Collection from the page needs 1 GB of free disk space.
- While a wallet is being collected from the dashboard, that dashboard does not audit it. On Windows, an open file could otherwise stop the collection.

### Fixed

- On Windows, another program could listen on the port that the dashboard or tape server was using.
- On Windows, a program reading `collect.lock` as a collection ended could turn a finished collection into an error.

## 0.4.0

### Explain a wallet result

- The dashboard shows which purchases, sales, payouts and other cash make up a total, and the saved rows behind each line.
- A new table splits the result by market, with recorded cash apart from the value of open shares. Conversion cash that belongs to a whole event has its own line. The same figures are in `audit.json` under `cash_by_market`.
- Enter a claimed profit or loss and its time. The answer is consistent, different or cannot tell. A missing price, an incomplete history or activity after the claim always gives cannot tell. A match uses the prices saved when the wallet was collected, and says so. `wallet verify` and the MCP `audit_wallet` tool return the same answer as `claim_check`.
- Save the result as one HTML page from the dashboard or with `polywitness wallet report`. It includes the data time, coverage and warnings. It also shows the wallet address.
- The MCP tool `get_saved_ledger` reads the audited rows of a local snapshot, by market or by line of the total.
- `polywitness wallet ledger` accepts `--market`.

### Tests

- Two replay tests could fail on Windows when two writes fell in one tick of the file clock. Replay itself was not affected.

## 0.3.0

### Wallet ledger

- The dashboard ledger now reaches every saved activity row, 200 at a time. It adds a market column, a filter by action and a search by market, outcome, transaction, condition or token. Before, only the newest 200 rows could be seen.
- Download the matching rows as CSV from the dashboard, or with `polywitness wallet ledger`. Each row carries the ID of the full saved ledger, which changes if any value changes, and says whether the history is complete.

### Dashboard

- A new logo, header and browser tab icon. The README and the dashboard footer state that the project is independent of Polymarket.
- The replay slider shows its time in UTC for a recording. The position label is no longer announced on top of the slider's own value, and a status message that has not changed is not written again.

### Fixes

- The dashboard and tape server refuse data requests that a browser marks as coming from another website or local port. Such a page could not read replies, but could keep the server busy.
- `--tape-url` accepts the IPv6 loopback address and refuses a URL that carries only a password.
- MCP tools return an error for an argument they do not know. They used to ignore it.
- An audit refuses a wallet folder whose rows belong to another wallet.
- `tape analyze` no longer fails with an unexplained error if the recording folder is moved while it runs.

## 0.2.0

### Dashboard

- A new layout places the market tape, wallet results, fills and activity ledger side by side on a desktop. On a phone or narrow window, Wallet, Tape and Activity are separate tabs.
- Light and Dark buttons override the system theme until the page is reloaded.
- A slider moves through a recording. It appears when the times of the first and last rows are known, and typing an exact millisecond still works. Each arrow key press moves it by one hundredth of the range. Recording health now reports `first_ms` beside `last_ms`.
- A chart above the order book compares cumulative shares on each side, with the best bid, best ask and spread. It shows up to 12 levels a side and stays hidden when the book is unavailable or one-sided.
- The activity ledger can show only buys or only sells. The filter covers the loaded rows and leaves the totals unchanged.

### Tests

- The test suite failed when the system's temporary folder was a Windows short name. One test check also depended on a decompression detail that changed in Python 3.14.8. The package itself was not affected.

## 0.1.0 (first public release)

Polywitness records public Polymarket order books for live lookup and replay. It collects public wallet activity and reconciles saved snapshots offline. The command line, local dashboard and stdio MCP server let you query the data and inspect the results.

### Replay index

- Automatic indexing covers complete batches in the current hour and builds the final index after writes for that hour have drained. A separate low-priority process handles one hour at a time. Set `replay_index_mode` to `manual` for explicit builds or `off` for ordinary replay. Recorder health reports the latest build and counts of built, skipped and evicted hours.
- The recorder and readers share a default cache per recording under the product home. A configured cache takes precedence. Automatic builds evict the oldest identifiable index files to stay within 512 MiB and skip the build if the free-space reserve would be crossed. Explicit builds decline at either limit.
- `polywitness tape index mode` reports the configured mode and cache. Build and verify accept `--recording` and an optional `--cache` override. Build and remove accept repeated UTC `--hour` selections. Build skips report a plain reason, including for damaged JSON, and exit with status 2 after processing the other eligible hours.
- Fresh readers can use a growing hour’s loss evidence. Requests before its first checkpoint continue the preceding book across live and final publication.
- On restart, recording starts at once and replay reuses the current hour's published prefix.
- A recorder at its default limit of 96 outcomes stayed indexed for the whole hour in the load tests. An index records which bytes it was built from, and a build waits for a busy cache instead of skipping the hour.
- A malformed tail reports its recording error without a second scan. Rollover reports a failed live builder even when the final build succeeds. Builders refuse a cache with another recording’s publications.
- Lookups verify the recording bytes and fall back within the original two-second default deadline. The journal format and replay answers are unchanged.

### Problems found in review and fixed before release

- The source distribution now includes the full offline test suite and the files it checks.

#### Dashboard

- Wallet and tape messages now appear next to their controls. Tape failures clear old depth, and choosing a different outcome loads its book. Loading, empty and unavailable states explain what happened in plain language.
- Wallet audits highlight marked net and flag incomplete estimates. The cash-flow chart shows values from the full saved activity, and the UTC ledger reports when it is limited to the newest 200 rows. Wallet warnings identify the affected data.
- Receive times display in UTC, with a range when both bounds are known. The dashboard follows the system theme, labels its controls and reflows market names and large amounts on narrow screens.

#### Collecting wallet history

- Rows added or replaced while the venue was paging could leave a hole in the saved history while the receipt still looked complete. Earlier refreshes could also miss changes between the newest and oldest pages.
- A busy second could make a valid history look shifted when the venue reordered its rows. If a fill was replaced or dropped across a page boundary, matching the last row alone could miss it.
- An empty follow-up page could make an unfinished activity, trade or position walk appear complete.
- A cursor repeated across requests could keep collection looping. The confirming read could also stop before finding the wallet's rows when the venue capped the page size or returned many rows for linked wallets.
- When a saved cursor expired, restarting at the last second could skip the boundary or count excluded wallet rows twice. A changed draft could also be accepted during that restart.
- A first collection that failed its history check could leave the rejected rows in the saved history and totals. Stopping a collection could lose progress, including after a replacement had been checked. If a replacement changed before promotion, it could displace the last usable history.
- An older receipt could look current after the collection rules changed. A malformed walk number could also pass the format check.
- Two collectors could write to the same wallet folder at once and interfere with each other's progress.
- An edit or a concurrent refresh could leave a receipt certifying different bytes from the ones used to calculate the totals. The dashboard could display rows from a different generation than the one it had verified.
- Missing or unreadable files could look like an empty wallet or an ordinary older receipt. Partial totals could omit the coverage warning or appear to have a complete generation identifier.
- A damaged wallet folder could make a new collection fail with an unhandled error or stay incomplete. A completed repair could still look unfinished if draft cleanup failed.
- A missing market reply could make a cached price look current. Restarting a history could also discard a usable saved estimate before the new walk was ready.
- After a history restarted or market collection recovered, position quotes could still belong to the prior refresh. A small history page budget could also leave quote collection unfinished after both histories completed.
- Open or closed positions could repeat across pages and distort the holdings, especially when one copy lacked an asset identifier. A position that moved during collection could leave the older price in the snapshot.
- If open positions hit their collection ceiling and the closed position request then failed, the open snapshot could lose its ceiling warning.

#### Tape replay and recording

- The recorder preserves and trims an incomplete live gzip tail, including a torn member followed by zero-filled bytes, under a single-recorder folder lock. Saved suffixes and an interrupted repair's gap survive a restart. A `write_error` gap marks analysis incomplete.
- Replay and index source checks include pending repair evidence. Final publication waits for the writer to drain the hour, including when startup repaired that hour.
- An unreadable or unwritable start hour no longer prevents the recorder from writing later writable hours. It retains restart and loss evidence without appending to the damaged hour.
- The recorder batches rows for up to half a second before writing. Recording lookups cannot see those rows until they reach disk, and an abrupt stop can lose the last half second of batched rows plus rows still queued.
- Gap scans and append checks can now skip decoding the ordinary price rows the recorder writes, while still validating the journal and its archive digest.
- Cold lookups now validate common price changes directly from journal bytes and avoid rebuilding depth that a checkpoint replaces.
- Live-sized price rows can use the same bounded lookup path; longer or unusually busy recordings can still exceed the request deadline.
- Metadata at the start of an hour could hide a restart gap when it carried no session.
- An early stop during analysis could overwrite reports inside a recording folder, including when an older row followed a valid row in a later hour. A partial read now writes reports only outside the recording.
- An analysis that got through no rows could replace an earlier report with an empty one. It now writes a report only if it found damage or an unsupported version.
- Analysis could call a healthy recording damaged if the read failed because an hour was archived, appended to or in use. It now reports the change or the unreadable file instead.
- Analysis could stop and report damage at a trade with a missing or unreadable price, or a list or object as its transaction hash. It now continues past these feed errors and includes the trade in its statistics once it has a checkpoint for the outcome.
- After encountering damaged data, analysis no longer probes later hours outside its CPU budget. It reports the damage rather than attempting to identify versions beyond it.
- The recorder now logs the exception behind a `write_error` gap.

- Tape recordings now use journal version 2. Polywitness refuses older recordings and leaves them unchanged. Record into a new folder or move the old files aside.
- After an abrupt stop, replay could show the old order book during the outage and the analyzer could miss the gap.
- A tape query could return an apparently current book while a frame was still waiting to be applied. A later frame stamped in the same millisecond could also change a timestamp that a history query had already served.
- A suspect quote could still look healthy after its grace period if the timer ran late. An agreement arriving after that period could clear the suspect state without the required recovery.
- When a timer promoted a book to dirty, the journal could lose that transition, so the state history read from a recording left out a change the live server had recorded.
- A burst of feed frames could fill the recorder without recording the gap when frames first began to drop. Playback could then show depth through a period the recorder had missed.
- A market resolution could be lost when the queue was full. An unreadable overloaded frame could also make markets on other connections look uncertain.
- Markets removed from the live watch could still be counted as active, and the recorder could continue writing checkpoints for them.
- A long watchlist could use up its request allowance before later markets were reached. Competing rate-limit replies could also shorten an existing backoff and cause an early retry.
- A default history window could report that it had aged out as the clock advanced during a single request. Applied trades could also be left out of the default trade results.
- Replay could accept a checkpoint even when its saved state disagreed with the book it contained.
- An unrelated prior hour could block a book lookup even when the requested hour contained a usable checkpoint. A retry that found a newer checkpoint could also reject a result merely because the old hour was no longer needed.
- A disconnect written in the next hour could leave an earlier book looking healthy. A cached answer could also survive after a late outage was recorded.
- A large following hour could make successive lookups repeat the same gap scan and run out of time.
- An edited index or a rewritten recording with familiar file metadata could keep giving the old answer or hide a recorded gap. Replay now checks the archived bytes before trusting gap information.
- When files changed between reads, replay could forget a gap it had already seen or report an ordinary time boundary for a conflicting recording. It could also reject a safe append as if earlier gap rows had changed.
- A replay could report a broken recording when the recorder had only moved an hour into the archive. Moving several dependent hours or appending to the live hour during a lookup could also make it fail.
- A sharing violation, blocked read or filesystem timeout could look like a broken recording or an expired request. A cached answer could also be discarded, forcing another scan, when the request deadline expired while it was being checked.
- Reading the last bytes of a live write could make a lookup report a broken recording even though the next read could recover. A failure while applying an already decoded event could also be retried as if the file were still being written.
- A fast gap search could skip over a malformed recording row and make the result look valid, and a malformed trade row could make a filtered trade query fail. The same bad row could pass one lookup and fail another depending on which ran first.
- An oversized recording row could consume memory or start decoding after the request deadline had already passed.
- Several lookups could each retry the same corrupt archive. The analyzer or dashboard could also give an unclear result for a recording that replay had already found invalid.
- Simultaneous catalogue requests could scan the same recording twice and duplicate the trade list. A cold lookup that ran out of time could leave later requests repeating the scan. A slow or failing scan start could also hold other requests past their deadline.
- A long recording could load an unbounded trade or state history into memory. Recording queries now limit those results, and the recording's health reply says when anything was dropped.

#### Wallet numbers

- Dashboard and MCP wallet summaries and audits now use the CLI’s JSON precision, so adding small payments no longer displays stray decimal digits.

- A malformed timestamp, payout or mark could stop a wallet report from rendering. Very large amounts or arithmetic overflow could also leave nonfinite values in the totals.
- Rounding fractional fills could hide a shortfall of one millionth of a share or leave a stray balance after all shares were sold. Rounding also affected which legs were available to redeem and whether balances at the edge of a conversion or combo tolerance passed.
- A redemption that paid nothing could be skipped without a visible accounting entry. The shares could remain in the ledger instead of closing with a loss.
- A payout with no outcome could be assigned to the wrong leg when several legs fit or when its cash disagreed with the available price. A partial match could also leave some payout cash or shares unexplained.
- Deposits, withdrawals, yield, referral rewards and incoming tips had no totals of their own and were listed only as invalid or unsupported rows. The report now shows them separately from trading totals.
- An unknown activity type or outgoing tip could leave other trades for the same condition in the totals. The excluded-cash warning could also make a missing amount look like zero.
- Excluding a condition from the share ledger could also hide unrelated cash entries recorded against that condition, including deposits, rewards and fees.
- A wallet total could look usable after an unsupported conversion was left out. A conversion with no condition could be grouped under a blank identifier, and a missing event record could be hard to identify in the receipt.
- Converted activity could be left out of the reconstructed total even when the event, share movements and cash release could be checked against the saved rows. Supported conversions now enter the cash and marked totals after those checks.
- Ordinary positions could be excluded or priced from combo data when both shared a market. A combo token without a flag could also be treated as an ordinary trade.
- A combo payout that lacked a condition, token or transaction could be booked against an ordinary holding or counted twice. Similar payouts in the activity and combo feeds could also be mistaken for separate redemptions.
- With a missing or unreadable combo feed, the receipt reported the incomplete feed but did not say that combo accounting had been skipped. Other combo records could be accepted despite conflicting links.
- The unpriced share total could carry rounding error. Excluded holdings could also leave the marked estimate looking complete enough to compare with a claim.
- A large converted event could make the reconciliation threshold too generous for unrelated ordinary holdings. Taking their balance out of the combined wallet total could also lose a small cash difference.
- The report could show a total without explaining which converted events passed their checks, which combos were excluded, or why a realized and unrealized split was unavailable.
- A supplied claim could appear comparable even when its time window had not been checked. Receipts now show the observed cutoffs and describe the basis and limits of the separate experimental estimate.
- The experimental estimate could include an outcome outside a converted event or accept an ordinary holding that disagreed with the ledger. A unique position row could also be rejected solely because its current value was absent.
- The experimental estimate could use an invalid average price as a settlement weight. It now reports when the prices required for that allocation are unavailable or unusable.
- A claim difference alone could make a complete walk look incomplete. The receipt now flags the difference separately and keeps the difference in its reasons.

#### Fee report

- The receipt could show explicit fee records without showing the estimate of fees embedded in recorded fills. The estimate now has its own line outside the trading totals.
- Rejected trades and invalid prices could be counted in the implied fee estimate. The report could also group trades excluded with an entire condition together with trades that simply lacked usable prices.
- The fee report could use the same rate for fills from different periods, changing the reported maker and taker counts. It now uses known historical rates and leaves fills with conflicting charges unclassified.
- Verification of large saved wallets repeatedly parsed the same market fee schedules and calculated an implied fee twice for the same fill. It now reuses that work while preserving the receipt values and processing order.

#### Dashboard and command line

- The dashboard now labels the venue’s position PnL and explains that it excludes rewards, rebates and yield.
- Wallet tools and dashboard responses refuse nonfinite figures instead of returning them as successful null values. CLI receipts keep their existing formatting.
- The dashboard distinguishes a tape server that did not answer from one that reported it was busy.
- A deadline after an HTTP reply could still say that the tape server had not answered. The dashboard now records the reply before decoding it.

- The tape server had no time limit on answering a query. It now replies with a deadline error.
- Slow name resolution, connection setup, or trickling response bytes could leave a dashboard lookup running past the time allowed for the request. Setup, waits and reads now share that time limit, and a dashboard request no longer retries a failed venue call.
- A failed socket setup for the first address could stop an otherwise reachable lookup. Trying other addresses now stays within the same request deadline.
- After a dashboard request timed out, its upstream work could keep a request slot occupied and make unrelated views report busy. Repeated slow work could also tie up more background threads.
- A wallet calculation that took longer than a dashboard request could leave the user with a timeout. The dashboard now polls for the completed calculation.
- If a local wallet folder appeared while the public summary was loading, the dashboard could return the public summary even though a saved receipt had become available.
- With the venue's newest-first pages, the dashboard could display older wallet activity in place of the latest trades and other events.
- An absent value could appear as zero or an invalid number, and a nested PnL response could fail to display the reported position figure. An incomplete mark could also be labelled as if unpriced shares were always the reason.
- An older wallet or book lookup could replace the current view after a search or demo switch. A late error could also put a newer, successful book back into an unavailable state.
- A failed manual book lookup now clears the previous depth and receive time and marks the book unavailable.
- The same invalid book depth could be accepted on one route and refused on another. Live queries, playback and the MCP interface now use the same bounds.
- Setting the container flag alone could allow the dashboard or tape API to listen beyond the local machine. Non-loopback binding now also requires a Linux container marker.
- An invalid request identifier could be accepted, and a failed tool or unencodable reply could lose the valid identifier the caller needed to match the error to its request.
- An oversized line could consume excessive memory or keep the MCP server reading indefinitely. Oversized input now has both a line limit and a limit on how much more the server drains.
- An otherwise valid UTC timestamp could prevent the Markdown report from rendering on Windows.
- A source installation could fail because the metadata included both a licence expression and an incompatible licence classifier.

#### Venue API changes

- Wallet queries relied on older endpoints and offset pages that stopped matching the venue's API. The client now uses cursor pages and the newer summary and position responses.
- The venue can return rows from linked wallets. The public positions preview could add them to the requested wallet's totals. Collection keeps only the requested wallet's rows.
- A response larger than the requested page could let collection proceed. The open position preview in a summary could also accept an oversized page or a malformed pagination envelope.
- A malformed preview amount or profile response could break a wallet summary. An unavailable leaderboard rank could also be shown as zero.
- Conflicting market records could supply the wrong quote. A malformed market reply could also stop collection with an unhandled error.
- A combo token or an identifier used only for conversion could trigger a market lookup that the venue could never fill, making coverage look incomplete.
- The ordinary wallet pages lacked the separate combo records and event data needed to check those positions. The collector now saves those records and checks their scope and ordering.
