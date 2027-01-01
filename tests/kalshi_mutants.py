"""Single changes that the public market checks must reject by assertion."""


def case(label, target, before, after, test):
    module = "polywitness.web.server" if target.startswith("Lookup.") else "polywitness.kalshi"
    if target in ("Urllib.request", "parse_retry_after"):
        module = "polywitness.http"
    if target in ("samples", "DemoKalshi.read_at"):
        module = "polywitness.demo.kalshi"
    suite, method = test.split(".")
    return (
        "kalshi " + label,
        module,
        target,
        before,
        after,
        f"test_kalshi.{suite}.test_{method}",
    )


def web(label, before, after):
    return (
        "kalshi " + label,
        "tests.test_packaging",
        "src/polywitness/web/static/kalshi.html",
        before,
        after,
        "test_packaging.Package.test_kalshi_order",
    )


LIST = "KalshiClient.listing"
VIEW = "KalshiClient.view"
GET = "KalshiClient.get"
ROUTE = "Lookup.kalshi"
PAUSE = "Limits.pause_stops_a_view_in_progress"
ERROR = "Routes.errors_hide_upstream_text"

CASES = [
    *[
        (
            "kalshi documentation " + path + " " + phrase,
            "tests.test_packaging",
            path,
            phrase,
            "",
            "test_kalshi.Stays.test_documentation",
        )
        for path, phrase in [
            *(
                (path, phrase)
                for path in ("README.md", "CHANGELOG.md")
                for phrase in ("up to 50 markets per page", "not part of the Insights feature")
            ),
            ("README.md", "primary rules"),
            ("README.md", "secondary rules"),
            ("docs/ARCHITECTURE.md", "86,400 seconds"),
            ("docs/ARCHITECTURE.md", "without reading the body"),
        ]
    ],
    case(
        "reserved route",
        "check_ticker",
        "market and value.lower()",
        "False and value.lower()",
        "Wire.reserved",
    ),
    case("case sensitive route", "check_ticker", "value.lower()", "value", "Wire.reserved"),
    case("reserved filter", "check_ticker", "market and ", "", "Wire.reserved"),
    case(
        "read 429 body",
        GET,
        "skip_429_body=True",
        "skip_429_body=False",
        "Limits.loopback_pause",
    ),
    case(
        "always skip body", "Urllib.request", "skip_429_body and ", "", "Limits.loopback_pause"
    ),
    case(
        "discard late headers",
        "Urllib.request",
        "not received_429 and ",
        "",
        "Limits.loopback_pause",
    ),
    case(
        "deadline before pause",
        GET,
        "if reply.status == 429:",
        "time_left()\n        if reply.status == 429:",
        "Limits.late_pause",
    ),
    case("short retry cap", GET, ", cap=86400", "", "Limits.long_pause"),
    case("ignore retry cap", "parse_retry_after", "min(cap,", "min(900,", "Limits.long_pause"),
    case(
        "truncate trade time", "trades", "(stamp, tail)", '(stamp, "")', "Shapes.fraction_order"
    ),
    case("unstable fractional ties", "trades", '.rstrip("0")', "", "Shapes.fraction_order"),
    case(
        "duplicate fields",
        "Lookup.dispatch",
        "len(values) > 1",
        "False",
        "Routes.duplicate_fields",
    ),
    case(
        "too many fields",
        "Lookup.dispatch",
        "if not markets:",
        "if True:",
        "Routes.duplicate_fields",
    ),
    case(
        "changing demo time",
        "DemoKalshi.read_at",
        '"2027-01-01 12:00:00"',
        "KalshiClient.read_at(self)",
        "Demo.fixed_time",
    ),
    case(
        "scalar without ask",
        "samples",
        "index in (1, 2)",
        "index in (1, 2, 3)",
        "Demo.figures_agree",
    ),
    case(
        "wrong budget explanation",
        ROUTE,
        "so the read was not completed",
        "so Kalshi was not asked",
        "Limits.full_is_not_a_deadline",
    ),
    case(
        "invalid quote absent", "quote", "else None", 'else "none"', "Shapes.list_empty_sides"
    ),
    case(
        "refused cursor as filter", GET, ' and "cursor" not in query', "", "Routes.cursor_400"
    ),
    case(
        "unchecked no levels",
        "book",
        'levels(orders["no_dollars"])',
        'orders["no_dollars"]',
        "Shapes.bad_no",
    ),
    case(
        "unlimited list",
        GET,
        "limit=REPLY_BYTES",
        'limit=None if kind == "markets" else REPLY_BYTES',
        "Limits.list_cap",
    ),
    case("bad ticker wording", ROUTE, "A ticker has only", "Use", "Routes.parameters"),
    case(
        "unknown ticker wording", ROUTE, "It may be too new", "Too new", "Routes.unknown_ticker"
    ),
    case(
        "unknown filter wording", ROUTE, "Check the ticker", "Check it", "Routes.refused_filter"
    ),
    case("any status", LIST, 'status="open", ', "", "Wire.list_query"),
    case("no page limit", LIST, "limit=PAGE, ", "", "Wire.list_query"),
    case("combinations included", LIST, ', mve_filter="exclude"', "", "Wire.list_query"),
    case("ticker prefix", "check_ticker", "re.fullmatch", "re.match", "Wire.tickers"),
    case("cursor prefix", "valid_cursor", "re.fullmatch", "re.match", "Routes.cursor_refused"),
    case(
        "missing market ignored", VIEW, "if data is None:", "if False:", "Routes.unknown_ticker"
    ),
    case(
        "pause reads body",
        GET,
        "parse_retry_after(reply.headers, cap=86400)",
        "parse_retry_after(reply.headers, reply.body, cap=86400)",
        "Limits.pause_after_429",
    ),
    case("ignore rate limit", GET, "reply.status == 429", "False", "Limits.pause_after_429"),
    case(
        "charge while paused",
        GET,
        "self.check_pause()\n        self.budget",
        "self.budget",
        PAUSE,
    ),
    case("send after pause starts", GET, "self.check_pause()\n        reply", "reply", PAUSE),
    case(
        "shorten pause",
        GET,
        "max(self.until, now + delay)",
        "now + delay",
        "Limits.pause_keeps_the_later_end",
    ),
    case("free reads", GET, "self.budget.spend(1)", "pass", "Limits.spacing"),
    case("unbounded reply", GET, "limit=REPLY_BYTES", "limit=None", "Limits.reply_cap"),
    case(
        "floating ask",
        "ask",
        'format(Decimal(1) - Decimal(opposite[0][0]), "f")',
        "str(1 - float(opposite[0][0]))",
        "Shapes.derived_asks",
    ),
    case(
        "same side ask", "book", "ask(no), ask(yes)", "ask(yes), ask(no)", "Shapes.derived_asks"
    ),
    case("empty ask at par", "ask", '"none"', '"1"', "Shapes.empty_book"),
    case(
        "unsorted bids",
        "levels",
        "return sorted(",
        "return side or sorted(",
        "Shapes.best_is_highest",
    ),
    case(
        "asks on any market",
        "book",
        'row.get("market_type") == "binary" and unit and Decimal(unit) == 1',
        "True",
        "Shapes.asks_only_for_dollar_binaries",
    ),
    case("ignore size", "quote", "Decimal(size) == 0", "False", "Shapes.list_empty_sides"),
    case("ignore price", "quote", "0 < Decimal(price) < 1", "True", "Shapes.list_empty_sides"),
    case(
        "ignore event",
        "summary",
        "if event and",
        "if False and",
        "Shapes.rows_outside_the_event",
    ),
    case("wrong market", VIEW, 'row["ticker"] != ticker', "False", "Shapes.market_must_match"),
    case(
        "wrong trades",
        "trades",
        'row["ticker"] != ticker',
        "False",
        "Shapes.trades_of_another_market",
    ),
    case("old taker", "trades", "taker_outcome_side", "taker_side", "Shapes.trades"),
    case("oldest first", "trades", "reverse=True", "reverse=False", "Shapes.trades"),
    case(
        "keep controls",
        "plain",
        ' if not unicodedata.category(c).startswith("C")',
        "",
        "Shapes.hostile_text",
    ),
    case("drop breaks", "plain", '" ".join(value.split())', "value", "Shapes.hostile_text"),
    case("unset year", "timestamp", " or stamp.year < 2000", "", "Shapes.times"),
    case("raw list error", LIST, 'with usable("Kalshi"):', "if True:", ERROR),
    case("raw market error", VIEW, 'with usable("Kalshi"):', "if True:", ERROR),
    case(
        "full escapes",
        ROUTE,
        "except Full:",
        "except Full:\n            raise",
        "Limits.full_is_not_a_deadline",
    ),
    case(
        "pause escapes",
        ROUTE,
        "except Limited as exc:",
        "except Limited as exc:\n            raise",
        "Limits.pause_after_429",
    ),
    case("demo reads", ROUTE, "app.kalshi[demo]", "app.kalshi[0]", "Demo.sends_nothing"),
    case(
        "file write",
        GET,
        "time_left()\n",
        """time_left()
        import os
        with open(os.devnull, "wb") as sink:
            sink.write(reply.body)
""",
        "Stays.nothing_written",
    ),
    case(
        "print body",
        GET,
        "time_left()\n",
        "time_left()\n        print(reply.body[:50])\n",
        "Stays.nothing_printed",
    ),
    web("late list", "turn !== listTurn", "false"),
    web("late list error", "listTurn !== turn", "false"),
    web("late list unlock", "turn === listTurn", "true"),
    web("late market", "turn !== marketTurn", "false"),
    web("late market error", "marketTurn !== turn", "false"),
    web("late market unlock", "turn === marketTurn", "true"),
    web(
        "cancelled market stays busy",
        "++marketTurn;\n  el('market').setAttribute('aria-busy', 'false');",
        "++marketTurn;",
    ),
    web("title markup", "button.textContent = row.title", "button.innerHTML = row.title"),
    web("rounded bid", "price(row.yes_bid)", "price(Number(row.yes_bid))"),
    web("edited filter", "...filter, cursor", "...criteria(), cursor"),
    web("repeated page", "before === seen.size", "false"),
    web("fixed trade count", "Kalshi has more trades than the ones shown here.", "Only 50."),
    web("no final page", "Kalshi has no more markets to list.", "Repeated."),
    web("stop on empty", "!data.rows.length && !cursors.has(next)", "false"),
    web("empty first page is final", "next && !data.rows.length", "more && !data.rows.length"),
    web("forget cursor", "if (more) cursors.add(next);", ""),
    web("repeat cursor", "|| cursors.has(next)", ""),
    web("demo attribution", "data.demo ?", "false ?"),
    web("demo lag", "clock(data.read_at) + '.' :", "clock(data.read_at) + '. lag' :"),
    web("demo notice", "Synthetic demo.", "Live."),
    web("hide demo", "hidden = !data.demo", "hidden = true"),
    web("empty trade table", "if (!trades.rows.length)", "if (false)"),
    web("ignore more trades on empty page", "trades.more ?", "false ?"),
    web("lost refresh failure", "text('refreshError', message);", ""),
    web(
        "double announcement",
        'id="refreshError" aria-hidden="true"',
        'id="refreshError" role="status"',
    ),
    web("old refresh failure", "text('refreshError', '');\n    say", "say"),
    web("other market failure", "text('refreshError', '');\n    listMessage", "listMessage"),
    web("refresh twice", "el('market').getAttribute('aria-busy') !== 'true'", "true"),
    web("disable refresh", "say('Loading market…');", "el('refresh').disabled = true;"),
    web("rules label", "Primary rules from Kalshi", "Rules text from Kalshi"),
    web("missing secondary note", "secondary rules", "rules"),
    web("spaces in filter", "value.trim()", "value"),
    web("lost retry", "if (error.reason === 'cursor_refused')", "if (true)"),
    web(
        "no first retry",
        "el('refresh').hidden = false;",
        "el('refresh').hidden = !el('figures').children.length;",
    ),
    web("refresh with no figures", "el('figures').children.length ?", "refresh ?"),
    web("missing units", "Volume (contracts)", "Volume"),
    web("focus last market", "firstAdded ??=", "firstAdded ="),
    web("no focus fallback", "firstAdded ?? el('times')", "firstAdded ?? el('more')"),
    web("steal focus", "document.activeElement === el('more')", "true"),
    web("times unreachable", 'id="times" tabindex="-1"', 'id="times"'),
    web("missing ticker label", '<label for="kind">Ticker type</label>', ""),
    web("wrong list ask", "price(row.yes_ask)", "price(row.last)"),
    web("wrong list last", "price(row.last)", "price(row.yes_bid)"),
    web("wrong list volume", "show(row.volume_24h)", "show(row.closes)"),
    web("wrong list close", "show(row.closes)", "show(row.volume_24h)"),
    web("wrong yes ask", "book.yes_ask]", "book.no_ask]"),
    web("wrong no ask", "book.no_ask]", "book.yes_ask]"),
    web("wrong yes bids", "'Yes bids', book.yes", "'Yes bids', book.no"),
    web("wrong no bids", "'No bids', book.no", "'No bids', book.yes"),
    web("wrong volume", "market.volume]", "market.volume_24h]"),
    web("wrong daily volume", "market.volume_24h]", "market.volume]"),
    web("wrong interest", "market.open_interest", "market.volume"),
    web("wrong opening", "market.opens", "market.closes"),
    web("wrong closing", "market.closes", "market.opens"),
    web("wrong last", "price(market.last)", "price(market.volume)"),
    web("wrong taker", "show(row.taker)", "show(row.count)"),
    web("wrong trade price", "price(row.price)", "price(row.count)"),
    web("wrong trade count", "show(row.count)", "show(row.price)"),
    web("wrong trade time", "append(row.time", "append(row.count"),
    web("missing block", "row.block ?", "false ?"),
    web("hidden refresh", "el('refresh').hidden = false;", "el('refresh').hidden = true;"),
    web("automatic live", "if (mode.demo)", "if (true)"),
    web(
        "same market late",
        "turn !== marketTurn",
        "turn !== marketTurn && data.market.ticker !== ticker",
    ),
    web("missing button", "const name = [button];", "const name = [];"),
    (
        "kalshi script error called assertion",
        "tests.test_packaging",
        "Package.check_page",
        "raise RuntimeError(",
        "raise AssertionError(",
        "test_kalshi.Stays.test_script_errors",
    ),
    web("lost focus", "opener.focus();", ""),
]
