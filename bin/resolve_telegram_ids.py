#!/usr/bin/env python3
"""Получение Telegram ID по username через Telethon."""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loguru import logger
from telethon import TelegramClient
from telethon.sessions import StringSession

from config import cfg

type TelegramFlags = tuple[int | None, bool | None, bool | None, bool | None]
type TelegramIdsByUsername = dict[str, TelegramFlags]


def _safe_flag(entity: object, name: str) -> bool | None:
    value = getattr(entity, name, None)
    return None if value is None else bool(value)


async def resolve_telegram_ids(usernames: list[str]) -> TelegramIdsByUsername:
    telethon_cfg = cfg.telegram.telethon
    client = TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
    )
    results: TelegramIdsByUsername = {}

    async with client:
        for username in usernames:
            normalized = username if username.startswith("@") else f"@{username}"

            try:
                entity = await client.get_entity(normalized)
                if isinstance(entity, list) or getattr(entity, "id", None) is None:
                    results[username] = (None, None, None, None)
                    continue

                results[username] = (
                    int(entity.id),
                    _safe_flag(entity, "premium"),
                    _safe_flag(entity, "fake"),
                    _safe_flag(entity, "bot"),
                )
            except Exception as exc:
                logger.error("Error resolving {}: {}", username, exc)
                results[username] = (None, None, None, None)

    return results


parser = argparse.ArgumentParser(description="Get Telegram IDs from usernames")
parser.add_argument("usernames", nargs="+", help="Telegram usernames (with or without @)")
parser.add_argument("-v", "--verbose", action="store_true", help="Выводить флаги premium, fake и bot")
args = parser.parse_args()

results = asyncio.run(resolve_telegram_ids(args.usernames))

for username, (telegram_id, premium, fake, bot) in results.items():
    if telegram_id is None:
        print(f"{username}: NOT FOUND")
    elif args.verbose:
        print(f"{username}: {telegram_id} premium={premium} fake={fake} bot={bot}")
    else:
        print(f"{username}: {telegram_id}")
