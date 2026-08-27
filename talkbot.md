## TalkBot: архитектура и возможности

В текущей реализации `bin/talkbot.py` это пользовательский Telegram-бот (Telethon) для
персонального разговора от лица владельца аккаунта. На входе он обрабатывает приватные сообщения
из разрешённого списка `talkbot.telegram_ids`, пишет их в `personal_messages`, строит ответ через LLM
по шаблону `templates/talkbot-prompt.j2` и отправляет ответ обратно в личный диалог.

### Что делает talkbot сейчас
- Отвечает от имени владельца (а не собеседника).
- Всегда пытается учитывать несколько уровней контекста:
  - последние `max_history` сообщений диалога (по умолчанию 100),
  - долгую память из файлов `summary_*.md` и `mystyle_*.md`,
  - векторный контекст из `message_embeddings` по семантике текущего вопроса,
  - ответы и связи по `reply_to_id`.
- Поддерживает обработку медиа-сообщений:
  - фото/видео/документы и т.д. сохраняются как `media_type`,
  - голосовые/видеосообщения и аудиофайлы декодируются в текст.
- Имеет офлайн-режимы: импорт истории, суммаризация, пересуммаризация, реиндекс, тестовый запрос.
- Поддерживает прокси:
  - стандартный HTTP/SOCKS (через `cfg.proxy`),
  - MTProto-прокси (`connection.ConnectionTcpMTProxyAbridged`) при `cfg.proxy.type == "mtproto"` или заполненных `mtproto_*`.

---

## Как это включено в проект
- Точка входа: [bin/talkbot.py](/Users/trueman/Documents/devel/tgsummarizer/bin/talkbot.py)
- Модули:
  - [src/talkbot/message_parse.py](/Users/trueman/Documents/devel/tgsummarizer/src/talkbot/message_parse.py) — единая нормализация медиа.
  - [src/talkbot/import_history.py](/Users/trueman/Documents/devel/tgsummarizer/src/talkbot/import_history.py) — загрузка и первичная индексация истории.
  - [src/talkbot/genanswer.py](/Users/trueman/Documents/devel/tgsummarizer/src/talkbot/genanswer.py) — построение prompt и вызов LLM.
  - [src/talkbot/summarize_history.py](/Users/trueman/Documents/devel/tgsummarizer/src/talkbot/summarize_history.py) — пайплайн саммари/стиля.
  - [src/audio_decode.py](/Users/trueman/Documents/devel/tgsummarizer/src/audio_decode.py) — расшифровка аудио.
  - [src/db_personal_messages.py](/Users/trueman/Documents/devel/tgsummarizer/src/db_personal_messages.py) — CRUD для `personal_messages`.
  - [src/db_embeddings.py](/Users/trueman/Documents/devel/tgsummarizer/src/db_embeddings.py) — работа с `message_embeddings`.
  - [src/embeddings.py](/Users/trueman/Documents/devel/tgsummarizer/src/embeddings.py) — локальный/API режимы эмбеддингов.
  - [src/llm.py](/Users/trueman/Documents/devel/tgsummarizer/src/llm.py) — вызов OpenRouter и трассировка.

---

## Режимы запуска `bin/talkbot.py`
Ключи:
- `--import-history` — полный реимпорт разговоров по всем `talkbot.telegram_ids`, включая очистку старых записей и последующее чтение истории из Telegram.
- `--summarize-history` — запуск построения итога по каждому диалогу и сохранение `summary_*.md`, `mystyle_*.md`.
- `--resummarize` — пересбор итоговых файлов из уже созданных partial-файлов (`summary_..._{from}-{to}.md`, `mystyle_..._{from}-{to}.md`) без потери информации.
- `--reindex` — пересбор эмбеддингов для всех `personal_messages` указанных чатов.
- `--testask "..."` — офлайн-режим: сгенерировать ответ на тестовый вопрос как будто он пришёл от первого `telegram_id`.
  - Важно: в таком режиме Telethon-клиент не поднимается.
- `--print-prompt` — только с `--testask`; печатает сформированный user-пrompt (читаемый текст), чтобы увидеть что именно ушло в LLM.

По умолчанию без флагов запускается живой режим:
- клиент подключается к Telegram,
- слушает `events.NewMessage`,
- пишет ответную реплику в чат.

---

