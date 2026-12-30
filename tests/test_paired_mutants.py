"""Each paired-window regression must cause an assertion failure."""

import unittest

from tests import test_connect
from tests.redgreen import run


@unittest.skipUnless(test_connect.Session, "requires connect")
class PairedFaults(unittest.TestCase):
    def test_boundaries(self):
        session = "polywitness.connect.session"
        paired = "polywitness.web.paired"
        for label, module, target, before, after, test in (
            (
                "poll keeps phone awake",
                session,
                "Session.begin",
                "if not polling:",
                "if True:",
                "Control.test_idle_and_stop",
            ),
            (
                "offers another start after failure",
                paired,
                "Window.control",
                "if job:",
                'if job and job["state"] != "failed":',
                "Control.test_failed_start_is_spent",
            ),
            (
                "confirmation survives unlock",
                paired,
                "Window.control",
                "unlock = session.unlock_number",
                "unlock = 0",
                "Control.test_confirmation_bound_to_unlock",
            ),
            (
                "stops with access still live",
                session,
                "Session.end",
                "self._drop()",
                "pass",
                "Control.test_window_end",
            ),
            (
                "reader enables automatic build",
                paired,
                "RecordingView.__init__",
                'index_mode="manual"',
                'index_mode="auto"',
                "Replay.test_read_only",
            ),
        ):
            with self.subTest(label=label):
                run((label, module, target, before, after, "test_paired." + test))
