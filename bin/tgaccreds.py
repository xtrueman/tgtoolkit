#!/usr/bin/env python3
"""Получение credentials существующего Telegram-аккаунта."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import tg_auth  # noqa: E402

sys.exit(tg_auth.main())