## Живой режим: полный путь обработки входящего сообщения
1. `events.NewMessage` приходит в приватный чат.
2. Фильтры:
   - только личные чаты (`event.is_private`),
   - только отправители из `ALLOWED_TELEGRAM_IDS`,
   - игнор пустых сообщений без текста/медиа.
3. Формирование `query`:
   - если сообщение имеет текст, берём `event.message.message`,
   - если это голос/видеосообщение/аудиофайл, вызывается декодер через `talkbot.import_history.decode_message_text`.
4. Определение `media_type` через `talkbot.message_parse.detect_media_type`.
5. Ищется последнее сообщение этого собеседника (`personal_messages_get_recent`), плюс вычисляется цепочка `reply_to_id`:
   - при наличии `reply_to_msg_id` пробуем найти соответствующий внутренний `entry_id`,
   - иначе fallback на последний пользовательский message.
6. Сообщение сохраняется в `personal_messages` (роль `user`).
7. Текущий текст индексируется в `message_embeddings` (если есть текст).
8. Запрос ответа собирается в `src/talkbot/genanswer.py` и уходит в OpenRouter через `llm_request`.
9. Ответ отправляется в Telegram, разбивается на чанки по 3800 символов и записывается обратно в БД как роль `bot`.
10. Для ответа бота так же запускается векторная индексация его текта.

---

## Как строится prompt и почему важен контекст
`generate_talkbot_answer()` → `_build_prompt()` в `genanswer.py`:
- Загружаются файлы:
  - `summary_<telegram_id>.md` — итог истории,
  - `mystyle_<telegram_id>.md` — профиль стиля владельца.
- Рендерится `templates/talkbot-prompt.j2`.
- Формируется исторический блок:
  - каждая строка `[YYYY-MM-DD HH:MM] owner:/partner: ...`,
  - роли в диалоге нормализованы как владелец=`owner`, собеседник=`partner`.
- Векторный контекст:
  - задаются параметры `talkbot.vector_top_k`, `vector_min_score`, `vector_context_radius`
    (по умолчанию 12 / 0.30 / 1),
  - query эмбеддится и ищется в `personal_embeddings_search`,
  - для каждого найденного блока достаются соседние строки, родители и дети по `reply_to_id`,
  - блоки форматируются и подаются в prompt.
- Итого в messages LLM уходит:
  - 1 системный message,
  - 1 пользовательский message с полной инструкцией + всеми контекстами.

---

## Обработка медиа и единый разбор сообщений
Единый модуль [src/talkbot/message_parse.py](/Users/trueman/Documents/devel/tgsummarizer/src/talkbot/message_parse.py):
- Определяет тип `media_type` для всех путей (`photo/video/document/voice/video_note/audio/...`).
- `detect_media_label()` даёт человеческую метку для prompt/preview.
- Поддерживается группировка медиасообщений (album) через `media_group_id`.

Для аудио в разговоре:
- декодирование на лету при новом сообщении в `bin/talkbot._handle_new_message`,
- декодирование исторических сообщений в `import_history.message_text`/`decode_message_text`.
- Поддерживается `faster-whisper` и fallback на `openai-whisper` для MPS-сценариев.
- Параметры взяты из `talkbot.audio` (модель, language, device, compute_type, beam_size).

---

## Импорт истории (`--import-history`)
Пробрасывается в [src/talkbot/import_history.py](/Users/trueman/Documents/devel/tgsummarizer/src/talkbot/import_history.py), поведение:
1. Перед импортом очищаются старые записи:
   - `DELETE FROM message_embeddings WHERE chat_id = %s` для каждого Telegram ID,
   - `personal_messages` удаляются массово по списку `telegram_ids`.
2. Для каждого партнёра (`partner_telegram_id`):
   - проход по истории через `client.iter_messages(..., reverse=True)`,
   - нормализация медиа-групп (`grouped_id`) в единый блок,
   - определение роли (`user` для входящих, `bot` для исходящих),
   - сохранение в `personal_messages`,
   - опционально callback для логики progress/лога и callback для немедленной индексации текста.

На уровне API есть точки:
- `--import-history` возвращает статистику по каждому `telegram_id`,
- прогресс по датам печатается в консоль (точка при смене даты),
- можно подцепить детальный вывод по декодированию аудио через `on_media_info`/`on_media_result`.

---

## Суммаризация и стиль (`--summarize-history`, `--resummarize`)
См. [src/talkbot/summarize_history.py](/Users/trueman/Documents/devel/tgsummarizer/src/talkbot/summarize_history.py).

