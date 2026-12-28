DO $$
DECLARE
    test_chat constant bigint := -1002000000001;
    rare_phrase constant text := '"мандариновый телескоп"';
BEGIN
    IF (SELECT count(*) FROM messages WHERE chat_id = test_chat) <> 20 THEN
        RAISE EXCEPTION 'Expected 20 messages in the test group';
    END IF;

    IF (SELECT array_agg(message_id) FROM search_messages(test_chat, rare_phrase))
        IS DISTINCT FROM ARRAY[9::bigint] THEN
        RAISE EXCEPTION 'Rare phrase search should return only message 9';
    END IF;

    IF NOT EXISTS (SELECT FROM search_messages(
        test_chat, rare_phrase, '2026-12-04 00:00+01', '2026-12-05 00:00+01'
    )) OR EXISTS (SELECT FROM search_messages(
        test_chat, rare_phrase, '2026-12-05 00:00+01', NULL
    )) OR EXISTS (SELECT FROM search_messages(
        test_chat, rare_phrase, NULL, '2026-12-04 10:00+01'
    )) THEN
        RAISE EXCEPTION 'Date filtering failed';
    END IF;

    IF (SELECT body FROM get_message(test_chat, 9)) IS DISTINCT FROM
        'Нашла мандариновый телескоп в синем шкафу. Коробка лежит на второй полке.'
        OR (SELECT reply_to_message_id FROM get_message(test_chat, 10)) IS DISTINCT FROM 9 THEN
        RAISE EXCEPTION 'Full text or reply lookup failed';
    END IF;

    IF EXISTS (SELECT FROM search_messages(-1002000000003, rare_phrase))
        OR EXISTS (SELECT FROM get_message(-1002000000003, 9))
        OR EXISTS (SELECT FROM get_message(-1002000000002, 10))
        OR (SELECT body FROM search_messages(-1002000000002, rare_phrase))
            IS DISTINCT FROM 'Мандариновый телескоп во второй группе.' THEN
        RAISE EXCEPTION 'Source scoping failed';
    END IF;

    RAISE NOTICE 'Step 2 checks passed';
END;
$$;

-- Run against disposable fixtures after migrations. Roll back the synthetic edit.
BEGIN;
DO $$
DECLARE
    test_chat constant bigint := -1002000000001;
BEGIN
    INSERT INTO messages (chat_id, message_id, body, search_body, sent_at,
                          redaction_status, redaction_model, redaction_rules)
    VALUES (test_chat, 90001, '[PII] пробнаязаявка', 'пробнаязаявка', now(),
            'clean', 'test', 'v2');
    IF NOT EXISTS (SELECT FROM search_messages(test_chat, 'пробнаязаявка'))
        OR EXISTS (SELECT FROM search_messages(test_chat, 'PII'))
        OR (SELECT body FROM get_message(test_chat, 90001)) IS DISTINCT FROM '[PII] пробнаязаявка'
    THEN
        RAISE EXCEPTION 'Masked display or marker-free search failed';
    END IF;
    UPDATE messages SET redaction_status = 'failed', body = '', search_body = ''
    WHERE chat_id = test_chat AND message_id = 90001;
    IF EXISTS (SELECT FROM get_message(test_chat, 90001))
        OR EXISTS (SELECT FROM search_messages(test_chat, 'пробнаязаявка'))
    THEN
        RAISE EXCEPTION 'Failed edit still retrievable';
    END IF;
END;
$$;
ROLLBACK;
