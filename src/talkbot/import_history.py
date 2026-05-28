"""Импорт личной истории диалогов в personal_messages."""

from __future__ import annotations

import tempfile
from datetime import datetime
from typing import Awaitable, Callable

from loguru import logger

import audio_decode
import db_personal_messages
import pgconn
import talkbot.message_parse


def _media_payload(message) -> tuple[str, int | None, int | None]:
    media_type = talkbot.message_parse.detect_media_type(message)
    if media_type in ("voice", "video_note", "audio"):
        media = (
            getattr(message, "voice", None)
            or getattr(message, "video_note", None)
            or getattr(message, "audio", None)
        )
        file_obj = getattr(message, "file", None)
        if media is None and file_obj is not None:
            media = file_obj
    else:
        return talkbot.message_parse.detect_media_label(message), None, None

    duration = getattr(media, "duration", None)
    if duration is None and media is not None:
        file_obj = getattr(message, "file", None)
        for attribute in getattr(file_obj, "attributes", []):
            attribute_duration = getattr(attribute, "duration", None)
            if attribute_duration is not None:
                duration = attribute_duration
                break
    size = getattr(media, "size", None)
    if size is None:
        size = getattr(media, "document", None)
        size = getattr(size, "size", None) if size is not None else None
    return media_type, (
        int(duration) if isinstance(duration, int | float) else None
    ), (
        int(size) if isinstance(size, int) else None
    )


def _resolve_reply_entry_id(chat_id: int, reply_to_message_id: int | None) -> int | None:
    if not reply_to_message_id:
        return None
    return db_personal_messages.personal_message_get_id_by_telegram_message(chat_id, int(reply_to_message_id))


async def _download_media_to_file(message, ext: str) -> str | None:
    path = tempfile.mktemp(suffix=ext)
    downloaded = await message.download_media(file=path)
    if not downloaded:
        return None
    return str(downloaded)


def _emit_media_info(
    message,
    audio_cfg: dict[str, object],
    on_media_info: Callable[[str], None] | None = None,
) -> None:
    media_type, duration, size = _media_payload(message)
    if on_media_info is None:
        return
    on_media_info(
        "decode-start id={msg_id} type={media_type} duration={duration}s size={size}B".format(
            msg_id=getattr(message, "id", "?"),
            media_type=media_type,
            duration=duration if duration is not None else "?",
            size=size if size is not None else "?",
        )
    )


async def decode_message_text(
    message,
    audio_cfg: dict[str, object],
    on_media_info: Callable[[str], None] | None = None,
    on_media_result: Callable[[str], None] | None = None,
) -> tuple[str, int]:
    if not audio_cfg.get("enabled", True):
        return talkbot.message_parse.detect_media_label(message), 0
    if not (
        getattr(message, "voice", None)
        or getattr(message, "video_note", None)
        or getattr(message, "audio", None)
    ):
        return "", 0

    _emit_media_info(message, audio_cfg, on_media_info)

    ext = ".mp4" if getattr(message, "video_note", None) else ".ogg"
    downloaded_path: str | None = None
    try:
        downloaded_path = await _download_media_to_file(message, ext=ext)
        if not downloaded_path:
            if on_media_result is not None:
                on_media_result(
                    "decode-result id={msg_id} chars=0".format(
                        msg_id=getattr(message, "id", "?"),
                    )
                )
            return f"{talkbot.message_parse.detect_media_label(message)}", 0
        text = await audio_decode.async_transcribe_audio_file(
            audio_path=downloaded_path,
            model_name=str(audio_cfg.get("model") or "large-v3"),
            language=str(audio_cfg.get("language") or None),
            device=str(audio_cfg.get("device") or "auto"),
            compute_type=str(audio_cfg.get("compute_type") or "auto"),
            beam_size=int(audio_cfg.get("beam_size") or 5),
        )
        if not text:
            if on_media_result is not None:
                on_media_result(
                    "decode-result id={msg_id} chars=0".format(
                        msg_id=getattr(message, "id", "?"),
                    )
                )
            return f"{talkbot.message_parse.detect_media_label(message)} (распознавание не удалось)", 0
        if on_media_result is not None:
            on_media_result(
                "decode-result id={msg_id} chars={chars}".format(
                    msg_id=getattr(message, "id", "?"),
                    chars=len(text),
                )
            )
        return f"{talkbot.message_parse.detect_media_label(message)}: {text}", len(text)
    except Exception as exc:
        logger.warning("Failed to transcribe media message {}: {}", message.id, exc)
        if on_media_result is not None:
            on_media_result(
                "decode-result id={msg_id} chars=0".format(
                    msg_id=getattr(message, "id", "?"),
                )
            )
        return f"{talkbot.message_parse.detect_media_label(message)} (ошибка распознавания)", 0
    finally:
        if downloaded_path:
            try:
                import os

                os.remove(downloaded_path)
            except Exception:
                pass


