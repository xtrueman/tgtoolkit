.PHONY: *

PYTHONPATH = src

# --- БД ---

db-init:
	PYTHONPATH=$(PYTHONPATH) psql -U AIAskChatBot -d AIAskChatDB -f sql/schema.sql

db-migrate-init:
	PYTHONPATH=$(PYTHONPATH) bin/db_migrate.py --init-migrations

db-migrate-list:
	PYTHONPATH=$(PYTHONPATH) bin/db_migrate.py --list

db-migrate-new:
	@test -n "$(name)" || (echo 'Usage: make db-migrate-new name=create-user-dialogs' && exit 1)
	PYTHONPATH=$(PYTHONPATH) bin/db_migrate.py --new $(name)

db-migrate:
	PYTHONPATH=$(PYTHONPATH) bin/db_migrate.py --migrate

# --- Запуск ---

bot:
	PYTHONPATH=$(PYTHONPATH) bin/bot_run.py

# --- Загрузка истории ---

# Загрузка истории из Telegram напрямую в БД:
#   make import-history USERNAME=myfamily
#   make import-history USERNAME=myfamily LIMIT=5000
USERNAME ?=
LIMIT    ?=
chats-list:
	PYTHONPATH=$(PYTHONPATH) bin/chats_list.py $(if $(FILTER),--filter "$(FILTER)",)

import-history:
	@test -n "$(USERNAME)" || (echo 'Usage: make import-history USERNAME=myfamily' && exit 1)
	PYTHONPATH=$(PYTHONPATH) bin/chat_import.py --username $(USERNAME) $(if $(LIMIT),--limit $(LIMIT),)

# Генерация эмбеддингов для семантического поиска:
#   make reindex USERNAME=myfamily
#   make reindex USERNAME=myfamily BATCH_SIZE=128
BATCH_SIZE ?=
reindex:
	@test -n "$(USERNAME)" || (echo 'Usage: make reindex USERNAME=myfamily' && exit 1)
	PYTHONPATH=$(PYTHONPATH) bin/chat_reindex.py --username $(USERNAME) $(if $(BATCH_SIZE),--batch-size $(BATCH_SIZE),)

# Регистрация чата:
#   make add-chat CHAT_ID=-100123456789 USERNAME=myfamily
#   make add-chat CHAT_ID=-100123456789 USERNAME=myfamily TITLE="Моя семья"
CHAT_ID ?=
TITLE   ?=
add-chat:
	@test -n "$(CHAT_ID)"  || (echo 'Usage: make add-chat CHAT_ID=-100123456789 USERNAME=myfamily' && exit 1)
	@test -n "$(USERNAME)" || (echo 'Usage: make add-chat CHAT_ID=-100123456789 USERNAME=myfamily' && exit 1)
	PYTHONPATH=$(PYTHONPATH) bin/add_chat.py --chat-id $(CHAT_ID) --username $(USERNAME) $(if $(TITLE),--title "$(TITLE)",)

# Отладка: задать вопрос к чату из командной строки:
#   make ask USERNAME=myfamily Q="Что решили по бюджету вчера?"
#   make ask USERNAME=myfamily PERIOD="последняя неделя" Q="Кто чаще всего писал?"
Q      ?=
PERIOD ?=
ask:
	@test -n "$(USERNAME)" || (echo 'Usage: make ask USERNAME=myfamily Q="вопрос"' && exit 1)
	@test -n "$(Q)"        || (echo 'Usage: make ask USERNAME=myfamily Q="вопрос"' && exit 1)
	PYTHONPATH=$(PYTHONPATH) bin/chat_answer.py --username $(USERNAME) $(if $(PERIOD),--period "$(PERIOD)",) "$(Q)"

# --- Тесты ---

test:
	PYTHONPATH=$(PYTHONPATH) pytest tests/ -v

test-fast:
	PYTHONPATH=$(PYTHONPATH) pytest tests/ -v -m "not db"

# --- Линтер ---

lint:
	flake8 src/ bin/ tests/

# --- Очистка ---

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
