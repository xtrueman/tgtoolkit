#!/usr/bin/env python3
"""
Загрузка истории чата из Telegram напрямую в PostgreSQL через Telethon.

Чат должен быть предварительно зарегистрирован через add_chat.py.
Mediagroup (альбомы) схлопываются в одну запись.

Использование:
  PYTHONPATH=src python bin/import_history.py --username myfamily
  PYTHONPATH=src python bin/import_history.py
  PYTHONPATH=src python bin/import_history.py --username myfamily --limit 5000
"""

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse
from telethon.network import connection

sys.path.insert(0, "src")

from loguru import logger
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import (
    MessageActionChatAddUser,
    MessageActionChatCreate,
    MessageActionChatDeleteUser,
    MessageActionChatEditTitle,
    MessageActionChatJoinedByLink,
    MessageActionChatJoinedByRequest,
    MessageMediaDocument,
    MessageMediaGiveaway,
    MessageMediaGiveawayResults,
    MessageMediaPhoto,
    MessageMediaPoll,
    MessageMediaStory,
    PeerUser,
)
from telethon.extensions import markdown as tl_markdown

import db_chats
import db_members
import db_messages
import logsetup
from config import cfg

parser = argparse.ArgumentParser(description="Import Telegram chat history into PostgreSQL")
parser.add_argument("--username", required=False, help="Chat username/alias as registered in DB (e.g. myfamily)")
parser.add_argument("--limit",    default=0, type=int, help="Max messages to fetch (0 = all)")
parser.add_argument("--reimport", action="store_true", help="Delete chat messages first and import from the beginning")
parser.add_argument("--debug",    action="store_true", help="Enable debug logs")
args = parser.parse_args()

if args.debug:
    cfg.logging.loglevel = "debug"

logsetup.setup_logger("import_history")

limit = args.limit or None
LOCAL_TZ = datetime.now().astimezone().tzinfo or timezone.utc


# ---------------------------------------------------------------------------
# Telethon helpers (AS IS из PRM2/bin/fetch_channel_posts.py)
# ---------------------------------------------------------------------------

def _tl_text(obj) -> str:
    return obj.text if hasattr(obj, 'text') else str(obj)


def _tl_extract_media_type(msg) -> str | None:
    if msg.photo or isinstance(msg.media, MessageMediaPhoto):
        return "photo"
    if isinstance(msg.media, MessageMediaDocument) and msg.file:
        mime = msg.file.mime_type or ""
        part = mime.split("/")[0]
        return part if part in ("video", "audio", "image") else "document"
    if isinstance(msg.media, MessageMediaPoll):
        return "poll"
    if isinstance(msg.media, MessageMediaGiveaway):
        return "giveaway"
    if isinstance(msg.media, MessageMediaGiveawayResults):
        return "giveaway_winners"
    if isinstance(msg.media, MessageMediaStory):
        return "story"
    return None


def _tl_extract_text(msg) -> str | None:
    raw_text = tl_markdown.unparse(msg.message or "", msg.entities or [])
    if raw_text:
        return raw_text

    media_type = _tl_extract_media_type(msg)

    if msg.photo or isinstance(msg.media, MessageMediaPhoto):
        return "MEDIA: photo"
    if isinstance(msg.media, MessageMediaDocument) and msg.file:
        return msg.file.name or f"MEDIA: {media_type or 'document'}"
    if isinstance(msg.media, MessageMediaPoll):
        poll     = msg.media.poll
        question = _tl_text(poll.question)
        options  = ', '.join(_tl_text(a.text) for a in poll.answers)
        return f"POLL: {question}\nOptions: {options}"
    if isinstance(msg.media, MessageMediaGiveaway):
        g        = msg.media
        qty      = getattr(g, 'quantity', '?')
        months   = getattr(g, 'months', '?')
        until    = getattr(g, 'until_date', None)
        date_str = until.strftime('%Y-%m-%d') if until else "unknown"
        prize    = getattr(g, 'prize_description', None) or f"{months} months Telegram Premium"
        return f"GIVEAWAY: {qty} winners, prize: {prize}, date: {date_str}"
    if isinstance(msg.media, MessageMediaGiveawayResults):
        count = getattr(msg.media, 'winners_count', '?')
        return f"GIVEAWAY WINNERS: {count} winners"
    if isinstance(msg.media, MessageMediaStory):
        return "STORY: forwarded story"
    if msg.media:
        return f"MEDIA: {type(msg.media).__name__}"
    return None


