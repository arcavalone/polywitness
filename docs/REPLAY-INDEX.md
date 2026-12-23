# Replay indexes

## Original closed-hour measurements

Windows, CPython 3.14.6 via `py -3.14`, 17 December 2026. Synthetic local version 2 recordings only. The operating system file cache was left warm. The production interpreter, live traffic, cold disks and Ubuntu were not tested.

All **900 of 900** indexed answers matched the expected live-state responses with the default two-second deadline. Each row below represents 30 new processes at 777 ms and another 30 at 3,599,980 ms into the first hour. The largest lookup time was 407 ms. Including interpreter and harness startup and shutdown, the slowest process took 1.414 seconds.

| Workload | Assets | Updates per hour | Rows per member | Build s | Cache bytes | Early p95 ms | Late p95 ms | Max ms | CPU p95 ms | Extra peak MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Single | 1 | 1.2M | 167 | 16.19 | 102,101 | 68 | 148 | 387 | 109 | 7.5 |
| Multi | 50 | 1.2M | 167 | 17.68 | 641,163 | 123 | 167 | 341 | 141 | 10.0 |
| Older small batches | 50 | 1.2M | 2 | 19.80 | 642,919 | 266 | 323 | 325 | 297 | 10.0 |
| Single | 1 | 1.2M | Whole hour | 13.94 | 16,120,973 | 75 | 121 | 125 | 109 | 5.8 |
| Multi | 50 | 1.2M | Whole hour | 15.55 | 88,911,851 | 188 | 198 | 232 | 203 | 10.3 |
| Variable values | 50 | 1.2M | Whole hour | 14.71 | 94,551,583 | 193 | 212 | 238 | 203 | 9.9 |
| Variable values | 50 | 1.2M | 167 | 14.57 | 641,175 | 138 | 143 | 271 | 141 | 10.0 |
| Two hours | 1 | 1.2M | 167 | 28.55 | 204,688 | 90 | 123 | 123 | 109 | 6.0 |
| Two hours | 50 | 1.2M | 167 | 33.41 | 1,288,723 | 243 | 266 | 273 | 234 | 10.6 |
| Archived | 1 | 1.2M | 167 | 13.90 | 102,122 | 85 | 228 | 357 | 109 | 6.0 |
| Archived | 50 | 1.2M | 167 | 14.57 | 641,184 | 119 | 138 | 163 | 141 | 10.1 |
| Two hours | 50 | 400k | 56 | 11.10 | 1,142,966 | 178 | 298 | 407 | 141 | 9.7 |
| Older small batches | 50 | 400k | 1 | 7.44 | 568,684 | 315 | 200 | 397 | 172 | 9.7 |
| Multi | 50 | 400k | 56 | 5.23 | 568,444 | 111 | 101 | 193 | 94 | 9.1 |
| Multi | 50 | 400k | Whole hour | 5.56 | 31,680,559 | 106 | 104 | 112 | 94 | 8.9 |

## Method and checks

