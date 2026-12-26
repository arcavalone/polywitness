"""Check the two watchdog regressions with the project's assertion-only runner."""

import unittest

from tests.redgreen import run


class ShutdownFaults(unittest.TestCase):
    def test_missing_guard_notification(self):
        run(
            (
                "watchdog leaves the guard waiting",
                "polywitness.connect.command",
                "watchdog",
                "request_stop()",
                "pass",
                "test_connect_serve.Sharing.test_sleep",
            )
        )

    def test_uninterrupted_wait(self):
        run(
            (
                "guard waits through a clock jump",
                "polywitness.connect.lifetime",
                "guard",
                "min(remaining, 0.5)",
                "remaining",
                "test_connect_lifetime.Lifetime.test_guard_rechecks_clock_after_sleep",
            )
        )
