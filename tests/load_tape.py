"""Optional local throughput probes for replay and automatic indexing."""

import argparse
import gzip
import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

from polywitness.config import load
from polywitness.tape.core import Tape
from polywitness.tape.recorder import FORMAT_VERSION, HOUR, Recorder, encode, read, segment
from polywitness.tape.replay import Replay
from tests.tape.helpers import Capture, change, snapshot
from tests.tape.test_index_auto import wait_for


def run(root, rate=5000, seconds=3):
    cfg = load(env={})["tape"]
    cfg["disk_floor_bytes"] = 0
    writer = Recorder(root / "journal", cfg)
    elapsed = []

    class Measured(Tape):
        def frame(self, t, *args):
            elapsed.append(self.clock() - t)
            super().frame(t, *args)

    tape = Measured(cfg, writer)
    raw = json.dumps(change())
    path = segment(root, 0)
    path.parent.mkdir(parents=True)
    with gzip.open(path, "wb", compresslevel=1) as stream:
        stream.write((b'{"v":%d,"type":"watermark","t":1}\n' % FORMAT_VERSION) * 450000)
    answers = []

    def replay():
        answers.append(Replay(root, 0.3).at("1", 1))

    thread = threading.Thread(target=replay)
    writer.start()
    tape.start()
    tape.submit(tape.up, 0, "a", ["1"]).result(2)
    tape.submit(tape.frame, 0, "a", json.dumps(snapshot()))
    start = time.perf_counter()
    cpu = time.process_time()
    count = rate * seconds
    thread.start()
    for i in range(0, count, 25):
        delay = start + i / rate - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        for _ in range(25):
            tape.submit(tape.frame, 0, "a", raw)
    tape.stop()
    writer.stop()
    thread.join()
    wall = time.perf_counter() - start
    elapsed.sort()
    assert len(elapsed) == count + 1 and tape.counts["frames"] == count + 1
    assert not writer.error and not writer.paused and not writer.overflow
    assert answers[0]["reason"] == "recorder_deadline"
    return dict(
        inputs=count,
        target_per_s=rate,
        actual_per_s=round(count / wall),
        cpu_us_per_input=round((time.process_time() - cpu) * 1e6 / count, 2),
        reader_high_water=tape.high_water,
        writer_high_water=writer.high_water,
        p99_ms=elapsed[int(0.99 * len(elapsed))],
        max_ms=max(elapsed),
    )


def make_hour(path, hour, count):
    settings = load(env={})["tape"]
    rows = Capture()
    tape = Tape(settings, rows)
    tape.up(hour, 0, "a", ["1"])
    tape.frame(hour + 1, 0, "a", json.dumps(snapshot()))
    tape.checkpoint(hour + 2)
    checkpoint = rows[-1]
    tape.frame(hour + 3, 0, "a", json.dumps(change()))
    event = rows.pop()
    with path.open("wb") as stream:
        stream.write(gzip.compress(b"".join(map(encode, rows)), compresslevel=1))
        for base in range(0, count, 167):
            batch = []
            for i in range(base, min(base + 167, count)):
                when = hour + 3 + i * (HOUR - 4) // count
                if i % 3340 == 0:
                    batch.append(encode(dict(checkpoint, t=when)))
                batch.append(encode(dict(event, t=when)))
            stream.write(gzip.compress(b"".join(batch), compresslevel=1))


