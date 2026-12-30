"""Start a time-limited view for a single enrolled phone."""

import os
import queue
import sys
import tempfile
import threading
import time
from pathlib import Path

from .phone import Store
from .serve import Ended, Problem, Runner, Serve


def watchdog(session, halt, wall=time.time, *, request_stop=None):
    try:
        previous = wall()
        while not halt.wait(0.5):
            current = wall()
            if abs(current - previous) > 60:
                break
            previous = current
            session.tick()
            if session.ended:
                break
    finally:
        session.end()
        halt.set()
        if request_stop is not None:
            request_stop()


def keyboard(events):
    try:
        while raw := os.read(sys.stdin.fileno(), 512):
            events.put(raw.decode(errors="ignore").strip())
    finally:
        events.put("end")


def terminal(session, serve, halt, events):
    from .session import Denied

    print("Private wallet view:", serve.origin, flush=True)
    print("Keep this terminal open. Type end or press Ctrl+C to stop.", flush=True)
    if not session.phone:
        print("Pairing code (90 seconds):", session.pair(), flush=True)
    last = None
    shown = None
    awaiting = False
    while not halt.is_set():
        if not serve.alive():
            session.tick()
            if session.ended:
                return
            raise Problem("Private sharing stopped.")
        try:
            line = events.get(timeout=0.25)
        except queue.Empty:
            line = ""
        if line.lower() == "end":
            return
        messages = []
        with session.lock:
            session.tick()
            if session.ended:
                return
            minutes = int((session.until - session.now() + 59) // 60)
            if last != minutes:
                messages.append(f"{minutes} minutes remaining.")
                last = minutes
            if awaiting and not session.provisional:
                messages.append("Paired." if session.phone else "Pairing did not finish.")
                session.pairing_failed = False
                awaiting = False
            if session.match:
                if shown != session.match:
                    shown = session.match
                    messages.append(
                        "Type the 8 characters shown on your phone, or no to refuse."
                    )
                elif line:
                    try:
                        session.confirm(line)
                    except Denied:
                        messages.append("Pairing refused.")
                    else:
                        awaiting = True
                        messages.append(
                            "Unlock on the phone within 90 seconds to finish pairing."
                        )
            elif not session.phone and not session.code:
                if line.lower() == "pair":
                    messages.append(f"Pairing code (90 seconds): {session.pair()}")
                    shown = None
                elif shown != "expired":
                    shown = "expired"
                    messages.append("Type pair to request another code.")
        for message in messages:
            print(message, flush=True)


def run_window(dashboard, session, serve, server, events=None):
    halt = threading.Event()
    timer = threading.Thread(
        target=watchdog,
        args=(session, halt),
        kwargs={"request_stop": serve.request_stop},
        daemon=True,
    )
    listener = threading.Thread(target=server.serve_forever, daemon=True)
    try:
        timer.start()
        serve.start(server.server_port, deadline=session.until)
        listener.start()
        if events is None:
            events = queue.Queue()
            threading.Thread(target=keyboard, args=(events,), daemon=True).start()
        terminal(session, serve, halt, events)
    finally:
        session.end()
        halt.set()
        try:
            serve.stop()
        finally:
            try:
                if listener.is_alive():
                    server.shutdown()
            finally:
                server.server_close()
        if session.pairing_failed:
            print("Pairing did not finish.", flush=True)


def main(root, settings, minutes, forget, demo, *, recording=None, address=None):
    store = Store(root)
    try:
        if (demo or forget) and (address is not None or recording is not None):
            raise Problem("Use --demo and --forget without recording or collection options.")
        if forget:
            store.delete()
            print("Phone credential removed.")
            return 0
        from ..web.server import Dashboard
        from .server import adapter
        from .session import Session

        if minutes not in (15, 60, 480):
            raise Problem("Choose 15 minutes, 1 hour or 8 hours.")
        from ..wallet.normalize import normalize_address
        from ..web.paired import RecordingView

        if address is not None:
            address = normalize_address(address)
        replay = None
        if recording is not None:
            print(
                "Checking five seconds of stability, the index and the full catalogue…",
                flush=True,
            )
            try:
                replay = RecordingView(recording, settings["tape"])
            except OSError, ValueError:
                print("Continuing without replay. Use a closed recording and enable its index.")
                print(
                    "Build it on this computer with polywitness tape index build --recording DIR"
                )
        serve = Serve(Runner())
        origin = serve.inspect()
        session = Session(time.monotonic, minutes * 60, store, serve.rp, origin)
        with tempfile.TemporaryDirectory() as tmp:
            dashboard = Dashboard(
                Path(tmp) if demo else root,
                tmp,
                demo=demo,
                fee=settings["wallet"]["default_fee_rate"],
            )
            dashboard.paired.replay = replay
            if address:
                print(f"Phone can collect {address} once. Locking leaves it running.")
                dashboard.paired.enable_collection(dashboard, address, settings["wallet"])
                session.on_end = dashboard.audits.collections.stop
            try:
                server = adapter(dashboard, session, serve.host, origin)
                run_window(dashboard, session, serve, server)
            finally:
                session.end()
                if dashboard.audits.collections:
                    dashboard.audits.collections.close()
    except ModuleNotFoundError as exc:
        if exc.name != "cryptography":
            raise
        print("Phone support requires the optional polywitness[connect] package.")
        return 1
    except KeyboardInterrupt, Ended:
        pass
    except (ValueError, Problem, OSError) as exc:
        print(f"Phone access unavailable: {exc}")
        return 1
    print("Phone access ended.")
    return 0
