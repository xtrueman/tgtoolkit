-- Таблица отслеживания применённых миграций
CREATE TABLE IF NOT EXISTS sql_migrations (
    filename   VARCHAR(255) PRIMARY KEY,     -- Имя SQL-файла миграции
    applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP -- Время применения миграции
);
