#!/usr/bin/env python3
"""
Выводит список групп и супергрупп, в которых состоит аккаунт Telethon.

Использование:
  PYTHONPATH=src python3 bin/chats_list.py
  PYTHONPATH=src python3 bin/chats_list.py --filter работа
"""

import argparse
import asyncio
import sys

sys.path.insert(0, "src")

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat

from config import cfg

parser = argparse.ArgumentParser(description="List Telegram groups/supergroups")
parser.add_argument("--filter", default="", help="Filter by title (case-insensitive substring)")
args = parser.parse_args()


async def main():
    telethon_cfg = cfg.telegram.telethon
    client = TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
    )

    await client.start()
    dialogs = await client.get_dialogs()
    await client.disconnect()

    results = []
    for d in dialogs:
        entity = d.entity
        if isinstance(entity, Channel) and entity.broadcast:
            continue
        if not isinstance(entity, (Channel, Chat)):
            continue

        title       = getattr(entity, "title", "") or ""
        tg_username = getattr(entity, "username", None)
        chat_id     = d.id

        if args.filter and args.filter.lower() not in title.lower():
            continue

        results.append((chat_id, title, tg_username))

    if not results:
        print("Групп не найдено.")
    else:
        print(f"{'chat_id':<22}  {'title':<40}  tg_username")
        print("-" * 80)
        for chat_id, title, tg_username in results:
            tg_un = f"@{tg_username}" if tg_username else "—"
            print(f"{chat_id:<22}  {title:<40}  {tg_un}")


asyncio.run(main())
