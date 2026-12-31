"""Offline checks for literal fact links and group previews."""

import re
from unittest import TestCase
from unittest.mock import patch

from src.librarian.answers import universal_agent as agent
from src.librarian.answers.reply_format import format_group, render_answer, supplied_links
from src.librarian.privacy.redaction import CleanText

CHAT = -100123


def render(summary, items, *, mode="group", **opts):
    data = dict(found=True, summary=summary, ids=[1], items=items, anchors=["вход в музей"])
    return render_answer(data, mode, set(range(1, 32)), CHAT, "", **opts)


class InlineTests(TestCase):
    def test_short_answer_links_the_fact(self):
        result = render("Оплатите вход в музей на месте.", [], authors={1: "Анна"})
        self.assertEqual(
            result, '<p>Оплатите <a href="https://t.me/c/123/1">вход в музей</a> на месте.</p>'
        )

    def test_no_repeated_links_or_author_names(self):
        result = render(
            "Оплатите вход в музей.",
            [
                dict(text="Вход по записи.", ids=[1]),
                dict(text="Вход по записи!", ids=[2]),
                dict(text="Билеты для детей бесплатные.", ids=[3]),
            ],
            excluded=supplied_links("Вот https://t.me/c/123/1?single и t.me/c/123/3."),
            authors={1: "Анна"},
        )
        self.assertEqual(result.count("href="), 1)
        self.assertIn('href="https://t.me/c/123/2"', result)
        self.assertEqual(re.sub("<[^>]+>", "", result).count("Вход по записи"), 1)
        self.assertNotRegex(result, "Анна|Источник|подробнее|<details>")

    def test_repeated_suggestion_keeps_new_condition(self):
        result = render(
            "Искать советовали в чате Липа и в приложении Клён.",
            [
                dict(text="Подойдёт также приложение Клён.", ids=[1]),
                dict(text="В чат пускают по приглашению.", ids=[1]),
            ],
        )
        self.assertEqual(result.count("Клён"), 1)
        self.assertIn("по приглашению", result)
        self.assertEqual(result.count("href="), 1)

    def test_keep_distinct_sources_conditions_and_negation(self):
        result = render(
            "Приложение Клён не подошло.",
            [
                dict(text="Подойдёт приложение Клён.", ids=[1]),
                dict(text="Приложение Клён.", ids=[2]),
                dict(text="В будни ждали 3 дня.", ids=[3]),
                dict(text="В выходные ждали 7 дней.", ids=[4]),
            ],
        )
        self.assertEqual(result.count("href="), 4)
        self.assertEqual(result.count("Клён"), 3)
        self.assertIn("3 дня", result)
        self.assertIn("7 дней", result)

    def test_concrete_preview_keeps_qualification_and_links(self):
        result = render(
            "Ждали четыре дня. Это один случай.",
            [
                dict(text="Ждали четыре дня.", ids=[1]),
                dict(text="Ещё один случай. " + "А" * 250, ids=[2]),
            ],
        )
        title = re.sub("<[^>]+>", "", result.split("</summary>")[0])
        self.assertEqual(title, "Ждали четыре дня. Это один случай.")
        self.assertEqual(re.sub("<[^>]+>", "", result).count("четыре дня"), 1)
        self.assertEqual(result.count("href="), 2)

    def test_generic_summary_promotes_first_verified_example(self):
        data = dict(
            found=True,
            summary="Примеры из обсуждения",
            ids=[],
            items=[
                dict(text="Первый ответ пришёл через неделю.", ids=[1]),
                dict(text="Другой случай. " + "А" * 250, ids=[2]),
            ],
        )
        result = render_answer(data, "group", {1, 2}, CHAT, "")
        self.assertNotIn("из обсуждения", result)
        self.assertIn("/123/1", result.split("</summary>")[0])
        self.assertEqual(result.count("неделю"), 1)
        self.assertIn("/123/2", result)

    def test_boundary_and_full_detail(self):
        self.assertNotIn("<details>", format_group("А" * 280))
        text = "Вход свободный. " + "Б" * 265
        self.assertEqual(len(text), 281)
        answer = format_group(text)
        self.assertIn("<summary><b>Вход свободный.</b></summary>", answer)
        self.assertIn("Б" * 265, answer)
        self.assertNotIn("…", answer)

    def test_private_has_ten_details_and_no_spoiler(self):
        result = render(
            "Вход свободный.",
            [
                dict(text=f"Длинное пояснение к отдельному правилу {i}.", ids=[i])
                for i in range(2, 20)
            ],
            mode="private",
        )
        self.assertEqual(result.count("• "), 10)
        self.assertNotIn("<details>", result)
        self.assertNotIn("<p>", result)

    def test_untrusted_anchor_cannot_inject_or_create_a_link(self):
        result = render(
            "Оплатите вход в музей.",
            [
                dict(
                    text="Отдел <тест> & касса (сообщение 99).",
                    ids=[2],
                    anchors=['" href="https://evil.invalid'],
                ),
            ],
        )
        self.assertNotRegex(result, "evil|<тест>|сообщение 99")
        self.assertIn("&lt;тест&gt;", result)
        with self.assertRaises(ValueError):
            render("Оплатите вход в музей.", [dict(text="Пункт без опоры.", ids=[888])])

    def test_twenty_distinct_facts_in_one_answer(self):
        bot = object.__new__(agent.UniversalAgent)
        bot.chat_id = CHAT
        bot.username = "bot"
        bot.public_username = ""
        bot.knowledge_enabled = False
        hits = [
            dict(message_id=500 + i, body=f"Подтвердите этап {i} заявки.") for i in range(1, 21)
        ]
        items = [
            dict(text=r["body"], message_id=i, anchor=f"этап {i}") for i, r in enumerate(hits, 1)
        ]
        actions = [
            (dict(action="search_chat"), 0),
            (dict(action="answer", text="Заполните заявку.", ids=[], items=items), 0),
        ]
        with (
            patch.object(agent, "clean", side_effect=lambda t: CleanText(t, t)),
            patch.object(agent, "search", return_value=hits),
            patch.object(bot, "ask_subq", side_effect=actions),
        ):
            result = bot.answer("group", "Как оформить заявку?")
        self.assertIn("<summary><b>Заполните заявку.</b></summary>", result)
        self.assertEqual(result.count("<a "), 20)
        for i in range(1, 21):
            self.assertIn(f'<a href="https://t.me/c/123/{500 + i}">этап {i}</a>', result)
