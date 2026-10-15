"""Утилиты разбора Telegram-сообщений и медиагрупп."""

from __future__ import annotations

from typing import Any


def _media_kind(obj: object) -> str | None:
    return getattr(obj, "__class__", type(obj)).__name__ if obj is not None else None


def detect_media_type(message: Any) -> str | None:
    if getattr(message, "photo", None) or _media_kind(getattr(message, "media", None)) == "MessageMediaPhoto":
        return "photo"

    for attribute, kind in (("voice", "voice"), ("video_note", "video_note"), ("sticker", "sticker"),
                            ("gif", "gif"), ("audio", "audio"), ("video", "video")):
        if getattr(message, attribute, None):
            return kind

    media = getattr(message, "media", None)
    file_obj = getattr(message, "file", None)
    if file_obj is None and media is not None:
        file_obj = getattr(media, "file", None)
    if _media_kind(media) == "MessageMediaDocument" and file_obj:
        document = getattr(media, "document", None)
        attributes = getattr(document, "attributes", None) or getattr(file_obj, "attributes", []) or []
        for attribute in attributes:
            attr_name = _media_kind(attribute)
            if attr_name == "DocumentAttributeVoice":
                return "voice"
            if attr_name == "DocumentAttributeAudio":
                return "voice" if bool(getattr(attribute, "voice", False)) else "audio"
            if attr_name == "DocumentAttributeVideo":
                return "video_note" if bool(getattr(attribute, "round_message", False)) else "video"

        mime = getattr(file_obj, "mime_type", None) or ""
        part = (mime.split("/", 1)[0] or "").lower()
        if part in ("image", "video", "audio"):
            return "photo" if part == "image" else part
        return "document"

    if getattr(message, "video", None):
        return "video"
    if getattr(message, "document", None):
        return "document"
    if getattr(message, "audio", None):
        return "audio"
    if getattr(message, "voice", None):
        return "voice"
    if getattr(message, "video_note", None):
        return "video_note"
    if getattr(message, "sticker", None):
        return "sticker"
    if getattr(message, "poll", None):
        return "poll"
    if getattr(message, "story", None):
        return "story"
    if getattr(message, "giveaway", None):
        return "giveaway"
    if getattr(message, "giveaway_winners", None):
        return "giveaway_winners"
    if getattr(message, "giveaway_completed", None):
        return "giveaway_completed"
    return None


def media_group_payload(messages: list[object]) -> dict[str, list[dict[str, int | str | None]]]:
    def _message_id(item: object) -> int:
        mid = getattr(item, "id", None)
        if mid is None:
            mid = getattr(item, "message_id", None)
        return int(mid or 0)

    return {
        "media_group": [
            {
                "message_id": _message_id(item),
                "media_type": detect_media_type(item),
            }
            for item in sorted(messages, key=_message_id)
            if _message_id(item) > 0
        ]
    }


def media_group_first_text(messages: list[object], fallback: str | None) -> str | None:
    def _message_id(item: object) -> int:
        mid = getattr(item, "id", None)
        if mid is None:
            mid = getattr(item, "message_id", None)
        return int(mid or 0)

    for message in sorted(messages, key=_message_id):
        text = getattr(message, "message", None)
        if text:
            return str(text).strip()
        caption = getattr(message, "caption", None)
        if caption:
            return str(caption).strip()
    return fallback


def detect_media_label(message: Any) -> str:
    media_type = detect_media_type(message)
    if media_type == "voice":
        return "Аудиосообщение"
    if media_type == "video_note":
        return "Видеосообщение (кружок)"
    if media_type == "audio":
        return "Аудиофайл"
    if media_type is None:
        return "Медиа"
    return f"Медиа ({media_type})"
