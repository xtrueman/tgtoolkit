"""Импорт личной истории диалогов в personal_messages."""

from __future__ import annotations

import tempfile
from typing import Callable

from loguru import logger

import audio_decode
import db_personal_messages


def _media_label(message) -> str:
    if getattr(message, "voice", None):
        return "Аудиосообщение"
    if getattr(message, "video_note", None):
        return "Видеосообщение (кружок)"
    if getattr(message, "audio", None):
        return "Аудиофайл"
    return "Медиа"


def _media_payload(message) -> tuple[str, int | None, int | None]:
    if getattr(message, "voice", None):
        media = getattr(message, "voice")
        media_type = "voice"
    elif getattr(message, "video_note", None):
        media = getattr(message, "video_note")
        media_type = "video_note"
    elif getattr(message, "audio", None):
        media = getattr(message, "audio")
        media_type = "audio"
    else:
        return _media_label(message), None, None

    duration = getattr(media, "duration", None)
    size = getattr(media, "size", None)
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
        return _media_label(message), 0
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
            return f"{_media_label(message)}", 0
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
            return f"{_media_label(message)} (распознавание не удалось)", 0
        if on_media_result is not None:
            on_media_result(
                "decode-result id={msg_id} chars={chars}".format(
                    msg_id=getattr(message, "id", "?"),
                    chars=len(text),
                )
            )
        return f"{_media_label(message)}: {text}", len(text)
    except Exception as exc:
        logger.warning("Failed to transcribe media message {}: {}", message.id, exc)
        if on_media_result is not None:
            on_media_result(
                "decode-result id={msg_id} chars=0".format(
                    msg_id=getattr(message, "id", "?"),
                )
            )
        return f"{_media_label(message)} (ошибка распознавания)", 0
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
        return _media_label(message), 0
    return "", 0


def _telegram_id_for_message(message, partner_telegram_id: int) -> int:
    if getattr(message, "out", False):
        return int(partner_telegram_id)
    sender_id = getattr(message, "sender_id", partner_telegram_id)
    if isinstance(sender_id, int):
        return int(sender_id)
    return int(partner_telegram_id)


async def import_user_history(
    client,
    partner_telegram_id: int,
    audio_cfg: dict[str, object],
    on_text_message: Callable[[], None] | None = None,
    on_media_info: Callable[[str], None] | None = None,
    on_media_result: Callable[[str], None] | None = None,
) -> int:
    entity = await client.get_entity(partner_telegram_id)
    total = 0
    async for message in client.iter_messages(entity, limit=None, reverse=True):
        telegram_message_id = int(message.id)
        chat_id = int(message.chat_id)
        role = "bot" if bool(getattr(message, "out", False)) else "user"
        if message.message and not message.media:
            if on_text_message is not None:
                on_text_message()
        text, decoded_chars = await message_text(
            message,
            audio_cfg,
            on_media_info=on_media_info,
            on_media_result=on_media_result,
        )
        if not text and not message.media:
            continue

        telegram_id_for_row = _telegram_id_for_message(message, partner_telegram_id)
        reply_to_message_id = getattr(message, "reply_to_msg_id", None)
        reply_to_id = _resolve_reply_entry_id(chat_id, reply_to_message_id)

        inserted_id = db_personal_messages.personal_message_add(
            telegram_id=telegram_id_for_row,
            chat_id=chat_id,
            telegram_message_id=telegram_message_id,
            role=role,
            message_text=text or _media_label(message),
            reply_to_message_id=reply_to_message_id,
            reply_to_id=reply_to_id,
        )
        if inserted_id:
            total += 1
    logger.info("Imported messages for telegram_id={}", partner_telegram_id)
    return total


async def run_import_history(
    client,
    telegram_ids: list[int],
    audio_cfg: dict[str, object],
    on_text_message: Callable[[], None] | None = None,
    on_media_info: Callable[[str], None] | None = None,
    on_media_result: Callable[[str], None] | None = None,
) -> dict[int, int]:
    results: dict[int, int] = {}
    for telegram_id in telegram_ids:
        results[telegram_id] = await import_user_history(
            client,
            telegram_id,
            audio_cfg,
            on_text_message=on_text_message,
            on_media_info=on_media_info,
            on_media_result=on_media_result,
        )
    return results
