import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

import minilm
import semantic_search
import telegram_embed_worker as worker

VECTOR = [1.0] + [0.0] * 383


class MiniTests(TestCase):
    def test_bad_socket_response(self):
        for result in [
            {"index": "different", "vectors": [VECTOR]},
            {"index": minilm.INDEX, "vectors": []},
            {"index": minilm.INDEX, "vectors": [[1]]},
            {"index": minilm.INDEX, "vectors": [VECTOR, [float("nan")] * 384]},
            {"index": minilm.INDEX, "vectors": [[0] * 384]},
        ]:
            with (
                patch.dict(os.environ, MINILM_SOCKET="test"),
                patch.object(minilm, "request", return_value=result),
                self.assertRaises(minilm.ModelError),
            ):
                minilm.encode("EKS")

    def test_hybrid_uses_local_encoding(self):
        with (
            patch.object(minilm, "encode", return_value=[VECTOR]) as local,
            patch.object(semantic_search, "psql", return_value="[]"),
            patch("embeddings.embed") as cloud,
        ):
            semantic_search.search(-100123, "EKS")
            local.assert_called_once_with("отчёт о доходах и расходах самозанятого")
            cloud.assert_not_called()

    def test_batch_is_not_partially_committed(self):
        data = json.dumps([dict(message_id=i, search_body="EKS", text_hash="test") for i in [1, 2]])
        with (
            patch.object(worker, "psql", return_value=data) as sql,
            patch.object(minilm, "encode", side_effect=[[VECTOR], minilm.ModelError]),
            self.assertRaises(minilm.ModelError),
        ):
            worker.process_batch(-100123)
        self.assertEqual(sql.call_count, 1)

    @skipUnless(os.getenv("MINILM_TEST_DIR"), "Requires pinned MiniLM files")
    def test_long_input(self):
        model = minilm.MiniLM(Path(os.environ["MINILM_TEST_DIR"]))
        result = model.encode("договор " * 300 + "заявка EKS")
        self.assertGreater(len(result), 2)
        for v in result:
            self.assertEqual(len(v), 384)
            self.assertAlmostEqual(sum(x * x for x in v), 1, places=5)
        self.assertNotEqual(result[0], result[-1])