def measure_index(root, seed, boundary, mode, rate, seconds):
    cfg = load(env={})["tape"]
    recording = root / "recording"
    cfg.update(
        disk_floor_bytes=0,
        disk_resume_margin_bytes=0,
        replay_index_mode=mode,
        replay_index=str(root / "cache"),
    )
    previous = segment(recording, boundary - 1)
    previous.parent.mkdir(parents=True)
    shutil.copyfile(seed, previous)
    start = None
    frame_lag = []
    journal_lag = []

    def clock():
        if start is None:
            return boundary - 1
        return boundary + int((time.perf_counter() - start) * 1000)

    class MeasuredTape(Tape):
        def frame(self, t, *args):
            frame_lag.append(self.clock() - t)
            super().frame(t, *args)

    class MeasuredRecorder(Recorder):
        def _append(self, path, rows, *, start=False):
            super()._append(path, rows, start=start)
            now = clock()
            journal_lag.extend(
                now - row["t"]
                for row in rows
                if row["t"] >= boundary
                and row["type"] == "event"
                and row["event"]["kind"] == "price_change"
            )

    writer = MeasuredRecorder(recording, cfg)
    tape = MeasuredTape(cfg, writer, clock=clock)
    tape.write(clock(), "start")
    writer.start(started_ms=clock())
    tape.start()
    index = writer.auto_index
    inputs = rate * seconds
    concurrent = 0
    first_build = last_build = None
    raw = json.dumps(change())
    try:
        # Complete validation of the pre-existing hour before timing input.
        wait_for(lambda: writer.written is not None, timeout=60)
        tape.submit(tape.up, 0, "a", ["1"]).result(5)
        tape.submit(tape.frame, 0, "a", json.dumps(snapshot()))
        tape.submit(tape.checkpoint).result(5)
        frame_lag.clear()
        start = time.perf_counter()
        cpu = time.process_time()
        tape.submit(tape.tick).result(5)
        for i in range(0, inputs, 5):
            delay = start + i / rate - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            now = time.perf_counter()
            chunk = min(5, inputs - i)
            if index is not None and index.process is not None:
                first_build = first_build or now
                last_build = now
                concurrent += chunk
            for _ in range(chunk):
                tape.submit(tape.frame, 0, "a", raw)
        tape.submit(tape.tick).result(5)
    finally:
        tape.stop()
        writer.stop()
    wall = time.perf_counter() - start
    cpu_per_input = (time.process_time() - cpu) * 1e6 / inputs
    path = segment(recording, boundary)
    recorded = sum(
        row["type"] == "event" and row["event"]["kind"] == "price_change" for row in read(path)
    )
    status = index.status() if index is not None else None
    dropped = tape.counts["dropped_frames"]
    assert dropped == 0 and recorded == inputs and len(frame_lag) == inputs
    assert not writer.error and not writer.paused and not writer.overflow
    if index is not None:
        assert status["built"] == 1 and status["skipped"] == 0, status
        assert concurrent >= rate * 5, concurrent
    else:
        assert not (root / "cache").exists()

    def p99(values):
        return sorted(values)[(99 * len(values) - 1) // 100]

    return dict(
        mode=mode,
        inputs=inputs,
        recorded=recorded,
        dropped_frames=dropped,
        target_per_s=rate,
        actual_per_s=round(recorded / wall, 2),
        wall_s=round(wall, 3),
        cpu_us_per_input=round(cpu_per_input, 2),
        reader_high_water=tape.high_water,
        writer_high_water=writer.high_water,
        frame_p99_ms=p99(frame_lag),
        journal_p99_ms=p99(journal_lag),
        concurrent_inputs=concurrent,
        concurrent_s=round(last_build - first_build, 3) if concurrent else 0,
        closed_hour_bytes=seed.stat().st_size,
        recorded_bytes=path.stat().st_size,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--auto-index", action="store_true")
    parser.add_argument("--rate", type=int)
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--trials", type=int, default=1)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        if not args.auto_index:
            print(json.dumps(run(root, args.rate or 5000, args.seconds or 3), sort_keys=True))
            return
        boundary = time.time_ns() // 1_000_000 // HOUR * HOUR - HOUR
        seed = root / "hour.gz"
        make_hour(seed, boundary - HOUR, 1_200_000)
        for trial in range(args.trials):
            modes = ("off", "auto") if trial % 2 == 0 else ("auto", "off")
            for mode in modes:
                result = measure_index(
                    root / f"{mode}-{trial}",
                    seed,
                    boundary,
                    mode,
                    args.rate or 500,
                    args.seconds or 40,
                )
                print(json.dumps(dict(trial=trial + 1, **result), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
