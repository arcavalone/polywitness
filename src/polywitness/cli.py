import argparse
import json
import sys
from contextlib import nullcontext
from pathlib import Path

from . import __version__
from .config import INDEX_MODES, INDEX_WARNING, load
from .paths import home, replay_cache
from .wallet.comparison import MAX_CLOCK

WINDOWS = {"15m": 15, "1h": 60, "8h": 480}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="polywitness")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config")
    commands = parser.add_subparsers(dest="command", required=True)
    tape = commands.add_parser("tape").add_subparsers(dest="action", required=True)
    run = tape.add_parser("run")
    run.add_argument("--bind")
    run.add_argument("--port", type=int)
    run.add_argument("--top-n", type=int)
    run.add_argument("--slug", action="append")
    run.add_argument("--token", action="append")
    run.add_argument("--recording", type=Path)
    run.add_argument("--replay-index-mode", choices=INDEX_MODES, help=INDEX_WARNING)
    analyze = tape.add_parser("analyze")
    analyze.add_argument("path", nargs="?", type=Path)
    analyze.add_argument("--recording", type=Path)
    analyze.add_argument("--demo", action="store_true")
    analyze.add_argument("--out", type=Path, default=Path.cwd())
    analyze.add_argument("--cpu-budget-s", type=float, default=60)
    index = tape.add_parser(
        "index", help="Manage local replay indexes for live and closed hours."
    )
    actions = index.add_subparsers(dest="operation", required=True)
    mode = actions.add_parser("mode", help="Show the configured replay index mode and cache.")
    mode.add_argument("--recording", type=Path)
    for operation in ("build", "inspect", "verify", "remove"):
        sub = actions.add_parser(operation)
        if operation in ("build", "verify"):
            sub.add_argument("--recording", type=Path, required=True)
        sub.add_argument("--cache", type=Path, required=operation in ("inspect", "remove"))
        if operation in ("build", "remove"):
            sub.add_argument(
                "--hour",
                action="append",
                metavar="YYYY-MM-DDTHH",
                help=(
                    "Select a UTC hour. Repeat to select several. "
                    + (
                        "Defaults to all closed hours."
                        if operation == "build"
                        else "Defaults to all cached hours."
                    )
                ),
            )
    wallet = commands.add_parser("wallet").add_subparsers(dest="action", required=True)
    for action in ("collect", "summary", "verify", "ledger", "report"):
        sub = wallet.add_parser(action)
        sub.add_argument("address", nargs="?")
        sub.add_argument("--demo", action="store_true")
        if action in ("verify", "report"):
            sub.add_argument("--claimed-pnl", type=float)
            sub.add_argument(
                "--claim-timestamp",
                type=int,
                help=f"Unix seconds for --claimed-pnl (1 through {MAX_CLOCK})",
            )
            sub.add_argument(
                "--out",
                type=Path,
                required=action == "report",
                help="Folder for both receipts."
                if action == "verify"
                else "HTML file to write or replace. It contains the wallet address.",
            )
        if action == "ledger":
            sub.add_argument("--action", dest="kind", default="", metavar="ACTION")
            sub.add_argument("--search", default="", metavar="TEXT")
            sub.add_argument("--market", default="", metavar="CONDITION_ID")
            sub.add_argument(
                "--out", type=Path, required=True, help="CSV file to write or replace."
            )
        if action == "collect":
            sub.add_argument(
                "--page-size", type=int, help="Rows per cursor page (1 to 1000, default 1000)."
            )
            sub.add_argument(
                "--max-pages",
                type=int,
                help="Limit new pages per history per call, excluding the head check. The call that finishes both "
                "histories reads all quote snapshots in full.",
            )
    mcp = commands.add_parser("mcp")
    sources = mcp.add_mutually_exclusive_group()
    sources.add_argument("--tape-url")
    sources.add_argument("--recording", type=Path)
    dash = commands.add_parser("dash")
    dash.add_argument("--bind")
    dash.add_argument("--port", type=int)
    dash.add_argument(
        "--allow-collect",
        action="store_true",
        help="Let the page start and stop wallet collection, through a private link printed at "
        "startup. Public data is saved on this computer.",
    )
    dash.add_argument("--exit-after-ready", action="store_true", help=argparse.SUPPRESS)
    options = dash.add_mutually_exclusive_group()
    options.add_argument("--demo", action="store_true")
    options.add_argument("--tape-url")
    options.add_argument("--recording", type=Path)
    phone = commands.add_parser(
        "phone",
        help="Show the wallet page on your own paired phone for a limited time. It needs "
        "Tailscale on both devices. It only reads unless you add --allow-collect.",
    )
    phone.add_argument(
        "--for",
        dest="window",
        choices=WINDOWS,
        default="15m",
        help="How long the phone may connect. The default is 15m.",
    )
    phone.add_argument("--demo", action="store_true", help="Show made-up wallets only.")
    phone.add_argument("--forget", action="store_true", help="Forget the paired phone.")
    phone.add_argument("--recording", type=Path, help="Share one closed, indexed recording.")
    phone.add_argument(
        "--allow-collect",
        metavar="ADDRESS",
        help="Allow one collection of this Polymarket wallet for this window.",
    )
    args = parser.parse_args(argv)
    try:
        return dispatch(args)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        return 130