- Copied the synthetic fixtures into a scratch folder. For the additional two-hour 1.2M cases, shifted receive times in a second copy forward one hour and sealed batches of 167 rows. Archive cases used copies in the archive hierarchy. The two-hour fixture has 400k updates per hour.
- Timed one explicit build per workload, including both hours for pairs. Used total cache file lengths including publication records and guard. Cache path lengths affect these figures. Large gzip members need separately compressed seekable chunks, which can exceed the source size.
- Separate fresh build processes peaked at 37.34 MiB for one asset and 40.93 MiB for 50 assets at 1.2M updates with 167 rows per member. The 400k pair peaked at 38.28 MiB. These are total Windows working sets, including the interpreter.
- Started each lookup timer just before constructing `Replay` and stopped it after `at`. Measured process CPU over the same interval. Used nearest-rank percentiles and maximum Windows peak working set minus resident bytes before construction. Maximum total process peak was 38.74 MiB. Samples include ordinary host activity and some overlap with other offline checks.
- Checked both fixture instants with an independent full scan using a 120-second diagnostic allowance. At 167 rows per member, unindexed one-asset scans took 4.31 and 5.07 seconds, and 50-asset scans took 4.41 and 3.99 seconds. Full scans on the additional 50-asset pair took 10.68 and 9.60 seconds.
- Compared 32 additional instants directly against full replay across one asset, 50 assets and both sizes of adjacent hours. These included initialization, both sides of a checkpoint, mid-hour and the last millisecond. All matched. Separate synthetic tests cover interruptions, unavailable states and source races.
- Finally, verified each cache and reran both fixture instants in 30 more fresh processes. All matched, with a maximum of 442 ms rounded up. Compared the inventory and SHA-256 of all 20 scratch recording files before building, after lookups and after removal. No files changed. With the cache removed, both 167-row 1.2M controls returned `recorder_deadline` in approximately 2.001 seconds.
- A separate comparison used ten seeded journals with two assets, four recording sessions each, raw and gzip storage, and gaps including a following-hour disconnect. All 700 sampled lookups used the index and matched full replay, including 129 `recording_gap` and 152 `disk_floor` answers.

## Building multiple hours

`tape index build` writes a UTC hour and a reason to standard error for each skipped hour, then continues building the eligible hours. When discovering hours without `--hour`, it names malformed or impossible date directories relative to the recording root and skips them. Explicit `--hour` values are validated before building. A valid explicitly selected hour can be skipped because it is still open or its recording is missing. A skipped hour publishes no new generation. Use `tape index inspect` to see which hours are available after a build that exits with status 2.

The cache limit and free-space reserve apply to the whole explicit build. Crossing either limit stops the build immediately. Publications made earlier in the run remain available.

## Automatic indexing

`auto` is the default. A periodic watermark follows the earlier receive timestamps through both the tape queue and the journal writer's batch. The writer offers finished hours after it has flushed that batch and cleared any pending start row that could still append to an older hour. A separate process checks the UTC boundary again, builds one hour, and publishes its index atomically. The following hour can keep growing while that build runs. Replay verifies each hour it needs.

The recorder offers only hours it touched during the run, starting with the hour in progress at startup. Each eligible hour gets one final build attempt. Skips and evictions leave the hour available to an explicit build. Shutdown stops the child, and a pipe also lets the child detect abrupt recorder exit. An interrupted build can leave an unpublished artifact, which readers ignore.

A startup repair of the hour in progress counts as a write to that hour. The recorder offers it after the same watermark fence. Pending repair marker presence and bytes participate in source checks for both builders and readers. A build refuses an hour with pending evidence, and a change in that evidence before publication invalidates the source. Once a repair changes the journal bytes, its previous index is stale. A new index can serve the intact history before a repair gap. Queries affected by the gap use ordinary replay, which observes subsequent snapshots and synced checkpoints in journal order under the same deadline.

The default cache key comes from the canonical recording directory. Each cache has a 512 MiB limit. When an automatic build needs room, it evicts identifiable index files by oldest UTC hour. A generation that carries the cache's identifying header can be evicted even if its publication was interrupted. Unrelated files and unidentifiable leftovers still count against the size limit. A build that would cross the free-space reserve is skipped. Space recovered by eviction is accounted for separately from the reserve.

After the recorder archives an hour at 14 days, its original index still points at the previous path and falls back to ordinary replay. The stale files can be evicted. Automatic indexing never rebuilds that archived hour. An explicit build locates and indexes the archived file.

### Lookups in the just-finished hour

A gap written in the following hour can reach back into the requested hour. The follower's opening rows can also establish that the preceding recording was interrupted. Replay therefore obtains this evidence before reconstructing the requested book. With a usable following-hour index, it verifies that index. Otherwise, the ordinary gap reader scans the follower, including validation of its version and rows. If the requested hour's index matches, replay then uses it to reconstruct the book. A completed follower scan can be reused, as described below, while the hour keeps growing.

### Lookups while the recorder is writing