Обычный `--summarize-history`:
1. Читаются все строки диалога `personal_messages` для `telegram_id`.
2. Диалог режется на чанки (по умолчанию 200000 символов в пайплайне чанков).
3. Для каждого чанка:
   - строится промежуточное summary (`summary_*_from-to.md`),
   - для сообщений владельца строится промежуточный style (`mystyle_*_from-to.md`).
4. Итоговые `summary_<id>.md` и `mystyle_<id>.md` собираются конкатенацией промежуточных файлов.
5. При пустом контексте пишутся fallback-результаты.

`--resummarize`:
- пересбор итоговых файлов уже существующими partial-файлами без повторного сжатия,
- без удаления уже имеющейся информации.

---

## Индексация эмбеддингов (`--reindex` и онлайн-индексация)
- В `--reindex` для каждого `chat_id` из `telegram_ids`:
  - удаляются старые записи `message_embeddings` (`chat_id`),
  - пакетно берутся недостающие тексты из `personal_messages`,
  - строятся эмбеддинги (локально или по API),
  - сохраняются батчами в `personal_embeddings_upsert_batch`.
- В онлайн-режиме и режиме импорта каждый новый текст тоже индексируется сразу.

Настройки:
- общий `cfg.ai.embeddings.provider`,
- batch size `cfg.ai.embeddings.batch_size`,
- провайдеры: `api` или `local`.

---

## LLM и трассировка
`src/llm.py`:
- `llm.llm_request` формирует payload и делает POST в OpenRouter,
- пишет короткую метрику в основной лог (`model`, `messages`, `request_bytes`, `response_bytes`),
- полноценный сырой запрос/ответ пишет в `logs/llm.log` через loguru с фильтром `llm_trace`.

---

## Как работают БД-таблицы talkbot
В [sql/schema.sql](/Users/trueman/Documents/devel/tgsummarizer/sql/schema.sql) для персонального сценария ключевые таблицы:
- `personal_messages`:
  - хранит диалог `user/bot`,
  - содержит `telegram_id`, `chat_id`, `telegram_message_id`, `reply_to_id`, `media_type`, `extra_data`,
  - уникальность по `(chat_id, telegram_message_id)`.
- `message_embeddings`:
  - общий векторный стор для всех диалогов (общего и личного),
  - ключ `(chat_id, message_id)`,
  - используется в talkbot через join с `personal_messages`.
- `user_dialogs` технически присутствует в схеме, но в текущем коде talkbot-ветки не участвует напрямую.

---

## Конфигурация
Основные параметры в [config/talkbot.yaml](/Users/trueman/Documents/devel/tgsummarizer/config/talkbot.yaml):
- `telegram_ids` — список собеседников.
- `max_history` — сколько последних сообщений брать в prompt-историю.
- `prompt_template` — jinja-шаблон (по умолчанию `templates/talkbot-prompt.j2`).
- `summary_prefix`/`style_prefix` и `summary_dir` для файлов.
- `vector_top_k`/`vector_min_score`/`vector_context_radius`.
- `embeddings.provider` (`api`/`local`).
- `audio.*` — настройки декодера.
- `llm.model` — модель для генерации.

Накладные настройки:
- прокси берётся из `cfg.proxy` (общая конфигурация приложения),
- Telegram клиент берёт `cfg.telegram.telethon` (api_id/api_hash/session_string).

---

## Деплой в systemd
Для сервера подготовлен юнит `config/systemd/talkbot.service`:
- рабочая директория `/srv/talkbot`,
- `ExecStart=/usr/bin/python3 /srv/talkbot/bin/talkbot.py`,
- `PYTHONPATH=/srv/talkbot/src`,
- автоперезапуск и автостарт через `multi-user.target`.

---

## Что важно учитывать как эксплуатационные особенности
- В `--testask` не нужна Telegram-сессия, это режим быстрой проверки качества промпта/ответа.
- В живом режиме обязательна корректная авторизация Telethon (session string в `config/local.yaml`).
- Качество ответа сильно зависит от чистоты `summary_*` и `mystyle_*`:
  - если они пустые, ответ уходит в нейтрально-«owner»-стиле из системного промпта,
  - при наличии файлов они получают высокий приоритет как долгой памяти и профиля.
- Для диагностик всегда полезно включать:
  - `--print-prompt` (только с `--testask`),
  - `logs/llm.log` (полный trace),
  - уровень сообщений в runtime-логе (`Talkbot ...`).
