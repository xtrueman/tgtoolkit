# AGENTS.md — инструкции для AI-агентов

Этот файл описывает соглашения, структуру и правила для AI-агентов, работающих с кодовой базой tgsummarizer.

---

## Обзор проекта

Telegram-бот для анализа истории групповых чатов через LLM. Стек: Python 3.12+, python-telegram-bot v20+ (async), Telethon, PostgreSQL + pgvector (без ORM), OpenRouter API (Gemini 2.0 Flash), httpx (async HTTP).

---

## Структура директорий

```
bin/        — исполняемые скрипты (запускаются напрямую, без if __name__ == "__main__")
src/        — модули (импортируются через PYTHONPATH=src)
config/     — YAML-конфиги (слоёная конфигурация через OmegaConf)
sql/        — DDL-схемы
tests/      — тесты (pytest)
logs/       — логи (создаются автоматически, не в git)
docs/       — документация (changelog, заметки)
```

---

## Правила написания кода

### Стиль

- Использовать **процедурный подход** — никаких классов для моделей и утилит БД.
- Никаких `try/except` внутри функций БД — исключения пробрасываются наверх.
- Никакого `if __name__ == "__main__":` в запускаемых скриптах — код выполняется напрямую.
- Пустая строка в конце каждого файла.
- Без trailing whitespace.
- Без лишних комментариев.
- `max-line-length = 130` (см. `.flake8`).

### Импорты

- Собственные модули — **всегда импортировать модуль целиком**, не отдельные функции:
  ```python
  import db_messages          # правильно
  from db_messages import message_upsert  # неправильно
  ```
- Обращение через квалифицированное имя: `db_messages.message_upsert(...)`.
- Настройки — через `cfg.*`, не через `from config import X`.

### Конфигурация

- Конфиги — только через `from config import cfg`. Никакого `python-dotenv`.
- Секреты — в `config/local.yaml` (не в git).
- Публичные дефолты — в `config/*.yaml` с заглушкой `"!!!"`.

### Логирование

- Использовать **loguru** (`from loguru import logger`).
- В функциях БД — **без логирования**. Только в бизнес-логике.
- LLM-трассировка — через `logger.bind(llm_trace=True)` в `src/llm.py` → пишется в `logs/llm.log`.

### База данных

- Обёртка — `src/pgconn.py` (`pgconn.select_all`, `pgconn.select_one`, `pgconn.update`, `pgconn.select_count`).
- DDL — только в `sql/schema.sql`.
- `sql/schema.sql` — справочный (reference) файл для AI-агентов и разработчиков; использовать для понимания целевой структуры БД. Идемпотентность и runtime-защиты (например, `DO $$ ...`) держать в миграциях, а не в справочном файле.
- Функции БД — в `src/db_*.py`.
- Используется `ON CONFLICT ... DO UPDATE` (upsert) для идемпотентности.
- `extra_data JSONB` — сериализация через `json.dumps(..., ensure_ascii=False)`, передаётся как `%s::jsonb`.
- Батчевые вставки эмбеддингов — через `psycopg2.extras.execute_values()` с шаблоном `(%s, %s, %s::vector)`, **не в цикле**.

### Асинхронность

- Все HTTP-запросы (LLM, embedding API) — **только через `httpx.AsyncClient`**, `await client.post(...)`.
- Никаких `threading.Lock` — в async event loop нет race conditions при инициализации одиночных ресурсов.
- CPU-bound операции (локальная embedding-модель) — через `asyncio.to_thread(...)`.
- В bot_handlers.py использовать `await embeddings.async_embed_text(...)` / `await embeddings.async_embed_texts(...)`.
- В скриптах (bin/) допустимы синхронные `embeddings.embed_text(...)` / `embeddings.embed_texts(...)`.

---

## Ключевые модули и их назначение

