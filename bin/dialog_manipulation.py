#!/usr/bin/env python3
"""Выполнение административных действий над Telegram-диалогом или группой."""

import argparse
import asyncio
import logging
import sys
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from loguru import logger
from telethon import TelegramClient
from telethon.errors import ChatIdInvalidError
from telethon.network import connection
from telethon.sessions import StringSession

import logsetup
from config import cfg

ACTIONS = ("del_srvc_msgs", "get_participants")
CHANNEL_DIALOG_ID_OFFSET = 1_000_000_000_000
DELETE_BATCH_SIZE = 100

parser = argparse.ArgumentParser(description="Выполнить действие над Telegram-диалогом или группой")
parser.add_argument("dialog_id", type=int, help="ID Telegram-диалога или группы, например -5494012545")
parser.add_argument("action", choices=ACTIONS, help="Действие над диалогом")
parser.add_argument(
    "--dry-run",
    action="store_true",
    help="Только найти подходящие сообщения, ничего не удаляя",
)
parser.add_argument(
    "--only-usernames",
    action="store_true",
    help="Для get_participants: выводить только username или <tg_id>",
)
parser.add_argument(
    "--quiet",
    action="store_true",
    help="Полностью отключить вывод логов",
)
args = parser.parse_args()

if args.only_usernames and args.action != "get_participants":
    parser.error("--only-usernames можно использовать только с action get_participants")

if args.quiet:
    logging.disable(logging.CRITICAL)
    logger.remove()
else:
    logsetup.setup_logger("dialog_manipulation")


def _build_telethon_client() -> TelegramClient:
    telethon_cfg = cfg.telegram.telethon
    proxy_cfg = cfg.get("proxy", {})
    proxy_enabled = bool(proxy_cfg.get("enabled"))

    client_args = (
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
    )
    if not proxy_enabled:
        logger.info("Telegram proxy disabled; using direct connection")
        return TelegramClient(*client_args)

    proxy_type = str(proxy_cfg.get("type") or "").strip().lower()
    mtproto_host = str(proxy_cfg.get("mtproto_host") or proxy_cfg.get("host") or "").strip()
    mtproto_port = int(proxy_cfg.get("mtproto_port") or proxy_cfg.get("port") or 0)
    mtproto_secret = str(proxy_cfg.get("mtproto_secret") or proxy_cfg.get("secret") or "").strip()

    if proxy_type == "mtproto" or (not proxy_type and mtproto_host and mtproto_port and mtproto_secret):
        if not (mtproto_host and mtproto_port and mtproto_secret):
            raise RuntimeError("MTProto proxy requires host, port and secret")
        logger.info("Using Telegram MTProto proxy: {}:{}", mtproto_host, mtproto_port)
        return TelegramClient(
            *client_args,
            connection=connection.ConnectionTcpMTProxyAbridged,
            proxy=(mtproto_host, mtproto_port, mtproto_secret),
        )

    proxy_url = str(proxy_cfg.get("url") or "").strip()
    if not proxy_url:
        logger.info("Telegram proxy enabled without URL; using direct connection")
        return TelegramClient(*client_args)

    parsed = urlparse(proxy_url)
    if not parsed.scheme or not parsed.hostname or not parsed.port:
        raise RuntimeError(f"Invalid Telegram proxy URL: {proxy_url!r}")

    scheme = parsed.scheme.lower()
    if scheme in ("http", "https", "socks4", "socks5"):
        proxy = (scheme, parsed.hostname, parsed.port)
    else:
        raise RuntimeError(f"Unsupported Telegram proxy scheme: {scheme!r}")

    logger.info("Using Telegram {} proxy: {}:{}", scheme, parsed.hostname, parsed.port)
    return TelegramClient(*client_args, proxy=proxy)


def _dialog_title(entity) -> str:
    first_name = getattr(entity, "first_name", None)
    last_name = getattr(entity, "last_name", None)
    full_name = " ".join(part for part in (first_name, last_name) if part)
    title = getattr(entity, "title", None)
    username = getattr(entity, "username", None)
    return full_name or title or (f"@{username}" if username else None) or str(getattr(entity, "id", "unknown"))


