#!/usr/bin/env python3
"""Экспорт полного Telegram-диалога в Markdown для последующего анализа агентами."""

import argparse
import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from loguru import logger
from telethon import TelegramClient
from telethon.extensions import markdown as tl_markdown
from telethon.network import connection
from telethon.sessions import StringSession
from telethon.tl.types import User

import logsetup
import talkbot.message_parse
from config import cfg

parser = argparse.ArgumentParser(
    description="Выгрузить весь Telegram-диалог в структурированный Markdown-файл",
)
parser.add_argument("dialog_id", type=int, help="ID Telegram-диалога или чата, например -5494012545")
parser.add_argument("outfilename", help="Имя выходного файла; расширение .md добавляется автоматически")
args = parser.parse_args()

logsetup.setup_logger("fetch_dialog")

LOCAL_TZ = datetime.now().astimezone().tzinfo or timezone.utc
REPLY_PREVIEW_LENGTH = 500


def _output_path_get(filename: str) -> Path:
    output_path = Path(filename).expanduser()
    if output_path.suffix.lower() != ".md":
        output_path = Path(f"{output_path}.md")
    output_path = output_path.resolve()
    if output_path == Path(__file__).resolve():
        raise ValueError("Выходной файл не может совпадать со скриптом fetch_dialog.py")
    if not output_path.parent.exists():
        raise FileNotFoundError(f"Каталог выходного файла не существует: {output_path.parent}")
    return output_path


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


def _single_line(value: object, fallback: str = "—") -> str:
    text = " ".join(str(value or "").split())
    return text or fallback


def _markdown_inline_escape(value: object) -> str:
    text = _single_line(value)
    for char in ("\\", "`", "*", "_", "[", "]", "<", ">", "|"):
        text = text.replace(char, f"\\{char}")
    return text


def _display_name(entity, fallback_id: int | None = None) -> str:
    if entity is None:
        return f"Неизвестный отправитель ({fallback_id})" if fallback_id is not None else "Неизвестный отправитель"

    first_name = getattr(entity, "first_name", None)
    last_name = getattr(entity, "last_name", None)
    full_name = " ".join(part for part in (first_name, last_name) if part)
    title = getattr(entity, "title", None)
    username = getattr(entity, "username", None)
    return _single_line(full_name or title or (f"@{username}" if username else None), str(fallback_id or "unknown"))


def _dialog_title(entity) -> str:
    return _display_name(entity, getattr(entity, "id", None))