| Файл | Назначение |
|------|-----------|
| `src/config.py` | OmegaConf, слоёные YAML, AttrDict |
| `src/pgconn.py` | Тонкая обёртка над psycopg2 |
| `src/llm.py` | Async запросы к OpenRouter, LLM-логирование |
| `src/embeddings.py` | Генерация эмбеддингов: `api` (httpx) или `local` (sentence-transformers) |
| `src/logsetup.py` | Инициализация loguru (файл + консоль) |
| `src/tg_utils.py` | Извлечение текста/медиатипа из PTB-сообщений |
| `src/db_chats.py` | `chat_upsert`, `chat_get`, `chat_get_by_username`, `chats_list`, `user_active_chat_*` |
| `src/db_members.py` | `member_upsert`, `member_deactivate`, `member_get_period`, `member_set_period` |
| `src/db_messages.py` | `message_upsert`, `messages_get_by_period`, `messages_search_fts_by_period`, `messages_get_thread_context`, `messages_count`, `messages_max_id` |
| `src/db_embeddings.py` | `embedding_upsert`, `embeddings_upsert_batch`, `embeddings_missing`, `embeddings_search`, `embeddings_count`, `embeddings_missing_count` |
| `src/bot_handlers.py` | Все обработчики PTB, query planner, гибридный retrieval, thread expansion, HTML-форматирование |
| `bin/bot_run.py` | Регистрация хендлеров, явный lifecycle (initialize→start→polling→stop→shutdown) |
| `bin/chat_add.py` | Регистрация чата: `--chat-id`, `--username` (алиас), `--title`; `--update` обновляет chat_members |
| `bin/chat_import.py` | Импорт истории Telegram → PostgreSQL через Telethon (инкрементальный по `min_id`) |
| `bin/chat_reindex.py` | Генерация эмбеддингов для всех сообщений чата батчами, прогресс + финальная статистика |
| `bin/chats_list.py` | Список чатов user-аккаунта через Telethon |

---

## Соглашения по Telethon

- Python 3.14 сломал `telethon.sync` — использовать только async API:
  ```python
  from telethon import TelegramClient   # не from telethon.sync
  async def main():
      async with client:
          ...
  asyncio.run(main())
  ```
- Session — `StringSession` из `cfg.telegram.telethon.session_string`.
- `api_id` передаётся как `int(...)`.

---

## Соглашения по PTB (python-telegram-bot)

- Версия 20+, async Application.
- Хендлеры регистрируются в `bin/bot_run.py`.
- В группах — реагировать только на @упоминание (`_is_bot_mentioned`).
- Mediagroup: буферизация через `_pending_groups` / `_pending_tasks` с `asyncio.sleep(0.5)`.
- Текст из PTB-сообщений — через `tg_utils.extract_post_text_markdown(msg)`.
- Ответы бота — в Telegram HTML (`parse_mode="HTML"`), функция `_reply_html()`:
  - Поддерживает `<b>`, `<i>`, `<code>`, `<blockquote>` (для цитат 1:1).
  - Разбивает текст на части по 4096 символов.
  - При ошибке парсинга HTML делает fallback на plain text.

---

## Retrieval-логика (текущая)

### Query Planner

Перед retrieval выполняется LLM-вызов (`temperature=0`, `parse_json=True`, модель `cfg.ai.openrouter.planner_model`):

```json
{
  "intent": "factoid",
  "period": "последняя неделя",
  "search_queries": ["PR ревью", "pull request код ревью"],
  "notes": "Ищем упоминания code review и PR"
}
```

- `intent`: `list` / `factoid` / `summary` / `timeline`
- `period`: строка периода для переопределения, или `null`
- `search_queries`: список из 1–3 оптимизированных запросов
- `notes`: подсказки для синтеза (передаются в финальный промпт)

### Период

- Определяется из ответа планировщика → inline-override в тексте → `/period` пользователя.
- `"all_time"` → `datetime(2000,1,1)` ... `now()`.
- Парсинг через `_parse_period` / `_normalize_period_text` в `bot_handlers.py`.

