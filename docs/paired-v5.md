# Paired browser contract v5

The existing pairing, passkey unlock, private adapter, browser origin checks, heartbeat,
session header, no-store responses, wallet overview and saved audit rules remain
in force. A paired, unlocked phone can inspect any saved audit outside the
demo. The native app opens this page in the system browser. It receives no credential.

`polywitness phone` is read-only by default. In this window only, the computer may add either
or both options. Neither works with `--demo` or `--forget`.

* `--recording DIR` selects one existing closed recording. Before sharing, the computer
  compares two listings five seconds apart, verifies the published index for all hours
  and reads the full catalogue. The reader uses manual mode. A missing index, open hour,
  disabled index mode, invalid recording or catalogue over 1 MiB leaves replay disabled. To prepare an index
  separately on the computer, use `polywitness tape index build --recording DIR`.
  A later change in the listed recording segments disables replay until restart.
  Drag the slider to preview the time and release it to request the book. For an exact
  seek, enter Unix milliseconds and choose **Go to time**.
* `--allow-collect ADDRESS` permits a single start for that Polymarket address. The
  phone displays the full address, the action and a separate confirmation before sending
  Start. This accesses public venue data and saves records on the computer. To refresh a
  completed wallet or repair a damaged one, use the computer. The phone cannot choose a
  folder, address, endpoint or limit.

## Messages

Only POST `/call` with an unlocked session. Every extra operation uses an empty
`wallet` string and a `params` object containing exactly the strings below.
Desktop collection routes and keys remain separate. When options are active,
`/api/mode` includes `paired: {recording: boolean, collection: boolean}`. Disabled
operations are absent from the window's route list.

| Path | Parameters | Successful JSON reply (200) |
| --- | --- | --- |
| `/api/paired/recording` | none | `first`, `last` receive milliseconds and `assets` mapping ids to outcome labels |
| `/api/paired/book` | `asset` from the catalogue, `t` in range as decimal milliseconds | `t`, `state`, and when available `bids` and `asks` of up to 12 price and size pairs per side. A gap has no reliable book. |
| `/api/paired/status` | none | Collection status |
| `/api/paired/start` | `expected` and `confirmation` from current idle status | Collection status |
| `/api/paired/stop` | none | Collection status |

Status contains `address` and `state`. Idle includes `expected` and a session-bound
confirmation only for `new`, `resume` or `retry`. Neither `refresh` nor `rebuild`
admits a start. Once a job starts, status includes `rows`, `requests`, `limited`,
`computer_only` (the checkpoint changed and now needs attention on the computer) and
one of running, stopping, stopped, complete, incomplete, paused or failed. A lost
start reply calls for a status check. Stop remains available when status is unknown.
If Stop arrives before Start, it cancels that confirmation. A new start then needs a
fresh confirmation. No second job is admitted, even after a failed run.

During a saved-file scan, idle status returns `expected: checking` without a
confirmation. The page checks again after five seconds. Resume and Retry share a
background check for this window. A changed file identity, size or timestamp
invalidates the cached result. The collector still checks the files under the
writer lock. A Windows sharing conflict detected before Start does not spend it.

An idle phone declines access while a collector holds the wallet. An interrupted
position page that disagrees with its receipt needs a rebuild on the computer.
Retry keeps the finished histories and reads open and closed positions, both combo
sections, events and markets again. Stop, network failure and exhausted request
budgets discard staged replacements. On a desktop refresh the previous rows
are excluded from current coverage while history changes. Prices are estimates.

A run that reaches the end chooses each section separately and publishes all
choices with a single receipt. Finished sections replace older rows even when
shorter. A finished lookup can still report missing events or market estimates.
If a section is partial, keep its earlier rows when they came from a full walk
or outnumber the new ones. Otherwise use the newer partial rows. Never mix rows.
The presence of `earlier_whole` marks retained evidence. Its boolean value records
whether the earlier walk was whole. Retained sections stay uncertified, with the
latest failure reason, even across repeated failures. The optional status flag
`snapshot_kept` indicates that at least one section was retained. Row counts
measure reads, not saved rows. If publication is interrupted, keep
the entire wallet folder together, including the hidden retry backup. The next
collector restores it before continuing. It moves unusable backups to
`recovery/` and preserves changed files there before restoring older copies.
A first collection still saves progress
page by page.

Errors carry fixed `error` text and `reason`. Invalid input gives 400 bad_request,
a changed recording gives 409 recording_changed, a refused start gives 409 stale,
an oversized response gives 413 too_large and a busy computer or expired deadline
gives 503 busy or deadline. Existing 401 locked, 404 closed, 410 ended and 429 busy
still apply. Status polls every five seconds while running or stopping and never
extend idle time. Stop has a separate allowance of six calls per minute.
The replay reader's own two-second timeout can return 200 with state
`unavailable`. The page reports that no reliable book is available.

## Limits and interruption

The computer limits a run to 15 minutes of request time from launch, 2,000 requests,
256 MiB of response bodies, 64 MiB per response and the configured page size.
The configured page count applies to history walks. Each position snapshot has
its own limit of 1,000 pages. The computer checks the 1 GB free-space floor before
requests. Paired history promotion, retry copies and atomic wallet saves also
check the available space including the size of the next write. This check
does not reserve space against other processes. One counted request may try
multiple network addresses. A failure
before body reading begins uses zero body bytes. In particular, an oversized
declared length stops the request without reading the body. Buffered responses
are charged for the bytes returned, even if refused.
The computer counts bytes as it reads them. If a socket fails during a read, it
counts the whole outstanding chunk (at most 64 KiB) because the socket can discard
part of it. A refused body can read one extra byte to detect overflow. Headers and
network overhead are outside this allowance. A job hitting
its own budget pauses with `limited: true`. Local processing can finish after a limit.

| Event | Access and collection |
| --- | --- |
| Change page | Discard controls and replies. The session and job continue. Return to the wallet page to check status. |
| Lock, 30 seconds hidden, missed heartbeats or five minutes idle | Clear the page and require unlock. The job continues within its limits. Unlock reads status again. |
| Stop | Keep access. The job reports stopping until the current request finishes or times out. |
| Window ends, terminal exits normally or Ctrl+C | Revoke access first, signal stop, then wait up to 12 seconds for the worker. |
| Sleep | Browser and server recheck elapsed time on wake. The watchdog ends the window after a clock jump over 60 seconds. |
| Forced process termination | The worker dies with the process. No clean shutdown is guaranteed. A new window can resume valid checkpoints. Check damaged folders on the computer. |

## Replay test coverage

The optional `POLYWITNESS_TEST_DAY=1` fixture uses 24 compressed hours with 200,000
repetitions per hour of a synthetic event for a single outcome. In one Windows run,
preflight took 37.97 seconds including the stability wait. Latest and three seeks
answered on their first attempts in 31–39 ms. File hashes and modification times
were unchanged. These timings cover row volume only. Recordings with many outcomes
or changing prices can have different catalogue sizes and indexing costs.
