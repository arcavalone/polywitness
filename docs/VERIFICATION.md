# Verification

## Run the checks

Use CPython 3.14. From the root of a checkout or unpacked source distribution, install the development dependencies in a virtual environment, then run the checks. Git-specific checks run only in a checkout. [Contributor setup](../CONTRIBUTING.md)

```sh
python -m pip install -e ".[dev]"
python -m unittest discover -s tests -t .
python -m tests.redgreen
ruff check .
ruff format --check .
```

`python -m tests.redgreen` temporarily undoes one fix at a time in memory and runs its regression test. It requires the test to fail by assertion with zero test errors, then restores the fix. A check that only skips or passes is a failure for the harness. [Harness source](https://github.com/arcavalone/polywitness/blob/main/tests/redgreen.py)

The revert checks need Node.js on `PATH`. Without it the dashboard JavaScript test skips, and its revert survives. [Dashboard test](../tests/test_packaging.py)

The CI workflow runs on pushes and pull requests on Windows and Ubuntu with Python 3.14. It runs the suite, the revert checks and both Ruff checks, then builds the distributions and runs packaging and hygiene checks against the artifacts. [CI workflow](https://github.com/arcavalone/polywitness/blob/main/.github/workflows/ci.yml), [packaging tests](../tests/test_packaging.py)

## Try the offline demo

The demo generates its own data. `wallet verify --demo` prints a wallet receipt and `tape analyze --demo` writes a tape validation report. The dashboard demo shows synthetic wallet activity alongside recorded books. For a terminal-only check, the dashboard can bind an ephemeral loopback port and exit after startup. [Demo instructions](../README.md#15-second-offline-demo)

```sh
python -m polywitness wallet verify --demo
python -m polywitness tape analyze --demo
python -m polywitness dash --demo --port 0 --exit-after-ready
```

## Check the read-only scope

- The HTTP transport uses GET for requests without a body. It allows a body only for POST to `/books`, which reads multiple order books. The call sites select the public endpoints. The market WebSocket sends subscription messages and pings. [HTTP transport](../src/polywitness/http.py), [wallet client](../src/polywitness/wallet/client.py), [market feed](../src/polywitness/tape/feed.py)
- `LocalPage.test_routes` checks that the dashboard refuses unknown tape routes and POST requests. `Requests` checks that collection is off by default and refuses requests without the key, from another site or port, or for another host name. `StopAndResume` stops a collection before every request in turn and compares the resumed files and audit with an uninterrupted run. [Collection tests](../tests/test_collect.py) `Stdio.test_protocol` checks the MCP tool list, including its wallet and tape queries. [Dashboard tests](../tests/test_web.py), [MCP tests](../tests/test_mcp.py), [MCP tool definitions](../src/polywitness/mcp/tools.py)
- `PictureRules` and `Routes` check that the overview fetches a picture only from the listed host, and that its demo makes no request. [Overview tests](../tests/test_overview.py)
- Both servers call `check_bind`. `BindPolicy` tests the loopback policy and the Linux container exception. `Package.test_docker` checks that Compose publishes the ports on host loopback. [Bind policy](../src/polywitness/config.py), [server tests](../tests/test_web.py), [Compose check](../tests/test_packaging.py)
- `Hygiene.test_tree` scans the source for several signing libraries, credential terms, order endpoints and HTTP write methods. `Hygiene.test_index` checks staged text for LF line endings. There is no runtime check for every possible way of making a write request. Recording, collection and reports write local files. [Hygiene checks](../tests/test_hygiene.py)

## Known limits

- Reconstructed wallet totals can differ materially from the venue's headline PnL. Reporting windows, marks and included cash flows can differ.
- Conversion checks reconcile shares and cash per question and event. Offsetting errors across individual conversions can pass.
- Some very large accounts never produce a complete receipt under the position and combo snapshot page limits. Repeated cursor refusals can also stall a busy history timestamp.
- Historical fee estimates cover only some market families. Conflicting or unsupported fee schedules can leave fills unclassified.
- The venue-style estimate is experimental. The inferred settlement allocation was developed using very few wallets and cannot confirm the claim.
- One missing event record for a conversion makes the reconstructed wallet totals unusable. The receipt reports the problem in its warnings.
