#!/usr/bin/env python3
"""Клиент для автоматического запуска MCP-сервера Telegram toolkit."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import tg_mcp_client  # noqa: E402

sys.exit(tg_mcp_client.main())