async def message_text(
    message,
    audio_cfg: dict[str, object],
    on_media_info: Callable[[str], None] | None = None,
    on_media_result: Callable[[str], None] | None = None,
) -> tuple[str, int]:
    if message.message:
        return str(message.message).strip(), 0

    decoded, decoded_chars = await decode_message_text(
        message,
        audio_cfg,
        on_media_info=on_media_info,
        on_media_result=on_media_result,
    )
    if decoded:
        return decoded, decoded_chars

    if message.media:
        return talkbot.message_parse.detect_media_label(message), 0
    return "", 0


def _telegram_id_for_message(message, partner_telegram_id: int) -> int:
    if getattr(message, "out", False):
        return int(partner_telegram_id)
    sender_id = getattr(message, "sender_id", partner_telegram_id)
    if isinstance(sender_id, int):
        return int(sender_id)
    return int(partner_telegram_id)


def _media_group_payload(messages: list[object]) -> dict[str, object]:
    return talkbot.message_parse.media_group_payload(messages)


async def _extract_group_text(
    messages: list[object],
    audio_cfg: dict[str, object],
    on_media_info: Callable[[str], None] | None = None,
    on_media_result: Callable[[str], None] | None = None,
) -> tuple[str, int]:
    messages_sorted = sorted(messages, key=lambda item: int(getattr(item, "id", 0)))
    for message in messages_sorted:
        message_text_value = getattr(message, "message", None)
        if message_text_value:
            return str(message_text_value).strip(), 0
    first = messages_sorted[0]
    return await message_text(
        first,
        audio_cfg,
        on_media_info=on_media_info,
        on_media_result=on_media_result,
    )