The recorder appends a gzip member about every half second. A lookup does not restart when that happens. At the start of each read of a live hour, replay captures the file's size and reads only the complete gzip members, or complete lines, before that size. An incomplete last member is not data yet. The ordinary decoder reads exactly these bytes, so the answer equals a lookup against a copy of the file cut at that boundary. Rows appended during the lookup are not seen by it.

At the end of a lookup that found a book, replay compares the file's size, times and identity with those it captured. If they differ, as they do whenever the hour has grown, it proves that the bytes it read are unchanged: the same file at the same path, at least as long, with an equal SHA-256 of the bytes before the boundary and the same pending repair marker. A replaced, moved, truncated or rewritten file, or a changed marker, fails the proof, and replay reads the hour again within the remaining deadline. When a lookup reads the same live hour twice, once on its own and again after the previous hour, the second read must begin with the same bytes as the first. An incomplete last member is reported as damage only if the file has not grown when the reader reaches it, so a torn hour that is no longer written keeps its error. Bytes that can never start or continue a gzip member, and a line longer than any line the recorder writes, are passed to the decoder in full for the same error.

The first file for the next hour can appear during an indexed lookup. It can contain a gap that started in the requested hour. On seeing that file, the reader retries with the original deadline and all evidence already observed. It checks the new file and verifies the requested hour's index again before using it. If the new file vanishes without a replacement, the reader cannot return a valid book for that request.

A replay reader keeps the result of its newest scan of each following hour: the backdated gaps, the opening evidence and the proven prefix. On the next lookup, it hashes that prefix again and, if it is unchanged, scans only the members added since. Any difference, or a following hour whose opening evidence was still open, means a full scan. At most 64 such results are kept. A result with more than 65,536 gap and opening rows answers its own lookup and is not kept, and neither is an answer that depended on it. If the file's size, times and identity are exactly as they were, a kept result is used without hashing the file again. A scan that misses the deadline keeps running for the next lookup of the same reader, which holds that one result until a lookup uses it or needs a different scan. The requested hour's own index is still checked against its exact source bytes.

### Reopening the current hour

Starting the recorder does no index work. The feed, the writer and the HTTP service start at once, so a restart loses no market data to indexing. A prefix published before the restart still names the first bytes of the same file. Each lookup proves it and reads the rows after it, as it did before the restart.

If the hour has no prefix, or a startup repair changed its bytes, the low-priority child folds the hour from its beginning after the first flushed write, once at least 8 KiB are waiting. It publishes when the row or byte trigger below is reached. Until that publication, ordinary replay answers. For a large hour it can miss the deadline. A request never waits for the child or receives extra time.

### Indexing complete batches of the live hour

In auto mode, the recorder identifies the newest hour it has written. A separate low-priority child folds complete gzip members when at least 8 KiB are waiting. It retains checkpoint, continuity and loss evidence across folds. At 16,384 new rows or 512 KiB of newly folded compressed data, it publishes a generation under the cache guard. The child checks for work twice a second. Elapsed time alone never causes publication. The targets leave room for one more fold and appends during publication. They are triggers, not a hard maximum on how far a slow or interrupted child may fall behind.

Each publication binds the directory to a byte count and hash. Replay proves those bytes against its own captured file and reads the remaining complete members for every relevant row, including losses, version errors and late interruptions. Fresh readers can use the same prefix to seed a following-hour scan once opening evidence has ended. A previous-hour index can supply the starting state before the first live checkpoint. When an earlier book or tracking session is needed, replay applies events from the beginning of the current file, including those before its first checkpoint. If both indexes prove the asset absent, replay avoids decoding unrelated blocks. After passing the requested instant and confirming continuity through it, replay can skip the rest of the ordered prefix. All gaps still count. It reads every timestamp in the remaining tail and falls back to ordinary replay if an event reaches back to the requested instant.

