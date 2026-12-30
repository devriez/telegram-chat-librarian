"""Host health transitions using fake Docker output and a fake notifier."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import bot_health as monitor


class HealthTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "state"
        self.send = Mock(return_value=True)
        self.good = dict.fromkeys(monitor.LABELS, True)

    def tick(self, n=1, **failed):
        for _ in range(n):
            monitor.report(self.good | failed, self.send, self.path)

    def test_confirm_deduplicate_recover(self):
        self.tick(2, telegram=False)
        self.tick()
        self.tick(2, telegram=False, requests=False)
        self.send.assert_not_called()
        self.tick(4, telegram=False, requests=False)
        self.send.assert_called_once()
        self.assertIn("Telegram", self.send.call_args.args[0])
        self.assertIn("обработка", self.send.call_args.args[0])
        self.tick()
        self.send.assert_called_once()
        self.tick(4)
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("восстановлена", self.send.call_args.args[0])

    def test_hidden_dependencies_and_new_failures(self):
        self.tick(3, database=False)
        for _ in range(3):
            monitor.report({"docker": True, "container": False}, self.send, self.path)
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("PostgreSQL", self.send.call_args.args[0])
        self.tick(2, database=False)
        self.assertIn("PostgreSQL", self.send.call_args.args[0])
        self.assertNotIn("восстановлена", self.send.call_args.args[0])
        self.tick(2)
        self.assertIn("восстановлена", self.send.call_args.args[0])

    def test_retry_failed_notifications(self):
        self.send.side_effect = [False, True, False, True]
        self.tick(5, minilm=False)
        self.tick(4)
        self.assertEqual(self.send.call_count, 4)
        self.assertEqual(self.send.call_args_list[0], self.send.call_args_list[1])
        self.assertEqual(self.send.call_args_list[2], self.send.call_args_list[3])

    def test_container_selection_and_failures(self):
        bot = "abcdef123456 running False"
        job = "0123456789ab running True"
        with patch.object(monitor, "docker") as run:
            for rows in ("", job, bot + "\n" + bot):
                run.return_value = rows
                self.assertEqual(monitor.probe(), dict(docker=True, container=False))
            run.side_effect = [bot + "\n" + job, json.dumps(dict.fromkeys(monitor.CHECKS, True))]
            self.assertEqual(monitor.probe(), self.good)
            run.side_effect = [bot, '{"database":false,"token":"sensitive"}']
            self.assertEqual(
                monitor.probe(), dict(docker=True, container=True, probe=False, database=False)
            )
            run.side_effect = [bot, subprocess.TimeoutExpired("probe", 32)]
            self.assertFalse(monitor.probe()["probe"])
            run.side_effect = OSError("secret")
            self.assertEqual(monitor.probe(), {"docker": False})
