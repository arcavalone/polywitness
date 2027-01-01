# Polywitness Insights preview

## Could the same order have filled?

In **Replay → One trade**, choose **Sample** at 1.0 s. Enter 10 shares, buy,
no price limit and 100 basis points for the assumed fee. Select **1, 5, 30 s**
and **Compare sizes and delays**. With the delay field at zero, only the start
has usable depth. The sample fills 10 shares at an average of $0.506.
The fee is $0.0506, so the cost exceeds the $0.50 reference by $0.1106.
The three later observations are unknown. Switching to **0.5, 1, 1.5 s**
shows why a 20-share request could fill only 12 shares at half a second.

For one point on a phone, choose **Paste book**, **Use a sample snapshot**
and **Compare two sizes**. For real data copy one snapshot from the desktop
simulation. The source is unverified. A single observation cannot establish
earlier liquidity or the result at another delay.

To repeat the comparison from an AI session, see the
[research MCP walkthrough](../research_mcp/README.md#offline-walkthrough).

These are local development builds. The released desktop app, pip dashboard
and paired phone page keep their own interfaces. Nothing here places an order,
signs a transaction or connects a trading account.

## Try the preview

- **Home** shows why the last reading moved. Choose **Review the change**
  for the two cutoffs, the arithmetic at each end and any remainder.
  Matching changes can still hide an error at both ends. Repeated or
  backwards source timestamps cannot define an activity interval.
- **Discover** compares traders within the loaded sample. On **Markets**,
  save a question or filter by **Watchlist activity**. **Market details**
  opens the latest matching trades and links back to their wallets. A match
  requires a condition ID, the same sample or public context, and a trade
  time no later than either observation. A scheduled end can precede settlement.
  Choose **Show signal filters** to see how often moves, changes of direction,
  high volume, wide spreads and scheduled ends coincide. Pick a row to see
  the test and the markets it matches. **First outcome price** compares the
  observation with your own limit in cents.
- **Analyze** opens a wallet report or a two-wallet comparison. Use the
  coverage and sample dates alongside concentration and drawdown.
- **Replay** includes [history and portfolio replay](../HISTORY.md). On
  Home, choose **Replay five sample orders** and **Run portfolio**. The
  sample has two full, two partial and one unknown fill. Compare three
  order sizes and step through the ledger to see what changed.
- **Library** holds saved wallets, groups, notes, alerts, the walkthrough
  and the optional research workspace.

On the web, press Tab to reach the selected section. Use Left and Right to
switch sections, Home for the first and End for the last. Press Tab again
to reach the current panel. The same keys work with the sections at the
bottom of a narrow screen.

### Reading the market signals

Each count starts from your filters on this page, including any watchlist
and calendar selection. A missing value is excluded from the denominator.
The app only checks the page you load. It never starts a subscription.

The hourly and daily tests use the first outcome's reported price changes.
The preceding 23 hours are an estimate from the difference between them.
The volume comparison needs at least seven days since the reported start
and a positive weekly total covering at least the last day's volume. The
seven-day daily mean includes the last 24 hours. A quoted spread gives no
guarantee of available size. The scheduled end uses the time this device
received the page. The venue can update these fields at different times.

**Multiple signals** needs two of four kinds of evidence. A price move, a
volume increase, a wide spread and an approaching scheduled end each count
once. The hourly and daily price tests together still count once. Your
price level is a separate filter. All thresholds are descriptive and have
no measured predictive value.

## Research workspace

Use `python apps/desktop.py --insights --demo --workspace` at the repository
root for the offline demo. It runs on loopback and uses a sample database.
In **Library → Research workspace → Desktop watch**, choose Cedar, an
above threshold of 180 and **Start sample watch**. **Advance sample readings**
crosses the threshold. The inbox keeps up to 100 notices.

In public mode `--workspace` enables manual sync. Desktop watch also needs
`--allow-watch` and an explicit start in the app. It checks one threshold
on all-time position PnL per wallet for up to eight saved Polymarket
addresses, every 5, 15 or 30 minutes. It sends individual public requests
to Polymarket while this process runs, even with the browser closed. A
missing reading or gap breaks continuity. A rate limit or refusal pauses
all checks. Use **Pause desktop watch** or stop the process. On restart,
rules and notices persist but checks need a new start. No device push,
startup entry, account or hosting is required.

Use **Sync** to compare notes, wallet references and starred markets with
the local desktop copy. Review before saving. Concurrent changes require a
fresh comparison. Merging preserves different edits and can bring removed
items back. Replace intentionally to apply deletions. One previous version
can be restored until erased. **Transfer** exchanges text between devices
you control. Review each incoming ID, label and reading. Transfers carry
no live settings, rules, credentials or automatic lookups.

Both copies are unencrypted. Browser or phone storage and the local
Polywitness home (`research/sample` or `research/public`) are separate.
Clearing an app library leaves the workspace, inbox and exported text
alone. Pause and clear checks separately. A workspace erase discards both
of its saved document versions. Keep copies only on trusted devices.

## Single orders, notes and foreground checks

Open **Trade replay** and choose **Compare sizes and delays** for independent
orders at the entered quantity and twice that amount. Compare the start with
delays of 0.5, 1 and 1.5 seconds or 1, 5 and 30 seconds, plus any extra delay
entered. For a pasted book, **Compare two sizes** uses only the supplied
timestamp. Its source is unverified. The pasted book supplies no reference
price of its own. If you started from a wallet trade, its reported price
still applies when the side matches.
The sample compares to the starting best quote.

Open **Research notebook** from a wallet. Notes retain a wallet reading,
its timestamp and the note date. Up to 100 notes stay on this device,
including notes for wallets removed from the watchlist. Use Clear local data
to remove them all. The app does not encrypt notes.

Use **Wallet monitor** on Home to select one saved Polymarket wallet.
Choose an interval and start checks. Only active foreground sessions check.
The selection, interval and successful check time persist. Returning from
the background or reopening requires another start. Each public check
contacts Polymarket. Samples advance locally. Alerts use the existing
threshold crossing rules and in-app history. There is no push service.

## Recording library and wallet profiles

On Home, open **Trader DNA** for a Polymarket wallet. **Compare** uses only
priced fills in the overlapping time range. Try Cedar and Birch offline.
An empty overlap has no comparison. Public pages can be incomplete and
volume counts buys and sells before fees. The histograms use UTC.

On desktop, add repeated `--library NAME=ABSOLUTE_PATH` arguments to
`--insights` for local recordings. Use short aliases starting with a letter.
Up to eight recordings can be selected including `--recording` (default).
Choose **Simulate this trade** and **Load recorded outcomes**. Only a unique,
verified match is selected automatically. Otherwise choose an alias to check
directly. Both instants must have usable depth. A gap between them is possible.
The standalone mobile app can use a pasted snapshot or samples. It cannot
browse the computer's directories. The paired web page is unchanged.

## Try the four features offline

1. Open **Rankings**, switch between **Profit** and **Share volume**, then
   **Save both samples**. Switch to **Watchlist** to compare Cedar and Birch.
2. From **Home**, open **Groups**. Create a group, add both wallets, then
   choose **Add group alert**. Choose **Gain**, **All time** and **180**.
   The first reading sets the baseline.
3. Open Cedar's **What changed?**. The initial $23 increase comprises $12
   of realized profit and $11 of open position change. Advance the sample one
   day. The next gain is $42 and Cedar crosses $180, from $164 to $206.
   Open the bell on Home to see the dated alert. Advancing only one example
   puts the two watchlist histories on different dates. Advance the other to
   compare them again.
4. Open **Trade replay**. At 1.0 s, buy 10 shares with no limit, 250 ms of
   delay and a 100 basis point fee. Four shares at $0.50 and six at $0.51
   cost $5.06 before the $0.0506 fee. The cash change is −$5.1106. Use a
   $0.50 limit to fill four shares. A delay of 1,000 ms hits a gap.

## Local builds

Use Node 22.23.1, npm, and the exact lockfile in this directory. A fresh
dependency install needs registry access. Use an existing installation when
working offline. Install no global Expo CLI. From this directory run

```
npm ci
npm run check
npm test
npm run build:desktop
```

The desktop export uses the project's Expo CLI. Its source map identifies the
bundled modules and licenses. The notices file names the exported script's
SHA-256. Keep the source map local. The desktop package rejects mismatched
notices. Building a standalone native app requires separate signing and
distribution steps.

For local native development, `npm run preview:samples` uses Expo Go on the
local host. On a physical phone the development server needs an explicitly
chosen private route. Use a trusted connection and stop the server afterward.
`EXPO_PUBLIC_POLYWITNESS_SAMPLES=1` is a build flag for the sample preview,
never a place for credentials. It turns off venue lookups and pairing links.
Samples have their own storage. Regular public lookups require a user action
or a monitor the user has explicitly started.
The optional app lock is unavailable inside Expo Go on iPhone.

For the desktop, install the source project in an isolated Python 3.14
environment. Run the following from the repository root, with the environment
active. The last two commands require PyInstaller 6.22.3 for packaging and
Playwright for Node plus Chrome for the browser check, respectively.

```
python apps/desktop.py --insights --demo
python apps/package.py --insights
python apps/check_insights.py
```

Stop the demo before trying another fixed-port launch. The browser check
uses temporary ports, fresh profiles, fake public responses and a generated
recording. It verifies the recording is byte-for-byte unchanged.
`--output DIRECTORY` saves synthetic screenshots. Add `--packaged` to open
the actual packaged demo, compare its served files to the build and repeat
the browser flows. The public-read fixtures still use a separate local server.

The app only reads from venues. With `--demo` omitted, selecting **Load
rankings**, **Load markets** or looking up a public address requests public data.
To choose a recording, add `--recording DIRECTORY` without `--demo`.
An older journal that fails the reader's format check needs its original
reader. Do not convert or overwrite it in place.

## What the numbers mean

- Discovery reads one page of up to 25 entries. Filtering that page keeps
  the venue rank. See the [Polymarket data API](https://data-api.polymarket.com/v2/openapi.json)
  for the venue fields. The sample board stays at its illustrative date.
  The watchlist ranks each comparable subset locally. Neither view predicts
  future profitability. An excluded wallet has no comparable reading for
  that selection.
- Alerts use saved, valid USD observations only. A first observation, a
  new group member or a resumed rule establishes a baseline. A later source
  point must cross from below to at least the threshold. Missing, stale and
  partial observations cannot trigger or rearm a rule. The period rolls
  forward, so older losses dropping out can change the result. Check now
  reads saved data only. A rule that cannot check any eligible wallet shows
  **Awaiting data**. A group that can check only some of its eligible members
  shows **Partial**. A changed value at the same source time waits for a newer
  point. An unfilled gap can keep an all-time rule waiting indefinitely.
  No push service or background refresh runs.
- Each device retains up to 30 saved and eight recent wallets, 20 groups,
  40 rules and the latest 100 crossings. These records are local and
  unencrypted. They may be included in device backups. Clearing the app
  does not erase data held by a venue or another device.
- Performance uses two dated readings. Refreshing within an hour keeps the
  comparison's starting point. Realized and open changes are reconciled to
  the reported position PnL at six decimal places. Missing components remain
  unknown. Fee and rebate changes provide context. Loaded activity need not
  explain the change. A Solana balance change is not a Pump.fun profit.
- Replay uses visible quantities on the opposite side of the book. The
  desktop requests up to 10,000 levels per side at the local receipt time
  plus delay. A pasted snapshot covers only one instant. A sample frame can
  be used for at most 500 ms within coverage. Gaps, crossed books and
  missing outcomes produce no estimate. Unfilled depth is unknown.
  The fee is a flat assumption on filled value. Real market fees, queue
  position, clock differences, changes caused by the trade itself and
  hidden liquidity can change the outcome. No estimate is a claim that
  an execution occurred.