async def import_user_history(
    client,
    partner_telegram_id: int,
    audio_cfg: dict[str, object],
    on_text_message: Callable[[datetime | None], None] | None = None,
    on_text_message_saved: Callable[[int, int, str], Awaitable[None]] | None = None,
    on_media_info: Callable[[str], None] | None = None,
    on_media_result: Callable[[str], None] | None = None,
) -> int:
    entity = await client.get_entity(partner_telegram_id)
    total = 0
    pending_group: list[object] = []
    pending_group_id: int | None = None

    async def _import_single_message(message) -> int:
        telegram_message_id = int(message.id)
        chat_id = int(message.chat_id)
        message_date = getattr(message, "date", None)
        if message.message or message.media:
            if on_text_message is not None:
                on_text_message(message_date)

        text, _decoded_chars = await message_text(
            message,
            audio_cfg,
            on_media_info=on_media_info,
            on_media_result=on_media_result,
        )
        if not text and not message.media:
            return 0

        telegram_id_for_row = _telegram_id_for_message(message, partner_telegram_id)
        reply_to_message_id = getattr(message, "reply_to_msg_id", None)
        reply_to_id = _resolve_reply_entry_id(chat_id, reply_to_message_id)
        role = "bot" if bool(getattr(message, "out", False)) else "user"

        inserted_id = db_personal_messages.personal_message_add(
            telegram_id=telegram_id_for_row,
            chat_id=chat_id,
            telegram_message_id=telegram_message_id,
            role=role,
            message_text=text or talkbot.message_parse.detect_media_label(message),
            reply_to_message_id=reply_to_message_id,
            reply_to_id=reply_to_id,
            has_media_group=False,
            media_group_id=None,
            media_type=talkbot.message_parse.detect_media_type(message),
            extra_data=None,
        )
        if inserted_id and on_text_message_saved is not None and text:
            await on_text_message_saved(chat_id, telegram_message_id, text)
        return 1 if inserted_id else 0

    async def _flush_group() -> int:
        if not pending_group:
            return 0

        messages_sorted = sorted(pending_group, key=lambda item: int(getattr(item, "id", 0)))
        first = messages_sorted[0]
        text, _decoded_chars = await _extract_group_text(
            messages_sorted,
            audio_cfg,
            on_media_info=on_media_info,
            on_media_result=on_media_result,
        )
        if not text:
            text = talkbot.message_parse.detect_media_label(first)

        telegram_message_id = int(first.id)
        chat_id = int(first.chat_id)
        telegram_id_for_row = _telegram_id_for_message(first, partner_telegram_id)
        reply_to_message_id = getattr(first, "reply_to_msg_id", None)
        reply_to_id = _resolve_reply_entry_id(chat_id, reply_to_message_id)

        inserted_id = db_personal_messages.personal_message_add(
            telegram_id=telegram_id_for_row,
            chat_id=chat_id,
            telegram_message_id=telegram_message_id,
            role="bot" if bool(getattr(first, "out", False)) else "user",
            message_text=text,
            reply_to_message_id=reply_to_message_id,
            reply_to_id=reply_to_id,
            has_media_group=True,
            media_group_id=str(first.grouped_id) if getattr(first, "grouped_id", None) else None,
            media_type=talkbot.message_parse.detect_media_type(first),
            extra_data=_media_group_payload(messages_sorted),
        )

        pending_group.clear()
        if inserted_id and text:
            await on_text_message_saved(chat_id, telegram_message_id, text)
        return 1 if inserted_id else 0

    async for message in client.iter_messages(entity, limit=None, reverse=True):
        if message.message or message.media:
            message_date = getattr(message, "date", None)
            if on_text_message is not None:
                on_text_message(message_date)

        if getattr(message, "grouped_id", None):
            if pending_group_id == int(message.grouped_id):
                pending_group.append(message)
            else:
                total += await _flush_group()
                pending_group = [message]
                pending_group_id = int(message.grouped_id)
            continue

        total += await _flush_group()
        pending_group_id = None
        total += await _import_single_message(message)

    total += await _flush_group()

    logger.info("Imported messages for telegram_id={}", partner_telegram_id)
    return total


async def run_import_history(
    client,
    telegram_ids: list[int],
    audio_cfg: dict[str, object],
    on_text_message: Callable[[datetime | None], None] | None = None,
    on_text_message_saved: Callable[[int, int, str], Awaitable[None]] | None = None,
    on_media_info: Callable[[str], None] | None = None,
    on_media_result: Callable[[str], None] | None = None,
) -> dict[int, int]:
    for telegram_id in telegram_ids:
        deleted = pgconn.update("DELETE FROM message_embeddings WHERE chat_id = %s", (telegram_id,))
        logger.info("Cleared {} old embeddings for personal chat_id={}", deleted, telegram_id)
    deleted_rows = db_personal_messages.personal_messages_delete_by_telegram_ids(telegram_ids)
    logger.info("Cleared {} personal_messages rows before import", deleted_rows)
    results: dict[int, int] = {}
    for telegram_id in telegram_ids:
        results[telegram_id] = await import_user_history(
            client,
            telegram_id,
            audio_cfg,
            on_text_message=on_text_message,
            on_text_message_saved=on_text_message_saved,
            on_media_info=on_media_info,
            on_media_result=on_media_result,
        )
    return results
