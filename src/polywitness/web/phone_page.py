"""Derive the read-only phone page from the desktop audit at startup."""

import re


def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError("Unexpected desktop audit layout")
    return text.replace(before, after)


def shared(script):
    kept = []
    omit = False
    pairs = 0
    for line in script.splitlines(keepends=True):
        if line.strip() == "// desktop only":
            if omit:
                raise ValueError("Nested desktop marker")
            omit = True
        elif line.strip() == "// end desktop only":
            if not omit:
                raise ValueError("Unmatched desktop marker")
            omit = False
            pairs += 1
        elif not omit:
            kept.append(line)
    if omit or not pairs:
        raise ValueError("Missing desktop marker")
    return "".join(kept)


def build(page, adapter):
    head, script, _ = re.split(r"<script>\n|</script>\n", page)
    if page.count("<script") != 1:
        raise ValueError("Unexpected audit script")
    css, body = head.split("<body>")
    style = css[css.index("<style>") : css.index("</style>") + 8]
    body = once(body, "Market terminal", "Saved audit")
    body = once(body, "Local · Read only", "Read only")
    body = re.sub(
        r'<div class="pages"[^>]*>.*?</div>',
        '<button id="backWallet" type="button">Back to wallet</button><button id="lock" type="button">Lock</button>',
        body,
        flags=re.S,
    )
    if 'id="backWallet"' not in body or "href=" in body:
        raise ValueError("Unexpected audit links")
    code = shared(script)
    code = once(
        code, "titles.get(m.title) > 1 ?", "m.shared_title || titles.get(m.title) > 1 ?"
    )
    code = once(
        code,
        "text('matches', error.message);",
        """offerRetry(el('matches'), error.message, () => loadRows(offset));""",
    )
    code = once(
        code,
        "appearance(systemDark.matches)",
        """appearance(document.documentElement.getAttribute('data-theme') !== 'light')""",
    )
    code = once(
        code,
        "(grouped.get(label) || 0) + 1",
        "(grouped.get(label) || 0) + (warning.count || 1)",
    )
    code = once(
        code,
        "markets = {rows, converted:",
        "markets = {rows, total: detail?.markets_total, converted:",
    )
    code = once(
        code,
        "'Largest gains and losses first. '",
        "(markets.total > 500 ? '500 largest of ' + count.format(markets.total) + ' markets. ' : 'Largest gains and losses first. ')",
    )
    code = once(
        code, "async function loadRows(offset)", "async function loadRows(offset, retry = true)"
    )
    code = once(
        code,
        "if (request !== ledgerRequest) return;",
        """if (request !== ledgerRequest) return;
    if (retry && error.reason === 'ledger_gone') return reopen(source, offset);""",
    )
    code = "window.phone.prepare(() => {\n" + code + "\n" + adapter + "\n});\n"
    if re.search(
        r"setInterval\s*\(|Storage|location\.|history\s*\.|fetch\s*\(|createObjectURL|onhashchange",
        code,
    ):
        raise ValueError("Desktop-only operation in phone script")
    return style + body, code
