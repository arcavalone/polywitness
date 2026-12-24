# Roadmap to 1.0

Everything here is proposed. The order can change, and there are no dates. Open an [issue](https://github.com/arcavalone/polywitness/issues) to say what would help you.

## What 1.0 will mean

From 1.0, these stay compatible until the next major version:

- the journal format, so a recording made with 1.0 stays readable
- command names, options and exit codes
- MCP tool names and arguments
- the keys in `audit.json`, `validation_report.json` and the ledger CSV

## 0.4: explain a wallet result

- Start from a total and follow it to the markets and rows behind it.
- Show recorded cash by market, apart from the value of open shares. Cash that cannot be assigned to one market, such as some conversions, stays on its own line.
- Enter a claimed P&L and its time in the dashboard. The answer is consistent, different or cannot tell. Missing prices, an incomplete history or a different cutoff always gives cannot tell.
- Save the result as one self-contained page with its data time, coverage and warnings.
- Read saved ledger rows through MCP.

## 0.5: collect without a terminal

- Start, stop and resume a wallet collection from the dashboard. One runs at a time, and only when you ask.
- The dashboard is read-only today, so this needs its own security review first. It would stay off unless enabled when the server starts.
- Stopping and resuming must give the same totals as one uninterrupted run.

## 0.6: longer recordings

- Follow a recording that is still growing without restarting the dashboard.
- Take the replay range from the earliest and latest rows, even if a recording was merged out of order.
- Let an explicit index build finish an hour while the next one is being recorded.
- Limit the size of any single HTTP reply held in memory.

## Before 1.0

- Test on macOS, real phones and with screen readers.
- Test the container setup from a clean machine.
- Run long live recordings and collect several large public wallets with the release candidate.
- Check conversion and fee results against independent records with matching cutoffs. The venue-style estimate stays experimental until this is done.
- Publish on PyPI, then list the MCP server in the public registry.
- Freeze the formats above and test that files from earlier releases still open.

## Not planned

Trading, order placement, account keys, hosted accounts, wallet rankings and copy trading.
