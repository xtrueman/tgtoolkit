#!/usr/bin/env python3
"""MCP-сервер Telegram toolkit по stdio."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import tg_mcp  # noqa: E402

tg_mcp.main()
