import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nym_small import NymSmall
from redaction import CleanText, RedactionError, redact


class RedactionTests(unittest.TestCase):
    def test_rules_and_preserved_context(self):
        for value in (
            "Hauptstraße 15, 12345 Berlin",
            "info (at) example (dot) org",
            "test@example.org",
            "DE00 0000 0000 0000 0000 00",
            "+49 151 00000000",
            "t.me/s/demo_test/45",
            "Анна",
            "@demo_user",
            "https://telegram.me/demo_user",
            "ул. Тестовая, д. 17",
        ):
            with self.subTest(value=value):
                result = redact(
                    "📩 " + value + ", EKS за 2025 год, § 19 UStG и 2500 €", lambda _: []
                )
                self.assertEqual(result.masked, "📩 [PII], EKS за 2025 год, § 19 UStG и 2500 €")
                self.assertNotIn("[PII]", result.searchable)
                self.assertNotIn(value, result.searchable)

    def test_value_only(self):
        result = redact("Steuer-ID: 12 345 678 901, TG id: 1234567", lambda _: [])
        self.assertEqual(result.masked, "Steuer-ID: [PII], TG id: [PII]")

    def test_overlapping_model_and_rule_spans(self):
        result = redact("📩 Анна Л. EKS", lambda _: [(7, 9), (3, 8), (2, 4)])
        self.assertEqual(result, CleanText("📩 [PII] EKS", "📩 EKS"))
        self.assertNotIn("EKS", repr(result))

    def test_no_searchable_content(self):
        self.assertEqual(redact("Анна", lambda _: []).searchable, "")
        self.assertEqual(redact("  ", lambda _: []).masked, "")

    def test_invalid_predictions(self):
        for span in [(-1, 1), (0, 0), (1, 5), (3, 2)]:
            with self.assertRaises(RedactionError):
                redact("test", lambda _, span=span: [span])

    def test_late_failure_withholds_entire_result(self):
        def broken(text):
            yield 0, 1
            raise RuntimeError(text)

        with self.assertRaises(RedactionError) as error:
            redact("private input", broken)
        self.assertNotIn("private", str(error.exception))

    def test_over_limit_never_truncates(self):
        with self.assertRaises(RedactionError):
            redact("x" * 16385, lambda _: [])

    def test_wrong_model_revision(self):
        with TemporaryDirectory() as directory:
            (Path(directory) / "config.json").write_text("{}")
            with self.assertRaises(RedactionError):
                NymSmall(Path(directory))


@unittest.skipUnless(os.getenv("NYM_TEST_DIR"), "Requires local Nym Small files")
class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = NymSmall(Path(os.environ["NYM_TEST_DIR"]))

    def test_neural_only_name_and_overflow(self):
        # The name is absent from the rules. Place it across the first window boundary.
        prefix = "📩 " + "тест " * 502
        text = prefix + "Это Эмиль Шульц. " + "тест " * 550 + "Это Эмиль Шульц."
        self.assertIn("Эмиль", redact(text, lambda _: []).masked)
        result = redact(text, self.model.detect)
        self.assertEqual(result.masked.count("Это [PII]."), 2)
        self.assertNotIn("Эмиль", result.masked)
        self.assertNotIn("Шульц", result.searchable)
        self.assertEqual(result.searchable.count("тест"), 1052)

    def test_invalid_logits(self):
        import numpy as np

        for array in (
            np.zeros((1, 1, 1)),
            np.full(
                (1, len(self.model.tokenizer.encode("EKS").ids), len(self.model.sensitive)), np.nan
            ),
        ):
            with (
                patch.object(self.model.session, "run", return_value=[array]),
                self.assertRaises(RedactionError),
            ):
                redact("EKS", self.model.detect)
