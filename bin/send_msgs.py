#!/usr/bin/env python3
"""Telegram toolkit: send_msgs."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import tg_cli  # noqa: E402

sys.exit(tg_cli.main('send_msgs'))
