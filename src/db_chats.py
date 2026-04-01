"""Функции для работы с таблицами chats и user_active_chats."""

from typing import Any

import pgconn


def chat_upsert(chat_id: int, title: str | None, username: str | None) -> None:
    pgconn.update(
        """
        INSERT INTO chats (chat_id, title, username)
        VALUES (%s, %s, %s)
        ON CONFLICT (chat_id) DO UPDATE
            SET title    = EXCLUDED.title,
                username = EXCLUDED.username
        """,
        (chat_id, title, username),
    )


def chat_get(chat_id: int) -> dict[str, Any] | None:
    return pgconn.select_one(
        "SELECT * FROM chats WHERE chat_id = %s",
        (chat_id,),
    )


def chat_get_by_username(username: str) -> dict[str, Any] | None:
    return pgconn.select_one(
        "SELECT * FROM chats WHERE username = %s",
        (username,),
    )


def chats_list() -> list[dict[str, Any]]:
    return pgconn.select_all(
        "SELECT chat_id, title, username, added_at FROM chats ORDER BY added_at",
    )


def user_active_chat_get(user_id: int) -> int | None:
    row = pgconn.select_one(
        "SELECT chat_id FROM user_active_chats WHERE user_id = %s",
        (user_id,),
    )
    return row["chat_id"] if row else None


def user_active_chat_set(user_id: int, chat_id: int) -> None:
    pgconn.update(
        """
        INSERT INTO user_active_chats (user_id, chat_id, updated_at)
        VALUES (%s, %s, NOW())
        ON CONFLICT (user_id) DO UPDATE
            SET chat_id    = EXCLUDED.chat_id,
                updated_at = NOW()
        """,
        (user_id, chat_id),
    )
