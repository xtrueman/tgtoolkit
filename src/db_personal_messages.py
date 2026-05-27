"""Функции для работы с таблицей personal_messages."""

from datetime import datetime
from typing import Any

import pgconn


def personal_message_get_last_entry_id(chat_id: int, telegram_id: int) -> int | None:
    row = pgconn.select_one(
        """
        SELECT id
          FROM personal_messages
         WHERE chat_id = %s
           AND telegram_id = %s
         ORDER BY created_at DESC, id DESC
         LIMIT 1
        """,
        (chat_id, telegram_id),
    )
    return int(row["id"]) if row else None


def personal_message_add(
    telegram_id: int,
    chat_id: int,
    telegram_message_id: int,
    role: str,
    message_text: str,
    reply_to_message_id: int | None = None,
    reply_to_id: int | None = None,
) -> int:
    inserted_id = pgconn.insert(
        """
        INSERT INTO personal_messages (
            telegram_id, chat_id, telegram_message_id, role,
            message_text, reply_to_message_id, reply_to_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (chat_id, telegram_message_id)
        DO NOTHING
        RETURNING id
        """,
        (
            telegram_id,
            chat_id,
            telegram_message_id,
            role,
            message_text,
            reply_to_message_id,
            reply_to_id,
        ),
    )
    if inserted_id is not None:
        return int(inserted_id)
    row = pgconn.select_one(
        """
        SELECT id
          FROM personal_messages
         WHERE chat_id = %s
           AND telegram_message_id = %s
        """,
        (chat_id, telegram_message_id),
    )
    return int(row["id"]) if row else 0


def personal_messages_get_recent(chat_id: int, telegram_id: int, limit: int = 30) -> list[dict[str, Any]]:
    rows = pgconn.select_all(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, created_at
          FROM personal_messages
         WHERE chat_id = %s
           AND telegram_id = %s
         ORDER BY created_at DESC, id DESC
         LIMIT %s
        """,
        (chat_id, telegram_id, limit),
    )
    rows.reverse()
    return rows


def personal_messages_get_all(
    telegram_id: int,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = 1000000,
) -> list[dict[str, Any]]:
    if date_from is None and date_to is None:
        rows = pgconn.select_all(
            """
            SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
                   reply_to_message_id, reply_to_id, created_at
              FROM personal_messages
             WHERE telegram_id = %s
             ORDER BY created_at, id
             LIMIT %s
            """,
            (telegram_id, limit),
        )
        return rows

    if date_from is not None and date_to is not None:
        return pgconn.select_all(
            """
            SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
                   reply_to_message_id, reply_to_id, created_at
              FROM personal_messages
             WHERE telegram_id = %s
               AND created_at >= %s
               AND created_at <= %s
             ORDER BY created_at, id
             LIMIT %s
            """,
            (telegram_id, date_from, date_to, limit),
        )

    if date_from is None:
        return pgconn.select_all(
            """
            SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
                   reply_to_message_id, reply_to_id, created_at
              FROM personal_messages
             WHERE telegram_id = %s
               AND created_at <= %s
             ORDER BY created_at, id
             LIMIT %s
            """,
            (telegram_id, date_to, limit),
        )

    return pgconn.select_all(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, created_at
          FROM personal_messages
         WHERE telegram_id = %s
           AND created_at >= %s
         ORDER BY created_at, id
         LIMIT %s
        """,
        (telegram_id, date_from, limit),
    )


def personal_message_get_id_by_telegram_message(chat_id: int, telegram_message_id: int) -> int | None:
    row = pgconn.select_one(
        """
        SELECT id
          FROM personal_messages
         WHERE chat_id = %s
           AND telegram_message_id = %s
         LIMIT 1
        """,
        (chat_id, telegram_message_id),
    )
    return int(row["id"]) if row else None


def personal_messages_get_range(
    chat_id: int,
    telegram_id: int,
    date_from: datetime,
    date_to: datetime | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    if date_to is None:
        return pgconn.select_all(
            """
            SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
                   reply_to_message_id, reply_to_id, created_at
              FROM personal_messages
             WHERE chat_id = %s
               AND telegram_id = %s
               AND created_at >= %s
             ORDER BY created_at, id
             LIMIT %s
            """,
            (chat_id, telegram_id, date_from, limit),
        )
    return pgconn.select_all(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, created_at
          FROM personal_messages
         WHERE chat_id = %s
           AND telegram_id = %s
           AND created_at >= %s
           AND created_at <= %s
         ORDER BY created_at, id
         LIMIT %s
        """,
        (chat_id, telegram_id, date_from, date_to, limit),
    )
