import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polywitness.config import check_bind, load
from polywitness.paths import home


class Settings(unittest.TestCase):
    def test_guard(self):
        with socket.socket() as sock, self.assertRaisesRegex(AssertionError, "external"):
            sock.connect(("offline.invalid", 443))

    def test_bind_marker_lookup(self):
        env = {"POLYWITNESS_CONTAINER": "1"}
        with patch("sys.platform", "linux"):
            for host in ("localhost", "127.0.0.1", "::1"):
                self.assertEqual(check_bind(host, env, is_file=self.fail), host)
            with self.assertRaises(ValueError):
                check_bind("0.0.0.0", {}, is_file=self.fail)
            host = check_bind("0.0.0.0", env, is_file=lambda path: path == "/.dockerenv")
            self.assertEqual(host, "0.0.0.0")

    def test_layers(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "settings.toml"
            file.write_text("[tape.discovery]\ntop_n=3")
            key = "tape.discovery.top_n"
            env = {"POLYWITNESS_TAPE_DISCOVERY_TOP_N": "4"}
            for flags, values, wanted in [({}, {}, 3), ({}, env, 4), ({key: 5}, env, 5)]:
                self.assertEqual(
                    load(file, flags, values)["tape"]["discovery"]["top_n"], wanted
                )
            self.assertEqual(home({"POLYWITNESS_HOME": tmp}), Path(tmp))
            for bad in [
                "other=1",
                "[web]\nport=65536",
                "[tape]\nring_min=false",
                "[wallet]\ndefault_fee_rate=-1",
            ]:
                file.write_text(bad)
                with self.assertRaises(ValueError):
                    load(file)

    def test_capacity(self):
        with self.assertRaisesRegex(ValueError, "capacity"):
            load(overrides={"tape.max_conns": 1})
        self.assertEqual(load(env={})["tape"]["bba_grace_ms"], 1000)

    def test_wallet_pages(self):
        try:
            default = load(env={})["wallet"]["page_size"]
        except ValueError:
            self.fail("default page size invalid")
        self.assertEqual(default, 1000)
        for size in (1, 1000):
            try:
                value = load(overrides={"wallet.page_size": size})["wallet"]["page_size"]
            except ValueError:
                self.fail("valid cursor width rejected")
            self.assertEqual(value, size)
        for size in (0, 1001):
            with self.assertRaises(ValueError):
                load(overrides={"wallet.page_size": size})