async def _dialog_entity_get(client: TelegramClient, dialog_id: int) -> tuple[object, int]:
    try:
        return await client.get_entity(dialog_id), dialog_id
    except ChatIdInvalidError:
        if dialog_id >= 0 or abs(dialog_id) > CHANNEL_DIALOG_ID_OFFSET:
            raise

    channel_dialog_id = -(CHANNEL_DIALOG_ID_OFFSET + abs(dialog_id))
    logger.info(
        "Dialog ID {} was rejected as a regular group; retrying as megagroup/channel ID {}",
        dialog_id,
        channel_dialog_id,
    )
    return await client.get_entity(channel_dialog_id), channel_dialog_id


async def _service_message_ids_get(client: TelegramClient, entity) -> tuple[list[int], dict[str, int]]:
    message_ids: list[int] = []
    action_counts: dict[str, int] = {}
    scanned = 0

    async for message in client.iter_messages(entity, limit=None):
        scanned += 1
        if message.action is not None:
            action_name = type(message.action).__name__
            message_ids.append(message.id)
            action_counts[action_name] = action_counts.get(action_name, 0) + 1

        if scanned % 1000 == 0:
            logger.info("Scanned {} messages; service messages found: {}", scanned, len(message_ids))

    logger.info("Scan complete: {} messages checked; {} service messages found", scanned, len(message_ids))
    return message_ids, action_counts


async def _service_messages_delete(client: TelegramClient, entity) -> tuple[int, int]:
    message_ids, action_counts = await _service_message_ids_get(client, entity)
    if not message_ids:
        logger.info("No service messages found")
        return 0, 0

    for action_name, count in sorted(action_counts.items()):
        logger.info("  {}: {}", action_name, count)

    if args.dry_run:
        logger.info("Dry-run complete; no messages were deleted")
        return len(message_ids), 0

    deleted = 0
    for offset in range(0, len(message_ids), DELETE_BATCH_SIZE):
        batch = message_ids[offset:offset + DELETE_BATCH_SIZE]
        await client.delete_messages(entity, batch, revoke=True)
        deleted += len(batch)
        logger.info("Deleted {}/{} service messages", deleted, len(message_ids))

    return len(message_ids), deleted


def _tsv_value(value: object) -> str:
    return " ".join(str(value or "").split())


async def _participants_print(client: TelegramClient, entity, only_usernames: bool) -> int:
    count = 0
    async for participant in client.iter_participants(entity):
        username = _tsv_value(getattr(participant, "username", None))
        if only_usernames:
            print(username or f"<{participant.id}>")
            count += 1
            continue

        first_name = _tsv_value(getattr(participant, "first_name", None))
        last_name = _tsv_value(getattr(participant, "last_name", None))
        full_name = " ".join(part for part in (first_name, last_name) if part)
        print(f"{participant.id}\t{username}\t{full_name}")
        count += 1
    return count


async def _run() -> None:
    client = _build_telethon_client()
    await client.start()
    try:
        entity, resolved_dialog_id = await _dialog_entity_get(client, args.dialog_id)
        title = _dialog_title(entity)
        logger.info("Resolved target dialog: {!r} ({})", title, resolved_dialog_id)

        if args.action == "del_srvc_msgs":
            found, deleted = await _service_messages_delete(client, entity)
        elif args.action == "get_participants":
            participants_count = await _participants_print(client, entity, args.only_usernames)
            logger.info("Participants printed: {}", participants_count)
            return
        else:
            raise ValueError(f"Unsupported action: {args.action}")

        if args.dry_run:
            print(
                f"Диалог: {title} ({resolved_dialog_id}). Найдено сервисных сообщений: {found}. "
                "Удаление не выполнялось: dry-run."
            )
        else:
            print(f"Диалог: {title} ({resolved_dialog_id}). Удалено сервисных сообщений: {deleted}.")
    finally:
        await client.disconnect()


try:
    asyncio.run(_run())
except KeyboardInterrupt:
    logger.warning("Operation interrupted by user")
    sys.exit(130)
except Exception:
    logger.exception("Dialog manipulation failed")
    sys.exit(1)