def _to_local(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


def _iso_datetime(dt: datetime | None) -> str:
    local_dt = _to_local(dt)
    return local_dt.isoformat(timespec="seconds") if local_dt else "—"


def _reply_to_id(message) -> int | None:
    reply_to = getattr(message, "reply_to", None)
    return getattr(reply_to, "reply_to_msg_id", None) if reply_to else None


def _topic_id(message) -> int | None:
    reply_to = getattr(message, "reply_to", None)
    if not reply_to:
        return None
    return getattr(reply_to, "reply_to_top_id", None) or getattr(reply_to, "top_msg_id", None)


def _message_text(message) -> str:
    text = tl_markdown.unparse(message.message or "", message.entities or [])
    return text.strip()


def _preview_text(message) -> str:
    text = _single_line(message.message, "")
    if not text:
        media_type = talkbot.message_parse.detect_media_type(message)
        if media_type:
            text = f"[вложение: {media_type}]"
        elif message.action:
            text = f"[служебное событие: {type(message.action).__name__}]"
        else:
            text = "[нет текстового содержимого]"
    if len(text) > REPLY_PREVIEW_LENGTH:
        return f"{text[:REPLY_PREVIEW_LENGTH].rstrip()}…"
    return text


def _quote_write(output, text: str) -> None:
    for line in text.splitlines() or [""]:
        output.write(f"> {line}\n" if line else ">\n")


def _safe_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _service_data(message) -> dict | None:
    if not message.action:
        return None
    action_data = message.action.to_dict() if hasattr(message.action, "to_dict") else {}
    return {
        "action_type": type(message.action).__name__,
        "data": action_data,
    }


def _forward_data(message) -> dict | None:
    forward = getattr(message, "forward", None)
    if not forward:
        return None
    from_id = getattr(forward, "from_id", None)
    return {
        "from_name": getattr(forward, "from_name", None),
        "from_id": getattr(from_id, "user_id", None) or getattr(from_id, "channel_id", None),
        "from_chat_title": getattr(forward, "from_chat_title", None),
        "channel_post": getattr(forward, "channel_post", None),
        "original_date": _iso_datetime(getattr(forward, "date", None)),
    }


def _reaction_label(reaction: object) -> str:
    emoticon = getattr(reaction, "emoticon", None)
    if emoticon:
        return str(emoticon)
    document_id = getattr(reaction, "document_id", None)
    if document_id:
        return f"custom_emoji:{document_id}"
    return type(reaction).__name__


def _reactions_data(message) -> list[dict]:
    reactions = getattr(getattr(message, "reactions", None), "results", None) or []
    return [
        {
            "reaction": _reaction_label(getattr(item, "reaction", None)),
            "count": int(getattr(item, "count", 0) or 0),
        }
        for item in reactions
    ]


def _attachment_data(message) -> dict | None:
    media = getattr(message, "media", None)
    if media is None:
        return None

    media_type = talkbot.message_parse.detect_media_type(message) or type(media).__name__
    result = {
        "type": media_type,
        "telegram_media_type": type(media).__name__,
    }
    file_obj = getattr(message, "file", None)
    if file_obj:
        result.update(
            {
                "file_name": getattr(file_obj, "name", None),
                "mime_type": getattr(file_obj, "mime_type", None),
                "size_bytes": getattr(file_obj, "size", None),
                "duration_seconds": getattr(file_obj, "duration", None),
                "width": getattr(file_obj, "width", None),
                "height": getattr(file_obj, "height", None),
                "emoji": getattr(file_obj, "emoji", None),
            }
        )

    poll_media = getattr(message, "poll", None)
    if poll_media:
        poll = getattr(poll_media, "poll", None)
        question = getattr(poll, "question", None)
        result["question"] = getattr(question, "text", None) or str(question or "")
        result["answers"] = [
            getattr(getattr(answer, "text", None), "text", None) or str(getattr(answer, "text", ""))
            for answer in getattr(poll, "answers", []) or []
        ]

    webpage = getattr(media, "webpage", None)
    if webpage:
        result["webpage"] = {
            key: value
            for key, value in {
                "url": getattr(webpage, "url", None),
                "display_url": getattr(webpage, "display_url", None),
                "site_name": getattr(webpage, "site_name", None),
                "title": getattr(webpage, "title", None),
                "description": getattr(webpage, "description", None),
                "author": getattr(webpage, "author", None),
            }.items()
            if value not in (None, "")
        }

    geo = getattr(media, "geo", None)
    if geo:
        result["geo"] = {
            "latitude": getattr(geo, "lat", None),
            "longitude": getattr(geo, "long", None),
        }

    for key in ("first_name", "last_name", "phone_number", "user_id", "title", "address", "emoticon", "value"):
        value = getattr(media, key, None)
        if value not in (None, ""):
            result[key] = value

    return {key: value for key, value in result.items() if value not in (None, "", [])}


def _participant_update(participants: dict, sender, sender_id: int | None) -> None:
    key = str(sender_id) if sender_id is not None else f"unknown:{_display_name(sender)}"
    participant = participants.setdefault(
        key,
        {
            "sender_id": sender_id,
            "name": _display_name(sender, sender_id),
            "username": getattr(sender, "username", None) if sender else None,
            "is_bot": bool(getattr(sender, "bot", False)) if isinstance(sender, User) else False,
            "message_count": 0,
        },
    )
    participant["message_count"] += 1


def _reply_cache_init(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE messages (message_id INTEGER PRIMARY KEY, sender TEXT NOT NULL, preview TEXT NOT NULL)")
    return db


def _reply_cache_get(db: sqlite3.Connection, message_id: int) -> tuple[str, str] | None:
    row = db.execute("SELECT sender, preview FROM messages WHERE message_id = ?", (message_id,)).fetchone()
    return (str(row[0]), str(row[1])) if row else None


def _reply_cache_add(db: sqlite3.Connection, message_id: int, sender: str, preview: str) -> None:
    db.execute(
        "INSERT OR REPLACE INTO messages (message_id, sender, preview) VALUES (?, ?, ?)",
        (message_id, sender, preview),
    )


def _message_write(output, message, sender_name: str, reply_cache: sqlite3.Connection) -> dict:
    local_date = _to_local(message.date)
    reply_to_id = _reply_to_id(message)
    topic_id = _topic_id(message)
    attachment = _attachment_data(message)
    service = _service_data(message)
    forward = _forward_data(message)
    reactions = _reactions_data(message)

    output.write(f'<a id="message-{message.id}"></a>\n')
    output.write(f"#### {local_date.strftime('%H:%M:%S')} — {_markdown_inline_escape(sender_name)}\n\n")

    metadata = [
        f"`message_id={message.id}`",
        f"`sender_id={message.sender_id}`",
        f"`date={_iso_datetime(message.date)}`",
    ]
    username = getattr(message.sender, "username", None) if message.sender else None
    if username:
        metadata.append(f"`username=@{username}`")
    if reply_to_id:
        metadata.append(f"`reply_to_message_id={reply_to_id}`")
        metadata.append(f"[исходное сообщение](#message-{reply_to_id})")
    if topic_id:
        metadata.append(f"`topic_id={topic_id}`")
    if message.grouped_id:
        metadata.append(f"`media_group_id={message.grouped_id}`")
    if message.edit_date:
        metadata.append(f"`edited_at={_iso_datetime(message.edit_date)}`")
    if getattr(message, "pinned", False):
        metadata.append("`pinned=true`")
    output.write(" · ".join(metadata))
    output.write("\n\n")

    if reply_to_id:
        reply_context = _reply_cache_get(reply_cache, reply_to_id)
        if reply_context:
            reply_sender, reply_preview = reply_context
            output.write(f"**Контекст ответа на message_id={reply_to_id} — {_markdown_inline_escape(reply_sender)}:**\n\n")
            _quote_write(output, reply_preview)
        else:
            output.write(f"**Контекст ответа:** исходное сообщение `message_id={reply_to_id}` недоступно в экспорте.\n")
        output.write("\n")

    text = _message_text(message)
    if text:
        output.write("**Текст сообщения:**\n\n")
        _quote_write(output, text)
        output.write("\n")
    elif not service and not attachment:
        output.write("**Текст сообщения:** `[нет текстового содержимого]`\n\n")

    if service:
        output.write(f"**Служебное событие:** `{service['action_type']}`\n\n")
        output.write(f"```json\n{_safe_json(service['data'])}\n```\n\n")
    if attachment:
        output.write(f"**Вложение:** `{_safe_json(attachment)}`\n\n")
    if forward:
        output.write(f"**Переслано:** `{_safe_json(forward)}`\n\n")
    if reactions:
        output.write(f"**Реакции:** `{_safe_json(reactions)}`\n\n")

    _reply_cache_add(reply_cache, message.id, sender_name, _preview_text(message))
    return {
        "has_reply": bool(reply_to_id),
        "has_attachment": bool(attachment),
        "is_service": bool(service),
        "is_forwarded": bool(forward),
        "is_edited": bool(message.edit_date),
    }


def _header_write(output, entity, output_path: Path, stats: dict, participants: dict) -> None:
    title = _dialog_title(entity)
    entity_username = getattr(entity, "username", None)
    exported_at = datetime.now(tz=LOCAL_TZ).isoformat(timespec="seconds")

    output.write(f"# Экспорт Telegram-диалога: {_markdown_inline_escape(title)}\n\n")
    output.write("## Метаданные экспорта\n\n")
    output.write(f"- **dialog_id:** `{args.dialog_id}`\n")
    output.write(f"- **Название:** {_markdown_inline_escape(title)}\n")
    if entity_username:
        output.write(f"- **Telegram username:** `@{entity_username}`\n")
    output.write(f"- **Тип сущности:** `{type(entity).__name__}`\n")
    output.write(f"- **Время экспорта:** `{exported_at}`\n")
    output.write(f"- **Часовой пояс дат:** `{LOCAL_TZ}`\n")
    output.write(f"- **Выходной файл:** `{output_path.name}`\n")
    output.write(f"- **Сообщений:** `{stats['messages']}`\n")
    output.write(f"- **Период:** `{stats['first_date'] or '—'}` — `{stats['last_date'] or '—'}`\n\n")

    output.write("## Как читать экспорт\n\n")
    output.write(
        "Сообщения расположены от старых к новым. Каждое имеет якорь `message-N`, стабильный Telegram `message_id`, "
        "автора и точное локальное время. Поле `reply_to_message_id` указывает, на какое сообщение дан ответ; рядом приведены "
        "ссылка и короткий контекст исходного сообщения. Медиафайлы не скачиваются, но их тип и доступные "
        "метаданные сохранены.\n\n"
    )

    output.write("## Участники\n\n")
    output.write("| sender_id | Имя | username | bot | Сообщений |\n")
    output.write("|---:|---|---|:---:|---:|\n")
    sorted_participants = sorted(participants.values(), key=lambda item: (-item["message_count"], str(item["sender_id"])))
    for participant in sorted_participants:
        sender_id = participant["sender_id"] if participant["sender_id"] is not None else "—"
        username = f"@{participant['username']}" if participant["username"] else "—"
        is_bot = "да" if participant["is_bot"] else "нет"
        output.write(
            f"| `{sender_id}` | {_markdown_inline_escape(participant['name'])} | "
            f"{_markdown_inline_escape(username)} | {is_bot} | {participant['message_count']} |\n"
        )
    output.write("\n## Сообщения\n\n")


def _footer_write(output, stats: dict) -> None:
    output.write("## Итоги экспорта\n\n")
    output.write(f"- **Всего сообщений:** {stats['messages']}\n")
    output.write(f"- **Ответов на сообщения:** {stats['replies']}\n")
    output.write(f"- **Сообщений с вложениями:** {stats['attachments']}\n")
    output.write(f"- **Служебных событий:** {stats['service']}\n")
    output.write(f"- **Пересланных сообщений:** {stats['forwarded']}\n")
    output.write(f"- **Отредактированных сообщений:** {stats['edited']}\n")


async def _fetch_dialog() -> Path:
    output_path = _output_path_get(args.outfilename)
    client = _build_telethon_client()
    stats = {
        "messages": 0,
        "replies": 0,
        "attachments": 0,
        "service": 0,
        "forwarded": 0,
        "edited": 0,
        "first_date": None,
        "last_date": None,
    }
    participants: dict = {}

    await client.start()
    try:
        entity = await client.get_entity(args.dialog_id)
        logger.info("Exporting dialog {!r} ({}) to {}", _dialog_title(entity), args.dialog_id, output_path)

        with tempfile.TemporaryDirectory(prefix="fetch-dialog-", dir=output_path.parent) as temp_dir_name:
            temp_dir = Path(temp_dir_name)
            body_path = temp_dir / "messages.md.part"
            final_path = temp_dir / "dialog.md.part"
            reply_cache = _reply_cache_init(temp_dir / "replies.sqlite3")
            current_day = None

            try:
                with body_path.open("w", encoding="utf-8", newline="\n") as body:
                    async for message in client.iter_messages(entity, limit=None, reverse=True):
                        if not message.id or not message.date:
                            continue

                        local_date = _to_local(message.date)
                        day = local_date.date().isoformat()
                        if day != current_day:
                            body.write(f"### {day}\n\n")
                            current_day = day

                        sender = message.sender
                        sender_name = _display_name(sender, message.sender_id)
                        _participant_update(participants, sender, message.sender_id)
                        message_stats = _message_write(body, message, sender_name, reply_cache)

                        stats["messages"] += 1
                        stats["replies"] += int(message_stats["has_reply"])
                        stats["attachments"] += int(message_stats["has_attachment"])
                        stats["service"] += int(message_stats["is_service"])
                        stats["forwarded"] += int(message_stats["is_forwarded"])
                        stats["edited"] += int(message_stats["is_edited"])
                        stats["first_date"] = stats["first_date"] or _iso_datetime(message.date)
                        stats["last_date"] = _iso_datetime(message.date)

                        if stats["messages"] % 1000 == 0:
                            reply_cache.commit()
                            logger.info("Exported {} messages...", stats["messages"])
                reply_cache.commit()
            finally:
                reply_cache.close()

            with final_path.open("w", encoding="utf-8", newline="\n") as output:
                _header_write(output, entity, output_path, stats, participants)
                with body_path.open("r", encoding="utf-8") as body:
                    shutil.copyfileobj(body, output)
                _footer_write(output, stats)

            os.replace(final_path, output_path)
    finally:
        await client.disconnect()

    logger.info("Export complete: {} messages written to {}", stats["messages"], output_path)
    return output_path


try:
    exported_path = asyncio.run(_fetch_dialog())
except KeyboardInterrupt:
    logger.warning("Export interrupted by user")
    sys.exit(130)
except Exception:
    logger.exception("Dialog export failed")
    sys.exit(1)

print(exported_path)
