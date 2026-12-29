"""Offline by default. RUN_SUBQ_TEST=1 uses SubQ with synthetic data only."""

import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from src.librarian.answers import telegram_reply as bot
from src.librarian.privacy.redaction import CleanText
from src.librarian.usage import subq_usage

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 20, 15, tzinfo=BERLIN)
CHAT = -1002000000001


class Dates(unittest.TestCase):
    def test_calendar(self):
        for phrase, first, end in [
            ("18 декабря", "2026-12-18", "2026-12-19"),
            ("25 декабря", "2025-12-25", "2025-12-26"),
            ("18 декабря 2024 года", "2024-12-18", "2024-12-19"),
            ("сегодня", "2026-12-20", "2026-12-21"),
            ("вчера", "2026-12-19", "2026-12-20"),
            ("позавчера", "2026-12-18", "2026-12-19"),
            ("на прошлой неделе", "2026-12-07", "2026-12-14"),
            ("в прошлом месяце", "2026-11-01", "2026-12-01"),
        ]:
            with self.subTest(phrase=phrase):
                topic, period = bot.history_query(f"Что писали про янтарный компас {phrase}?", NOW)
                self.assertEqual(topic, "янтарный компас")
                self.assertEqual(period, (first + "T00:00:00+01:00", end + "T00:00:00+01:00"))

    def test_dst(self):
        _, period = bot.history_query("Что обсуждали 29 марта?", NOW)
        self.assertEqual(period, ("2026-03-29T00:00:00+01:00", "2026-03-30T00:00:00+02:00"))

    def test_no_forced_filter(self):
        for question in (
            "Где встреча 18 декабря?",
            "Что писали с 5 по 18 декабря?",
            "Что писали про встречу на 18 декабря?",
            "Что писали 31 февраля?",
            "Что обсуждали вчера и сегодня?",
            "Что писали про компас?",
        ):
            self.assertEqual(bot.history_query(question, NOW), (question, (None, None)))


