# Roadmap to 1.0

Everything here is proposed. The order can change, and there are no dates. Open an [issue](https://github.com/arcavalone/polywitness/issues) to say what would help you.

## What 1.0 will mean

From 1.0, these stay compatible until the next major version:

- the journal format, so a recording made with 1.0 stays readable
- command names, options and exit codes
- MCP tool names and arguments
- the keys in `audit.json`, `validation_report.json` and the ledger CSV

## Before 1.0

- Test on macOS, on Android phones and with screen readers.
- Try recorded order books and phone-started collections on real phones.
- Finish the optional Insights preview, or leave it out of 1.0.
- Test the container setup from a clean machine.
- Run long live recordings and collect several large public wallets with the release candidate.
- Check conversion and fee results against independent records with matching cutoffs. The venue-style estimate stays experimental until this is done.
- Publish on PyPI, then list the MCP server in the public registry.
- Freeze the formats above and test that files from earlier releases still open.

The dashboard's own `/api` routes serve its pages and can change in any version.

## Not planned

Trading, order placement, account keys, hosted accounts, a proprietary trader score and copy trading. The optional Insights preview shows Polymarket's own board and lets you sort comparable wallets you saved. Neither establishes trading skill.
