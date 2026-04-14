#!/usr/bin/env python3
"""
Выводит все непрочитанные сообщения Telegram-аккаунта из Telethon-сессии.

Использование:
  PYTHONPATH=src python3 bin/chat_get_unread_msgs.py
  PYTHONPATH=src python3 bin/chat_get_unread_msgs.py --only-topics
"""

import asyncio
import argparse
import sys
from datetime import datetime, timezone

sys.path.insert(0, "src")

from telethon import TelegramClient
from telethon import functions, types
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat, User

from config import cfg

parser = argparse.ArgumentParser(description="Show unread Telegram messages for account")
parser.add_argument(
    "--only-topics",
    action="store_true",
    help="Show only chats (not messages) that have unread messages in unmuted scope",
)
args = parser.parse_args()


def _display_name(entity) -> str:
    if isinstance(entity, User):
        first = getattr(entity, "first_name", "") or ""
        last = getattr(entity, "last_name", "") or ""
        username = getattr(entity, "username", None)
        full = f"{first} {last}".strip()
        if full:
            return full
        if username:
            return f"@{username}"
        return str(getattr(entity, "id", "unknown"))
    title = getattr(entity, "title", None)
    if title:
        return str(title)
    username = getattr(entity, "username", None)
    if username:
        return f"@{username}"
    return str(getattr(entity, "id", "unknown"))


def _msg_text(msg) -> str:
    text = (msg.message or "").strip()
    if text:
        return text
    if msg.media:
        return f"<media:{type(msg.media).__name__}>"
    if msg.action:
        return f"<service:{type(msg.action).__name__}>"
    return "<empty>"


def _is_dialog_muted(dialog) -> bool:
    notify_settings = getattr(getattr(dialog, "dialog", None), "notify_settings", None)
    if not notify_settings:
        return False

    mute_until = getattr(notify_settings, "mute_until", None)
    if mute_until is None:
        return False

    if hasattr(mute_until, "timestamp"):
        mute_until_ts = int(mute_until.timestamp())
    else:
        try:
            mute_until_ts = int(mute_until)
        except (TypeError, ValueError):
            return False

    now_ts = int(datetime.now(tz=timezone.utc).timestamp())
    return mute_until_ts > now_ts


def _topic_id_from_message(msg) -> int | None:
    reply_to = getattr(msg, "reply_to", None)
    if not reply_to:
        return None
    for attr in ("top_msg_id", "reply_to_top_id"):
        val = getattr(reply_to, attr, None)
        if isinstance(val, int) and val > 0:
            return val
    return None


async def _is_topic_muted(client: TelegramClient, input_peer, topic_id: int) -> bool:
    try:
        result = await client(
            functions.account.GetNotifySettingsRequest(
                peer=types.InputNotifyForumTopic(
                    peer=input_peer,
                    top_msg_id=topic_id,
                ),
            )
        )
    except Exception:
        return False

    mute_until = getattr(result, "mute_until", None)
    if mute_until is None:
        return False

    try:
        mute_until_ts = int(mute_until)
    except (TypeError, ValueError):
        return False

    now_ts = int(datetime.now(tz=timezone.utc).timestamp())
    return mute_until_ts > now_ts


async def main() -> None:
    telethon_cfg = cfg.telegram.telethon
    client = TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
    )

    await client.start()
    dialogs = await client.get_dialogs()

    total_unread = 0
    topics_rows: list[tuple[int, str, int]] = []
    for d in dialogs:
        unread = int(getattr(d, "unread_count", 0) or 0)
        if unread <= 0:
            continue
        if _is_dialog_muted(d):
            continue

        entity = d.entity
        if isinstance(entity, Channel) and entity.broadcast:
            # Каналы тоже считаются диалогами, но оставим их в выводе как обычные непрочитанные.
            pass
        if not isinstance(entity, (Channel, Chat, User)):
            continue

        input_peer = await client.get_input_entity(entity)
        topic_mute_cache: dict[int, bool] = {}
        printed_in_dialog = 0
        found_in_dialog = False
        async for msg in client.iter_messages(entity, limit=unread):
            if msg.out:
                continue
            topic_id = _topic_id_from_message(msg)
            if topic_id is not None:
                if topic_id not in topic_mute_cache:
                    topic_mute_cache[topic_id] = await _is_topic_muted(client, input_peer, topic_id)
                if topic_mute_cache[topic_id]:
                    continue
            found_in_dialog = True
            if args.only_topics:
                break
            if printed_in_dialog == 0:
                title = _display_name(entity)
                print(f"\n=== {title} (chat_id={d.id}) unread={unread} ===")
            dt = msg.date
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt_local = dt.astimezone()
            sender = getattr(msg, "sender", None)
            sender_name = None
            if sender is not None:
                sender_name = _display_name(sender)
            if not sender_name:
                sender_name = f"uid={getattr(msg, 'sender_id', None)}"

            body = _msg_text(msg).replace("\n", " ")
            print(f"[{dt_local.strftime('%Y-%m-%d %H:%M:%S')}] id={msg.id} from={sender_name}: {body}")
            printed_in_dialog += 1

        if args.only_topics:
            if found_in_dialog:
                topics_rows.append((d.id, _display_name(entity), unread))
                total_unread += 1
        else:
            total_unread += printed_in_dialog

    await client.disconnect()

    if args.only_topics:
        if not topics_rows:
            print("Нет незамьюченных чатов с непрочитанными сообщениями.")
            return
        print("Чаты с непрочитанными сообщениями (незамьюченные):")
        for chat_id, title, unread in topics_rows:
            print(f"- chat_id={chat_id} unread={unread} title={title}")
        print(f"\nИтого чатов: {total_unread}")
    else:
        if total_unread == 0:
            print("Непрочитанных сообщений нет.")
        else:
            print(f"\nИтого непрочитанных сообщений: {total_unread}")


asyncio.run(main())
