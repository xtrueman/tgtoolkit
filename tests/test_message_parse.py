"""Тесты для единообразного разбора Telegram-сообщений."""

from talkbot.message_parse import detect_media_type, media_group_payload


class _Dummy:
    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


def _named_obj(class_name: str, **attrs):
    return type(class_name, (), attrs)()


def test_detect_media_type_single_messages():
    assert detect_media_type(_Dummy(photo=True)) == "photo"
    assert detect_media_type(_Dummy(voice=True)) == "voice"
    assert detect_media_type(_Dummy(video=True)) == "video"
    assert detect_media_type(_Dummy(audio=True)) == "audio"
    assert detect_media_type(_Dummy(video_note=True)) == "video_note"
    assert detect_media_type(_Dummy(sticker=True)) == "sticker"
    assert detect_media_type(_Dummy(document="x")) == "document"


def test_detect_media_type_document_attributes():
    file_doc = _named_obj(
        "File",
        attributes=[
            _named_obj("DocumentAttributeAudio", voice=False),
        ],
        mime_type="audio/ogg",
    )
    assert detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=file_doc))) == "audio"

    file_doc_round = _named_obj(
        "File",
        attributes=[
            _named_obj("DocumentAttributeVideo", round_message=True),
        ],
        mime_type="video/mp4",
    )
    assert (
        detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=file_doc_round)))
        == "video_note"
    )

    file_doc_voice = _named_obj(
        "File",
        attributes=[
            _named_obj("DocumentAttributeAudio", voice=True),
        ],
        mime_type="audio/ogg",
    )
    assert (
        detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=file_doc_voice)))
        == "voice"
    )


def test_detect_media_type_by_media_mime():
    file_obj = _named_obj(
        "File",
        mime_type="audio/ogg",
        attributes=[],
    )
    assert detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=file_obj))) == "audio"

    image_file = _named_obj(
        "File",
        mime_type="image/png",
        attributes=[],
    )
    assert detect_media_type(_Dummy(media=_named_obj("MessageMediaDocument", file=image_file))) == "photo"


def test_media_group_payload_sorted_and_ordered():
    messages = [
        _Dummy(id=13, media=_named_obj("MessageMediaDocument", file=_named_obj("File", attributes=[], mime_type="video/mp4"))),
        _Dummy(id=7, voice=True),
        _Dummy(message_id=99, document="x"),
        _Dummy(id=2, message=""),
        _Dummy(id=0, audio=True),
    ]
    payload = media_group_payload(messages)["media_group"]

    assert payload == [
        {"message_id": 2, "media_type": None},
        {"message_id": 7, "media_type": "voice"},
        {"message_id": 13, "media_type": "video"},
        {"message_id": 99, "media_type": "document"},
    ]
