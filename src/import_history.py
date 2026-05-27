"""Импорт личной истории диалогов в personal_messages."""

from __future__ import annotations

import tempfile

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


async def decode_message_text(message, audio_cfg: dict[str, object]) -> str:
    if not audio_cfg.get("enabled", True):
        return _media_label(message)
    if not (
        getattr(message, "voice", None)
        or getattr(message, "video_note", None)
        or getattr(message, "audio", None)
    ):
        return ""

    ext = ".mp4" if getattr(message, "video_note", None) else ".ogg"
    downloaded_path: str | None = None
    try:
        downloaded_path = await _download_media_to_file(message, ext=ext)
        if not downloaded_path:
            return f"{_media_label(message)}"
        text = await audio_decode.async_transcribe_audio_file(
            audio_path=downloaded_path,
            model_name=str(audio_cfg.get("model") or "whisper-large-v3"),
            language=str(audio_cfg.get("language") or None),
            device=str(audio_cfg.get("device") or "auto"),
            compute_type=str(audio_cfg.get("compute_type") or "auto"),
            beam_size=int(audio_cfg.get("beam_size") or 5),
        )
        if not text:
            return f"{_media_label(message)} (распознавание не удалось)"
        return f"{_media_label(message)}: {text}"
    except Exception as exc:
        logger.warning("Failed to transcribe media message {}: {}", message.id, exc)
        return f"{_media_label(message)} (ошибка распознавания)"
    finally:
        if downloaded_path:
            try:
                import os

                os.remove(downloaded_path)
            except Exception:
                pass


async def message_text(message, audio_cfg: dict[str, object]) -> str:
    if message.message:
        return str(message.message).strip()

    decoded = await decode_message_text(message, audio_cfg)
    if decoded:
        return decoded

    if message.media:
        return _media_label(message)
    return ""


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
) -> int:
    entity = await client.get_entity(partner_telegram_id)
    total = 0
    async for message in client.iter_messages(entity, limit=None, reverse=True):
        telegram_message_id = int(message.id)
        chat_id = int(message.chat_id)
        role = "bot" if bool(getattr(message, "out", False)) else "user"
        text = (await message_text(message, audio_cfg)).strip()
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
) -> dict[int, int]:
    results: dict[int, int] = {}
    for telegram_id in telegram_ids:
        results[telegram_id] = await import_user_history(client, telegram_id, audio_cfg)
    return results
