"""Offline crash, retry and notification tests. Never call a live service."""
import importlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

s = importlib.import_module("oracle-a1-server")

class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.armed = self.root / "armed"
        self.armed.touch()
        self.path = self.root / "state.json"
        s.atomic(self.path, {"phase": "ready"})
        for mod, name in [(s, "config"), (s.a, "acquire"), (s, "verify"),
                          (s, "previous_email"), (s, "send_success")]:
            p = patch.object(mod, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.previous_email.return_value = None
        self.verify.return_value = "UK-LONDON-1-AD-3"
        self.send_success.return_value = "test-email"

    def run_once(self):
        s.run(self.root, self.armed)

    def state(self):
        return json.loads(self.path.read_text())

    def test_standby(self):
        self.armed.unlink()
        self.run_once()
        self.acquire.assert_not_called()

    def test_missing_state_fails_closed(self):
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.run_once()
        self.acquire.assert_not_called()

    def test_crash_marker_blocks_launch(self):
        s.atomic(self.path, {"phase": "submitting"})
        self.run_once()
        self.acquire.assert_not_called()

    def test_capacity_cooldown(self):
        self.acquire.return_value = ("no_capacity", None)
        self.run_once()
        self.run_once()
        self.acquire.assert_called_once()
        self.assertEqual(self.state()["phase"], "retry")
        self.send_success.assert_not_called()

    def test_provider_cooldown(self):
        self.acquire.return_value = ("rate_limited", 3600)
        self.run_once()
        self.run_once()
        self.acquire.assert_called_once()
        self.assertGreater(self.state()["retry_at"], s.time.time() + 3500)

    def test_uncertain_launch_never_repeated(self):
        self.acquire.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_once()
        self.run_once()
        self.acquire.assert_called_once()
        self.send_success.assert_not_called()

    def test_one_verified_success(self):
        self.acquire.return_value = ("accepted", "test-receipt")
        self.run_once()
        self.run_once()
        self.acquire.assert_called_once()
        self.verify.assert_called_once()
        self.send_success.assert_called_once()
        self.assertEqual(self.state()["phase"], "notified")

    def test_failed_verify_no_notification(self):
        self.acquire.return_value = ("accepted", "test-receipt")
        self.verify.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_once()
        self.run_once()
        self.acquire.assert_called_once()
        self.send_success.assert_not_called()

    def test_previous_email_suppresses_send(self):
        self.acquire.return_value = ("accepted", "test-receipt")
        self.previous_email.return_value = "already-accepted"
        self.run_once()
        self.send_success.assert_not_called()
        self.assertEqual(self.state()["phase"], "notified")

    def test_ambiguous_email_never_repeated(self):
        self.acquire.return_value = ("accepted", "test-receipt")
        self.send_success.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_once()
        self.run_once()
        self.send_success.assert_called_once()
        self.acquire.assert_called_once()

if __name__ == "__main__":
    unittest.main()
