-- Схема БД для tgsummarizer

-- Зарегистрированные чаты
CREATE TABLE IF NOT EXISTS chats (
    chat_id   BIGINT PRIMARY KEY,         -- Уникальный идентификатор чата в Telegram (chat_id)
    title     TEXT,                       -- Название чата на момент регистрации
    username  TEXT,                       -- Короткий алиас чата для команд бота
    added_at  TIMESTAMP WITH TIME ZONE DEFAULT NOW() -- Время добавления чата в систему
);

-- Участники чатов
CREATE TABLE IF NOT EXISTS chat_members (
    chat_id     BIGINT NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE, -- Идентификатор чата
    user_id     BIGINT NOT NULL,         -- Идентификатор пользователя Telegram
    username    TEXT,                     -- Username пользователя (@username), если есть
    first_name  TEXT,                     -- Имя пользователя из Telegram
    last_name   TEXT,                     -- Фамилия пользователя из Telegram
    period      TEXT,                     -- Период по умолчанию для запросов этого пользователя в чате
    is_active   BOOLEAN DEFAULT TRUE,     -- Флаг активности участника
    updated_at  TIMESTAMP WITH TIME ZONE DEFAULT NOW(), -- Время последнего обновления записи участника
    PRIMARY KEY (chat_id, user_id)
);

