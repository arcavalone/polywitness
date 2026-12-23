"""Each address or decoder guard must fail a block test by assertion."""


def mutation(label, function, before, after, test):
    return (
        label,
        "polywitness.tape.index_blocks",
        function,
        before,
        after,
        "tape.test_index_blocks.Blocks.test_" + test,
    )


CASES = [
    mutation(
        "accept an unsealed gzip member",
        "_pieces",
        "decoder is not None or ",
        "",
        "damaged_gzip",
    ),
    mutation(
        "ignore a short source range",
        "_pieces",
        " or (limit is not None and pos < limit)",
        "",
        "range_lengths",
    ),
    mutation(
        "strip zero padding before the first gzip header",
        "_pieces",
        "if pos > len(pending):",
        "if True:",
        "damaged_gzip",
    ),
    mutation(
        "inflate an entire member in a single step",
        "_pieces",
        "decoder.decompress(pending, CHUNK)",
        "decoder.decompress(pending)",
        "large_member_does_not_require_unbounded_inflate_or_skip",
    ),
    mutation(
        "seek from the start of an oversized member",
        "_block",
        " and skip < TARGET",
        "",
        "large_member_does_not_require_unbounded_inflate_or_skip",
    ),
    mutation(
        "copy a member just under the limit",
        "build_blocks",
        "member_size >= MEMBER",
        "member_size >= MEMBER - CHUNK",
        "member_limit_is_exact",
    ),
    mutation(
        "copy a member that one flush can produce",
        "build_blocks",
        "member_size >= MEMBER",
        "member_size >= TARGET",
        "single_member",
    ),
    mutation(
        "omit deadline checks between pieces",
        "_pieces",
        "check()",
        "pass",
        "deadline_between_reads",
    ),
    mutation(
        "admit an oversized recording row",
        "build_blocks",
        "> MAX_LINE:",
        "> MAX_LINE + 1:",
        "invalid_line",
    ),
    mutation(
        "admit a torn final row",
        "build_blocks",
        "if cut != len(buf):",
        "if False:",
        "invalid_line",
    ),
    mutation(
        "ignore the declared decoded block size",
        "read_block",
        "len(data) != size or ",
        "",
        "range_lengths",
    ),
    mutation(
        "parse different block bytes after verification",
        "read_block",
        " or hashlib.sha256(data).hexdigest() != digest",
        "",
        "changed_bytes",
    ),
]
for guard in (
    'kind not in ("raw", "gzip", "copy")',
    "offset < 0",
    "stored <= 0",
    "not 0 <= skip < TARGET",
    "not 0 < size <= MAX_BLOCK",
):
    CASES.append(
        mutation(
            f"ignore invalid block address ({guard})",
            "read_block",
            guard,
            "False",
            "damaged_directory",
        )
    )
