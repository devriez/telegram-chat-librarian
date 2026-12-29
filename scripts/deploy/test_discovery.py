"""Offline checks for catalogue boundaries and private delivery."""

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import discovery as d


class DiscoveryTests(TestCase):
    def test_only_same_origin_document_paths(self):
        html = """
        <a href="__42.html?view=1#note">§ 42 <span>Example</span></a>
        <a href="https://elsewhere.invalid/estg/__43.html">Wrong host</a>
        <a href="http://www.gesetze-im-internet.de/estg/__44.html">HTTP</a>
        <a href="/sgb_2/__45.html">Different law</a>
        """
        self.assertEqual(
            d.documents("estg", html),
            {"https://www.gesetze-im-internet.de/estg/__42.html": "§ 42 Example"},
        )
        with self.assertRaises(ValueError):
            d.documents("BA", '<a href="/datei/example.pdf">Unrelated</a>')
        self.assertEqual(len(d.documents("BA", '<a href="/datei/example.pdf">Anlage EKS</a>')), 1)

    def test_baseline_retry_removed_link_and_deduplication(self):
        send = Mock(return_value=False)
        old = {"https://example.invalid/a": "Old"}
        new = {"https://example.invalid/b": "New"}
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(d, "CATALOGUES", {"demo": ()}),
            patch.object(d.time, "sleep"),
            patch.object(d, "fetch", side_effect=[old, OSError(), new, old, new]),
        ):
            state = Path(temp) / "seen.json"
            self.assertTrue(d.check(send, state))
            self.assertFalse(d.check(send, state))
            send.assert_not_called()
            self.assertFalse(d.check(send, state))
            send.assert_called_once()
            self.assertIn("https://example.invalid/b", send.call_args.args[0])
            self.assertNotIn("Old", send.call_args.args[0])
            send.return_value = True
            self.assertTrue(d.check(send, state))
            self.assertTrue(d.check(send, state))
            self.assertEqual(send.call_count, 2)
