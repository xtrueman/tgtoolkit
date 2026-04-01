"""Функции для работы с таблицей user_dialogs."""

from datetime import datetime
from typing import Any

import pgconn


def dialog_get_last_entry_id(chat_id: int, user_id: int) -> int | None:
    row = pgconn.select_one(
        """
        SELECT id
          FROM user_dialogs
         WHERE chat_id = %s
           AND user_id = %s
         ORDER BY created_at DESC, id DESC
         LIMIT 1
        """,
        (chat_id, user_id),
    )
    return int(row["id"]) if row else None


def dialog_add(
    user_id: int,
    chat_id: int | None,
    role: str,
    message_text: str,
    reply_to_id: int | None = None,
    period_text: str | None = None,
    llm_model: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    request_bytes: int | None = None,
    response_bytes: int | None = None,
    latency_ms: int | None = None,
) -> int:
    inserted_id = pgconn.insert(
        """
        INSERT INTO user_dialogs (
            user_id, chat_id, role, message_text, reply_to_id, period_text,
            llm_model, prompt_tokens, completion_tokens, total_tokens,
            request_bytes, response_bytes, latency_ms
        )
        VALUES (
            %s, %s, %s::user_dialog_role, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s
        )
        RETURNING id
        """,
        (
            user_id, chat_id, role, message_text, reply_to_id, period_text,
            llm_model, prompt_tokens, completion_tokens, total_tokens,
            request_bytes, response_bytes, latency_ms,
        ),
    )
    return int(inserted_id)


def dialogs_get_recent(chat_id: int, user_id: int, limit: int = 30) -> list[dict[str, Any]]:
    rows = pgconn.select_all(
        """
        SELECT id, user_id, chat_id, role, message_text, reply_to_id,
               period_text, llm_model, prompt_tokens, completion_tokens,
               total_tokens, request_bytes, response_bytes, latency_ms, created_at
          FROM user_dialogs
         WHERE chat_id = %s
           AND user_id = %s
         ORDER BY created_at DESC, id DESC
         LIMIT %s
        """,
        (chat_id, user_id, limit),
    )
    rows.reverse()
    return rows


def dialogs_get_since(
    chat_id: int,
    user_id: int,
    date_from: datetime,
    limit: int = 200,
) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT id, user_id, chat_id, role, message_text, reply_to_id,
               period_text, llm_model, prompt_tokens, completion_tokens,
               total_tokens, request_bytes, response_bytes, latency_ms, created_at
          FROM user_dialogs
         WHERE chat_id = %s
           AND user_id = %s
           AND created_at >= %s
         ORDER BY created_at, id
         LIMIT %s
        """,
        (chat_id, user_id, date_from, limit),
    )