def dispatch(args):
    if args.command == "tape" and args.action == "run":
        import asyncio

        from .tape.app import serve

        flags = {
            "tape.port": args.port,
            "tape.bind": args.bind,
            "tape.replay_index_mode": args.replay_index_mode,
            "tape.discovery.top_n": args.top_n,
            "tape.discovery.watch_tokens": args.token,
            "tape.discovery.watch_slugs": args.slug,
        }
        settings = load(args.config, flags)["tape"]
        show_index_mode(settings["replay_index_mode"])
        asyncio.run(serve(settings, args.recording or home() / "tape"))
        return 0
    flags = {}
    if args.command == "wallet" and args.action == "collect":
        flags = {"wallet.page_size": args.page_size, "wallet.max_pages": args.max_pages}
    if args.command == "dash":
        flags = {"web.bind": args.bind, "web.port": args.port}
    cfg = load(args.config, flags)
    if args.command == "tape":
        if args.action == "index":
            return index_command(args, cfg["tape"])

        import tempfile

        from .demo.generate import recording
        from .tape.analyze import report_with_path

        with tempfile.TemporaryDirectory() if args.demo else nullcontext() as tmp:
            source = (
                recording(Path(tmp))
                if args.demo
                else args.recording or args.path or home() / "tape"
            )
            result, path = report_with_path(source, args.out, args.cpu_budget_s)
        if "message" in result:
            print(result["message"], file=sys.stderr)
        elif result["status"] != "complete":
            print(f"The analysis is incomplete: {result['reason']}.", file=sys.stderr)
        if path is not None:
            print(path)
        return 0 if result["status"] == "complete" else 2
    if args.command == "wallet":
        return wallet_command(args, cfg["wallet"])

    if args.command == "phone":
        try:
            from .connect import command
        except ModuleNotFoundError as exc:
            if exc.name != "polywitness.connect":
                raise
            raise RuntimeError("this copy of Polywitness has no phone connection") from None

        extras = {}
        if args.recording is not None:
            extras["recording"] = args.recording
        if args.allow_collect is not None:
            extras["address"] = args.allow_collect
        return command.main(home(), cfg, WINDOWS[args.window], args.forget, args.demo, **extras)

    from .tape.client import source

    tape = source(
        args.tape_url,
        args.recording,
        index=cfg["tape"]["replay_index"] or None,
        index_mode=cfg["tape"]["replay_index_mode"],
    )
    if args.command == "mcp":
        from .mcp.server import run
        from .mcp.tools import Tools

        return run(Tools(home(), tape, cfg["wallet"]["default_fee_rate"]))
    from .web.server import serve

    return serve(
        cfg["web"],
        home(),
        tape,
        args.demo,
        args.exit_after_ready,
        cfg["wallet"]["default_fee_rate"],
        (cfg["wallet"]["page_size"], cfg["wallet"]["max_pages"])
        if args.allow_collect
        else None,
    )


