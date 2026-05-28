"""Функции для работы с таблицей personal_messages."""

import json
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
    has_media_group: bool = False,
    media_group_id: str | None = None,
    media_type: str | None = None,
    extra_data: dict | None = None,
) -> int:
    extra_data_json = json.dumps(extra_data, ensure_ascii=False) if extra_data else None
    inserted_id = pgconn.insert(
        """
        INSERT INTO personal_messages (
            telegram_id, chat_id, telegram_message_id, role, message_text,
            reply_to_message_id, reply_to_id, has_media_group, media_group_id,
            media_type, extra_data
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (chat_id, telegram_message_id) DO UPDATE
        SET message_text       = EXCLUDED.message_text,
            telegram_id        = EXCLUDED.telegram_id,
            role               = EXCLUDED.role,
            reply_to_message_id = EXCLUDED.reply_to_message_id,
            reply_to_id         = EXCLUDED.reply_to_id,
            has_media_group     = EXCLUDED.has_media_group,
            media_group_id      = EXCLUDED.media_group_id,
            media_type          = EXCLUDED.media_type,
            extra_data          = EXCLUDED.extra_data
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
            has_media_group,
            media_group_id,
            media_type,
            extra_data_json,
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
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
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
                   reply_to_message_id, reply_to_id, has_media_group, media_group_id,
                   media_type, extra_data, created_at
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
                   reply_to_message_id, reply_to_id, has_media_group, media_group_id,
                   media_type, extra_data, created_at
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
                   reply_to_message_id, reply_to_id, has_media_group, media_group_id,
                   media_type, extra_data, created_at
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
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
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


def personal_message_get_row_by_telegram_message(
    chat_id: int,
    telegram_message_id: int,
) -> dict[str, Any] | None:
    return pgconn.select_one(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
          FROM personal_messages
         WHERE chat_id = %s
           AND telegram_message_id = %s
         LIMIT 1
        """,
        (chat_id, telegram_message_id),
    )


def personal_message_get_by_id(entry_id: int) -> dict[str, Any] | None:
    return pgconn.select_one(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
          FROM personal_messages
         WHERE id = %s
         LIMIT 1
        """,
        (entry_id,),
    )


def personal_messages_get_by_entry_ids(ids: list[int], *, chat_id: int | None = None) -> list[dict[str, Any]]:
    if not ids:
        return []
    query = """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
          FROM personal_messages
         WHERE id = ANY(%s)
    """
    params = [ids]
    if chat_id is not None:
        query += "    AND chat_id = %s"
        params.append(chat_id)
    query += " ORDER BY created_at, id"
    return pgconn.select_all(query, tuple(params))


def personal_messages_get_children(chat_id: int, parent_ids: list[int]) -> list[dict[str, Any]]:
    if not parent_ids:
        return []
    return pgconn.select_all(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
          FROM personal_messages
         WHERE chat_id = %s
           AND reply_to_id = ANY(%s)
         ORDER BY created_at, id
        """,
        (chat_id, parent_ids),
    )


def personal_messages_get_nearby_rows(
    chat_id: int,
    entry_id: int,
    radius: int = 2,
) -> list[dict[str, Any]]:
    if radius <= 0:
        return []
    anchor = personal_message_get_by_id(entry_id)
    if not anchor:
        return []
    created_at = anchor.get("created_at")
    anchor_id = anchor.get("id")
    if not created_at or anchor_id is None:
        return [anchor]
    before_rows = pgconn.select_all(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
          FROM personal_messages
         WHERE chat_id = %s
           AND (
                created_at < %s OR (created_at = %s AND id < %s)
           )
         ORDER BY created_at DESC, id DESC
         LIMIT %s
        """,
        (chat_id, created_at, created_at, anchor_id, radius),
    )
    after_rows = pgconn.select_all(
        """
        SELECT id, telegram_id, chat_id, telegram_message_id, role, message_text,
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
          FROM personal_messages
         WHERE chat_id = %s
           AND (
                created_at > %s OR (created_at = %s AND id > %s)
           )
         ORDER BY created_at ASC, id ASC
         LIMIT %s
        """,
        (chat_id, created_at, created_at, anchor_id, radius),
    )
    rows = before_rows[::-1] + [anchor] + after_rows
    rows.sort(key=lambda item: (item["created_at"], item["id"]))
    return rows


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
                   reply_to_message_id, reply_to_id, has_media_group, media_group_id,
                   media_type, extra_data, created_at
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
               reply_to_message_id, reply_to_id, has_media_group, media_group_id,
               media_type, extra_data, created_at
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


def personal_messages_delete_by_telegram_ids(telegram_ids: list[int]) -> int:
    if not telegram_ids:
        return 0
    rows = pgconn.delete(
        """
        DELETE FROM personal_messages
         WHERE telegram_id = ANY(%s)
        """,
        (telegram_ids,),
    )
    return rows