def _tl_extract_service_payload(msg) -> tuple[str, dict]:
    action = msg.action
    if not action:
        return "", {}

    action_type = type(action).__name__
    payload: dict = {"action_type": action_type}

    if isinstance(action, MessageActionChatAddUser):
        user_ids = list(getattr(action, "users", []) or [])
        payload["user_ids"] = user_ids
        text = f"SERVICE: users_added user_ids={','.join(str(u) for u in user_ids)}"
        return text, payload

    if isinstance(action, MessageActionChatDeleteUser):
        user_id = getattr(action, "user_id", None)
        payload["user_id"] = user_id
        return f"SERVICE: user_left user_id={user_id}", payload

    if isinstance(action, MessageActionChatJoinedByLink):
        inviter_id = getattr(action, "inviter_id", None)
        payload["inviter_id"] = inviter_id
        return f"SERVICE: joined_by_link inviter_id={inviter_id}", payload

    if isinstance(action, MessageActionChatJoinedByRequest):
        return "SERVICE: joined_by_request", payload

    if isinstance(action, MessageActionChatCreate):
        title = getattr(action, "title", None)
        user_ids = list(getattr(action, "users", []) or [])
        payload["title"] = title
        payload["user_ids"] = user_ids
        return f"SERVICE: chat_created title={title!r} user_ids={','.join(str(u) for u in user_ids)}", payload

    if isinstance(action, MessageActionChatEditTitle):
        title = getattr(action, "title", None)
        payload["title"] = title
        return f"SERVICE: chat_title_changed title={title!r}", payload

    return f"SERVICE: {action_type}", payload


def _sender_info(msg) -> tuple[int | None, str | None, str | None]:
    user_id    = None
    username   = None
    first_name = None
    if isinstance(msg.from_id, PeerUser):
        user_id = msg.from_id.user_id
    if msg.sender:
        username   = getattr(msg.sender, "username", None)
        first_name = getattr(msg.sender, "first_name", None)
    return user_id, username, first_name


def _reply_to_id(msg) -> int | None:
    if msg.reply_to and hasattr(msg.reply_to, "reply_to_msg_id"):
        return msg.reply_to.reply_to_msg_id
    return None


def _to_local_datetime(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


def _save_single(chat_id: int, msg) -> None:
    local_date = _to_local_datetime(msg.date)
    user_id, username, first_name = _sender_info(msg)
    logger.debug(
        "Import message: message_id={}, media_type={}, date={}, username={}",
        msg.id,
        _tl_extract_media_type(msg),
        local_date.isoformat(),
        username,
    )
    if user_id:
        last_name = getattr(msg.sender, "last_name", None) if msg.sender else None
        db_members.member_upsert(chat_id, user_id, username, first_name, last_name)
    db_messages.message_upsert(
        chat_id             = chat_id,
        message_id          = msg.id,
        user_id             = user_id,
        username            = username,
        first_name          = first_name,
        text                = _tl_extract_text(msg),
        date                = local_date,
        reply_to_message_id = _reply_to_id(msg),
        has_media_group     = False,
        media_group_id      = None,
        media_type          = _tl_extract_media_type(msg),
        extra_data          = None,
    )


def _save_service(chat_id: int, msg) -> None:
    local_date = _to_local_datetime(msg.date)
    user_id, username, first_name = _sender_info(msg)
    service_text, service_payload = _tl_extract_service_payload(msg)

    logger.debug(
        "Import service message: message_id={}, date={}, username={}, action={}",
        msg.id,
        local_date.isoformat(),
        username,
        service_payload.get("action_type"),
    )

    if user_id:
        last_name = getattr(msg.sender, "last_name", None) if msg.sender else None
        db_members.member_upsert(chat_id, user_id, username, first_name, last_name)

    db_messages.message_upsert(
        chat_id             = chat_id,
        message_id          = msg.id,
        user_id             = user_id,
        username            = username,
        first_name          = first_name,
        text                = service_text or "SERVICE: unknown_action",
        date                = local_date,
        reply_to_message_id = _reply_to_id(msg),
        has_media_group     = False,
        media_group_id      = None,
        media_type          = "service",
        extra_data          = {"service": service_payload},
    )


def _save_group(chat_id: int, msgs: list) -> None:
    """Схлопывает media group в одну запись и сохраняет в БД (AS IS из PRM2)."""
    msgs_sorted  = sorted(msgs, key=lambda m: m.id)
    first        = msgs_sorted[0]
    first_local_date = _to_local_datetime(first.date)
    user_id, username, first_name = _sender_info(first)

    if user_id:
        last_name = getattr(first.sender, "last_name", None) if first.sender else None
        db_members.member_upsert(chat_id, user_id, username, first_name, last_name)

    for m in msgs_sorted:
        _, item_username, _ = _sender_info(m)
        item_local_date = _to_local_datetime(m.date)
        logger.debug(
            "Import message: message_id={}, media_type={}, date={}, username={}",
            m.id,
            _tl_extract_media_type(m),
            item_local_date.isoformat(),
            item_username,
        )

    media_items = [
        {'message_id': m.id, 'media_type': _tl_extract_media_type(m)}
        for m in msgs_sorted
    ]
    extra_data = {'media_group': media_items}

    text = next(
        (tl_markdown.unparse(m.message or "", m.entities or []) for m in msgs_sorted if m.message),
        None,
    )
    if not text:
        text = _tl_extract_text(first)

    db_messages.message_upsert(
        chat_id             = chat_id,
        message_id          = first.id,
        user_id             = user_id,
        username            = username,
        first_name          = first_name,
        text                = text,
        date                = first_local_date,
        reply_to_message_id = _reply_to_id(first),
        has_media_group     = True,
        media_group_id      = str(first.grouped_id),
        media_type          = _tl_extract_media_type(first),
        extra_data          = extra_data,
    )


# ---------------------------------------------------------------------------
# Основной цикл
# ---------------------------------------------------------------------------

telethon_cfg = cfg.telegram.telethon


def _build_telethon_client():
    proxy_cfg = cfg.get("proxy", {})
    proxy_url = str(proxy_cfg.get("url") or "").strip()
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
            logger.error("MTProto proxy requires host, port and secret")
            raise RuntimeError("Invalid MTProto proxy config")

        logger.info(f"Telegram MTProto proxy enabled: {mt_host}:{mt_port}")
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
            connection=connection.ConnectionTcpMTProxyAbridged,
            proxy=(mt_host, mt_port, mt_secret),
        )

    if not proxy_url:
        logger.info("Telegram proxy disabled for chat import (cfg.proxy.enabled=false or missing url)")
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )

    parsed = urlparse(proxy_url)
    if not parsed.hostname or not parsed.port:
        logger.error(f"Invalid telegram proxy url in config: {proxy_url!r}")
        raise RuntimeError(f"Invalid proxy url: {proxy_url!r}")

    scheme = parsed.scheme.lower()
    if scheme.startswith("http"):
        proxy = ("http", parsed.hostname, parsed.port)
    elif scheme.startswith("socks5"):
        proxy = ("socks5", parsed.hostname, parsed.port)
    elif scheme.startswith("socks4"):
        proxy = ("socks4", parsed.hostname, parsed.port)
    else:
        logger.error(f"Unsupported proxy scheme for Telethon: {scheme!r}")
        raise RuntimeError(f"Unsupported proxy scheme: {scheme!r}")

    logger.info(f"Telegram proxy enabled: {proxy_url}")
    return TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
        proxy=proxy,
    )


