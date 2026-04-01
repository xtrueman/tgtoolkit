-- Схема БД для tgsummarizer

-- Зарегистрированные чаты
CREATE TABLE IF NOT EXISTS chats (
    chat_id   BIGINT PRIMARY KEY,
    title     TEXT,
    username  TEXT,
    added_at  TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Участники чатов
CREATE TABLE IF NOT EXISTS chat_members (
    chat_id     BIGINT NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
    user_id     BIGINT NOT NULL,
    username    TEXT,
    first_name  TEXT,
    last_name   TEXT,
    period      TEXT,
    is_active   BOOLEAN DEFAULT TRUE,
    updated_at  TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (chat_id, user_id)
);

-- Сообщения (текст хранится в markdown)
CREATE TABLE IF NOT EXISTS messages (
    id                  BIGSERIAL PRIMARY KEY,
    chat_id             BIGINT NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
    message_id          BIGINT NOT NULL,
    user_id             BIGINT,
    username            TEXT,
    first_name          TEXT,
    text                TEXT,
    date                TIMESTAMP WITH TIME ZONE NOT NULL,
    reply_to_message_id BIGINT,
    has_media_group     BOOLEAN DEFAULT FALSE,
    media_group_id      TEXT,
    media_type          TEXT,
    extra_data          JSONB,
    UNIQUE (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_chat_date ON messages (chat_id, date);
CREATE INDEX IF NOT EXISTS idx_messages_fts ON messages
    USING GIN (to_tsvector('simple', coalesce(text, '')));
CREATE INDEX IF NOT EXISTS idx_messages_media_group ON messages (chat_id, media_group_id)
    WHERE media_group_id IS NOT NULL;

-- Эмбеддинги сообщений для семантического поиска (pgvector)
CREATE TABLE IF NOT EXISTS message_embeddings (
    chat_id    BIGINT NOT NULL,
    message_id BIGINT NOT NULL,
    embedding  vector(768),
    PRIMARY KEY (chat_id, message_id),
    FOREIGN KEY (chat_id, message_id) REFERENCES messages(chat_id, message_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_message_embeddings_hnsw
    ON message_embeddings USING hnsw (embedding vector_cosine_ops);

-- Активный чат пользователя (для личной переписки с ботом)
CREATE TABLE IF NOT EXISTS user_active_chats (
    user_id    BIGINT PRIMARY KEY,
    chat_id    BIGINT REFERENCES chats(chat_id) ON DELETE SET NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
