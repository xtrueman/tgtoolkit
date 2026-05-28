#!/usr/bin/env python3
"""Персональный диалоговый userbot на базе Telethon."""

import argparse
import asyncio
import sys
from datetime import datetime
from urllib.parse import urlparse

from loguru import logger
from telethon import TelegramClient, events
from telethon.network import connection
from telethon.sessions import StringSession

sys.path.insert(0, "src")

from config import cfg
import db_embeddings
import db_personal_messages
import embeddings
import logsetup
import pgconn
import talkbot.genanswer
import talkbot.import_history
import talkbot.message_parse
import talkbot.summarize_history

parser = argparse.ArgumentParser(description="Personal talkbot for Telegram")
parser.add_argument(
    "--import-history",
    action="store_true",
    help="Загрузить полную историю диалогов для всех talkbot.telegram_ids",
)
parser.add_argument(
    "--summarize-history",
    action="store_true",
    help="Сгенерировать итоговые md-отчеты по личным диалогам",
)
parser.add_argument(
    "--testask",
    type=str,
    default="",
    help="Тестовый вопрос от первого партнера из talkbot.telegram_ids",
)
parser.add_argument(
    "--print-prompt",
    action="store_true",
    help="Показать полный prompt для режима --testask",
)
parser.add_argument(
    "--resummarize",
    action="store_true",
    help="Пересобрать итоговые summary/style из уже существующих chunk-файлов без сжатия",
)
parser.add_argument(
    "--reindex",
    action="store_true",
    help="Сгенерировать эмбеддинги для всех personal_messages и сохранить в message_embeddings",
)
ARGS = parser.parse_args()
if ARGS.resummarize and not ARGS.summarize_history:
    ARGS.summarize_history = True

talkbot_cfg = cfg.get("talkbot", {})
raw_telegram_ids = talkbot_cfg.get("telegram_ids")
if raw_telegram_ids is None:
    raw_telegram_ids = talkbot_cfg.get("allowed_user_id", 790570529)
if isinstance(raw_telegram_ids, (int, str)):
    telegram_ids_iterable = [raw_telegram_ids]
elif isinstance(raw_telegram_ids, (tuple, list)):
    telegram_ids_iterable = raw_telegram_ids
else:
    raise RuntimeError("talkbot.telegram_ids must be a number or a list of numbers")

ALLOWED_TELEGRAM_IDS: list[int] = [int(tid) for tid in telegram_ids_iterable]
LAST_IMPORT_MESSAGE_DATE: str | None = None
history_cfg = talkbot_cfg.get("max_history", 100)
if isinstance(history_cfg, dict):
    history_cfg = 100
HISTORY_LIMIT = max(1, int(history_cfg))
TALKBOT_LLM_MODEL = str(talkbot_cfg.get("llm", {}).get("model") or "deepseek/deepseek-v3.2")
PROMPT_TEMPLATE_NAME = str(talkbot_cfg.get("prompt_template", "templates/talkbot-prompt.j2"))
talkbot_embeddings_cfg = talkbot_cfg.get("embeddings", {})
talkbot_embeddings_provider = str(talkbot_embeddings_cfg.get("provider") or "local").strip().lower()
if not talkbot_embeddings_provider:
    talkbot_embeddings_provider = "local"

audio_cfg = talkbot_cfg.get("audio", {})

logsetup.setup_logger("talkbot")
embeddings.configure_provider(talkbot_embeddings_provider)
embeddings.warmup()
logger.info("Talkbot embeddings provider set to {}", talkbot_embeddings_provider)

if not ALLOWED_TELEGRAM_IDS or any(tid <= 0 for tid in ALLOWED_TELEGRAM_IDS):
    raise RuntimeError("talkbot.telegram_ids must contain positive integer telegram IDs")
if HISTORY_LIMIT <= 0:
    raise RuntimeError("talkbot.max_history must be a positive integer")
if not str(audio_cfg.get("model") or "").strip():
    raise RuntimeError("talkbot.audio.model must be set")


