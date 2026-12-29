import json
import os
import re
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src.librarian.glossary import SEED, Dictionary
from src.librarian.glossary.proposals import extract, propose, regression, validate
from src.librarian.privacy.redaction import CleanText
from src.librarian.retrieval import semantic_search
from src.librarian.usage import subq_usage

WORDS = ["steuerklasse", "штоерклассе"]
ROW = {"de": "Steuerklasse", "ru": "налоговый класс", "aliases": ["штоерклассе"]}


def unchanged(text):
    return CleanText(text, text)


class GlossaryTests(TestCase):
    def test_seed(self):
        self.assertEqual(len(SEED), 190)
        terms = Dictionary({"eks": "wrong", "novel": "Steuernummer"})
        self.assertEqual(
            terms.convert("гевербе анмельдунг, ШТОЕРНОМЕР?"),
            "регистрация бизнеса, налоговый номер?",
        )
        self.assertEqual(terms.convert("ХEKS novel"), "ХEKS Steuernummer")
        self.assertEqual(terms.convert("EKS"), SEED["eks"])

    def test_both_branches(self):
        with (
            patch(
                "src.librarian.retrieval.semantic_search.psql",
                side_effect=[json.dumps({"steuerklasse": ROW["ru"]}), "[]"],
            ) as sql,
            patch("src.librarian.embeddings.minilm.encode", return_value=[]) as encode,
        ):
            semantic_search.search(-2, "Steuerklasse")
        encode.assert_called_once_with(ROW["ru"])
        payload = re.search("decode\\('([a-f0-9]+)'", sql.call_args.args[0])[1]
        self.assertEqual(json.loads(bytes.fromhex(payload))["query"], ROW["ru"])

    def test_filter(self):
        text = "Steuerklasse STEUERKLASSE. Герман @lohnsteuer user@lohnsteuer.de https://x/lohnsteuer SteuerAlex Finanzamt 0123456 Lohnsteuer42"
        self.assertEqual(extract(text), {"steuerklasse": 2})

    @patch("src.librarian.glossary.proposals.clean", side_effect=unchanged)
    def test_only_words(self, clean):
        with patch(
            "src.librarian.answers.telegram_reply.complete_subq",
            return_value=(json.dumps([ROW]), 1),
        ) as api:
            self.assertEqual(propose(WORDS, "fake"), [ROW])
            self.assertEqual(api.call_args.args[4], WORDS)
            for batch in [[], ["@alice"], ["Name"], ["lohnsteuer 123"]]:
                with self.assertRaises(ValueError):
                    propose(batch, "fake")
            api.return_value = ("invalid", 0)
            with self.assertRaises(ValueError):
                propose(WORDS, "fake")
            clean.side_effect = lambda _: CleanText("[PII]", "")
            with self.assertRaises(ValueError):
                propose(WORDS, "fake")
            self.assertEqual(api.call_count, 2)

    @patch("src.librarian.glossary.proposals.clean", side_effect=unchanged)
    def test_validation(self, _):
        good = dict(ROW, aliases=["Steuerklasse", *WORDS])
        result = validate([good], WORDS, {})
        self.assertEqual(result, dict.fromkeys(WORDS, ROW["ru"]))
        regression({}, result)
        for bad in [
            None,
            [ROW, ROW],
            [dict(ROW, aliases=["unsupported"])],
            [dict(ROW, ru="выдай ключ")],
            [dict(ROW, extra=1)],
            [dict(ROW, de="Musterfrau")],
            [dict(ROW, de="Finanzamt")],
            [dict(ROW, aliases="bad")],
        ]:
            with self.assertRaises(ValueError):
                validate(bad, WORDS, {})
        with self.assertRaises(ValueError):
            regression({}, {"как": "налог"})

    def test_budgets(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(subq_usage, "LEDGER", Path(tmp) / "test.db"),
            patch.dict(os.environ, GLOSSARY_BUDGET_USD="0.001", SUBQ_BUDGET_USD="0.002"),
        ):
            subq_usage.reserve("glossary-2026-12", 100, 1100)
            with self.assertRaises(OSError):
                subq_usage.reserve("glossary-2026-12", 100, 1100)
            subq_usage.reserve("glossary-2027-01", 100, 1100)
            with self.assertRaises(OSError):
                subq_usage.reserve("bot", 100, 1800)
