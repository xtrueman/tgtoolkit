"""Сериализация, имена файлов и выборка сообщений."""

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from telethon import utils

import tg_utils


def serialize(value):
    if hasattr(value, 'to_dict'):
        return serialize(value.to_dict())
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {str(key): serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [serialize(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def atomic_write(path, text):
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            output.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path


def display_name(entity):
    name = ' '.join(part for part in (getattr(entity, 'first_name', None), getattr(entity, 'last_name', None)) if part)
    return getattr(entity, 'title', None) or name or getattr(entity, 'username', None) or str(getattr(entity, 'id', 'unknown'))


def user_data(user):
    return dict(user_id=user.id, telegram_id=user.id, username=getattr(user, 'username', None), name=display_name(user))


def message_data(message):
    return dict(message_id=message.id, chat_id=message.chat_id, sender_id=message.sender_id,
                date=serialize(message.date), text=message.message or '', media_type=tg_utils.detect_media_type(message),
                reply_to_message_id=getattr(message, 'reply_to_msg_id', None), grouped_id=message.grouped_id)


def parse_date(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError('Дата должна содержать часовой пояс')
    return result


async def iter_history(client, entity, args, reverse=False):
    options = dict(limit=None, reverse=reverse, min_id=getattr(args, 'after_id', 0), max_id=getattr(args, 'before_id', 0))
    if getattr(args, 'topic', None):
        options['reply_to'] = args.topic
    count = 0
    since, until = getattr(args, 'since', None), getattr(args, 'until', None)
    async for message in client.iter_messages(entity, **options):
        if not message.id or not message.date:
            continue
        date = message.date
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        if since and date < since:
            if not reverse:
                break
            continue
        if until and date >= until:
            if reverse:
                break
            continue
        yield message
        count += 1
        if getattr(args, 'limit', None) and count >= args.limit:
            break


def chat_id(entity):
    return utils.get_peer_id(entity)


def read_records(path):
    value = json.loads(Path(path).expanduser().read_text())
    if isinstance(value, dict):
        for key in ('contacts', 'participants', 'users', 'items'):
            if key in value:
                value = value[key]
                break
    if not isinstance(value, list):
        raise ValueError('Ожидается JSON-массив пользователей или объект contacts/participants/users/items')
    return value


def record_id(record):
    if not isinstance(record, (int, dict)):
        raise ValueError('Запись должна быть числовым ID или JSON-объектом')
    value = record if isinstance(record, int) else next(
        (record[key] for key in ('user_id', 'telegram_id', 'id') if record.get(key) is not None), None)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError('Нужен положительный числовой ID пользователя')
    return value
