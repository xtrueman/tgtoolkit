"""Тесты для единообразного разбора Telegram-сообщений."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from telethon.tl.types import User

import tg_export
import tg_utils


class _Dummy:
    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


def _named_obj(class_name: str, **attrs):
    return type(class_name, (), attrs)()


def test_detect_media_type_single_messages():
    assert tg_utils.detect_media_type(_Dummy(photo=True)) == "photo"
    assert tg_utils.detect_media_type(_Dummy(voice=True)) == "voice"
    assert tg_utils.detect_media_type(_Dummy(video=True)) == "video"
    assert tg_utils.detect_media_type(_Dummy(audio=True)) == "audio"
    assert tg_utils.detect_media_type(_Dummy(video_note=True)) == "video_note"
    assert tg_utils.detect_media_type(_Dummy(sticker=True)) == "sticker"
    assert tg_utils.detect_media_type(_Dummy(document="x")) == "document"


def test_detect_media_type_document_attributes():
    file_doc = _named_obj(
        "File",
        attributes=[
            _named_obj("DocumentAttributeAudio", voice=False),
        ],
        mime_type="audio/ogg",
    )
    assert tg_utils.detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=file_doc))) == "audio"

    file_doc_round = _named_obj(
        "File",
        attributes=[
            _named_obj("DocumentAttributeVideo", round_message=True),
        ],
        mime_type="video/mp4",
    )
    round_message = _Dummy(media=_named_obj("MessageMediaDocument", file=file_doc_round))
    assert tg_utils.detect_media_type(round_message) == "video_note"

    file_doc_voice = _named_obj(
        "File",
        attributes=[
            _named_obj("DocumentAttributeAudio", voice=True),
        ],
        mime_type="audio/ogg",
    )
    voice_message = _Dummy(media=_named_obj("MessageMediaDocument", file=file_doc_voice))
    assert tg_utils.detect_media_type(voice_message) == "voice"


def test_detect_media_type_by_media_mime():
    file_obj = _named_obj(
        "File",
        mime_type="audio/ogg",
        attributes=[],
    )
    assert tg_utils.detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=file_obj))) == "audio"

    image_file = _named_obj(
        "File",
        mime_type="image/png",
        attributes=[],
    )
    assert tg_utils.detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=image_file))) == "photo"


def test_media_group_payload_sorted_and_ordered():
    messages = [
        _Dummy(id=13, media=_named_obj("MessageMediaDocument", file=_named_obj("File", attributes=[], mime_type="video/mp4"))),
        _Dummy(id=7, voice=True),
        _Dummy(message_id=99, document="x"),
        _Dummy(id=2, message=""),
        _Dummy(id=0, audio=True),
    ]
    payload = tg_utils.media_group_payload(messages)["media_group"]

    assert payload == [
        {"message_id": 2, "media_type": None},
        {"message_id": 7, "media_type": "voice"},
        {"message_id": 13, "media_type": "video"},
        {"message_id": 99, "media_type": "document"},
    ]


def test_export_preserves_reply_context_without_database(monkeypatch, tmp_path):
    sender = User(id=42, first_name="Автор", username="author")
    original = "Привет 🌍\nВторая строка с кавычками: \"текст\""
    messages = []
    for message_id, text, reply_id in ((1, original, None), (2, "Ответ", 1), (3, "Ещё ответ", 1)):
        messages.append(SimpleNamespace(
            id=message_id, message=text, entities=[], media=None, action=None,
            date=datetime(2026, 10, 13, 10, message_id, tzinfo=timezone.utc),
            sender=sender, sender_id=42, reply_to=SimpleNamespace(reply_to_msg_id=reply_id),
            grouped_id=None, edit_date=None, pinned=False, forward=None, reactions=None,
        ))

    async def iter_messages(*args, **kwargs):
        assert kwargs == {"limit": None, "reverse": True, "min_id": 0, "max_id": 0}
        for message in messages:
            yield message

    client = SimpleNamespace(get_entity=AsyncMock(return_value=sender), iter_messages=iter_messages)
    output_path = tmp_path / "dialog.md"
    args = SimpleNamespace(output=str(output_path), since=None, until=None, limit=None, topic=None, after_id=0, before_id=0)
    asyncio.run(tg_export.export(client, telethon_peer(), args))

    output = output_path.read_text()
    assert output.count("Контекст ответа на message_id=1") == 2
    assert 'Привет 🌍 Вторая строка с кавычками: "текст"' in output
    assert "Всего сообщений:** 3" in output
    assert list(tmp_path.iterdir()) == [output_path]

    with (tmp_path / "replies.jsonl").open("w+", encoding="utf-8") as stream:
        cache = (stream, {})
        tg_export._reply_cache_add(cache, 1, "Автор 🌍", original)
        tg_export._reply_cache_add(cache, 2, "Другой автор", "Ответ")
        assert tg_export._reply_cache_get(cache, 1) == ("Автор 🌍", original)
        tg_export._reply_cache_add(cache, 3, "Третий автор", "Третий текст")
        assert tg_export._reply_cache_get(cache, 2) == ("Другой автор", "Ответ")
        assert tg_export._reply_cache_get(cache, 3) == ("Третий автор", "Третий текст")
        assert tg_export._reply_cache_get(cache, 99) is None


def telethon_peer():
    from telethon.tl.types import InputPeerUser
    return InputPeerUser(42, 1)
