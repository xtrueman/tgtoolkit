"""Функции для работы с таблицей messages."""

import json
from datetime import datetime
from typing import Any

import pgconn


def message_upsert(
    chat_id: int,
    message_id: int,
    user_id: int | None,
    username: str | None,
    first_name: str | None,
    text: str | None,
    date: datetime,
    reply_to_message_id: int | None = None,
    has_media_group: bool = False,
    media_group_id: str | None = None,
    media_type: str | None = None,
    extra_data: dict | None = None,
) -> None:
    extra_data_json = json.dumps(extra_data, ensure_ascii=False) if extra_data else None
    pgconn.update(
        """
        INSERT INTO messages
            (chat_id, message_id, user_id, username, first_name, text, date,
             reply_to_message_id, has_media_group, media_group_id, media_type, extra_data)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (chat_id, message_id) DO UPDATE
            SET text                = EXCLUDED.text,
                username            = EXCLUDED.username,
                first_name          = EXCLUDED.first_name,
                reply_to_message_id = EXCLUDED.reply_to_message_id,
                has_media_group     = EXCLUDED.has_media_group,
                media_group_id      = EXCLUDED.media_group_id,
                media_type          = EXCLUDED.media_type,
                extra_data          = EXCLUDED.extra_data
        """,
        (chat_id, message_id, user_id, username, first_name, text, date,
         reply_to_message_id, has_media_group, media_group_id, media_type, extra_data_json),
    )


def messages_get_thread_context(chat_id: int, message_ids: list[int]) -> list[dict[str, Any]]:
    """Возвращает родителей и прямые ответы для списка сообщений.

    Родители: сообщения, на которые ссылаются найденные (reply_to_message_id).
    Дети: сообщения, которые отвечают на найденные.
    """
    if not message_ids:
        return []
    # reply_to_message_id найденных сообщений (родители)
    parents = pgconn.select_all(
        """
        SELECT m.message_id, m.user_id, m.username, m.first_name, m.text, m.date,
               m.reply_to_message_id
          FROM messages m
          JOIN messages src ON src.chat_id = m.chat_id
                            AND src.reply_to_message_id = m.message_id
         WHERE m.chat_id = %s
           AND src.message_id = ANY(%s)
           AND m.text IS NOT NULL AND m.text <> ''
        """,
        (chat_id, message_ids),
    )
    # сообщения, которые отвечают на найденные (дети)
    children = pgconn.select_all(
        """
        SELECT message_id, user_id, username, first_name, text, date,
               reply_to_message_id
          FROM messages
         WHERE chat_id = %s
           AND reply_to_message_id = ANY(%s)
           AND text IS NOT NULL AND text <> ''
        """,
        (chat_id, message_ids),
    )
    return parents + children


def messages_get_by_period(
    chat_id: int,
    date_from: datetime,
    date_to: datetime,
    limit: int = 1000,
) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT message_id, user_id, username, first_name, text, date,
               reply_to_message_id, has_media_group, media_type
          FROM messages
         WHERE chat_id = %s
           AND date >= %s
           AND date <= %s
           AND text IS NOT NULL AND text <> ''
         ORDER BY date
         LIMIT %s
        """,
        (chat_id, date_from, date_to, limit),
    )


def messages_search_fts(chat_id: int, query: str, limit: int = 100) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT message_id, user_id, username, first_name, text, date,
               ts_rank(to_tsvector('simple', coalesce(text, '')),
                       plainto_tsquery('simple', %s)) AS rank
          FROM messages
         WHERE chat_id = %s
           AND to_tsvector('simple', coalesce(text, '')) @@ plainto_tsquery('simple', %s)
         ORDER BY rank DESC, date DESC
         LIMIT %s
        """,
        (query, chat_id, query, limit),
    )


def messages_search_fts_by_period(
    chat_id: int,
    query: str,
    date_from: datetime,
    date_to: datetime,
    limit: int = 100,
) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT message_id, user_id, username, first_name, text, date,
               ts_rank(to_tsvector('simple', coalesce(text, '')),
                       plainto_tsquery('simple', %s)) AS rank
          FROM messages
         WHERE chat_id = %s
           AND date >= %s
           AND date <= %s
           AND to_tsvector('simple', coalesce(text, '')) @@ plainto_tsquery('simple', %s)
         ORDER BY rank DESC, date DESC
         LIMIT %s
        """,
        (query, chat_id, date_from, date_to, query, limit),
    )


def messages_get_recent(chat_id: int, limit: int = 200) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT message_id, user_id, username, first_name, text, date
          FROM messages
         WHERE chat_id = %s
           AND text IS NOT NULL AND text <> ''
         ORDER BY date DESC
         LIMIT %s
        """,
        (chat_id, limit),
    )


def messages_count(chat_id: int) -> int:
    return pgconn.select_count(
        "SELECT COUNT(*) FROM messages WHERE chat_id = %s",
        (chat_id,),
    )


def messages_max_id(chat_id: int) -> int | None:
    row = pgconn.select_one(
        "SELECT MAX(message_id) AS max_id FROM messages WHERE chat_id = %s",
        (chat_id,),
    )
    return row["max_id"] if row else None


def messages_delete_by_chat(chat_id: int) -> int:
    return pgconn.delete(
        "DELETE FROM messages WHERE chat_id = %s",
        (chat_id,),
    )