def _build_telethon_client():
    telethon_cfg = cfg.telegram.telethon
    proxy_cfg = cfg.get("proxy", {})
    proxy_url = str(proxy_cfg.get("url") or "").strip()
    mtproto_host = str(proxy_cfg.get("mtproto_host") or "").strip() or str(proxy_cfg.get("host") or "").strip()
    mtproto_port = int(proxy_cfg.get("mtproto_port") or proxy_cfg.get("port") or 0)
    mtproto_secret = str(proxy_cfg.get("mtproto_secret") or proxy_cfg.get("secret") or "").strip()
    proxy_enabled = bool(proxy_cfg.get("enabled"))
    if not proxy_enabled:
        logger.info("No proxy settings in config, using direct Telegram connection")
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )

    logger.info("Proxy explicitly enabled in config")

    proxy_type = str(proxy_cfg.get("type") or "").strip().lower()
    if proxy_type == "mtproto" or (not proxy_type and (mtproto_host and mtproto_port and mtproto_secret)):
        mt_host = mtproto_host
        mt_port = mtproto_port
        mt_secret = mtproto_secret
        if not (mt_host and mt_port and mt_secret):
            raise RuntimeError("MTProto proxy requires host/port/secret")
        logger.info("Using MTProto proxy for talkbot: {}:{}", mt_host, mt_port)
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
            connection=connection.ConnectionTcpMTProxyAbridged,
            proxy=(mt_host, mt_port, mt_secret),
        )

    proxy_url = str(proxy_cfg.get("url") or "").strip()
    if not proxy_url:
        return TelegramClient(
            StringSession(telethon_cfg.session_string),
            int(telethon_cfg.api_id),
            telethon_cfg.api_hash,
        )

    parsed = urlparse(proxy_url)
    if not parsed.scheme or not parsed.hostname:
        raise RuntimeError(f"Invalid proxy URL: {proxy_url!r}")
    if not parsed.port:
        raise RuntimeError(f"Proxy URL must include port: {proxy_url!r}")

    scheme = parsed.scheme.lower()
    if scheme in ("http", "https"):
        proxy = (scheme, parsed.hostname, parsed.port)
    elif scheme == "socks5":
        proxy = ("socks5", parsed.hostname, parsed.port)
    elif scheme == "socks4":
        proxy = ("socks4", parsed.hostname, parsed.port)
    else:
        raise RuntimeError(f"Unsupported proxy scheme: {scheme!r}")

    logger.info("Using {} proxy for talkbot: {}:{}", scheme, parsed.hostname, parsed.port)
    return TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
        proxy=proxy,
    )


def _get_client() -> TelegramClient:
    global CLIENT
    if CLIENT is None:
        CLIENT = _build_telethon_client()
    return CLIENT


def _split_long_text(text: str, limit: int = 3800) -> list[str]:
    chunks: list[str] = []
    text = text.strip()
    while len(text) > limit:
        split_at = text.rfind("\n\n", 0, limit)
        if split_at < 0:
            split_at = text.rfind("\n", 0, limit)
        if split_at < 0:
            split_at = text.rfind(" ", 0, limit)
        if split_at < 0:
            split_at = limit
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip()
    if text:
        chunks.append(text)
    return chunks


async def _reply_event(event, answer: str) -> int | None:
    if not answer:
        return None
    first_message_id: int | None = None
    for chunk in _split_long_text(answer, 3800):
        sent = await event.respond(chunk)
        if first_message_id is None:
            first_message_id = int(getattr(sent, "id", 0) or 0)
    return first_message_id or None


def _resolve_reply_entry_id(chat_id: int, reply_to_message_id: int | None) -> int | None:
    if not reply_to_message_id:
        return None
    return db_personal_messages.personal_message_get_id_by_telegram_message(chat_id, int(reply_to_message_id))


def _progress_on_import_message(message_date: datetime | None) -> None:
    global LAST_IMPORT_MESSAGE_DATE
    current_date = message_date.date().isoformat() if isinstance(message_date, datetime) else None
    if not current_date:
        return
    if current_date != LAST_IMPORT_MESSAGE_DATE:
        if LAST_IMPORT_MESSAGE_DATE is None:
            print(current_date, end="", flush=True)
        else:
            print(f"\n{current_date}", end="", flush=True)
        LAST_IMPORT_MESSAGE_DATE = current_date
        print(".", end="", flush=True)


def _run_reindex_for_chat(chat_id: int, batch_size: int) -> tuple[int, int]:
    total_processed = 0
    total_existing = 0
    rows = db_embeddings.personal_embeddings_missing_count(chat_id)
    total_existing += db_embeddings.personal_embeddings_count(chat_id)
    if rows == 0:
        return 0, total_existing

    while True:
        missing_rows = db_embeddings.personal_embeddings_missing(chat_id, batch_size=batch_size)
        if not missing_rows:
            break
        texts = [str(row["text"]) for row in missing_rows]
        message_ids = [int(row["message_id"]) for row in missing_rows]
        vectors = embeddings.embed_texts(texts)
        if not vectors:
            break
        db_embeddings.personal_embeddings_upsert_batch(
            chat_id,
            list(zip(message_ids, vectors)),
        )
        total_processed += len(message_ids)
    return total_processed, db_embeddings.personal_embeddings_count(chat_id)


