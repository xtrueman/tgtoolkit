-- create-user-dialogs

DO $$
BEGIN
    CREATE TYPE user_dialog_role AS ENUM ('user', 'bot');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END
$$;

CREATE TABLE IF NOT EXISTS user_dialogs (
    id                BIGSERIAL PRIMARY KEY, -- Внутренний автоинкрементный идентификатор записи диалога
    user_id           BIGINT NOT NULL,       -- Идентификатор пользователя Telegram
    chat_id           BIGINT REFERENCES chats(chat_id) ON DELETE SET NULL,  -- Идентификатор чата, к которому относится диалог
    role              user_dialog_role NOT NULL, -- Роль автора сообщения: user или bot
    message_text      TEXT NOT NULL,       -- Текст сообщения пользователя или ответа бота
    reply_to_id       BIGINT REFERENCES user_dialogs(id) ON DELETE SET NULL, -- Ссылка на предыдущую запись диалога в цепочке
    period_text       TEXT,                     -- Период, использованный при обработке запроса
    llm_model         TEXT,                     -- Идентификатор модели LLM, использованной для ответа
    prompt_tokens     INTEGER,                  -- Количество токенов промпта LLM
    completion_tokens INTEGER,                  -- Количество токенов ответа LLM
    total_tokens      INTEGER,                  -- Общее количество токенов (prompt + completion)
    request_bytes     INTEGER,                  -- Размер запроса к LLM в байтах
    response_bytes    INTEGER,                  -- Размер ответа LLM в байтах
    latency_ms        INTEGER,                  -- Задержка запроса к LLM в миллисекундах
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW() -- Время создания записи диалога
);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_user_created
    ON user_dialogs (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_chat_created
    ON user_dialogs (chat_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_reply_to
    ON user_dialogs (reply_to_id);

CREATE INDEX IF NOT EXISTS idx_user_dialogs_role_created
    ON user_dialogs (role, created_at DESC);