The latest live pointer (`.part`) remains usable while the final index (`.ref`) builds. A verified final directory can also prove the absence of a checkpoint before the query. Replay reopens the current hour after finding the previous book and checks its evidence again, even if the final pointer replaced the live one between reads. Writers stage unique files and check the source, the staged files and the destination before replacing the small pointer. The live publisher retries sharing failures a bounded number of times. A failed publication keeps the prior prefix. The publisher keeps the generation before the current one, because a reader may have just read its name, and removes any other generation of that hour that no pointer names. Recognizable stale generations can be evicted. Foreign files count toward the cap and are left alone. Manual mode reads existing prefixes and never starts a builder. Explicit builds and `tape index verify` cover closed hours only. A prefix is proved at each lookup. Off mode bypasses indexing entirely.

The live builder waits while a repair marker is present, then rereads the repaired file. If publication is refused, for example because the disk is nearly full, it reports the reason and tries again after a pause that doubles up to 64 seconds. The same reason is not repeated until a different one or a successful publication, which also resets the pause. A journal it cannot read for a while is handled the same way. If the child process dies, the recorder starts it again after 5 seconds, with a pause that doubles up to ten minutes for each further failure in that hour. If loss evidence exceeds 32 KiB, a book or row exceeds the limits in the architecture notes, or the directory exceeds its size or item limit, it stops extending that hour and reports the reason. Replay can use the previous valid prefix and read the rest normally. Explicit removal can clear an intact pointer whose generation is missing. Automatic eviction requires an identifiable artifact.

The directory stores one packed list of checkpoints per outcome and joins adjacent gzip members into blocks of about 1 MiB of decoded rows. A single larger member, up to 4 MiB decoded, is one block. In the measured workloads an hour at the recorder's default capacity, 96 outcomes with a checkpoint every ten seconds, fits well inside the 2 MiB limit. The directory also names the size and SHA-256 of the bytes it was built from, so a pointer cannot pair it with a different recording.

A pointer has an exact set of fields and ends with a checksum of the others. A file at a pointer's name that is not exactly what this program writes, down to the checksum, is not treated as a publication: it is neither replaced nor removed, and a build that would have to replace it reports it. The checksum shows where a file came from by accident, not by proof: a file made on purpose to imitate a pointer can carry a correct one. A generation file is recognized by its exact name together with a header that names this cache folder and that file. Its later contents are not checked before it is removed as stale.

A shared cache has one writer lock and one eviction budget. While holding that lock a builder checks for publications from other recordings before staging or eviction. It also rechecks the destination just before replacement and the partial owner just before retirement. No lock stops an unrelated program from writing to the same name in the instant between a check and the step after it, so leave the cache folder to this program. The name `.polywitness-index` is reserved: an empty file of that name, alone in the folder, is filled in as an interrupted guard. An explicit build of many hours steps aside between two hours when five seconds have passed since it last did, so a live publication can go ahead. It does not step aside within an hour. A live publication waits up to 30 seconds for the lock, and a finished hour's automatic build up to three minutes. While that build waits, the recorder does not extend the next hour's prefix, so a long explicit build can make recent lookups in a busy hour time out until it ends. Use a separate directory for each recording. Explicit removal by cache path still acts on that cache, optionally filtered by UTC hour.

The coordinator requests a clean exit over the parent pipe, then checks the actual exit status. It counts a terminal report once and records a failure that races rollover. A forced stop after half a second ignores only the platform's expected termination status. On Windows a forced stop and a simultaneous independent exit with code 1 can still have the same status.

The final source check and error checks share the lookup deadline. The deadline is checked between steps, so it is a target for ordinary use and not a guarantee of elapsed time. A malformed ordinary tail row is a recording error. Replay does not retry it as index damage. A running filesystem call can still finish late. Ordinary replay can exceed the deadline if no usable prefix is available. The proof still hashes the prefix, so its cost depends on compressed size. The 64 MiB target applies to the extra working set of a lookup. The live builder also caps copied blocks at 64 MiB and stops for the hour when it reaches that. A member is copied when it decodes to more than about 4 MiB, or when a block would have to start far inside it. Each publication writes the copies again. It leaves unsupported recordings to the ordinary reader.

