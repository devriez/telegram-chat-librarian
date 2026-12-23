"""Check the local configuration without reading real credentials."""

import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import embedding_usage
import embeddings
import settings
import subq_usage


class SettingsTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        self.enterContext(patch.object(settings, "ROOT", self.root))
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def test_environment_overrides_file_even_when_empty(self):
        (self.root / ".env").write_text("VOYAGE_API_KEY='local=value'\n", encoding="utf-8")
        self.assertEqual(embeddings.api_key(), "local=value")
        os.environ["VOYAGE_API_KEY"] = "override"
        self.assertEqual(embeddings.api_key(), "override")
        os.environ["VOYAGE_API_KEY"] = ""
        with self.assertRaises(embedding_usage.EmbeddingError):
            embeddings.api_key()

    def test_zero_limits_from_file_apply_to_standalone_commands(self):
        (self.root / ".env").write_text(
            "VOYAGE_TOKEN_LIMIT=0\nSUBQ_BUDGET_USD=0\n", encoding="utf-8"
        )
        self.assertEqual(embedding_usage.limit(), 0)
        self.assertEqual(subq_usage.limit(), 0)

    def test_group_scope(self):
        for value in ("", "0", "1", "abc", str(-(2**63) - 1)):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                os.environ["TELEGRAM_TEST_CHAT_ID"] = value
                settings.group_id()
        os.environ["TELEGRAM_TEST_CHAT_ID"] = "-1001234567890"
        self.assertEqual(settings.group_id(), -1001234567890)


class ExampleTests(TestCase):
    def test_compose_settings_are_documented(self):
        root = Path(__file__).resolve().parents[1]
        compose = (root / "compose.yaml").read_text(encoding="utf-8")
        example = (root / ".env.example").read_text(encoding="utf-8")
        values = dict(re.findall(r"^([A-Z_]+)=(.*)$", example, re.MULTILINE))
        self.assertEqual(set(values), set(re.findall(r"\$\{([A-Z_]+)", compose)))
        for key in (
            "CHAT_BOT_DB_PASSWORD",
            "TELEGRAM_COLLECTOR_TOKEN",
            "VOYAGE_API_KEY",
            "SUBQ_API_KEY",
        ):
            self.assertEqual(values[key], "")
        self.assertEqual(values["TELEGRAM_ALLOW_TEST_GROUP_IN_PRIVATE"], "0")
