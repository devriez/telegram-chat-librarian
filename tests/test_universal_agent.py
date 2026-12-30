"""Offline checks for the group answer policy."""

import os
from collections import Counter
from pathlib import Path
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from scripts.benchmarks import bc2_cases, bc_cases
from scripts.benchmarks.agent_cases import MESSAGES, PUBLIC, cases
from src.librarian.answers import universal_agent as agent
from src.librarian.dialogue.dialogue import Exchange, Turn
from src.librarian.privacy.nym_small import NymSmall
from src.librarian.privacy.redaction import CleanText, RedactionError, redact

SEARCH = dict(action="search_chat", query="билет")
LAW = dict(action="search_law", topics=[27])
ROW = dict(message_id=814, body="Вход стоит 10 евро.", reply_to_message_id=804)
DOC = dict(
    title="Test", body="Test document", url="https://example.invalid/27", checked_at="2026-12-28"
)


def reply(text, *ids):
    return dict(action="answer", text=text, ids=list(ids))


class AgentTests(TestCase):
    def setUp(self):
        self.bot = object.__new__(agent.UniversalAgent)
        self.bot.chat_id, self.bot.username, self.bot.public_username = -100123, "bot", ""
        self.bot.knowledge_enabled = True
        self.clean = self.enterContext(
            patch.object(agent, "clean", side_effect=lambda s: CleanText(s, s))
        )
        self.ask = self.enterContext(patch.object(self.bot, "ask_subq"))
        self.search = self.enterContext(patch.object(agent, "search", return_value=[ROW]))
        self.read = self.enterContext(patch.object(agent, "read_message"))
        self.public = self.enterContext(patch.object(agent.routing, "lookup", return_value=[DOC]))

    def run_case(self, *actions, question="Помоги", turn=None):
        self.ask.side_effect = [(a, 0) for a in actions]
        return self.bot.answer("group", question, turn=turn)

    def test_simple(self):
        turn = Turn((Exchange("Вопрос", "Старый ответ", "Тема"),), branch=(-100123, -3, 0))
        result = self.run_case(reply("Привет! <b> https://t.me/fake/1"), turn=turn)
        self.assertIn("&lt;b&gt;", result)
        self.assertNotIn("t.me", result)
        self.assertEqual(self.ask.call_count, 1)
        self.assertIn("Старый ответ", str(self.ask.call_args.args[1]))
        self.assertIsNotNone(turn.pending)
        self.search.assert_not_called()
        self.public.assert_not_called()

    def test_explicit_law_link_requires_retrieval_even_for_title_translation(self):
        result = self.run_case(
            reply("Test. Официальный текст закона: https://example.invalid/fake"),
            LAW,
            reply("Test.", 1),
            question="Как называется § 19 UStG по-немецки? Дай ссылку на сам закон.",
        )
        self.assertIn(DOC["url"], result)
        self.assertNotIn("fake", result)
        self.search.assert_not_called()

    def test_mixed(self):
        result = self.run_case(SEARCH, LAW, reply("Вход стоит 10 евро.", 1, 3))
        self.assertIn("t.me/c/123/814", result)
        self.assertIn(DOC["url"], result)
        self.assertEqual(len({c.args[0] for c in self.ask.call_args_list}), 1)

    def test_parallel_retrieval(self):
        both = Barrier(2, timeout=2)

        def chat(*args, **kwargs):
            both.wait()
            return [ROW]

        def public(ids, years):
            self.assertEqual(years, ())
            both.wait()
            return [DOC]

        self.search.side_effect = chat
        self.public.side_effect = public
        result = self.run_case(
            dict(action="search_both", query="билет", topics=[27]),
            reply("Вход стоит 10 евро.", 1, 2),
        )
        self.assertIn(DOC["url"], result)
        self.assertIn("/814", result)
        self.assertEqual(self.ask.call_count, 2)

    def test_failed_public_preserves_supported_chat(self):
        self.public.return_value = None
        result = self.run_case(
            dict(action="search_both", query="билет", topics=[27]), reply("Вход стоит 10 евро.", 1)
        )
        self.assertIn(agent.routing.FAILED, result)
        self.assertIn("/814", result)

    def test_stop_after_two_empty_queries(self):
        self.search.return_value = []
        result = self.run_case(SEARCH, dict(SEARCH, query="вход"))
        self.assertEqual(result, agent.NO_ANSWER)
        self.assertEqual(self.ask.call_count, 2)

    def test_duplicate_search_is_not_a_retry(self):
        self.search.return_value = []
        result = self.run_case(
            SEARCH, dict(SEARCH, query="БИЛЕТ!"), dict(SEARCH, query="вход"), question="Билет?"
        )
        self.assertEqual(result, agent.NO_ANSWER)
        self.assertEqual(self.search.call_count, 2)
        self.assertEqual(self.search.call_args.args[1], "вход")

    def test_invalid_mixed_topics_never_start_search(self):
        self.run_case(*([dict(action="search_both", query="билет", topics=[999])] * 5))
        self.public.assert_not_called()
        self.search.assert_not_called()

    def test_read_only_local_references(self):
        self.read.return_value = dict(message_id=804, body="Билет в музей.")
        result = self.run_case(
            SEARCH,
            dict(action="get_message", message=804),
            dict(action="get_message", message=2),
            reply("В музей.", 2),
        )
        self.read.assert_called_once_with(-100123, "804", include_author=True)
        self.assertIn("/804", result)

    def test_invalid_claims_and_cap(self):
        result = self.run_case(
            SEARCH,
            reply("Вход стоит 12 евро.", 1),
            reply("Ответ", 814),
            reply("Ответ", 2),
            reply("Без источников"),
        )
        self.assertEqual(result, agent.UNAVAILABLE)
        self.assertEqual(self.ask.call_count, 5)

    def test_unavailable_source(self):
        self.public.return_value = None
        self.assertEqual(self.run_case(LAW), agent.routing.FAILED)
        self.ask.assert_called_once()

    def test_disabled_public(self):
        self.bot.knowledge_enabled = False
        self.assertEqual(self.run_case(*([LAW] * 5)), agent.UNAVAILABLE)
        self.public.assert_not_called()

    def test_arithmetic(self):
        result = self.run_case(reply("Шесть"), question="Сколько будет дважды три?")
        self.assertIn("Шесть", result)
        self.ask.assert_called_once()
        self.assertNotIn("calculator", self.ask.call_args.args[0])
        self.search.assert_not_called()

    def test_mask_failure(self):
        self.clean.side_effect = RedactionError
        self.assertEqual(self.run_case(reply("Привет")), agent.UNAVAILABLE)
        self.ask.assert_not_called()

    def test_missing_history(self):
        self.search.return_value = []
        result = self.run_case(
            SEARCH,
            reply("В шкафу"),
            dict(SEARCH, query="билеты"),
            dict(action="no_answer"),
            question="Что в чате писали о билетах?",
        )
        self.assertEqual(result, agent.NO_ANSWER)
        self.assertEqual(self.search.call_count, 2)

    def test_synthetic_cases(self):
        sample = list(cases())
        self.assertEqual(len({case.question for case in sample}), 100)
        for case in sample:
            self.assertTrue(0 <= case.mid <= len(MESSAGES))
            if case.law:
                self.assertIn(case.law, {row[0] for row in PUBLIC})

    def test_paired_cases(self):
        old = list(cases())
        seen = {c.question.casefold() for c in old}
        for fixture in (bc_cases, bc2_cases):
            new = list(fixture.cases())
            questions = {c.question.casefold() for c in new}
            self.assertEqual(len(questions), 100)
            self.assertTrue(questions.isdisjoint(seen))
            seen.update(questions)
            self.assertEqual(Counter(c.group for c in old), Counter(c.group for c in new))
            topics = {row[0] for row in fixture.PUBLIC}
            for case in new:
                self.assertTrue(0 <= case.mid <= len(fixture.MESSAGES))
                if case.law:
                    self.assertIn(case.law, topics)

    def test_implicit_miss_searches_before_reply(self):
        for action in (dict(action="no_answer"), reply(agent.NO_ANSWER)):
            with self.subTest(action=action):
                self.search.reset_mock()
                result = self.run_case(
                    action, reply("Вход стоит 10 евро.", 1), question="Сколько стоит вход?"
                )
                self.assertIn("/814", result)
                self.search.assert_called_once()
                self.assertEqual(self.search.call_args.args[:2], (-100123, "Сколько стоит вход?"))

    def test_miss_uses_masked_branch_subject(self):
        turn = Turn((Exchange("Встреча", "В музее", "Экскурсия [PII]"),), branch=(-100123, -3, 0))
        self.search.return_value = []
        result = self.run_case(
            dict(action="no_answer"), SEARCH, question="Какой день после изменения?", turn=turn
        )
        self.assertEqual(result, agent.NO_ANSWER)
        query = self.search.call_args_list[0].args[1]
        self.assertIn("Экскурсия", query)
        self.assertNotIn("[PII]", query)

    def test_no_search_on_final_step_does_not_claim_a_miss(self):
        result = self.run_case(*([{}] * 4), dict(action="no_answer"))
        self.assertEqual(result, agent.UNAVAILABLE)
        self.search.assert_not_called()

    def test_lookup_failure_is_not_an_empty_history(self):
        self.search.side_effect = OSError()
        self.assertEqual(self.run_case(dict(action="no_answer")), agent.UNAVAILABLE)

    def test_official_miss_does_not_trigger_chat(self):
        self.assertEqual(self.run_case(LAW, dict(action="no_answer")), agent.routing.MISSING)
        self.search.assert_not_called()

    def test_retry_masked_answer_without_echoing_draft(self):
        turn = Turn()
        self.clean.side_effect = lambda s: (
            CleanText("[PII]", "") if "Груша" in s else CleanText(s, s)
        )
        result = self.run_case(
            reply("Груша — она на втором месте."), reply("На втором месте — груша."), turn=turn
        )
        self.assertIn("груша", result)
        self.assertNotIn("Груша", str(self.ask.call_args_list))
        self.assertEqual(turn.pending.answer, "На втором месте — груша.")
        self.assertEqual(self.ask.call_count, 2)
        self.search.assert_not_called()

    def test_rewrite_preserves_evidence(self):
        result = self.run_case(SEARCH, reply("[PII]", 1), reply("Вход стоит 10 евро.", 1))
        self.assertIn("/814", result)
        self.assertEqual(
            self.run_case(SEARCH, reply("[PII]", 1), reply("Ответ")), agent.MASKED_REPLY
        )

    def test_only_one_masked_retry(self):
        turn = Turn()
        result = self.run_case(reply("[PII]"), reply("Это [PII]."), turn=turn)
        self.assertEqual(result, agent.MASKED_REPLY)
        self.assertIsNone(turn.pending)
        self.assertEqual(self.ask.call_count, 2)

    def test_local_nym_rephrasing(self):
        if not os.getenv("NYM_TEST_DIR"):
            self.skipTest("Requires local Nym Small files")
        model = NymSmall(Path(os.environ["NYM_TEST_DIR"]))
        self.clean.side_effect = lambda text: redact(text, model.detect)
        prior = "Сначала слива, потом груша, затем лимон."
        turn = Turn((Exchange("Перечисли фрукты", prior, "Фрукты"),), branch=(-100123, -3, 0))
        result = self.run_case(
            reply("Груша — она на втором месте."),
            reply("На втором месте — груша."),
            question="Что у тебя на втором месте?",
            turn=turn,
        )
        self.assertIn("груша", result)
        self.assertNotIn("[PII]", result)
        self.assertNotIn("Груша —", str(self.ask.call_args_list))
        self.assertEqual(self.ask.call_count, 2)

    def test_group_scope_is_independent_of_public_menu(self):
        for enabled in (False, True):
            self.bot.knowledge_enabled = enabled
            self.assertIn(
                "Сатурн", self.run_case(reply("Сатурн"), question="Назови планету с кольцами.")
            )
            policy = self.ask.call_args.args[0]
            self.assertIn("Общайся на любые темы", policy)
            self.assertEqual(agent.MENU in policy, enabled)
        self.search.assert_not_called()
        self.public.assert_not_called()

    def test_false_business_restriction_retries_with_history(self):
        self.search.return_value = [dict(ROW, body="Флажки лежат в корзине у трибуны.")]
        result = self.run_case(
            reply("Я помогу только с вопросами о начале самостоятельной деятельности в Германии."),
            dict(SEARCH, query="флажки эстафета"),
            reply("В корзине у трибуны.", 1),
            question="Куда складывать флажки для эстафеты?",
        )
        self.assertIn("/814", result)
        self.assertNotIn("Германии", result)
        self.public.assert_not_called()

    def test_new_implicit_subject_drops_stale_history(self):
        turn = Turn((Exchange("Старое", "Контекст", "Тема"),))
        self.run_case(reply("Привет!"), question="Привет!", turn=turn)
        self.assertEqual(self.ask.call_args.args[1]["dialogue"], [])

    def test_private_delegates_to_existing_policy(self):
        with patch.object(agent.TelegramReplies, "answer", return_value="private") as parent:
            self.assertEqual(self.bot.answer("private", "Вопрос"), "private")
            parent.assert_called_once()
        self.ask.assert_not_called()

    def test_group_date_and_chat_boundaries(self):
        self.search.return_value = [
            dict(ROW, sent_at="2026-03-10T00:00:00+01:00"),
            dict(ROW, message_id=815, sent_at="2026-03-11T00:00:00+01:00"),
        ]
        result = self.run_case(
            SEARCH, reply("Вход стоит 10 евро.", 1), question="Что писали 10 марта 2026 про билет?"
        )
        self.assertIn("/814", result)
        self.assertEqual(
            self.search.call_args.args,
            (
                -100123,
                "Что писали 10 марта 2026 про билет?",
                "2026-03-10T00:00:00+01:00",
                "2026-03-11T00:00:00+01:00",
            ),
        )
        self.assertEqual(len(self.ask.call_args.args[1]["messages"]), 1)

    def test_full_question_precedes_model_terms(self):
        question = "До скольких можно оставить вещи на выставке «Латунный парус» и сколько стоит жетон по данным чата? Приложи ссылку."
        self.search.return_value = [
            dict(message_id=80, body="Камера хранения работает до 19:35. Жетон стоит 11 евро.")
        ]
        answer = self.run_case(
            dict(SEARCH, query="Латунный парус оставить вещи жетон"),
            reply("До 19:35, жетон стоит 11 евро.", 1),
            question=question,
        )
        self.search.assert_called_once_with(
            -100123, question, None, None, hybrid=True, include_authors=True
        )
        self.assertIn("/80", answer)

    def test_rephrase_empty_or_insufficient_evidence(self):
        question = "Сколько стоит вход на выставку «Парус»?"
        for first, miss in [
            ([], dict(action="no_answer")),
            ([dict(message_id=70, body="Открылась выставка.")], dict(action="no_answer")),
            ([dict(message_id=70, body="Открылась выставка.")], reply("Цена не указана.", 1)),
            ([dict(message_id=70, body="Открылась выставка.")], reply(agent.NO_ANSWER)),
        ]:
            with self.subTest(first=first, miss=miss):
                self.search.reset_mock()
                self.search.side_effect = [first, [ROW]]
                answer = self.run_case(
                    dict(action="search_chat"),
                    miss,
                    dict(SEARCH, query="Парус"),
                    reply("Вход стоит 10 евро.", len(first) + 1),
                    question=question,
                )
                self.assertEqual(
                    [c.args[1] for c in self.search.call_args_list], [question, "Парус"]
                )
                self.assertIn(agent.REPHRASE, str(self.ask.call_args.args[1]["steps"]))
                self.assertIn("/814", answer)

    def test_retry_uses_same_scope_and_masking(self):
        question = "Что писали 10 марта 2026 про билет?"
        self.clean.side_effect = lambda text: CleanText(
            text.replace("PRIVATE", "[PII]"), text.replace("PRIVATE", "").strip()
        )
        self.search.side_effect = [[], []]
        result = self.run_case(
            SEARCH, dict(SEARCH, query="PRIVATE вход"), question=question + " PRIVATE"
        )
        self.assertEqual(result, agent.NO_ANSWER)
        a, b = self.search.call_args_list
        self.assertEqual(a.args[1], question)
        self.assertEqual(b.args, (-100123, "вход", *a.args[2:]))
        self.assertNotIn("PRIVATE", str(self.ask.call_args.args[1]))

    def test_direct_retry_can_displace_a_neighbor(self):
        self.search.side_effect = [
            [dict(message_id=i, body="Завтра выставка.", related=i > 10) for i in range(1, 21)],
            [dict(message_id=42, body="Вход стоит 10 евро.", related=False)],
        ]
        answer = self.run_case(SEARCH, dict(SEARCH, query="вход"), reply("Вход стоит 10 евро.", 21))
        self.assertIn("/42", answer)
        ids = [m["message_id"] for m in self.ask.call_args.args[1]["messages"]]
        self.assertEqual(len(ids), 20)
        self.assertNotIn(20, ids)

    def test_retry_failure_does_not_claim_missing_history(self):
        self.search.side_effect = [[ROW], OSError()]
        self.assertEqual(self.run_case(SEARCH, dict(SEARCH, query="выставка")), agent.UNAVAILABLE)

    def test_experience_combines_distinct_authors_and_deduplicates(self):
        question = "Сколько ждали ремонт в мастерской «Синий якорь»? Поделитесь опытом."
        first = dict(message_id=80, body="Я ждал 3 дня.", author_key="local-alpha")
        second = dict(message_id=81, body="Я ждала 12 дней.", author_key="local-beta")
        correction = dict(message_id=82, body="Поправка, 4 дня.", author_key="local-alpha")
        self.search.side_effect = [[first], [first, second, correction]]
        result = self.run_case(
            dict(SEARCH, experience=True, query="Синий якорь"),
            reply("Один ждал 4 дня.", 3),
            reply("Один ждал 4 дня, другая — 12 дней.", 3, 2),
            question=question,
        )
        self.assertEqual([c.args[1] for c in self.search.call_args_list], [question, "Синий якорь"])
        context = self.ask.call_args.args[1]
        self.assertEqual([m["speaker"] for m in context["messages"]], [1, 2, 1])
        self.assertNotIn("local-", str(self.ask.call_args_list) + result)
        self.assertIn("/82", result)
        self.assertIn("/81", result)
        self.assertNotIn("/80", result)

    def test_experience_requires_distinct_query_and_handles_unknown_authors(self):
        self.search.side_effect = [[ROW], [ROW]]
        result = self.run_case(
            dict(SEARCH, experience=True, query="Отзывы!"),
            reply("Вход стоит 10 евро.", 1),
            dict(SEARCH, query="цена билета"),
            reply("Вход стоит 10 евро.", 1),
            question="Отзывы?",
        )
        self.assertEqual(self.search.call_count, 2)
        self.assertIn("/814", result)
        self.assertNotIn("speaker", self.ask.call_args.args[1]["messages"][0])

    def test_experience_does_not_force_irrelevant_sources(self):
        self.search.side_effect = [
            [dict(ROW, author_key="local-alpha")],
            [dict(message_id=81, body="Отзыв о другом музее.", author_key="local-beta")],
        ]
        only = reply("Вход стоит 10 евро.", 1)
        result = self.run_case(dict(SEARCH, experience=True), only, only)
        self.assertIn("/814", result)
        self.assertNotIn('/81"', result)
        self.assertEqual(self.ask.call_count, 3)

    def test_fact_and_arithmetic_do_not_need_experience_search(self):
        self.search.return_value = [dict(ROW, author_key="local-alpha")]
        self.run_case(SEARCH, reply("Вход стоит 10 евро.", 1))
        self.search.assert_called_once()
        self.assertNotIn("speaker", self.ask.call_args.args[1]["messages"][0])
        self.search.reset_mock()
        turn = Turn((Exchange("Сколько?", "Вход стоит 14 евро.", "Вход"),), branch=(-100123, -3, 0))
        result = self.run_case(reply("42 евро."), question="А за троих?", turn=turn)
        self.assertIn("42 евро", result)
        self.search.assert_not_called()

    def test_experience_reviews_missing_third_account_once(self):
        rows = [
            dict(message_id=300 + i, body=f"Ждал {days} дней.", author_key=f"local-{i}")
            for i, days in enumerate((5, 6, 7))
        ]
        self.search.side_effect = [rows[:2], rows[1:]]
        result = self.run_case(
            dict(SEARCH, experience=True),
            reply("Ждали 5 и 6 дней.", 1, 2),
            reply("Ждали 5, 6 и 7 дней.", 1, 2, 3),
        )
        self.assertEqual(self.search.call_count, 2)
        self.assertEqual(self.ask.call_count, 3)
        for mid in range(300, 303):
            self.assertIn(f"/{mid}", result)