#### Lookups while recording, measured

Windows, CPython 3.14, other load on the host. The finished hour H held 1,200,000 synthetic rows and had a final index. The real tape, recorder and HTTP service started inside hour H+1, which already held the stated number of rows and had no index, and recorded at the stated rate. A client asked for books through HTTP with the default two-second deadline. Times are after the first publication: 56 lookups early in H+1, 56 near its newest rows and 84 in H per run, in seven groups. Cells give the range of the group medians, then the maximum. Nine answers per run were compared with a full read and matched. No update was dropped.

| Updates/s | H+1 rows at start | First publication | Early in H+1 | Newest rows | H |
| ---: | ---: | ---: | --- | --- | --- |
| 333 | 300,000 | 3.4 s | 40 to 56 / 76 ms | 38 to 57 / 61 ms | 52 to 64 / 90 ms |
| 2,000 | 300,000 | 3.6 s | 43 to 84 / 97 ms | 45 to 67 / 91 ms | 56 to 74 / 93 ms |
| 333 | 1,200,000 | 12.3 s | 65 to 77 / 110 ms | 66 to 89 / 115 ms | 54 to 68 / 115 ms |
| 2,000 | 1,200,000 | 13.2 s | 61 to 110 / 134 ms | 75 to 90 / 123 ms | 56 to 84 / 134 ms |

Before the first publication, a lookup in H+1 reached the deadline. Of 784 lookups after it, five returned `reader_backlog`, which is the recorder's own answer while it catches up with its input. All others returned a book.

After retirement, an outcome gets no more checkpoints unless it is tracked again. For each outcome with a checkpoint in the indexed part of the hour, the index stores the last event or checkpoint. A lookup that starts from such a checkpoint skips the blocks that begin after that row. A lookup that needs the previous hour's book or session history can read later blocks too. Rows beyond the indexed prefix are read as usual.

#### Historical baseline before partial indexing

Windows, CPython 3.14, warm operating system file cache, other load on the host. The finished hour H held 1,200,000 synthetic rows in 167-row gzip members and was indexed. The following hour H+1 started with the stated number of copied rows, and the real tape and recorder appended to it at the stated rate during the whole run. Ten lookups ran per cell with the default two-second deadline. The H lookups alternated between the start and the end of H. The live-hour lookups asked for an instant inside H+1 before the writer's first row. "One reader" used one reader for all ten lookups; "new reader" made a fresh reader for each. Cells give answers out of 10, then median / maximum seconds. The first three answers in each cell equalled a full read with a long deadline afterwards. No lookup restarted on growth, and the writer dropped nothing. H+1 kept growing during each run, and the new-reader cells ran after the one-reader cells: at 2,000 updates/s the writer added about 120,000 to 220,000 updates per run, so later cells saw a larger hour than the starting size.

| Updates/s | H+1 rows at start | H, one reader | H, new reader | H+1, one reader | H+1, new reader |
| ---: | ---: | --- | --- | --- | --- |
| 333 | 0 | 10/10, 0.05 / 0.06 | 10/10, 0.07 / 0.11 | 0/10, 2.00 / 2.00 | 0/10, 2.00 / 2.00 |
| 333 | 20,000 | 10/10, 0.05 / 0.14 | 10/10, 0.18 / 0.21 | 10/10, 0.18 / 0.22 | 10/10, 0.21 / 0.25 |
| 333 | 100,000 | 10/10, 0.06 / 0.64 | 10/10, 0.70 / 0.76 | 10/10, 0.96 / 1.08 | 10/10, 1.00 / 1.06 |
| 333 | 300,000 | 10/10, 0.06 / 1.99 | 10/10, 1.92 / 1.98 | 0/10, 2.00 / 2.00 | 0/10, 2.00 / 2.00 |
| 333 | 1,200,000 | 7/10, 0.06 / 2.01 | 0/10, 2.01 / 2.02 | 0/10, 2.00 / 2.03 | 0/10, 2.23 / 2.49 |
| 2,000 | 0 | 10/10, 0.05 / 0.07 | 10/10, 0.17 / 0.20 | 0/10, 2.00 / 2.00 | 0/10, 2.00 / 2.00 |
| 2,000 | 20,000 | 10/10, 0.05 / 0.13 | 10/10, 0.30 / 0.39 | 10/10, 0.28 / 0.35 | 10/10, 0.37 / 0.43 |
| 2,000 | 100,000 | 10/10, 0.04 / 0.61 | 10/10, 0.74 / 0.80 | 10/10, 0.85 / 0.99 | 10/10, 0.90 / 0.97 |
| 2,000 | 300,000 | 10/10, 0.05 / 1.99 | 4/10, 2.00 / 2.01 | 0/10, 2.00 / 2.00 | 0/10, 2.00 / 2.00 |
| 2,000 | 1,200,000 | 7/10, 0.05 / 2.02 | 0/10, 2.01 / 2.02 | 0/10, 2.00 / 2.00 | 0/10, 2.14 / 2.36 |

