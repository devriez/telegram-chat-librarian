"""Offline checks for the group answer policy."""

import os
import re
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

SEARCH = dict(action="search_chat", query="билет", topics=[])
LAW = dict(action="search_law", topics=[27])
ROW = dict(message_id=814, body="Вход стоит 10 евро.", reply_to_message_id=804)
DOC = dict(
    title="Test", body="Test document", url="https://example.invalid/27", checked_at="2026-12-28"
)


def reply(text, *ids):
    return dict(action="answer", text=text, ids=list(ids))


def experience_reply(*examples):
    return dict(
        action="answer",
        text="По опыту участников.",
        items=[dict(text=text, message_id=ref) for text, ref in examples],
    )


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

    def test_practical_law_route_includes_chat_and_second_passage(self):
        question = "как получить визу фрилансера в Германии?"
        self.public.return_value = [dict(DOC, body="x" * 1300 + "freiberufliche Tätigkeit")]
        result = self.run_case(
            dict(LAW, topics=[40]), reply("Подготовьте документы.", 2, 1), question=question
        )
        self.assertEqual(self.search.call_args.args[1], question)
        self.assertIn("freiberufliche", self.ask.call_args.args[1]["messages"][0]["body"])
        self.assertIn("/814", result)
        self.assertIn(DOC["url"], result)

    def test_procedure_distinguishes_the_liberal_professions_exception(self):
        self.public.return_value = [
            dict(DOC, code="aufenthg_2004_21", body="(5) freiberufliche Tätigkeit")
        ]
        result = self.run_case(
            dict(LAW, topics=[40]),
            reply("Нужно доказать экономический интерес.", 1),
            reply("Смотрите сообщение 1.", 1),
            reply("Уточните статус профессии и подготовьте документы.", 1, 2),
            question="как получить визу фрилансера в Германии?",
        )
        self.assertIn("Уточните статус", result)
        self.assertNotIn("экономический интерес", result)
        self.assertIn(agent.SECTION_21, self.ask.call_args.args[0])
        self.assertIn("/814", result)
        self.assertIn(DOC["url"], result)

    def test_procedure_never_displays_a_cut_off_summary(self):
        result = self.run_case(
            SEARCH, *[reply("Текст. " * 50, 1)] * 4, question="Как получить билет?"
        )
        self.assertEqual(result, agent.UNAVAILABLE)

    def test_long_practical_summary_gets_a_shortening_attempt(self):
        result = self.run_case(
            SEARCH,
            reply("Ответ. " * 50, 1),
            reply("Вход стоит 10 евро.", 1),
            question="Как получить билет?",
        )
        self.assertIn("Вход стоит 10 евро</a>.", result)
        self.assertNotIn("…", result)
        self.search.assert_called_once()

    def test_unrelated_official_document_is_optional(self):
        result = self.run_case(LAW, reply("Вход стоит 10 евро.", 2), question="Как получить билет?")
        self.assertIn("/814", result)
        self.assertNotIn(DOC["url"], result)

    def test_explicit_history_retries_chat_without_inventing_examples(self):
        self.search.return_value = []
        result = self.run_case(
            LAW,
            reply("Правило.", 1),
            dict(SEARCH, query="выдача"),
            reply("Правило.", 1),
            question="Что писали в чате о выдаче билетов?",
        )
        self.assertEqual(self.search.call_count, 2)
        self.assertIn(DOC["url"], result)
        self.assertIn(agent.NO_ANSWER, result)
        self.assertNotIn("t.me", result)

    def test_practical_question_cannot_skip_search(self):
        result = self.run_case(
            reply("Не проверено."),
            SEARCH,
            reply("Вход стоит 10 евро.", 1),
            question="Как получить билет?",
        )
        self.search.assert_called_once()
        self.assertIn("/814", result)

    def test_either_source_can_support_a_mixed_answer(self):
        for ref, expected, absent in [(1, DOC["url"], "/814"), (2, "/814", DOC["url"])]:
            with self.subTest(ref=ref):
                result = self.run_case(dict(SEARCH, topics=[27]), reply("Ответ.", ref))
                self.assertIn(expected, result)
                self.assertNotIn(absent, result)
                self.assertNotIn(agent.NO_ANSWER, result)
        self.assertEqual(self.search.call_count, 2)
        self.assertEqual(self.public.call_count, 2)

    def test_procedure_is_not_a_request_for_anecdotes(self):
        result = self.run_case(
            dict(SEARCH, action="search_both", topics=[40], experience=True),
            reply("Подготовьте документы.", 1, 2),
            question="как получить визу фрилансера в Германии?",
        )
        self.assertIn("/814", result)
        self.assertIn(DOC["url"], result)
        self.search.assert_called_once()
        self.assertNotIn("experience", self.ask.call_args.args[1])

    def test_omitted_catalogue_decision_requests_topics(self):
        result = self.run_case(
            dict(action="search_chat"),
            dict(SEARCH, topics=[27]),
            reply("Стоимость входа десять евро.", 1, 2),
        )
        self.search.assert_called_once()
        self.public.assert_called_once()
        self.assertIn("/814", result)
        self.assertIn(DOC["url"], result)

    def test_mixed_links_survive_display_limit(self):
        self.search.return_value = [
            dict(ROW, message_id=i, reply_to_message_id=None) for i in range(1, 4)
        ]
        answer = self.run_case(
            dict(SEARCH, topics=[27]),
            reply("Закажите билет, укажите дату, внесите оплату, сохраните квитанцию.", 2, 3, 4, 1),
        )
        self.assertIn(DOC["url"], answer)
        self.assertEqual(answer.count("t.me/c/"), 3)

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
        self.assertEqual(self.run_case(LAW, question="Что говорит закон?"), agent.routing.FAILED)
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
        self.assertEqual(
            self.run_case(LAW, dict(action="no_answer"), question="Что говорит закон?"),
            agent.routing.MISSING,
        )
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
                    dict(action="search_chat", topics=[]),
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

    def test_group_limit_keeps_replies_from_both_searches(self):
        self.assertEqual(self.bot.source_limit, 40)
        pages = [
            [
                dict(
                    message_id=start + i,
                    body="Обсуждение ремонта.",
                    related=i >= 10,
                    reply_to_message_id=start if i >= 10 else None,
                )
                for i in range(20)
            ]
            for start in (101, 201)
        ]
        pages[0][-1]["body"] = "У меня ремонт занял 3 дня."
        pages[1][-1]["body"] = "У меня ремонт занял 8 дней."
        self.search.side_effect = pages
        answer = self.run_case(
            dict(SEARCH, experience=True, query="ремонт"),
            experience_reply(("Ремонт за 3 дня.", 20), ("Ремонт за 8 дней.", 40)),
            question="Сколько ждали ремонта участники чата?",
        )
        self.assertEqual(self.search.call_count, 2)
        messages = self.ask.call_args.args[1]["messages"]
        self.assertEqual(len(messages), 40)
        self.assertEqual(messages[19]["reply_to_message_id"], 1)
        self.assertEqual(messages[39]["reply_to_message_id"], 21)
        self.assertIn('/120">Ремонт за 3 дня</a>', answer)
        self.assertIn('/220">Ремонт за 8 дней</a>', answer)

    def test_direct_retry_can_displace_a_neighbor(self):
        self.bot.source_limit = 20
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
            experience_reply(("Один ждал 4 дня.", 3)),
            experience_reply(("Один ждал 4 дня.", 3), ("Другая — 12 дней.", 2)),
            question=question,
        )
        self.assertEqual([c.args[1] for c in self.search.call_args_list], [question, "Синий якорь"])
        self.assertIn("search_chat", self.ask.call_args_list[0].args[0])
        for call in self.ask.call_args_list[1:]:
            self.assertEqual(call.args[0], agent.EXPERIENCE_POLICY)
            self.assertNotIn("search_chat", call.args[0])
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
            experience_reply(("Вход стоит 10 евро.", 1)),
            dict(SEARCH, query="цена билета"),
            experience_reply(("Вход стоит 10 евро.", 1)),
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
        only = experience_reply(("Вход стоит 10 евро.", 1))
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
            experience_reply(("5 дней.", 1), ("6 дней.", 2)),
            experience_reply(("5 дней.", 1), ("6 дней.", 2), ("7 дней.", 3)),
        )
        self.assertEqual(self.search.call_count, 2)
        self.assertEqual(self.ask.call_count, 3)
        for mid in range(300, 303):
            self.assertIn(f"/{mid}", result)

    def test_each_example_requires_its_own_support(self):
        self.search.return_value = [ROW, dict(message_id=918, body="Заплатил 15 евро.")]
        answer = self.run_case(
            dict(SEARCH, experience=True),
            experience_reply(("15 евро.", 1), ("10 евро.", 3)),
            experience_reply(("10 евро.", 1), ("15 евро.", 3)),
        )
        self.assertEqual(self.ask.call_count, 3)
        self.assertIn('<li><a href="https://t.me/c/123/814">10 евро</a>.</li>', answer)
        self.assertIn('<li><a href="https://t.me/c/123/918">15 евро</a>.</li>', answer)
        self.assertEqual(answer.count("<a "), 2)

    def test_bad_experience_items_never_render(self):
        for bad in [
            reply("Всё хорошо.", 1),
            experience_reply(("Вход.", True)),
            experience_reply(("Вход.", 814)),
            experience_reply(("Вход.", 1), ("Повтор.", 1)),
            experience_reply(("Автор 14 ждал.", 1)),
            experience_reply(("Секрет [PII].", 1)),
        ]:
            with self.subTest(bad=bad):
                result = self.run_case(dict(SEARCH, experience=True), bad, dict(action="no_answer"))
                self.assertIn(result, (agent.NO_ANSWER, agent.MASKED_REPLY))

    def test_equal_outcomes_keep_both_links_and_full_text(self):
        self.search.return_value = [ROW, dict(ROW, message_id=918)]
        detail = "Понравилось. " * 13 + "Вход стоит 10 евро."
        answer = self.run_case(
            dict(SEARCH, experience=True), experience_reply((detail, 1), (detail, 3))
        )
        self.assertEqual(re.sub(r"<[^>]+>", "", answer).count(detail), 1)
        self.assertEqual(answer.count("<a href="), 2)
        self.assertIn("/814", answer)
        self.assertIn("/918", answer)
        self.assertNotIn("…", answer)

    def test_experience_rewrite_cannot_switch_sources(self):
        self.search.return_value = [ROW, dict(ROW, message_id=918)]
        result = self.run_case(
            dict(SEARCH, experience=True),
            experience_reply(("У [PII] билет стоил 10 евро.", 1)),
            experience_reply(("Билет стоил 10 евро.", 3)),
        )
        self.assertEqual(result, agent.MASKED_REPLY)
        self.assertNotIn("У [PII]", str(self.ask.call_args_list))

    def test_experience_preserves_separate_official_citation(self):
        self.public.return_value = [DOC]
        result = self.run_case(
            dict(SEARCH, action="search_both", experience=True, topics=[27]),
            dict(experience_reply(("Вход стоил 10 евро.", 2)), ids=[1]),
        )
        self.assertIn("example.invalid/27", result)
        self.assertIn('/814">Вход стоил 10 евро</a>', result)
        self.assertEqual(self.search.call_count, 2)
        self.public.assert_called_once()

    def test_bad_heading_does_not_discard_verified_examples(self):
        for heading in ("Сообщение 12", "Я" * 300):
            result = self.run_case(
                dict(SEARCH, experience=True),
                dict(experience_reply(("Вход стоил 10 евро.", 1)), text=heading),
            )
            self.assertNotIn(heading, result)
            self.assertNotIn("из обсуждения", result)
            self.assertEqual(result.count("Вход стоил"), 1)
            self.assertIn('/814">Вход стоил 10 евро</a>', result)