class Replies(unittest.TestCase):
    def setUp(self):
        cleaner = patch.object(bot, "clean", side_effect=lambda text: CleanText(text, text))
        cleaner.start()
        self.addCleanup(cleaner.stop)
        self.agent = object.__new__(bot.TelegramReplies)
        self.agent.answers = ThreadPoolExecutor(max_workers=2)
        self.addCleanup(self.agent.answers.shutdown)
        self.agent.usage_scope = "test"
        if self._testMethodName != "test_live":
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            ledger = patch.object(subq_usage, "LEDGER", Path(folder.name) / "test.sqlite")
            ledger.start()
            self.addCleanup(ledger.stop)
            env = patch.dict(os.environ, SUBQ_BUDGET_USD="13")
            env.start()
            self.addCleanup(env.stop)
        self.agent.chat_id = CHAT
        self.agent.username = "test_bot"
        self.agent.public_username = ""

    def test_one_fact(self):
        data = dict(
            found=True,
            summary="В зелёной коробке.",
            ids=[1],
            items=[dict(text="Место хранения компаса — зелёная коробка.", ids=[1])],
        )
        self.assertEqual(
            bot.render_answer(data, "private", {1}, CHAT, ""),
            'В зелёной коробке. <a href="https://t.me/c/2000000001/1">Источник</a>',
        )
        data["items"] = [dict(text="Коробка на второй полке.", ids=[1], additional=True)]
        self.assertIn("второй полке", bot.render_answer(data, "private", {1}, CHAT, ""))

    def test_private_delivery(self):
        self.agent.token = "fake"
        self.agent.group_url = "https://t.me/+example"
        update = dict(update_id=10, message=dict(chat=dict(id=42), message_id=15))
        with (
            patch.object(
                self.agent,
                "answer",
                return_value='Ответ. <a href="https://t.me/c/2000000001/1">Источник</a>',
            ),
            patch.object(bot, "telegram") as send,
        ):
            self.agent.deliver(update, "private", "Где компас?", bot.time.monotonic())
        _, method, payload = send.call_args.args
        self.assertEqual(method, "sendMessage")
        self.assertIn("Первоисточники доступны участникам группы.", payload["text"])
        self.assertIn("https://t.me/c/2000000001/1", payload["text"])
        self.assertEqual(
            payload["reply_markup"]["inline_keyboard"][0][0],
            {"text": "Вступить в группу", "url": self.agent.group_url},
        )

    def test_delivery_deadline(self):
        self.agent.token, self.agent.group_url = "fake", None
        update = dict(update_id=10, message=dict(chat=dict(id=42), message_id=15))
        with patch.object(bot, "telegram") as send, patch.object(self.agent, "answers") as pool:
            future = pool.submit.return_value
            future.result.side_effect = TimeoutError()
            done = bot.Event()
            self.agent.deliver(update, "private", "Где?", bot.time.monotonic() - 46, done)
            future.cancel.assert_called_once()
            future.result.assert_called_once_with(timeout=0)
            self.assertTrue(done.is_set())
            send.assert_called_once()
            self.assertEqual(send.call_args.args[2]["text"], bot.UNAVAILABLE)

    def test_retry_period(self):
        wrong = dict(
            action="search",
            query="место встречи",
            since="2025-12-18T00:00:00+01:00",
            until="2025-12-19T00:00:00+01:00",
        )
        with (
            patch.object(bot, "datetime", wraps=datetime) as clock,
            patch.object(bot, "search", return_value=[]) as search,
            patch.object(
                self.agent, "ask_subq", side_effect=[(wrong, 0), (dict(action="no_answer"), 0)]
            ),
        ):
            clock.now.return_value = NOW
            self.assertEqual(
                self.agent.answer("private", "Что писали про встречу 18 декабря?"), bot.NO_ANSWER
            )
            self.assertEqual(search.call_count, 2)
            for call in search.call_args_list:
                self.assertEqual(
                    call.args[2:], ("2026-12-18T00:00:00+01:00", "2026-12-19T00:00:00+01:00")
                )

    def test_subq_response(self):
        self.agent.key = "fake"
        self.agent.reasoning_effort = "low"
        for reason, content in [
            ("length", None),
            ("length", '{"action":'),
            ("stop", None),
            ("stop", "  "),
            ("stop", '{"action":"no_answer"}'),
        ]:
            with self.subTest(reason=reason, content=content), patch.object(bot, "urlopen") as post:
                body = dict(
                    choices=[dict(finish_reason=reason, message=dict(content=content))],
                    usage=dict(
                        total_tokens=1700,
                        completion_tokens=1500,
                        completion_tokens_details=dict(reasoning_tokens=1400),
                    ),
                )
                post.return_value.__enter__.return_value.read.return_value = bot.json.dumps(body)
                if reason == "length" or not (content or "").strip():
                    with self.assertRaises(bot.IncompleteAnswer):
                        self.agent.ask_subq("", {}, 20)
                    self.assertEqual(
                        bot.json.loads(post.call_args.args[0].data)["max_tokens"], 2500
                    )
                else:
                    self.assertEqual(
                        self.agent.ask_subq("", {}, 50, max_tokens=2500),
                        ({"action": "no_answer"}, 1700),
                    )
                    self.assertEqual(
                        bot.json.loads(post.call_args.args[0].data)["max_tokens"], 2500
                    )

    def test_incomplete_is_not_no_answer(self):
        with (
            patch.object(bot, "search", return_value=[]),
            patch.object(
                self.agent, "ask_subq", side_effect=bot.IncompleteAnswer("empty content")
            ) as ask,
        ):
            self.assertEqual(self.agent.answer("private", "Где компас?"), bot.UNAVAILABLE)
            self.assertEqual(ask.call_count, 2)
            self.assertLess(len(ask.call_args_list[1].args[0]), len(ask.call_args_list[0].args[0]))

    def test_shared_retry_and_deadline(self):
        for errors in (
            [TimeoutError(), bot.IncompleteAnswer("length")],
            [bot.IncompleteAnswer("length"), TimeoutError()],
        ):
            with (
                patch.object(bot, "search", return_value=[]),
                patch.object(self.agent, "ask_subq", side_effect=errors) as ask,
                patch.object(bot.time, "monotonic", return_value=0) as clock,
            ):

                def run(*args, errors=errors):
                    clock.return_value += 25
                    raise errors[ask.call_count - 1]

                ask.side_effect = run
                self.assertEqual(self.agent.answer("private", "Где?"), bot.UNAVAILABLE)
                self.assertEqual([call.args[2] for call in ask.call_args_list], [25, 20])

    def test_successful_retry(self):
        result = dict(found=True, summary="В музее.", ids=[1], items=[])
        with (
            patch.object(
                bot, "search", return_value=[dict(message_id=1, body="В музее.")]
            ) as search,
            patch.object(
                self.agent, "ask_subq", side_effect=[bot.IncompleteAnswer("length"), (result, 100)]
            ),
        ):
            self.assertIn("В музее.", self.agent.answer("private", "Где?"))
            search.assert_called_once()

    def test_string_id_no_retry(self):
        rows = [dict(message_id=7, body="В шкафу.")]
        result = dict(found=True, summary="В шкафу.", ids=["1"])
        with (
            patch.object(bot, "search", return_value=rows) as search,
            patch.object(self.agent, "ask_subq", return_value=(result, 100)) as ask,
        ):
            self.assertIn('/7"', self.agent.answer("private", "Где фонарь?"))
            self.assertEqual((search.call_count, ask.call_count), (1, 1))

    def test_repair_uses_existing_evidence(self):
        rows = [dict(message_id=7, body="В шкафу.")]
        result = dict(found=True, summary="В шкафу.", ids=[1], items=[])
        for bad in [
            dict(result, ids=[99]),
            dict(result, ids=[True]),
            dict(result, items=None),
            dict(action="search", query="фонарь?"),
            dict(action="get_message", message="x"),
            dict(result, summary=""),
            [],
            dict(action="unknown"),
        ]:
            with (
                self.subTest(bad=bad),
                patch.object(bot, "search", return_value=rows) as search,
                patch.object(
                    self.agent, "ask_subq", side_effect=[(bad, 100), (result, 100)]
                ) as ask,
            ):
                self.assertIn("В шкафу.", self.agent.answer("private", "Где фонарь?"))
                search.assert_called_once()
                self.assertEqual(ask.call_count, 2)
                self.assertEqual(ask.call_args.args[1]["messages"][0]["message_id"], 1)

    def test_invalid_sources_never_sent(self):
        bad = dict(found=True, summary="В шкафу.", ids=[99])
        with (
            patch.object(bot, "search", return_value=[dict(message_id=7, body="Тест")]) as search,
            patch.object(self.agent, "ask_subq", return_value=(bad, 100)) as ask,
        ):
            self.assertEqual(self.agent.answer("private", "Где?"), bot.UNAVAILABLE)
            self.assertEqual((search.call_count, ask.call_count), (1, 2))

    def test_typing(self):
        done = bot.Event()
        msg = dict(chat=dict(id=42), is_topic_message=True, message_thread_id=7)
        with patch.object(bot, "telegram", side_effect=OSError()) as send:
            bot.typing("fake", msg, done)
            send.assert_called_once_with(
                "fake", "sendChatAction", dict(chat_id=42, action="typing", message_thread_id=7)
            )
        done.set()
        with patch.object(bot, "telegram") as send:
            bot.typing("fake", msg, done)
            send.assert_not_called()

    def test_budget(self):
        os.environ["SUBQ_BUDGET_USD"] = "0.0014"

        def attempt(_):
            try:
                return subq_usage.reserve("bot", 100, 2500)
            except OSError:
                return 0

        with ThreadPoolExecutor(4) as pool:
            amounts = list(pool.map(attempt, range(8)))
        self.assertEqual(sum(bool(n) for n in amounts), 1)
        with self.assertRaises(OSError):
            subq_usage.reserve("test", 100, 2500)
        subq_usage.settle(
            "bot",
            sum(amounts),
            dict(
                prompt_tokens=100,
                completion_tokens=100,
                prompt_tokens_details=dict(cached_tokens=20),
                completion_tokens_details=dict(reasoning_tokens=75),
            ),
        )
        subq_usage.question(5, False, True)
        with subq_usage.ledger() as db:
            row = db.execute("SELECT * FROM totals WHERE scope='bot'").fetchone()
            self.assertEqual(row["cost"], 5820)
            self.assertEqual(row["reasoning"], 75)
            self.assertEqual(row["reserved"], 0)
            self.assertEqual(row["missing"], 1)
        subq_usage.reserve("test", 100, 2500)
        subq_usage.report()

    def test_timeout_charge(self):
        self.agent.key, self.agent.reasoning_effort = "fake", "low"
        with (
            patch.object(bot, "urlopen", side_effect=TimeoutError()),
            self.assertRaises(TimeoutError),
        ):
            self.agent.ask_subq("", {}, 25)
        with subq_usage.ledger() as db:
            row = db.execute("SELECT * FROM totals WHERE scope='test'").fetchone()
            self.assertEqual(row["pending"], 1)
            self.assertGreater(row["reserved"], 0)

    def discussion(self, mode, live=False, probe=False):
        rows = [
            (1, "Лена", None, "Встреча клуба «Маяк» в пятницу в 18:00 в библиотеке."),
            (2, "Олег", 1, "А сколько стоит вход?"),
            (
                3,
                "Лена",
                1,
                "Поправка по встрече клуба «Маяк»: библиотеку закрыли. Встречаемся в музее в 19:30.",
            ),
            (4, "Нина", 3, "Зал музея забронирован, приходите через боковой вход со двора."),
        ]

        def search(chat_id, query, since, until, **opts):
            self.assertEqual(chat_id, CHAT)
            self.assertEqual(opts["include_authors"], mode == "group")
            return [
                dict(
                    message_id=i,
                    body=body,
                    sent_at=f"2026-12-18T12:0{i}:00+01:00",
                    reply_to_message_id=parent,
                    **({"author_name": name} if opts["include_authors"] else {}),
                )
                for i, name, parent, body in rows
            ]

        def mock_model(instructions, context, timeout, **kwargs):
            if "messages" not in context:
                return {"chat": True, "topics": []}, 0
            for message in context["messages"]:
                self.assertNotIn("author_name", message)
            return dict(
                action="answer",
                found=True,
                summary="В музее в 19:30.",
                ids=[3],
                items=[
                    dict(
                        text="встречу перенесли из библиотеки в музей.", ids=[3], source="уточняет"
                    ),
                    dict(text="заходить со двора.", ids=[4], source="пишет"),
                ],
            ), 0

        ask = self.agent.ask_subq if live else mock_model
        if probe:
            request = ask
            calls = 0

            def ask(instructions, context, timeout, **kwargs):
                nonlocal calls
                # This opt-in probe measures only the evidence answer and pays for one call.
                if "messages" not in context:
                    return {"chat": True, "topics": []}, 0
                if calls:
                    self.fail(
                        "SubQ requested another step. Probe allows only one API call per sample."
                    )
                calls += 1
                started = time.monotonic()
                try:
                    return request(instructions, context, 50, max_tokens=2500)
                except bot.IncompleteAnswer as exc:
                    self.fail(f"{mode}: {exc}")
                except (TimeoutError, bot.URLError) as exc:
                    # Stop before the production loop can retry this sample.
                    self.fail(f"{mode}: {exc}")
                finally:
                    print(
                        f"probe mode={mode} elapsed={time.monotonic() - started:.2f}s", flush=True
                    )

        with (
            patch.object(bot, "search", search),
            patch.object(bot, "read_message", return_value=None),
            patch.object(self.agent, "ask_subq", ask),
            patch.object(bot, "datetime", wraps=datetime) as clock,
        ):
            clock.now.return_value = NOW
            result = self.agent.answer(
                mode, "Что писали 18 декабря про встречу клуба «Маяк»? Где, во сколько и как войти?"
            )
        if live:
            print(result, flush=True)
            self.assertNotEqual(result, bot.UNAVAILABLE, "No answer received from SubQ")
        for word in ("музе", "19:30", "двор", '/3"', '/4"'):
            self.assertIn(word, result.lower())
        if mode == "private":
            self.assertNotRegex(result, "Лена|Олег|Нина|<details>")
        else:
            for word in ("Лена", "Нина", "<details>"):
                self.assertIn(word, result)

    def test_discussion(self):
        for mode in ("group", "private"):
            with self.subTest(mode=mode):
                self.discussion(mode)

    @unittest.skipUnless(os.getenv("RUN_SUBQ_TEST") == "1", "requires live SubQ opt-in")
    def test_live(self):
        self.agent.key = os.environ["SUBQ_API_KEY"]
        self.agent.reasoning_effort = os.getenv("SUBQ_REASONING_EFFORT", "low")
        probe = os.getenv("SUBQ_PROBE") == "1"
        modes = ("group", "private", "private", "group") if probe else ("private", "group")
        for sample, mode in enumerate(modes, 1):
            with self.subTest(sample=sample, mode=mode):
                print(f"sample={sample} mode={mode} probe={probe}", flush=True)
                self.discussion(mode, live=True, probe=probe)


if __name__ == "__main__":
    unittest.main()