With the design before that one, the same load at 333 updates/s gave 0 of 10 answers in every column for 100,000 and 300,000 starting rows, with up to 30 restarts per ten lookups. With a 10,000-row H, it also gave 0 of 10 at 300,000 rows, where the measured one answered 10 of 10 for H with either reader.

Without an index, a lookup in H reads all 1,200,000 rows of H, which took longer than two seconds in every trial here. With a 10,000-row H and no index, a new reader per lookup answered 9 of 10 at 300,000 starting rows and none at 1,200,000; one reader answered 10 of 10 and 7 of 10.

Live-hour lookups at 0 starting rows ask for an instant before the hour's first row, so they read the whole 1,200,000-row H for the starting state. With a 10,000-row H, the same lookups returned `recording_gap` in about 0.1 seconds, since nothing was recorded at that instant. The first lookups of one reader at 1,200,000 rows run out of time while its first scan finishes; the later ones use it.

The live-prefix implementation above addresses the three measured causes of missed deadlines in this baseline. The table remains a record of the earlier implementation.

### Recorder load with an automatic build, before partial indexing

Windows, CPython 3.14.6 via `py -3.14`. Two paired runs used synthetic input at 500 updates per second, equivalent to 1.8 million per hour. Each trial fed 20,000 updates over 40 seconds through the tape and the journal writer. The finished hour contained 1.2 million updates in a 7,462,698-byte compressed file. The test volume had approximately 185 GB free. The harness alternated mode order and used a fresh recording and cache for each trial.

| Trial | Mode | Recorded updates/s | Dropped frames | Tape queue peak | Writer queue peak | Recorder CPU µs/input | Tape lag p99 ms | Journal lag p99 ms | Updates during build |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | Off | 500.01 | 0 | 6 | 10 | 110.16 | 0 | 525 | |
| 1 | Auto | 499.99 | 0 | 6 | 10 | 75.78 | 0 | 522 | 4,205 |
| 2 | Auto | 500.01 | 0 | 6 | 14 | 84.38 | 0 | 525 | 4,380 |
| 2 | Off | 499.99 | 0 | 6 | 14 | 101.56 | 0 | 522 | |

Each auto build finished during the trial, with approximately 8.40 and 8.75 seconds of overlapping input. All 80,000 updates reached disk. The active journals occupied 44,492 to 44,552 bytes per trial. CPU covers the recorder process and its threads. Tape lag is measured to the start of frame processing at millisecond resolution. Journal lag runs from receipt to the end of the writer's append.

A separate run used the real Windows UTC rollover. It held a watermark received 1,199 ms before the boundary in the tape worker until the next hour. The recorder published the finished hour about 1.98 seconds after the boundary, after the held watermark reached disk. The earlier recording in the same directory was outside the run and received no build.

```sh
python -m tests.load_tape --auto-index --rate 500 --seconds 40 --trials 2
```
