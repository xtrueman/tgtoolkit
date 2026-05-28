"""Функции для работы с таблицей message_embeddings."""

from datetime import datetime
from typing import Any

import psycopg2.extras

import pgconn


def _vec_str(embedding: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in embedding) + "]"


def embedding_upsert(chat_id: int, message_id: int, embedding: list[float]) -> None:
    pgconn.update(
        """
        INSERT INTO message_embeddings (chat_id, message_id, embedding)
        VALUES (%s, %s, %s::vector)
        ON CONFLICT (chat_id, message_id) DO UPDATE
            SET embedding = EXCLUDED.embedding
        """,
        (chat_id, message_id, _vec_str(embedding)),
    )


def embeddings_upsert_batch(chat_id: int, rows: list[tuple[int, list[float]]]) -> None:
    if not rows:
        return
    cur = pgconn.cursor()
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO message_embeddings (chat_id, message_id, embedding)
        VALUES %s
        ON CONFLICT (chat_id, message_id) DO UPDATE
            SET embedding = EXCLUDED.embedding
        """,
        [(chat_id, message_id, _vec_str(embedding)) for message_id, embedding in rows],
        template="(%s, %s, %s::vector)",
    )
    cur.close()


def personal_embeddings_upsert_batch(chat_id: int, rows: list[tuple[int, list[float]]]) -> None:
    if not rows:
        return
    cur = pgconn.cursor()
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO message_embeddings (chat_id, message_id, embedding)
        VALUES %s
        ON CONFLICT (chat_id, message_id) DO UPDATE
            SET embedding = EXCLUDED.embedding
        """,
        [(chat_id, message_id, _vec_str(embedding)) for message_id, embedding in rows],
        template="(%s, %s, %s::vector)",
    )
    cur.close()


def embeddings_missing(chat_id: int, batch_size: int = 500) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT m.message_id, m.text
          FROM messages m
         WHERE m.chat_id = %s
           AND m.text IS NOT NULL AND m.text <> ''
           AND NOT EXISTS (
               SELECT 1 FROM message_embeddings e
                WHERE e.chat_id = m.chat_id AND e.message_id = m.message_id
           )
         ORDER BY m.date
         LIMIT %s
        """,
        (chat_id, batch_size),
    )


def personal_embeddings_missing(chat_id: int, batch_size: int = 500) -> list[dict[str, Any]]:
    return pgconn.select_all(
        """
        SELECT p.telegram_message_id AS message_id, p.message_text AS text
          FROM personal_messages p
         WHERE p.chat_id = %s
           AND p.message_text IS NOT NULL AND p.message_text <> ''
           AND NOT EXISTS (
               SELECT 1 FROM message_embeddings e
                WHERE e.chat_id = p.chat_id AND e.message_id = p.telegram_message_id
           )
         ORDER BY p.created_at
         LIMIT %s
        """,
        (chat_id, batch_size),
    )


def embeddings_search(
    chat_id: int,
    query_embedding: list[float],
    date_from: datetime,
    date_to: datetime,
    limit: int = 50,
) -> list[dict[str, Any]]:
    vec = _vec_str(query_embedding)
    return pgconn.select_all(
        """
        SELECT m.message_id, m.user_id, m.username, m.first_name, m.text, m.date,
               1 - (e.embedding <=> %s::vector) AS score
          FROM message_embeddings e
          JOIN messages m ON m.chat_id = e.chat_id AND m.message_id = e.message_id
         WHERE e.chat_id = %s
           AND m.date >= %s
           AND m.date <= %s
           AND m.text IS NOT NULL AND m.text <> ''
         ORDER BY e.embedding <=> %s::vector
         LIMIT %s
        """,
        (vec, chat_id, date_from, date_to, vec, limit),
    )


def personal_embeddings_search(
    chat_id: int,
    query_embedding: list[float],
    limit: int = 50,
) -> list[dict[str, Any]]:
    vec = _vec_str(query_embedding)
    return pgconn.select_all(
        """
        SELECT p.id,
               p.telegram_id,
               p.role,
               p.message_text,
               p.chat_id,
               p.created_at,
               p.reply_to_id,
               p.reply_to_message_id,
               1 - (e.embedding <=> %s::vector) AS score
          FROM message_embeddings e
          JOIN personal_messages p ON p.chat_id = e.chat_id AND p.telegram_message_id = e.message_id
         WHERE e.chat_id = %s
           AND p.message_text IS NOT NULL AND p.message_text <> ''
         ORDER BY e.embedding <=> %s::vector
         LIMIT %s
        """,
        (vec, chat_id, vec, limit),
    )


def embeddings_count(chat_id: int) -> int:
    return pgconn.select_count(
        "SELECT COUNT(*) FROM message_embeddings WHERE chat_id = %s",
        (chat_id,),
    )


def personal_embeddings_count(chat_id: int) -> int:
    return pgconn.select_count(
        "SELECT COUNT(*) FROM message_embeddings WHERE chat_id = %s",
        (chat_id,),
    )


def embeddings_missing_count(chat_id: int) -> int:
    return pgconn.select_count(
        """
        SELECT COUNT(*)
          FROM messages m
         WHERE m.chat_id = %s
           AND m.text IS NOT NULL AND m.text <> ''
           AND NOT EXISTS (
               SELECT 1 FROM message_embeddings e
                WHERE e.chat_id = m.chat_id AND e.message_id = m.message_id
           )
        """,
        (chat_id,),
    )


def personal_embeddings_missing_count(chat_id: int) -> int:
    return pgconn.select_count(
        """
        SELECT COUNT(*)
          FROM personal_messages p
         WHERE p.chat_id = %s
           AND p.message_text IS NOT NULL AND p.message_text <> ''
           AND NOT EXISTS (
               SELECT 1 FROM message_embeddings e
                WHERE e.chat_id = p.chat_id AND e.message_id = p.telegram_message_id
           )
        """,
        (chat_id,),
    )


def embeddings_coverage(chat_id: int) -> dict[str, int]:
    row = pgconn.select_one(
        """
        SELECT
            COUNT(*) FILTER (WHERE m.text IS NOT NULL AND m.text <> '')::bigint AS total_messages,
            COUNT(e.message_id) FILTER (WHERE e.message_id IS NOT NULL)::bigint AS embedded_messages
        FROM messages m
        LEFT JOIN message_embeddings e
            ON e.chat_id = m.chat_id AND e.message_id = m.message_id
         WHERE m.chat_id = %s
        """,
        (chat_id,),
    )
    return {
        "total_messages": int(row["total_messages"] or 0),
        "embedded_messages": int(row["embedded_messages"] or 0),
    }


def personal_embeddings_coverage(chat_id: int) -> dict[str, int]:
    row = pgconn.select_one(
        """
        SELECT
            COUNT(*) FILTER (WHERE p.message_text IS NOT NULL AND p.message_text <> '')::bigint AS total_messages,
            COUNT(e.message_id) FILTER (WHERE e.message_id IS NOT NULL)::bigint AS embedded_messages
        FROM personal_messages p
        LEFT JOIN message_embeddings e
            ON e.chat_id = p.chat_id AND e.message_id = p.telegram_message_id
         WHERE p.chat_id = %s
        """,
        (chat_id,),
    )
    return {
        "total_messages": int(row["total_messages"] or 0),
        "embedded_messages": int(row["embedded_messages"] or 0),
    }
