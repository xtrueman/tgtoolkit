# tgsummarizer
> «Пообщайся со своим чатом»

Telegram-бот для анализа истории групповых чатов: саммаризация, поиск, ответы на вопросы по архиву переписки.

---

## Задача

Нужен инструмент, который позволяет «задать вопрос» любому Telegram-чату — рабочему, семейному, проектному.
Примеры запросов:

- «Какие возражения коллег были при переходе на ORM?»
- «Дай краткую сводку за последние 6 месяцев»
- «Какие PR были предложены на ревью за последние 10 дней?»
- «Что решили по поводу бюджета в марте 2026?»

Бот работает в двух режимах:
- **в личке** — полный интерфейс, переключение между несколькими чатами, любой текст = запрос
- **в группе** — только по @упоминанию бота

---

## Требования к системе

- Python 3.12+
- PostgreSQL с расширением `pgvector` (векторный поиск + полнотекстовый через `tsvector`)
- Telegram Bot API (python-telegram-bot v20+, async)
- Telethon (импорт исторических сообщений через user account)
- OpenRouter / Gemini 2.0 Flash как LLM
- Embedding-модель: локально через sentence-transformers **или** API-сервер (по умолчанию)
- Текст сообщений хранится в Markdown (жирный, курсив, ссылки, цитаты)
- Медиагруппы (альбомы) схлопываются в одну запись БД

---

## Архитектура

```
tgsummarizer/
├── bin/
│   ├── bot_run.py          # запуск бота
│   ├── chat_add.py         # регистрация чата в БД; --update обновляет chat_members
│   ├── chat_import.py      # импорт истории из Telegram в БД (Telethon, инкрементальный)
│   ├── chat_reindex.py     # генерация эмбеддингов для сообщений (pgvector)
│   └── chats_list.py       # список доступных Telegram-чатов аккаунта
├── src/
│   ├── bot_handlers.py     # все обработчики команд и сообщений
│   ├── config.py           # OmegaConf, слоёные YAML-конфиги
│   ├── db_chats.py         # работа с таблицами chats, user_active_chats
│   ├── db_embeddings.py    # работа с таблицей message_embeddings (pgvector)
│   ├── db_members.py       # работа с таблицей chat_members
│   ├── db_messages.py      # работа с таблицей messages
│   ├── embeddings.py       # генерация эмбеддингов (api / local провайдер)
│   ├── llm.py              # async запросы к OpenRouter, логирование в logs/llm.log
│   ├── logsetup.py         # loguru, файл + консоль
│   ├── pgconn.py           # тонкая обёртка над psycopg2
│   └── tg_utils.py         # extract_post_text_markdown, extract_media_type, ...
├── config/
│   ├── ai.yaml             # модель, температура, таймаут, embeddings-провайдер
│   ├── app.yaml            # логирование
│   ├── db.yaml             # заглушки для БД
│   ├── telegram.yaml       # bot_token, bot_username, telethon, лимиты контекста
│   └── local.yaml          # реальные секреты (не в git)
├── sql/
│   └── schema.sql          # DDL: chats, chat_members, messages, message_embeddings, user_active_chats
├── logs/
│   ├── bot.log
│   └── llm.log             # все запросы/ответы LLM в читаемом формате
└── Makefile
```

---

## Схема БД

| Таблица               | Назначение                                                                                         |
|-----------------------|----------------------------------------------------------------------------------------------------|
| `chats`               | Зарегистрированные чаты. `username` — пользовательский алиас (не Telegram username)               |
| `chat_members`        | Участники чата. `period TEXT` — персональный период по умолчанию для запросов                     |
| `messages`            | Все сообщения. `text` в Markdown, `extra_data JSONB` для медиагрупп                               |
| `message_embeddings`  | Векторные эмбеддинги сообщений (`vector(768)`). HNSW-индекс с `vector_cosine_ops`                 |
| `user_active_chats`   | Активный чат пользователя в личке бота                                                             |

Индексы: `(chat_id, date)`, GIN по `tsvector(text)`, частичный по `media_group_id`, HNSW по `embedding`.

---

## Команды бота

### Личка

| Команда | Описание |
|---------|----------|
| `/start`, `/help` | Приветствие и инструкция |
| `/chatlist` | Список зарегистрированных чатов |
| `/changechat <username>` | Выбрать активный чат по алиасу |
| `/period [text]` | Показать или задать период по умолчанию |
| *любой текст* | Запрос к истории активного чата |