def show_index_mode(mode):
    print(f"Replay index mode is {mode}. {INDEX_WARNING}", file=sys.stderr, flush=True)


def existing(folder, what):
    if not Path(folder).is_dir():
        raise ValueError(f"no {what} at {folder}")
    return folder


def index_command(args, cfg):
    from .tape import index

    if args.operation == "mode":
        mode = cfg["replay_index_mode"]
        show_index_mode(mode)
        cache = replay_cache(args.recording or home() / "tape", cfg["replay_index"])
        report = dict(mode=mode, cache=str(cache))
    elif args.operation == "build":
        if cfg["replay_index_mode"] == "off":
            raise ValueError(
                "replay index mode is off: set replay_index_mode to manual or auto in "
                "polywitness.toml or POLYWITNESS_TAPE_REPLAY_INDEX_MODE to build an index"
            )
        existing(args.recording, "recording folder")
        try:
            report = index.build(
                args.recording,
                args.cache or replay_cache(args.recording, cfg["replay_index"]),
                args.hour,
                floor=cfg["disk_floor_bytes"] + cfg["disk_resume_margin_bytes"],
                progress=lambda message: print(message, file=sys.stderr, flush=True),
            )
        except index.SkippedHours:
            return 2
    elif args.operation == "remove":
        report = index.remove(existing(args.cache, "replay index"), args.hour)
    elif args.operation == "verify":
        cache = args.cache or replay_cache(args.recording, cfg["replay_index"])
        existing(args.recording, "recording folder")
        report = index.verify(args.recording, existing(cache, "replay index"))
    else:
        report = index.inspect(existing(args.cache, "replay index"))
    print(json.dumps(report))
    return 0


def wallet_command(args, cfg):
    import tempfile

    from .demo.generate import wallet
    from .wallet.client import PolymarketClient
    from .wallet.collector import collect, directory, read
    from .wallet.ledger import Ledger, newest_first
    from .wallet.report import render, write
    from .wallet.verify import verified_snapshot, verify

    if bool(args.address) == args.demo:
        raise ValueError("provide one address or --demo")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) if args.demo else home()
        address = wallet(root) if args.demo else args.address
        path = directory(root, address)
        if args.action == "verify":
            result = verify(
                root,
                address,
                args.claimed_pnl,
                cfg["default_fee_rate"],
                claim_timestamp=args.claim_timestamp,
            )
            write(result, args.out or path)
        elif args.action in ("ledger", "report"):
            from .tape.analyze import atomic

            if args.out.resolve().is_relative_to((home() / "wallets").resolve()):
                raise ValueError("--out must be outside the saved wallet folders")
            if args.action == "report":
                from .wallet.page import page

                result = verify(
                    root,
                    address,
                    args.claimed_pnl,
                    cfg["default_fee_rate"],
                    claim_timestamp=args.claim_timestamp,
                )
                atomic(args.out, page(result, synthetic=args.demo))
                print(
                    render(
                        dict(
                            path=str(args.out),
                            complete=result["complete"],
                            marked_net=result["mark_to_market_net"],
                            claim_check=result.get("claim_check"),
                        )
                    )
                )
                return 0
            receipt, activity = verified_snapshot(
                root, address, default_fee_rate=cfg["default_fee_rate"]
            )
            complete = receipt["coverage"]["activity"]["complete"]
            ledger = Ledger(newest_first(activity), complete)
            matched, data = ledger.csv(args.kind, args.search, args.market)
            atomic(args.out, data)
            result = dict(
                ledger=ledger.id,
                rows=len(ledger.rows),
                matched=matched,
                history_complete=complete,
                path=str(args.out),
            )
        elif args.action == "collect":
            result = (
                read(path, "meta")
                if args.demo
                else collect(
                    root, address, PolymarketClient(), cfg["page_size"], cfg["max_pages"]
                )
            )
        elif args.demo:
            result = verify(root, address)
        else:
            result = PolymarketClient().summary(address)
        print(render(result))
        return 0
