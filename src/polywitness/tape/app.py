import asyncio
import logging
import signal
import threading
import time

from ..http import guard
from .api import API, Server
from .core import Tape
from .discovery import Discovery
from .feed import ENDPOINT, Feed
from .recorder import Recorder, archive_old
from .replay import Replay
from .restlane import Lane


async def serve(settings, root):
    writer = Recorder(root, settings)
    try:
        await _serve(settings, root, writer)
    finally:
        writer.stop()


async def _serve(settings, root, writer):
    guard(ENDPOINT)
    tape = Tape(settings, writer)
    feed = Feed(tape)
    discovery = Discovery(settings, Lane())
    replay = Replay(
        root,
        settings["replay_timeout_s"],
        writer,
        index=settings["replay_index"] or None,
        index_mode=settings["replay_index_mode"],
    )
    api = API(tape, replay)
    server = Server((settings["bind"], settings["port"]), api, settings["http_slots"])
    started = tape.clock()
    try:
        tape.write(started, "start")
        writer.start(started_ms=started)
        tape.start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
    except BaseException:
        server.server_close()
        raise
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    async def update():
        while not stop.is_set():
            try:
                with tape.lock:
                    resolved = [a for a, b in tape.books.items() if b.resolved]
                wanted = await discovery.refresh(time.time(), resolved)
                for s in feed.shards:
                    for asset in s.wanted - wanted.keys():
                        feed.drop(asset)
                for asset, meta in wanted.items():
                    await asyncio.wrap_future(tape.submit(tape.track, asset, meta))
                    feed.add(asset)
                feed.start()
            except (OSError, ValueError, RuntimeError) as exc:
                logging.getLogger("polywitness").warning("discovery %s", exc)
            await asyncio.sleep(60)

    task = asyncio.create_task(update())
    next_cp = next_archive = 0
    try:
        while not stop.is_set():
            await asyncio.wrap_future(tape.submit(tape.tick))
            now = time.monotonic()
            if now >= next_cp:
                await asyncio.wrap_future(tape.submit(tape.checkpoint))
                next_cp = now + 10
            if now >= next_archive:
                await asyncio.to_thread(archive_old, root, tape.clock())
                next_archive = now + 3600
            with tape.lock:
                for s in feed.shards:
                    for asset in s.sent & s.wanted:
                        book = tape.books[asset]
                        if book.synced and (
                            book.dirty
                            or (book.pending is not None and tape.clock() - book.pending > 250)
                        ):
                            s.refresh.add(asset)
            await asyncio.sleep(0.2)
    finally:
        try:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await feed.close()
            server.shutdown()
            server.server_close()
            tape.stop()
        finally:
            writer.stop()
