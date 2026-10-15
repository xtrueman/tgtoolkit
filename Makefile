.PHONY: chats-list test test-fast lint clean

PYTHON ?= python3
export PYTHONPATH := src

chats-list:
	$(PYTHON) bin/chats.py list $(if $(FILTER),--search "$(FILTER)",)

test:
	$(PYTHON) -m pytest tests/ -v

test-fast: test

lint:
	$(PYTHON) -m flake8 --select E,F,W src/ bin/ tests/ telegram_mcp.py

clean:
	find src bin tests -type d -name __pycache__ -exec rm -rf {} +
