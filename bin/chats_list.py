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
from telethon.network import connection
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat

from config import cfg

parser = argparse.ArgumentParser(description="List Telegram groups/supergroups")
parser.add_argument("--filter", default="", help="Filter by title (case-insensitive substring)")
args = parser.parse_args()


def _build_telethon_client():
    telethon_cfg = cfg.telegram.telethon
    proxy_cfg = cfg.get("proxy", {})
    proxy_enabled = bool(proxy_cfg.get("enabled"))
    if not proxy_enabled:
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )

    proxy_type = str(proxy_cfg.get("type") or "").strip().lower()
    if proxy_type == "mtproto":
        mt_host = str(proxy_cfg.get("mtproto_host") or "").strip() or str(proxy_cfg.get("host") or "").strip()
        mt_port = int(proxy_cfg.get("mtproto_port") or proxy_cfg.get("port") or 0)
        mt_secret = str(proxy_cfg.get("mtproto_secret") or proxy_cfg.get("secret") or "").strip()

        if not mt_host or not mt_port or not mt_secret:
            raise RuntimeError("MTProto proxy requires host/port/secret")

        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
            connection=connection.ConnectionTcpMTProxyAbridged,
            proxy=(mt_host, mt_port, mt_secret),
        )

    from urllib.parse import urlparse

    proxy_url = str(proxy_cfg.get("url") or "").strip()
    if not proxy_url:
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )

    parsed = urlparse(proxy_url)
    if not parsed.hostname or not parsed.port:
        raise RuntimeError(f"Invalid proxy url: {proxy_url!r}")

    scheme = parsed.scheme.lower()
    if scheme.startswith("http"):
        proxy = ("http", parsed.hostname, parsed.port)
    elif scheme.startswith("socks5"):
        proxy = ("socks5", parsed.hostname, parsed.port)
    elif scheme.startswith("socks4"):
        proxy = ("socks4", parsed.hostname, parsed.port)
    else:
        raise RuntimeError(f"Unsupported proxy scheme: {scheme!r}")

    return TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
        proxy=proxy,
    )


async def main():
    client = _build_telethon_client()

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