async def _run_import() -> None:
    client = _build_telethon_client()

    try:
        await client.start()
    except Exception as exc:
        logger.error(
            f"Failed to connect TelegramClient for import. proxy_enabled={proxy_enabled}, url={proxy_url!r}",
            exc_info=exc,
        )
        raise

    if args.username:
        chat = db_chats.chat_get_by_username(args.username)
        if not chat:
            logger.error(f"Chat with username '{args.username}' not found. Register it first with add_chat.py")
            await client.disconnect()
            sys.exit(1)
        chats = [chat]
    else:
        chats = db_chats.chats_list()
        if not chats:
            logger.error("No registered chats found in DB. Add chats first with chat_add.py")
            await client.disconnect()
            sys.exit(1)

    async def _import_one_chat(chat: dict) -> None:
        chat_id = chat["chat_id"]
        chat_username = chat.get("username") or "—"
        chat_title = chat.get("title") or str(chat_id)
        logger.info(f"Start import for chat: {chat_title!r} ({chat_id}), username={chat_username!r}")

        entity = await client.get_entity(chat_id)
        if args.reimport:
            deleted = db_messages.messages_delete_by_chat(chat_id)
            logger.info(f"Reimport mode for chat_id={chat_id}: deleted {deleted} existing messages")
            min_id = 0
        else:
            min_id = db_messages.messages_max_id(chat_id) or 0
        if min_id and not args.reimport:
            logger.info(f"Incremental mode for chat_id={chat_id}: fetching messages with id > {min_id}")
        else:
            logger.info(f"Full import for chat_id={chat_id}: no messages in DB yet")
        logger.info(f"Fetching messages for chat_id={chat_id}, limit={limit or 'all'}")

        raw_count = 0
        saved_singles = 0
        saved_groups = 0

        pending_group: list = []
        pending_group_id: int | None = None

        def _flush_group() -> int:
            if not pending_group:
                return 0
            _save_group(chat_id, pending_group)
            return 1

        async for msg in client.iter_messages(entity, limit=limit, reverse=True, min_id=min_id):
            if not msg.id:
                continue
            if msg.action:
                saved_groups += _flush_group()
                pending_group.clear()
                pending_group_id = None
                _save_service(chat_id, msg)
                saved_singles += 1
                raw_count += 1
                continue

            if msg.grouped_id:
                if msg.grouped_id == pending_group_id:
                    pending_group.append(msg)
                else:
                    saved_groups += _flush_group()
                    pending_group.clear()
                    pending_group.append(msg)
                    pending_group_id = msg.grouped_id
            else:
                saved_groups += _flush_group()
                pending_group.clear()
                pending_group_id = None
                _save_single(chat_id, msg)
                saved_singles += 1

            raw_count += 1
            if raw_count % 1000 == 0:
                logger.info(
                    f"  chat_id={chat_id}: processed {raw_count} messages "
                    f"(singles={saved_singles}, groups={saved_groups})..."
                )

        saved_groups += _flush_group()
        total = db_messages.messages_count(chat_id)
        logger.info(
            f"Done for chat_id={chat_id}. raw={raw_count}, singles={saved_singles}, groups={saved_groups}. "
            f"Total in DB for this chat: {total}"
        )

    try:
        for chat in chats:
            await _import_one_chat(chat)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(_run_import())
