"""Public FAQ adaptations. Run with an isolated VPS database and explicit API opt-in."""

import json
import os
import time
from pathlib import Path

from src.librarian.answers.telegram_reply import TelegramReplies
from src.librarian.dialogue.dialogue import Turn

CASES = [
    (
        "elster",
        "Я фрилансер без Gewerbe. Какую анкету открыть в ELSTER для регистрации в налоговой?",
    ),
    (
        "elster",
        "В ELSTER какой Finanzamt выбирать для нового Einzelunternehmen, если живу в другом городе?",
    ),
    (
        "elster_start",
        "Зарегистрировал Gewerbe. Как теперь получить Steuernummer и какой срок подачи анкеты?",
    ),
    (
        "elster_start",
        "Пока нет Steuernummer. Если зарегистрироваться в ELSTER по e-mail, смогу сразу сдавать все декларации?",
    ),
    ("bmf", "Выставляю E-Rechnung частной фирме в Германии. Обязательно ли указывать Leitweg-ID?"),
    ("bmf", "Какие форматы E-Rechnung в Германии признаёт BMF? Подойдёт обычный PDF?"),
    (
        "bmf",
        "Я Kleinunternehmer. Нужно ли уметь принимать E-Rechnung и достаточно ли почтового ящика e-mail?",
    ),
    ("bmf", "Прислали XRechnung в XML. Как посмотреть её в читаемом виде через ELSTER?"),
    ("ba", "В Jobcenter попросили бизнес-план для Einstiegsgeld. Какие ещё документы готовить?"),
    ("ba", "Как долго могут платить Einstiegsgeld и вычтут ли его из основного пособия?"),
    (
        "ba_grant",
        "Заканчиваются первые шесть месяцев Gründungszuschuss. Продление автоматическое или надо ещё раз подать заявление?",
    ),
    (
        "ba_grant",
        "Сколько дней ALG I должно остаться к началу самостоятельной деятельности для Gründungszuschuss? Есть ли исключения?",
    ),
    ("drv", "Куда онлайн подавать на проверку статуса самозанятого в DRV и какой номер формы?"),
    (
        "drv_faq",
        "Заказчик не хочет вместе подавать заявление на Statusfeststellung. Могу ли я сам инициировать проверку?",
    ),
    ("drv_faq", "Сколько в среднем длится Statusfeststellungsverfahren и как его ускорить?"),
    ("none", "Сколько точно дней будет обрабатывать мою анкету Finanzamt в Мюнхене?"),
    ("none", "Кто в Берлине бесплатно переведёт мне договор аренды на русский?"),
    (
        "elster_start",
        "Получил регистрационный сертификат ELSTER только по электронной почте. Что делать с аккаунтом после получения налогового номера?",
    ),
    ("ba", "Если бизнес-план выглядит убедительно, Jobcenter обязан выдать Einstiegsgeld?"),
    (
        "drv",
        "Является ли решение Clearingstelle о статусе обязательным или это просто консультация?",
    ),
    (
        "bmf",
        "Покупатель — обычная немецкая фирма. Нужно ли запрашивать у него Leitweg-ID как при работе с госзаказчиком?",
    ),
]


def run(indices):
    if (
        os.getenv("RUN_GUIDANCE_TEST") != "1"
        or not Path("../utfdb/PG_VERSION").exists()
        or os.environ["CHAT_BOT_DB_HOST"] != str(Path.cwd().parent)
    ):
        raise SystemExit("Isolated test cluster and explicit opt-in required")
    agent = object.__new__(TelegramReplies)
    agent.chat_id, agent.username, agent.public_username = -1008888123, "test_bot", ""
    agent.usage_scope = "test"
    agent.key = os.environ["SUBQ_API_KEY"]
    agent.reasoning_effort = "low"
    agent.knowledge_enabled = True
    for i in indices:
        _, query = CASES[i]
        start = time.monotonic()
        result = agent.answer("private", query, turn=Turn())
        print(
            json.dumps(
                {"case": i + 1, "seconds": round(time.monotonic() - start, 2), "answer": result},
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    run(range(len(CASES)))