### В группе

Реагирует только на @упоминание. Поддерживает `/period`, `/help`, `/chatlist` и произвольные запросы.

### Примеры периодов

```
/period 6 месяцев          → последние 6 месяцев
/period март 2026          → марта 2026 года
/period 2026               → 2026 год
/period вчера              → вчера
/period последние 10 дней  → последние 10 дней
/period всё время          → с 2000-01-01 по сегодня
```

---

## Быстрый старт

### 1. Настройка

Создай `config/local.yaml`:
```yaml
db:
  host: "localhost"
  port: 5432
  database: "mydb"
  user: "myuser"
  password: "mypassword"
  autocommit: true

ai:
  openrouter:
    api_key: "sk-or-v1-..."
  embeddings:
    provider: "api"              # "api" или "local"
    api_url: "http://neuroserver:8001"  # только для provider=api

telegram:
  bot_token: "12345:ABC..."
  telethon:
    api_id: "12345678"
    api_hash: "abc123..."
    session_string: "1ApW..."
```

### 2. Инициализация БД

```bash
# Включить расширение pgvector (от суперпользователя postgres)
psql -U postgres -d mydb -c "CREATE EXTENSION IF NOT EXISTS vector;"

make db-init
```

### 3. Регистрация чата

Сначала узнай Telegram `chat_id` (через `make chats-list`), затем:

```bash
make add-chat CHAT_ID=-100123456789 USERNAME=myfamily
make add-chat CHAT_ID=-100123456789 USERNAME=myfamily TITLE="Моя семья"

# Обновить список участников (chat_members) для уже зарегистрированного чата:
make add-chat USERNAME=myfamily --update
```

### 4. Импорт истории

```bash
make import-history USERNAME=myfamily
make import-history USERNAME=myfamily LIMIT=5000
# Повторный запуск безопасен — докачает только новые сообщения
```

### 5. Индексация эмбеддингов

```bash
make reindex USERNAME=myfamily
make reindex USERNAME=myfamily BATCH_SIZE=256
# --reindex-all пересоздаёт все эмбеддинги с нуля
```

### 6. Запуск бота

```bash
make bot
```

---

## Retrieval-логика

При получении запроса бот выполняет многошаговый pipeline:

1. **Query Planner** — LLM-вызов (`temperature=0`, `parse_json=True`) классифицирует запрос:
   - `intent`: `list` / `factoid` / `summary` / `timeline`
   - `period`: явный период из запроса или `null`
   - `search_queries`: список оптимизированных поисковых строк
   - `notes`: подсказки для итоговой генерации

2. **Период** — из планировщика, или из inline-override, или из `/period` пользователя.
   - `"all_time"` → с 2000-01-01 по текущий момент.

3. **Гибридный retrieval** по каждому `search_query`:
   - FTS через `plainto_tsquery('simple', ...)` → ранжирование по `ts_rank`
   - Векторный поиск через `<=>` (cosine distance), порог `vector_min_score = 0.40`
   - Результаты объединяются по `message_id`, дедуплицируются

4. **Thread expansion** — для найденных сообщений подгружаются:
   - родители (сообщения, на которые они отвечают)
   - дети (прямые ответы на найденные сообщения)

5. Контекст обрезается до `max_chars_context` (80 000 символов), целыми строками.

6. **Синтез** — LLM получает system prompt + `notes` от планировщика + контекст в формате `[YYYY-MM-DD HH:MM] username: text`. Ответ форматируется в Telegram HTML (`<b>`, `<i>`, `<blockquote>`), разбивается на части по 4096 символов.

---

## Embedding-провайдеры

| Провайдер | Описание |
|-----------|----------|
| `api` (по умолчанию) | HTTP POST к embedding-серверу (совместим с OpenAI `/v1/embeddings`). `sentence_transformers` **не загружается** в память. |
| `local` | Локальная модель через `sentence-transformers`. Загружается лениво при первом обращении. |

Настраивается через `cfg.ai.embeddings.provider`. Модель по умолчанию — `cointegrated/LaBSE-en-ru` (768 измерений).

---

## Зависимости

```
python-telegram-bot
telethon
psycopg2-binary
httpx
loguru
omegaconf
sentence-transformers
pgvector
```

---

## Разработка

```bash
make lint      # flake8
make test      # pytest tests/
make test-fast # только не-db тесты
make clean     # удалить __pycache__
```