async def _index_single_personal_message(chat_id: int, telegram_message_id: int, message_text: str | None) -> None:
    if not message_text:
        return
    text = message_text.strip()
    if not text:
        return
    vector = await embeddings.async_embed_text(text)
    db_embeddings.personal_embeddings_upsert_batch(chat_id, [(telegram_message_id, vector)])


def _reindex_all_personal_messages() -> dict[int, dict[str, int]]:
    batch_size = int(cfg.ai.embeddings.batch_size)
    if batch_size <= 0:
        batch_size = 100
    result: dict[int, dict[str, int]] = {}
    for chat_id in ALLOWED_TELEGRAM_IDS:
        deleted = pgconn.update("DELETE FROM message_embeddings WHERE chat_id = %s", (chat_id,))
        if deleted is None:
            deleted = 0
        logger.info("Reindex personal vectors: dropped old embeddings for chat_id={}, removed={}", chat_id, deleted)
        processed, after = _run_reindex_for_chat(chat_id, batch_size)
        result[chat_id] = {"processed": processed, "total": after}
        logger.info(
            "Reindex done for chat_id={}: processed={}, total_in_db={}",
            chat_id,
            processed,
            after,
        )
    return result


async def _handle_new_message(event) -> None:
    if not event.is_private:
        return
    if event.sender_id not in ALLOWED_TELEGRAM_IDS:
        return
    if not event.text and not event.media:
        return

    message = event.message
    if message is None:
        return

    query = (message.message or "").strip()
    is_voice_like = bool(
        getattr(message, "voice", None)
        or getattr(message, "video_note", None)
        or getattr(message, "audio", None)
    )
    media_type = talkbot.message_parse.detect_media_type(message)
    has_text = bool(query)
    logger.info(
        "Talkbot incoming message: sender_id={}, message_id={}, has_text={}, is_voice_like={}",
        int(event.sender_id),
        int(getattr(message, "id", 0)),
        has_text,
        is_voice_like,
    )
    if is_voice_like:
        media_text, media_chars = await talkbot.import_history.decode_message_text(
            message,
            audio_cfg,
            on_media_info=None,
            on_media_result=None,
        )
        if media_text:
            if media_chars > 0 and query:
                query = f"{query}\n[Транскрипция аудио]: {media_text}"
            elif media_chars > 0:
                query = media_text
            elif not query:
                query = media_text
            logger.info(
                "Talkbot voice/media decoded: chat_id={}, telegram_message_id={}, media_chars={}",
                int(getattr(message, "chat_id", 0) or 0),
                int(getattr(message, "id", 0) or 0),
                media_chars,
            )
        if not query:
            return

    logger.info(
        "Talkbot new user text prepared: chat_id={}, text_len={}",
        int(getattr(message, "chat_id", 0) or 0),
        len(query),
    )

    user_id = int(event.sender_id)
    chat_id = int(event.chat_id or user_id)
    logger.info("Received message from allowed user: chat_id={}", chat_id)

    history_rows = db_personal_messages.personal_messages_get_recent(chat_id, user_id, limit=HISTORY_LIMIT)
    prev_entry_id = db_personal_messages.personal_message_get_last_entry_id(chat_id, user_id)
    user_telegram_message_id = int(event.message.id)
    reply_to_message_id = getattr(event.message, "reply_to_msg_id", None)
    reply_to_id = _resolve_reply_entry_id(chat_id, reply_to_message_id)
    if not reply_to_id and not reply_to_message_id:
        reply_to_id = prev_entry_id

    if query:
        user_entry_id = db_personal_messages.personal_message_add(
            telegram_id=user_id,
            chat_id=chat_id,
            telegram_message_id=user_telegram_message_id,
            role="user",
            message_text=query,
            reply_to_message_id=reply_to_message_id,
            reply_to_id=reply_to_id,
            media_type=media_type,
        )
    else:
        user_entry_id = None
    await _index_single_personal_message(chat_id, user_telegram_message_id, query)
    logger.info(
        "Talkbot message stored: chat_id={}, telegram_message_id={}, db_id={}",
        chat_id,
        user_telegram_message_id,
        int(user_entry_id or 0),
    )

    answer = await talkbot.genanswer.generate_talkbot_answer(
        query,
        history_rows,
        telegram_id=user_id,
        chat_id=chat_id,
        model=TALKBOT_LLM_MODEL,
        prompt_template=PROMPT_TEMPLATE_NAME,
        query_from="partner",
    )
    logger.info("Generating answer with {} context rows", len(history_rows))
    logger.info(
        "Talkbot LLM response generated: chat_id={}, response_len={}",
        chat_id,
        len(answer or ""),
    )

    bot_message_id = await _reply_event(event, answer)
    if answer and bot_message_id:
        db_personal_messages.personal_message_add(
            telegram_id=user_id,
            chat_id=chat_id,
            telegram_message_id=bot_message_id,
            role="bot",
            message_text=answer,
            reply_to_id=user_entry_id,
            reply_to_message_id=user_telegram_message_id,
            media_type="text",
        )
        await _index_single_personal_message(chat_id, bot_message_id, answer)
        logger.info(
            "Talkbot answer sent: chat_id={}, bot_message_id={}",
            chat_id,
            bot_message_id,
        )


