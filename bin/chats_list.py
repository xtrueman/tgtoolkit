#!/usr/bin/env python3
"""
Выводит список диалогов Telethon.

Использование:
  PYTHONPATH=src python3 bin/chats_list.py
  PYTHONPATH=src python3 bin/chats_list.py --filter работа
  PYTHONPATH=src python3 bin/chats_list.py --private-chats
"""

import argparse
import asyncio
import sys
import time

sys.path.insert(0, "src")

from loguru import logger
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat, User

import logsetup
from config import cfg

logsetup.setup_logger("chats_list")

parser = argparse.ArgumentParser(description="List Telegram dialogs")
parser.add_argument("--filter", default="", help="Filter by title (case-insensitive substring)")
parser.add_argument(
    "--private-chats",
    action="store_true",
    help="Show only private one-to-one chats",
)
args = parser.parse_args()


def _build_telethon_client():
    telethon_cfg = cfg.telegram.telethon
    proxy_cfg = cfg.get("proxy", {})
    proxy_enabled = bool(proxy_cfg.get("enabled"))
    if not proxy_enabled:
        logger.info("Proxy disabled in config, starting client without proxy")
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )

    proxy_type = str(proxy_cfg.get("type") or "").strip().lower()
    if proxy_type == "mtproto":
        logger.warning("MTProto proxy is disabled in chats_list for this run")
        mt_host = str(proxy_cfg.get("mtproto_host") or "").strip() or str(proxy_cfg.get("host") or "").strip()
        mt_port = int(proxy_cfg.get("mtproto_port") or proxy_cfg.get("port") or 0)
        mt_secret = str(proxy_cfg.get("mtproto_secret") or proxy_cfg.get("secret") or "").strip()

        if not mt_host or not mt_port or not mt_secret:
            raise RuntimeError("MTProto proxy requires host/port/secret")

        logger.warning(
            "MTProto proxy found in config (host={}, port={}); fallback to direct Telegram connection",
            mt_host,
            mt_port,
        )
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )

    logger.info("Proxy is not HTTP/SOCKS for this mode; running without proxy")
    return TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
    )


def _dialog_type_get(entity):
    if isinstance(entity, User):
        return "личный диалог"
    if isinstance(entity, Channel):
        return "супергруппа"
    if isinstance(entity, Chat):
        return "группа"
    return "неизвестно"


def _dialog_last_message_id_get(dialog):
    last_message_id = getattr(getattr(dialog, "message", None), "id", None)
    if last_message_id is not None:
        return last_message_id
    return getattr(getattr(dialog, "dialog", None), "top_message", None)


async def main():
    logger.info("Starting chats_list execution")
    logger.debug("Private chats mode: {}", args.private_chats)
    logger.debug("DB user: {}", cfg.db.user)
    logger.debug("Filter: {}", args.filter or "<none>")
    logger.debug("Telegram api_id: {}", cfg.telegram.telethon.api_id)

    client = _build_telethon_client()
    logger.info("Telethon client created")

    start_time = time.time()
    logger.info("Starting Telegram client")
    try:
        await asyncio.wait_for(client.start(), timeout=60)
        logger.info("Telegram client connected in {:.2f} s", time.time() - start_time)
    except asyncio.TimeoutError:
        logger.error("Timeout while starting client after {:.2f} s", time.time() - start_time)
        await client.disconnect()
        raise

    dialogs_time = time.time()
    logger.info("Fetching dialogs")
    total_dialogs = 0
    dialogs = []

    async def _fetch_dialogs():
        nonlocal total_dialogs
        async for d in client.iter_dialogs():
            dialogs.append(d)
            total_dialogs += 1
            if total_dialogs % 50 == 0:
                logger.debug("Received dialogs: {}", total_dialogs)

    fetch_timeout = 180
    try:
        await asyncio.wait_for(_fetch_dialogs(), timeout=fetch_timeout)
    except asyncio.TimeoutError:
        logger.error("Timeout while fetching dialogs after {:.2f} s", time.time() - dialogs_time)
        logger.error("Dialogs received before timeout: {}", total_dialogs)
        await client.disconnect()
        raise
    except Exception:
        logger.exception("Error while fetching dialogs after {:.2f} s", time.time() - dialogs_time)
        await client.disconnect()
        raise

    fetch_time = time.time() - dialogs_time
    logger.info("Fetched dialogs in {:.2f} s; total={}", fetch_time, total_dialogs)
    await client.disconnect()
    logger.info("Telegram client disconnected")

    results = []
    for d in dialogs:
        entity = d.entity

        if args.private_chats:
            if not isinstance(entity, User) or entity.bot or entity.is_self:
                continue
            first_name = getattr(entity, "first_name", "") or ""
            last_name = getattr(entity, "last_name", "") or ""
            title = (f"{first_name} {last_name}").strip() or getattr(entity, "title", "") or getattr(d, "name", "")
        else:
            if isinstance(entity, Channel) and entity.broadcast:
                continue
            if not isinstance(entity, (Channel, Chat)):
                continue
            title = getattr(entity, "title", "") or ""

        if not title and entity:
            title = getattr(d, "name", "")

        if not title:
            continue

        tg_username = getattr(entity, "username", None)
        chat_id     = d.id
        dialog_type = _dialog_type_get(entity)
        has_topics  = isinstance(entity, Channel) and bool(getattr(entity, "forum", False))
        last_msg_id = _dialog_last_message_id_get(d)

        if args.filter and args.filter.lower() not in title.lower():
            continue

        results.append((chat_id, dialog_type, has_topics, last_msg_id, title, tg_username))

    if not results:
        if args.private_chats:
            print("Личных диалогов не найдено.")
        else:
            print("Групп не найдено.")
    else:
        logger.info("Matched dialogs: {}", len(results))
        print(f"{'chat_id':<22}  {'type':<15}  {'topics':<6}  {'last_msg_id':<12}  {'name':<40}  tg_username")
        print("-" * 115)
        for chat_id, dialog_type, has_topics, last_msg_id, title, tg_username in results:
            tg_un = f"@{tg_username}" if tg_username else "—"
            topics = "да" if has_topics else "нет"
            last_id = last_msg_id if last_msg_id is not None else "—"
            print(f"{chat_id:<22}  {dialog_type:<15}  {topics:<6}  {last_id:<12}  {title:<40}  {tg_un}")


asyncio.run(main())
