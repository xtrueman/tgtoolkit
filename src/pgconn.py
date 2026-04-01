"""
Менеджер соединений с PostgreSQL.

Основные функции:
- Управление соединением с БД (создание, переподключение)
- Предоставление курсоров (обычных и словарных)
- Высокоуровневые helper-функции (select_one, select_all, insert, update, delete)

Использует psycopg2 для работы с PostgreSQL.
Поддерживает автоматическое переподключение при обрыве связи.
"""

from typing import Any, cast

import psycopg2
import psycopg2.extensions
import psycopg2.extras
import psycopg2.sql
from loguru import logger

from config import cfg

DB_CREDENTIALS: dict[str, Any] = {k: v for k, v in cfg.db.items() if k != "autocommit"}

conn: psycopg2.extensions.connection | None = None

Params = tuple[Any, ...] | dict[str, Any] | None
type Query = str | psycopg2.sql.Composable


def is_connection_alive(connection: psycopg2.extensions.connection | None) -> bool:
    if not connection:
        return False
    try:
        if connection.closed != 0:
            return False
        if connection.get_transaction_status() == psycopg2.extensions.TRANSACTION_STATUS_INERROR:
            connection.rollback()
        connection.isolation_level
        return True
    except (psycopg2.OperationalError, psycopg2.InterfaceError, AttributeError):
        return False


def create_connection() -> psycopg2.extensions.connection:
    if cfg.db.autocommit:
        isolation_level = psycopg2.extensions.ISOLATION_LEVEL_AUTOCOMMIT
    else:
        isolation_level = psycopg2.extensions.ISOLATION_LEVEL_READ_COMMITTED
    try:
        new_conn = psycopg2.connect(**DB_CREDENTIALS)
        new_conn.set_isolation_level(isolation_level)
        status = new_conn.poll()
        if status != psycopg2.extensions.POLL_OK:
            logger.warning(f"DB connection status warning: {status}")
        user = DB_CREDENTIALS.get("user") or "unknown"
        dbname = DB_CREDENTIALS.get("database") or DB_CREDENTIALS.get("dbname") or "unknown"
        logger.debug(f"New DB connection created: {user}@{dbname}")
        return new_conn
    except Exception as e:
        logger.error(f"Error creating DB connection: {e}")
        raise


def get_connection() -> psycopg2.extensions.connection:
    global conn
    if is_connection_alive(conn):
        assert conn is not None
        return conn
    if conn is not None:
        try:
            conn.close()
        except Exception as exc:
            logger.warning("Failed to close old DB connection: {}", exc)
        logger.info("Old DB connection closed")
    conn = create_connection()
    return conn


def cursor() -> psycopg2.extensions.cursor:
    return get_connection().cursor()


def dict_cursor() -> psycopg2.extras.RealDictCursor:
    return get_connection().cursor(cursor_factory=psycopg2.extras.RealDictCursor)


def select_one(query: Query, params: Params = None) -> psycopg2.extras.RealDictRow | None:
    cur = dict_cursor()
    try:
        cur.execute(query, params or ())
        return cur.fetchone()
    finally:
        cur.close()


def select_one_list(query: Query, params: Params = None) -> tuple[Any, ...] | None:
    cur = cursor()
    try:
        cur.execute(query, params or ())
        return cur.fetchone()
    finally:
        cur.close()


def select_count(query: Query, params: Params = None) -> int:
    result = select_one_list(query, params)
    return result[0] if result else 0


def select_all(query: Query, params: Params = None) -> list[dict[str, Any]]:
    cur = dict_cursor()
    try:
        cur.execute(query, params or ())
        return cast(list[dict[str, Any]], cur.fetchall())
    finally:
        cur.close()


def select_all_list(query: Query, params: Params = None) -> list[tuple[Any, ...]]:
    cur = cursor()
    try:
        cur.execute(query, params or ())
        return cur.fetchall()
    finally:
        cur.close()


def insert(query: Query, params: Params = None) -> Any:
    cur = cursor()
    try:
        cur.execute(query, params or ())
        result = cur.fetchone()
        return result[0] if result else None
    finally:
        cur.close()


def update(query: Query, params: Params = None) -> int:
    cur = cursor()
    try:
        cur.execute(query, params or ())
        return cur.rowcount
    finally:
        cur.close()


def delete(query: Query, params: Params = None) -> int:
    cur = cursor()
    try:
        cur.execute(query, params or ())
        return cur.rowcount
    finally:
        cur.close()


def rollback() -> None:
    connection = get_connection()
    try:
        connection.rollback()
    except Exception as exc:
        logger.warning("DB rollback failed: {}", exc)