-- Сообщения (текст хранится в markdown)
CREATE TABLE IF NOT EXISTS messages (
    id                  BIGSERIAL PRIMARY KEY, -- Внутренний автоинкрементный идентификатор записи
    chat_id             BIGINT NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE, -- Идентификатор чата Telegram
    message_id          BIGINT NOT NULL,     -- Идентификатор сообщения внутри чата Telegram
    user_id             BIGINT,              -- Идентификатор автора сообщения в Telegram
    username            TEXT,                -- Username автора сообщения
    first_name          TEXT,                -- Имя автора сообщения
    text                TEXT,                -- Нормализованный текст сообщения (markdown/текстовый fallback)
    date                TIMESTAMP WITH TIME ZONE NOT NULL, -- Дата и время сообщения в Telegram
    reply_to_message_id BIGINT,              -- ID сообщения, на которое дан ответ
    has_media_group     BOOLEAN DEFAULT FALSE, -- Признак, что запись представляет схлопнутую media group
    media_group_id      TEXT,                -- Идентификатор media group (альбома) в Telegram
    media_type          TEXT,                -- Тип медиаконтента сообщения (photo/video/document и т.д.)
    extra_data          JSONB,               -- Дополнительные данные сообщения в JSONB
    UNIQUE (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_chat_date ON messages (chat_id, date);
CREATE INDEX IF NOT EXISTS idx_messages_fts ON messages
    USING GIN (to_tsvector('simple', coalesce(text, '')));
CREATE INDEX IF NOT EXISTS idx_messages_media_group ON messages (chat_id, media_group_id)
    WHERE media_group_id IS NOT NULL;

-- Эмбеддинги сообщений для семантического поиска (pgvector)
CREATE TABLE IF NOT EXISTS message_embeddings (
    chat_id    BIGINT NOT NULL,          -- Идентификатор чата сообщения
    message_id BIGINT NOT NULL,          -- Идентификатор сообщения в чате
    embedding  vector(768),              -- Векторное представление сообщения (pgvector, 768)
    PRIMARY KEY (chat_id, message_id),
    -- Объединённое хранилище эмбеддингов для групповых и личных сообщений
);

CREATE INDEX IF NOT EXISTS idx_message_embeddings_hnsw
    ON message_embeddings USING hnsw (embedding vector_cosine_ops);

-- Активный чат пользователя (для личной переписки с ботом)
CREATE TABLE IF NOT EXISTS user_active_chats (
    user_id    BIGINT PRIMARY KEY,          -- Идентификатор пользователя Telegram
    chat_id    BIGINT REFERENCES chats(chat_id) ON DELETE SET NULL, -- Текущий активный чат пользователя
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() -- Время последней смены активного чата
);

-- История диалога пользователя с ботом
CREATE TYPE user_dialog_role AS ENUM ('user', 'bot');

CREATE TABLE IF NOT EXISTS user_dialogs (
    id                BIGSERIAL PRIMARY KEY, -- Внутренний автоинкрементный идентификатор записи диалога
    user_id           BIGINT NOT NULL,       -- Идентификатор пользователя Telegram
    chat_id           BIGINT REFERENCES chats(chat_id) ON DELETE SET NULL,  -- Идентификатор чата, к которому относится диалог
    role              user_dialog_role NOT NULL, -- Роль автора сообщения: user или bot
    message_text      TEXT NOT NULL,       -- Текст сообщения пользователя или ответа бота
    reply_to_id       BIGINT REFERENCES user_dialogs(id) ON DELETE SET NULL, -- Ссылка на предыдущую запись в цепочке диалога
    period_text       TEXT,                     -- Период, использованный при обработке запроса
    llm_model         TEXT,                     -- Идентификатор модели LLM, использованной для ответа
    prompt_tokens     INTEGER,                  -- Количество токенов промпта LLM
    completion_tokens INTEGER,                  -- Количество токенов ответа LLM
    total_tokens      INTEGER,                  -- Общее количество токенов (prompt + completion)
    request_bytes     INTEGER,                  -- Размер запроса к LLM в байтах
    response_bytes    INTEGER,                  -- Размер ответа LLM в байтах
    latency_ms        INTEGER,                  -- Задержка запроса к LLM в миллисекундах
    created_at        TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW() -- Время создания записи диалога
);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_user_created
    ON user_dialogs (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_chat_created
    ON user_dialogs (chat_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_reply_to
    ON user_dialogs (reply_to_id);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_role_created
    ON user_dialogs (role, created_at DESC);

-- История личных диалогов пользователя-бота
CREATE TABLE IF NOT EXISTS personal_messages (
    id                     BIGSERIAL PRIMARY KEY,          -- Внутренний автоинкрементный идентификатор записи
    telegram_id            BIGINT NOT NULL,               -- Telegram ID участника диалога (клиента)
    chat_id                BIGINT NOT NULL,               -- Идентификатор личного чата в Telegram
    telegram_message_id     BIGINT NOT NULL,               -- Идентификатор сообщения в Telegram
    role                   TEXT NOT NULL CHECK (role IN ('user','bot')), -- Роль отправителя сообщения: user или bot
    message_text           TEXT NOT NULL,                 -- Текст сообщения пользователя или бота
    reply_to_message_id     BIGINT,                        -- Telegram message_id, на который был ответ
    reply_to_id            BIGINT
                              REFERENCES personal_messages(id)
                              ON DELETE SET NULL, -- Ссылка на внутренний id предыдущего сообщения
    has_media_group        BOOLEAN DEFAULT FALSE,         -- Признак, что запись представляет схлопнутую media group
    media_group_id         TEXT,                          -- Идентификатор media group (альбома) в Telegram
    media_type             TEXT,                          -- Тип медиаконтента сообщения (photo/video/document и т.д.)
    extra_data             JSONB,                         -- Дополнительные данные сообщения в JSONB
    created_at             TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW() -- Время создания записи диалога
);

CREATE INDEX IF NOT EXISTS idx_personal_messages_telegram_id_created
    ON personal_messages (telegram_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_personal_messages_chat_created
    ON personal_messages (chat_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_personal_messages_reply_to
    ON personal_messages (reply_to_id);

CREATE INDEX IF NOT EXISTS idx_personal_messages_telegram_message_id
    ON personal_messages (chat_id, telegram_message_id);

CREATE INDEX IF NOT EXISTS idx_personal_messages_media_group_id
    ON personal_messages (media_group_id)
    WHERE media_group_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_personal_messages_chat_message
    ON personal_messages (chat_id, telegram_message_id);
