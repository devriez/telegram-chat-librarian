"""Offline checks for progress, synthetic model probes and stalled futures."""

import json
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.librarian.telegram import health


class CollectorHealth(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "health.json"
        self.clock = self.enterContext(patch.object(health.time, "monotonic", return_value=100))
        self.recorder = health.Progress(self.path)

    def test_idle_chat_and_storage_failure(self):
        self.assertFalse(health.progress(self.path)["telegram"])
        self.recorder.polled()
        self.recorder.storage(False)
        self.assertFalse(health.progress(self.path)["storage"])
        self.recorder.storage(True)
        self.clock.return_value = 190
        self.assertTrue(all(health.progress(self.path).values()))
        self.clock.return_value = 191
        self.assertFalse(health.progress(self.path)["telegram"])
        self.recorder.polled()
        self.assertTrue(all(health.progress(self.path).values()))
        self.assertEqual(json.loads(self.path.read_text())["stored"], 100)

    def test_late_answer_after_delivery_timeout(self):
        answer = Future()
        delivery = Future()
        self.recorder.track(answer)
        self.recorder.track(delivery)
        delivery.set_result("private")
        self.clock.return_value = 191
        self.recorder.polled()
        self.assertFalse(health.progress(self.path)["requests"])
        answer.set_result("private")
        self.recorder.track(answer)
        self.assertTrue(health.progress(self.path)["requests"])
        self.assertNotIn("private", self.path.read_text())

    def test_snapshot_failure_and_dependency_isolation(self):
        self.path.write_text("invalid")
        with (
            patch.object(health, "STATUS", self.path),
            patch.dict(
                health.os.environ,
                CHAT_BOT_DB_HOST="fixture",
                MINILM_SOCKET="fixture",
                REDACTION_SOCKET="fixture",
            ),
            patch.object(health, "psql", return_value="1") as sql,
            patch.object(health, "clean", side_effect=OSError("sensitive")),
            patch.object(health.minilm, "encode", return_value=[[1]]) as encode,
        ):
            self.assertEqual(health.probe(), dict(database=True, redactor=False, minilm=True))
            sql.assert_called_once_with("SELECT 1")
            encode.assert_called_once_with(health.SAMPLE)
        with patch.dict(health.os.environ, clear=True), patch.object(health, "psql") as sql:
            self.assertFalse(any(health.probe().values()))
            sql.assert_not_called()
