#!/usr/bin/env python3
"""
Регистрация Telegram-чата в базе данных.

--chat-id   — Telegram chat ID (обязательный)
--username  — пользовательский алиас (обязательный, используется в командах бота)
--title     — название чата (опционально; если не указано — берётся через Telethon)
--update    — обновить список участников чата (загрузить из Telegram в chat_members)

Использование:
  PYTHONPATH=src bin/chat_add.py --chat-id -100123456789 --username myfamily
  PYTHONPATH=src bin/chat_add.py --chat-id -100123456789 --username myfamily --title "Моя семья"
  PYTHONPATH=src bin/chat_add.py --chat-id -100123456789 --username myfamily --update
"""

import asyncio
import sys
sys.path.insert(0, "src")

import argparse
from loguru import logger
from telethon import TelegramClient
from telethon.sessions import StringSession

import db_chats
import db_members
import logsetup
from config import cfg

logsetup.setup_logger("add_chat")

parser = argparse.ArgumentParser(description="Register a Telegram chat in the database")
parser.add_argument("--chat-id",  required=True, type=int, help="Telegram chat ID (e.g. -100123456789)")
parser.add_argument("--username", required=True, help="User-defined alias for this chat")
parser.add_argument("--title",    default=None,  help="Display title (auto-fetched via Telethon if omitted)")
parser.add_argument("--update",   action="store_true", help="Fetch and upsert all chat members into chat_members")
args = parser.parse_args()

chat_id  = args.chat_id
username = args.username


async def main() -> None:
    need_telethon = (args.title is None) or args.update

    client = None
    entity = None
    resolved_title = args.title

    if need_telethon:
        telethon_cfg = cfg.telegram.telethon
        client = TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )
        await client.start()
        entity = await client.get_entity(chat_id)

        if resolved_title is None:
            resolved_title = (
                getattr(entity, "title", None)
                or getattr(entity, "first_name", None)
                or str(chat_id)
            )
            logger.info(f"Fetched title: {resolved_title!r}")

    existing = db_chats.chat_get(chat_id)
    db_chats.chat_upsert(chat_id, resolved_title, username)
    action = "updated" if existing else "registered"
    logger.info(f"Chat {action}: chat_id={chat_id}, username={username!r}, title={resolved_title!r}")
    print(f"OK: chat_id={chat_id}, username={username!r}, title={resolved_title!r}")

    if args.update:
        logger.info("Fetching participants...")
        count = 0
        async for user in client.iter_participants(entity):
            if getattr(user, "bot", False):
                continue
            db_members.member_upsert(
                chat_id,
                user.id,
                getattr(user, "username", None),
                getattr(user, "first_name", None),
                getattr(user, "last_name", None),
            )
            count += 1
        logger.info(f"Members updated: {count}")
        print(f"Members updated: {count}")

    if client:
        await client.disconnect()


asyncio.run(main())