### Гибридный retrieval

Для каждого `search_query` из плана:

1. **FTS**: `messages_search_fts_by_period(chat_id, sq, date_from, date_to)` через `plainto_tsquery('simple', ...)`.
2. **Vector**: `embeddings_search(chat_id, await async_embed_text(sq), date_from, date_to, limit=VEC_LIMIT)`.
   - Фильтр по score: `score >= VEC_MIN_SCORE` (по умолчанию `0.40`).
   - Метрика: cosine similarity (`1 - <=>` cosine distance).
3. Результаты объединяются по `message_id`, дедуплицируются.
4. **Thread expansion**: `messages_get_thread_context(chat_id, message_ids)` — один уровень родителей и детей, рекурсии нет.

### Синтез

- Контекст обрезается до `cfg.bot.max_chars_context` (80 000 символов), целыми строками.
- LLM получает system prompt + `notes` от планировщика + контекст `[YYYY-MM-DD HH:MM] username: text`.
- Ответ отправляется через `_reply_html()`.

---

## Embedding-провайдеры

| Провайдер | Поведение |
|-----------|-----------|
| `api` (по умолчанию) | HTTP POST к `cfg.ai.embeddings.api_url/v1/embeddings`. `sentence_transformers` **никогда не импортируется**. |
| `local` | Ленивая загрузка `SentenceTransformer` внутри `_get_local_model()`. В режиме `api` эта функция не вызывается. |

- Модель: `cfg.ai.embeddings.model` (по умолчанию `cointegrated/LaBSE-en-ru`, 768 измерений).
- Батч-размер для скриптов: `cfg.ai.embeddings.batch_size` (по умолчанию 128).
- Ленивый импорт `sentence_transformers` обязателен — не выносить на уровень модуля.

---

## Батчевые операции с эмбеддингами

`embeddings_upsert_batch` использует `psycopg2.extras.execute_values()`:

```python
psycopg2.extras.execute_values(
    cur,
    "INSERT INTO message_embeddings (chat_id, message_id, embedding) VALUES %s "
    "ON CONFLICT (chat_id, message_id) DO UPDATE SET embedding = EXCLUDED.embedding",
    [(chat_id, message_id, _vec_str(embedding)) for message_id, embedding in rows],
    template="(%s, %s, %s::vector)",
)
```

- `_vec_str(embedding)` → `"[f1,f2,...,f768]"` (строка, не список).
- Никогда не использовать цикл с `embedding_upsert` для батчей.

---

## Именование в БД

- `chats.username` — **пользовательский алиас**, задаётся вручную в `chat_add.py`. Не Telegram username.
- `chat_id` — внутренний Telegram ID (BIGINT, отрицательный для групп).
- В командах бота (`/changechat`, `--username`) используется алиас, не `chat_id`.

---

## Тестирование

```bash
make test        # все тесты
make test-fast   # только без тега db
make lint        # flake8
```

Конфигурация pytest — `tests/conftest.py`. БД-зависимые тесты маркируются `@pytest.mark.db`.

---

## Что нельзя делать агенту без явного запроса

- Создавать README.md или любые .md файлы (кроме обновления существующих по запросу).
- Добавлять логирование в функции `db_*.py`.
- Менять схему `sql/schema.sql` без обновления соответствующих функций БД.
- Использовать ORM, `python-dotenv`, классы-менеджеры для БД.
- Указывать версии в `requirements.txt`.
- Добавлять `try/except` внутри функций БД.
- Использовать `telethon.sync`.
- Использовать `threading.Lock` или синхронные HTTP-вызовы в bot_handlers.py.
- Импортировать `sentence_transformers` на уровне модуля (только внутри `_get_local_model()`).
- Вызывать `embedding_upsert` в цикле вместо `embeddings_upsert_batch`.
