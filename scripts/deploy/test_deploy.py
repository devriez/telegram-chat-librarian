import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import deploy as d

SHA = "a" * 40


class DeployTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(d, "STATE", Path(tmp.name)))
        self.run_data = dict(
            head_sha=SHA,
            head_branch="main",
            event="push",
            workflow_id=d.WORKFLOW,
            head_repository={"full_name": d.REPO},
            status="completed",
            conclusion="success",
            id=1,
        )
        self.jobs = [
            dict(name=name, head_sha=SHA, conclusion="success")
            for name in ("Python checks", "Bot image and PostgreSQL")
        ]

    def approved(self):
        with patch.object(
            d,
            "api",
            side_effect=[
                {"workflow_runs": [self.run_data]},
                {"jobs": self.jobs, "total_count": len(self.jobs)},
            ],
        ):
            return d.approved(SHA)

    def test_gate(self):
        self.assertTrue(self.approved())
        for key, value in (
            ("head_sha", "bad"),
            ("status", "queued"),
            ("conclusion", "failure"),
            ("event", "pull_request"),
            ("head_branch", "other"),
            ("workflow_id", 1),
        ):
            with patch.dict(self.run_data, {key: value}):
                self.assertFalse(self.approved())
        for status in ("skipped", "failure", None):
            with patch.dict(self.jobs[0], conclusion=status):
                self.assertFalse(self.approved())
        self.jobs.pop()
        self.assertFalse(self.approved())

    def test_rollback(self):
        d.save(d.CONFIG, "previous command")
        with patch.object(d, "activate", side_effect=[RuntimeError(), None]) as activate:
            with self.assertRaises(RuntimeError):
                d.switch(SHA, {"bot": "new"}, {"bot": "old"}, "new command")
            self.assertEqual((d.STATE / d.CONFIG).read_text(), "previous command")
            self.assertEqual(activate.call_args_list, [call({"bot": "new"}), call({"bot": "old"})])
            self.assertEqual((d.STATE / "failed").read_text(), SHA)
            self.assertFalse((d.STATE / "pending").exists())

    def test_changed_head(self):
        with (
            patch.object(d, "head", side_effect=[SHA, "b" * 40]),
            patch.object(d, "approved", return_value=True),
            patch.object(d, "run", return_value=SHA),
            patch.object(d, "digest", return_value=d.CONFIG_HASH),
            patch.object(d, "compose"),
            patch.object(d, "switch") as switch,
            patch.object(Path, "read_text", return_value=""),
        ):
            d.deploy()
            switch.assert_not_called()

    def test_no_redeploy(self):
        d.save("current", SHA)
        with patch.object(d, "head", return_value=SHA), patch.object(d, "approved") as gate:
            d.deploy()
            gate.assert_not_called()