logger.info("Personal talkbot starting for telegram_ids={}", ALLOWED_TELEGRAM_IDS)
CLIENT: TelegramClient | None = None


if not ARGS.testask and not ARGS.import_history and not ARGS.summarize_history and not ARGS.reindex:
    client = _get_client()

    @client.on(events.NewMessage)
    async def _on_new_message(event):
        try:
            await _handle_new_message(event)
        except Exception:
            logger.exception("Error in talkbot message handler")
            if event.is_private and event.sender_id in ALLOWED_TELEGRAM_IDS:
                await event.respond("Не удалось обработать сообщение, попробую позже.")


async def main():
    if ARGS.print_prompt and not ARGS.testask:
        raise RuntimeError("--print-prompt is supported only when --testask is specified")
    if ARGS.testask:
        telegram_id = ALLOWED_TELEGRAM_IDS[0]
        chat_id = telegram_id
        history_rows = db_personal_messages.personal_messages_get_recent(
            telegram_id,
            telegram_id,
            limit=HISTORY_LIMIT,
        )
        if ARGS.print_prompt:
            prompt_messages = await talkbot.genanswer.build_prompt(
                ARGS.testask.strip(),
                history_rows,
                telegram_id,
                PROMPT_TEMPLATE_NAME,
                chat_id=chat_id,
                query_from="partner",
            )
            print(talkbot.genanswer.format_prompt_for_print(prompt_messages))
        answer = await talkbot.genanswer.generate_talkbot_answer(
            ARGS.testask.strip(),
            history_rows,
            telegram_id=telegram_id,
            chat_id=chat_id,
            model=TALKBOT_LLM_MODEL,
            prompt_template=PROMPT_TEMPLATE_NAME,
            query_from="partner",
        )
        logger.info("Talkbot testask generated answer for telegram_id={}", telegram_id)
        print(answer)
        return
    if ARGS.reindex:
        logger.info("Starting talkbot reindex mode")
        result = _reindex_all_personal_messages()
        logger.info("Talkbot reindex completed: {}", result)
        return
    if ARGS.import_history:
        logger.info("Starting Telegram session for talkbot import-history")
        client = _get_client()
        global LAST_IMPORT_MESSAGE_DATE
        LAST_IMPORT_MESSAGE_DATE = None
        try:
            await client.start()
            logger.info("Telegram session started for talkbot import-history")
        except Exception:
            logger.exception("Failed to start Telegram session for talkbot import-history")
            raise
        logger.info("Starting talkbot import-history mode")
        results = await talkbot.import_history.run_import_history(
            client,
            ALLOWED_TELEGRAM_IDS,
            audio_cfg,
            on_text_message=_progress_on_import_message,
            on_text_message_saved=_index_single_personal_message,
            on_media_info=lambda line: print(line, flush=True),
            on_media_result=lambda line: print(line, flush=True),
        )
        print()
        total = sum(results.values())
        logger.info(
            "Import history completed for {} users, total messages={}",
            len(results),
            total,
        )
        try:
            await client.disconnect()
            logger.info("Telegram session disconnected after import-history")
        except Exception:
            logger.exception("Failed to disconnect Telegram session after import-history")
        return
    if ARGS.summarize_history:
        logger.info("Starting talkbot summarize-history mode")
        await talkbot.summarize_history.run_summarize_history(
            ALLOWED_TELEGRAM_IDS,
            TALKBOT_LLM_MODEL,
            resummarize=ARGS.resummarize,
        )
        return
    logger.info("Starting Telegram session for talkbot runtime")
    client = _get_client()
    try:
        await client.start()
        logger.info("Telegram session started for talkbot runtime")
    except Exception:
        logger.exception("Failed to start Telegram session for talkbot runtime")
        raise
    logger.info("Personal talkbot online")
    try:
        await client.run_until_disconnected()
    finally:
        try:
            await client.disconnect()
            logger.info("Telegram session disconnected on runtime exit")
        except Exception:
            logger.exception("Failed to disconnect Telegram session on runtime exit")


asyncio.run(main())
