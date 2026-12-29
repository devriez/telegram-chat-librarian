"""Offline checks for approved sources, routing, evidence and links."""

from unittest import TestCase
from unittest.mock import patch

from src.librarian import knowledge
from src.librarian.answers.evidence import facts
from src.librarian.answers.telegram_reply import TelegramReplies
from src.librarian.knowledge.sync import SIGNATURES, chunks, extract
from src.librarian.knowledge.topics import GUIDE_HINTS, topic
from src.librarian.privacy.redaction import CleanText


class GuideTests(TestCase):
    def test_scoped_agency_content(self):
        self.assertEqual(len(knowledge.SOURCES), 106)
        self.assertEqual(set(SIGNATURES), knowledge.GUIDES.keys() - knowledge.editions().keys())
        for code, label in SIGNATURES.items():
            if code == "ba_eks":
                continue
            body = label + " " + ("Substantive information. " * 12)
            html = f"<main><nav>Menu</nav><div id='content'><div class='article-text'>Index<h2>FAQ</h2>{body}<script>ignore</script></div></div></main>"
            text = extract(('<meta charset="utf-8">' + html).encode(), code)
            self.assertIn(label, text)
            self.assertNotIn("Menu", text)
            self.assertNotIn("ignore", text)
            if code == "bmf":
                self.assertNotIn("Index", text)
            with self.assertRaises(ValueError):
                extract(b"<main>Maintenance</main>", code)

    def test_new_topics_match_approved_sources(self):
        for number, code in enumerate(
            ("sgb_2_11b", "sgb_2_41a", "ao_1977_108", "ao_1977_122", "estg_7g", "ustg_1980_18j"), 74
        ):
            title, url = knowledge.LAWS[code]
            section = code.rsplit("_", 1)[1]
            self.assertTrue(url.endswith(f"/__{section}.html"))
            self.assertIn(f"§ {section} ", title)
            self.assertIn(f"§ {section} ", topic([number]))
        for number, code in enumerate(("drv_status", "tk_side", "tk_reduce"), 80):
            self.assertEqual(GUIDE_HINTS[number][0], code)
            with self.assertRaises(ValueError):
                extract(b"<main>" + b"Different page " * 30 + b"</main>", code)

    def test_eks_pages_and_invalid_documents(self):
        for raw in (b"<main>Unavailable</main>", b"%PDF-broken"):
            with self.assertRaises(ValueError):
                extract(raw, "ba_eks")
        with patch("pypdf.PdfReader") as reader:
            first, second = reader.return_value.pages = [reader.first, reader.second]
            first.extract_text.return_value = SIGNATURES["ba_eks"] + " a" * 150
            second.extract_text.return_value = " b" * 150
            parts = list(chunks("EKS", extract(b"%PDF-test", "ba_eks")))
            self.assertEqual(len(parts), 2)
            self.assertTrue(parts[1].startswith("EKS (Seite 2)"))
            first.extract_text.return_value = "wrong " * 100
            with self.assertRaises(ValueError):
                extract(b"%PDF-test", "ba_eks")

    def test_topic_and_source_mapping(self):
        self.assertEqual(
            {code for code, _ in GUIDE_HINTS.values()}
            | (knowledge.editions().keys() & knowledge.GUIDES.keys()),
            knowledge.GUIDES.keys(),
        )
        for i in GUIDE_HINTS:
            self.assertTrue(topic([i]))
        with self.assertRaises(ValueError):
            topic([True])
        self.assertEqual(facts("1. Januar 2025, 300 Euro"), facts("1 января 2025, 300 евро"))
        self.assertNotEqual(facts("300 Euro"), facts("30 евро"))

    def test_private_guidance_retries_bad_plan(self):
        title, url = knowledge.SOURCES["drv"]
        row = dict(code="drv", title=title, url=url, checked_at="2026-12-28", body="Clearingstelle")
        agent = object.__new__(TelegramReplies)
        agent.chat_id, agent.username, agent.public_username = -1005, "bot", ""
        agent.knowledge_enabled = True
        with (
            patch(
                "src.librarian.answers.telegram_reply.clean", side_effect=lambda x: CleanText(x, x)
            ),
            patch.object(
                agent,
                "ask_subq",
                side_effect=[
                    ({"chat": False, "topics": ["private"]}, 1),
                    ({"chat": True, "topics": [68]}, 1),
                    (dict(found=True, summary="Clearingstelle", ids=[1], items=[]), 1),
                ],
            ) as ask,
            patch("src.librarian.embeddings.embeddings.request_vectors") as api,
            patch("src.librarian.knowledge.topic_vectors", return_value={68: [0.0]}) as cached,
            patch("src.librarian.knowledge.rank", return_value=[[row]]),
            patch("src.librarian.answers.telegram_reply.search") as chat,
        ):
            answer = agent.answer("private", "Какая форма у DRV?")
            api.assert_not_called()
            cached.assert_called_once_with([68])
            self.assertEqual(ask.call_args.args[1]["messages"][0]["kind"], "guidance")
            chat.assert_not_called()
            self.assertIn(url, answer)
