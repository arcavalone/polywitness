# Polywitness apps

## Optional Insights preview

Only a preview build includes these launchers. With the usual desktop app closed, open
`Insights demo.cmd` for the two sample wallets and a short synthetic order book.
Close the terminal to stop the preview. It uses separate browser storage for samples.

For the workspace sample, try `Insights workspace demo.cmd`. Choose **Replay five sample
orders**, then **Run portfolio**. Compare the results at three order sizes. In
**Library → Research workspace** try the sample Desktop watch and Sync. Closing the
terminal stops checks. Restarting always leaves them paused.

`Insights.cmd` starts the public version. Looking up a wallet sends its public address
to the selected service. Wallet monitor can refresh a wallet while the app is open.
Desktop watch requires a separate opt-in. Start `Polywitness.exe --insights --workspace`
to enable local sync. Add `--allow-watch` only if you intend to check public addresses
from this computer while the browser is closed. Select the rules and start the checks
in the app. Notices stay in the local inbox. No remote push service is involved.
Workspace data and exports are unencrypted. Keep them private. The computer's research
folder and the browser's library are separate. Clearing one leaves the other in place.
For a recorded book, start the preview from the extracted directory with
`Polywitness.exe --insights --recording "path to an existing recording"`.
It reads that directory without starting a recorder or building an index.

The standard dashboard and the pip installation do not include these screens.
The experimental phone client is a separate build. On a phone, try a sample or paste
a snapshot or history export. Use **Transfer** to exchange a reviewed copy of notes,
wallet references and starred markets. The phone cannot access recording directories.

## Windows quick start

Extract the entire ZIP into a new folder. The Windows build is unsigned,
so Windows may show a warning. Verify the source and
published checksum before running. Do not disable Windows protections.

1. Open Demo.cmd to try a synthetic wallet offline.
2. Press Ctrl+C in the terminal to stop the demo.
3. Open Polywitness.exe for public wallet lookup. Paste a public address only.
4. To check for new stable releases each time you launch, use Start with update check.cmd
   instead. It contacts GitHub once at startup and prints the result in the
   terminal. It never downloads or installs an update. The regular launcher
   and the demo skip this check.

For upgrades, stop the old app and extract the new version separately.
Keep the previous folder until the new version works. You can return to it
by closing the new launcher and opening the old one. Keep any saved data.

## Desktop

Use a trusted checkout and Python 3.14 with venv and pip. On Windows double-click
**Start-Polywitness.cmd**. In a terminal from the project root use
`py -3.14 apps/start.py --demo` on Windows or `python3.14 apps/start.py --demo`
on Linux or macOS. Omit `--demo` for public lookups. First run sets up the isolated
environment under `.scratch/venv` and downloads websockets 15.0.1 via pip.
If setup was interrupted and reports missing pip, rename the checkout's .scratch/venv directory and start again. The demo uses synthetic data. After setup the demo needs no internet connection.

For a packaged Windows build, unzip the whole folder and open **Polywitness.exe**.
Keep the accompanying files together. Python is included. To use the paired phone page,
install the command-line tools separately as described in the README.
The source launcher and packaged executable open the wallet overview in your
default browser at http://127.0.0.1:18718/overview. If a browser does not open,
use the printed URL. Use the console for startup errors. An occupied port stops
startup. Do not open a link from another process to fix it.
From the overview, choose **Audit and replay**, then **Kalshi markets**.

The server stays on this computer. No background service or startup item is
installed. Keep the terminal open. **Press Ctrl+C in the terminal to quit**.
Closing the tab alone leaves the local server running. Use `--no-browser` to
skip automatic opening. Both flags also work on the packaged executable.
Collection is off. If you need it, use the existing dashboard command and
private link described in the README. The app does not enable or share it.

The launcher supplies a desktop manifest and icons. If your browser offers
installation, the shortcut still needs the local launcher running. There is
no desktop offline cache.

## Phone

The phone build is a static web app in `apps/phone`. It starts with a sample.
For a local preview on a development machine use
`python -m http.server 18719 --bind 127.0.0.1 --directory apps/phone` and
open http://127.0.0.1:18719/ on that same device. Reserve that origin for the preview.
Stop with Ctrl+C. Do not change the desktop server binding.

For installation on another device the static files need a dedicated trusted
HTTPS origin. No site is provided by this build. When a trusted host is available,
open its link on the phone. Select **Install app** or use Safari's Share menu
and **Add to Home Screen**. Opening a ZIP or a file URL does not install it.
The host must serve the manifest and JavaScript with the correct MIME types.
Only the static phone directory belongs on the host. Never serve the checkout
or desktop data directory.

**Look up wallet** sends the public address and your network address directly
to the selected service (Polymarket, Hyperliquid or the public Solana node
for Pump.fun). Only public reads are supported. Never enter private keys.
No account, desktop connection or collection is involved. Public profile images load from the Polymarket upload host. The browser can
block these requests. A connection failure leaves the demo available through
**Look up wallet → Clear and use demo**. A busy reply stops the lookup.
Switching sites clears the current wallet. Figures are venue estimates.

**Hyperliquid** shows positions and orders for one exchange at a time.
Fills span exchanges. If the exchange list fails the picker is unavailable.

**Pump.fun** reads trades only on request, up to three transactions per
press, at least two seconds apart. A page without trades can still have
another page. The public Solana node returned HTTP 403 in our Chrome
preview, so live lookups failed there. There is no proxy or automatic retry.
Use the sample to explore this screen if the node refuses your browser.

**Polymarket** records load 50 at a time. Select Load more to continue. A broken cursor stops that list.
The four cards below the chart show fees, rebates, redeems and rewards.
Lifetime fees, rebates and rewards come from wallet statistics. The phone checks
up to 1,000 open positions and the newest 500 events per payment category.
Partial redeems and counts are labeled. Refresh rereads those lists. Load
the wallet again to update lifetime figures. Use the desktop for the full audit and replay. The phone does not sync with it.
When an update is ready, close every tab for the app and reopen it to use the new version.
Offline mode serves the sample, not a saved wallet. The app caches only its
static assets and stores theme preference. Clear site data to remove both.
When changing assets, use the first 16 hex digits of the asset digest in test_worker_version as the cache version in sw.js.

## Local development

Install the project and PyInstaller 6.22.3 in an isolated Python 3.14 environment.
Use Node 22 for comparison tests. From the checkout run:

```
python -m unittest discover -s apps
python apps/package.py
python apps/smoke.py
```

The packager regenerates dist/Polywitness and produces a ZIP and SHA-256 file
in dist. Build on the target OS. On Unix, check executable permissions after
extracting. For browser checks with Playwright and Chrome available run
`node apps/check-browser.cjs`. The check uses a disposable profile and simulated
public responses. It cannot establish live API availability or physical device
compatibility. The separate app workflow is manual and only produces artifacts.

## Browser coverage

Tested on Windows in desktop Chrome 159.0.8154.113 at 320, 390, 768 and 1440 CSS
pixels. The 390-pixel regression check simulates a browser without JSON source
text or the newer abort helpers. The paired page served by `polywitness phone` was
tried on an iPhone, including saved audits. The separate static app in
`apps/phone` has not been tested on a physical phone. Android remains untested.

Older browsers may round long numeric inputs before the app
receives them. Browsers that provide the original JSON digits retain those digits.
