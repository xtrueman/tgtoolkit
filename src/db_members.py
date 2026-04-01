"""Функции для работы с таблицей chat_members."""

from typing import Any

import pgconn

_period_column_ready = False


def _ensure_period_column() -> None:
    global _period_column_ready
    if _period_column_ready:
        return
    pgconn.update(
        """
        ALTER TABLE chat_members
        ADD COLUMN IF NOT EXISTS period TEXT
        """,
    )
    _period_column_ready = True


def member_upsert(
    chat_id: int,
    user_id: int,
    username: str | None,
    first_name: str | None,
    last_name: str | None,
) -> None:
    pgconn.update(
        """
        INSERT INTO chat_members (chat_id, user_id, username, first_name, last_name, is_active, updated_at)
        VALUES (%s, %s, %s, %s, %s, TRUE, NOW())
        ON CONFLICT (chat_id, user_id) DO UPDATE
            SET username   = EXCLUDED.username,
                first_name = EXCLUDED.first_name,
                last_name  = EXCLUDED.last_name,
                is_active  = TRUE,
                updated_at = NOW()
        """,
        (chat_id, user_id, username, first_name, last_name),
    )


def member_deactivate(chat_id: int, user_id: int) -> None:
    pgconn.update(
        """
        UPDATE chat_members
           SET is_active = FALSE, updated_at = NOW()
         WHERE chat_id = %s AND user_id = %s
        """,
        (chat_id, user_id),
    )


def member_is_active(chat_id: int, user_id: int) -> bool:
    row = pgconn.select_one(
        "SELECT is_active FROM chat_members WHERE chat_id = %s AND user_id = %s",
        (chat_id, user_id),
    )
    return bool(row and row["is_active"])


def members_list(chat_id: int) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT user_id, username, first_name, last_name, period, is_active, updated_at
          FROM chat_members
         WHERE chat_id = %s
         ORDER BY first_name, username
        """,
        (chat_id,),
    )


def member_get_period(chat_id: int, user_id: int) -> str | None:
    _ensure_period_column()
    row = pgconn.select_one(
        "SELECT period FROM chat_members WHERE chat_id = %s AND user_id = %s",
        (chat_id, user_id),
    )
    if not row:
        return None
    return row.get("period")


def member_set_period(chat_id: int, user_id: int, period: str) -> None:
    _ensure_period_column()
    pgconn.update(
        """
        INSERT INTO chat_members (chat_id, user_id, period, is_active, updated_at)
        VALUES (%s, %s, %s, TRUE, NOW())
        ON CONFLICT (chat_id, user_id) DO UPDATE
            SET period     = EXCLUDED.period,
                is_active  = TRUE,
                updated_at = NOW()
        """,
        (chat_id, user_id, period),
    )
