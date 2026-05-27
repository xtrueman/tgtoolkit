-- personal-messages

CREATE TABLE IF NOT EXISTS personal_messages (
    id                     BIGSERIAL PRIMARY KEY,          -- Внутренний автоинкрементный идентификатор записи
    telegram_id            BIGINT NOT NULL,               -- Telegram ID участника диалога (клиента)
    chat_id                BIGINT NOT NULL,               -- Идентификатор личного чата в Telegram
    telegram_message_id     BIGINT NOT NULL,               -- Идентификатор сообщения в Telegram
    role                   TEXT NOT NULL CHECK (role IN ('user','bot')),
                                                                -- Роль отправителя сообщения: user или bot
    message_text           TEXT NOT NULL,                 -- Текст сообщения пользователя или бота
    reply_to_message_id     BIGINT,                        -- Telegram message_id, на который был ответ
    reply_to_id            BIGINT REFERENCES personal_messages(id) ON DELETE SET NULL,
                                                                -- Ссылка на внутренний id предыдущего сообщения
    created_at             TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
                                                                -- Время создания записи диалога
);

CREATE INDEX IF NOT EXISTS idx_personal_messages_telegram_id_created
    ON personal_messages (telegram_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_personal_messages_chat_created
    ON personal_messages (chat_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_personal_messages_reply_to
    ON personal_messages (reply_to_id);

CREATE INDEX IF NOT EXISTS idx_personal_messages_telegram_message_id
    ON personal_messages (chat_id, telegram_message_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_personal_messages_chat_message
    ON personal_messages (chat_id, telegram_message_id);
