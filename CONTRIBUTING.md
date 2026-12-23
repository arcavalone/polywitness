# Contributing

Use CPython 3.14 in a virtual environment. On Windows create it with `py -3.14 -m venv .venv`. Activate the environment and run `python -m pip install -e ".[dev]"`.

Run all four checks before committing.

```sh
python -m unittest discover -s tests -t .
python -m tests.redgreen
ruff check .
ruff format --check .
```

Use LF endings and synthetic data only. Generate fixtures at runtime under temporary directories. Use decimal asset IDs up to twelve digits and slugs beginning with `demo-`. Construct addresses from a hex prefix, 36 zeros and four hex digits. Use 60 zeros for condition identifiers and hashes. Never commit captures or personal data.

Keep tests offline. Bind loopback on port zero. Child processes use the hidden subprocess flags from the test package. Set `POLYWITNESS_RELEASE=1` to run the full repository scrub. For additional checks, point `POLYWITNESS_SCRUB_EXTRA` to a local file with one regular expression per line.

Follow red-before-green for every fix. Add a firing test and a source replacement to `tests/redgreen.py`. Verify the replacement triggers an assertion with zero errors. Exercise neighboring orderings for concurrency changes and use a real clock as well as controlled times for deadlines. For load checks use `python -m tests.load_tape`.

Keep commits reviewable. Never force-push.
