"""Скачивание оригинальных вложений и альбомов."""

import asyncio
import json
import mimetypes
import os
import re
from pathlib import Path

from loguru import logger

import config
import tg_data
import tg_utils

FILE_TYPES = {'photo', 'video', 'document', 'voice', 'audio', 'video_note', 'sticker', 'gif'}


async def album_messages(client, entity, message):
    if not message.grouped_id:
        return [message]
    result = {message.id: message}
    for reverse in (False, True):
        options = dict(limit=10, reverse=reverse)
        options['min_id' if reverse else 'offset_id'] = message.id
        async for item in client.iter_messages(entity, **options):
            if item.grouped_id != message.grouped_id:
                break
            result[item.id] = item
    return sorted(result.values(), key=lambda item: item.id)


def file_name(message):
    file = getattr(message, 'file', None)
    name = getattr(file, 'name', None)
    if not name:
        suffix = getattr(file, 'ext', None) or mimetypes.guess_extension(getattr(file, 'mime_type', '') or '') or '.bin'
        name = f'{tg_utils.detect_media_type(message)}{suffix}'
    name = re.sub(r'[^\w.() -]', '_', str(name).replace('\\', '/').rsplit('/', 1)[-1]).strip(' .') or 'file.bin'
    return f'{message.chat_id}_{message.id}_{name[:140]}'


async def download(client, messages, output, overwrite=False, dry_run=False):
    directory = Path(output).expanduser().resolve()
    manifest_path = directory / 'manifest.json'
    saved = {}
    if manifest_path.exists():
        records = json.loads(manifest_path.read_text())
        saved = {f"{record['chat_id']}:{record['message_id']}": record for record in records}
    items, failures = [], 0
    async for message in messages:
        kind = tg_utils.detect_media_type(message)
        if kind not in FILE_TYPES:
            continue
        target = directory / file_name(message)
        key = f'{message.chat_id}:{message.id}'
        media = getattr(message, 'document', None) or getattr(message, 'photo', None)
        data = dict(chat_id=message.chat_id, message_id=message.id, grouped_id=message.grouped_id,
                    media_id=getattr(media, 'id', None), edited_at=tg_data.serialize(message.edit_date),
                    media_type=kind, file=target.name, size_bytes=getattr(getattr(message, 'file', None), 'size', None))
        if dry_run:
            items.append(dict(data, status='planned'))
            continue
        directory.mkdir(parents=True, exist_ok=True)
        previous = saved.get(key)
        if not overwrite and target.is_file() and previous and previous.get('status') in ('saved', 'skipped'):
            unchanged = all(previous.get(key) == data.get(key) for key in ('media_id', 'edited_at', 'size_bytes'))
            if unchanged and target.stat().st_size == previous.get('saved_size'):
                data.update(status='skipped', saved_size=target.stat().st_size)
                items.append(data)
                continue
        partial = target.with_name(target.name + '.part')
        try:
            retries = int(config.cfg.get('toolkit', {}).get('download_retries', 2))
            for attempt in range(retries + 1):
                try:
                    def progress(current, total):
                        if total and current == total:
                            logger.info('Downloaded message {}: {} bytes', message.id, current)
                    path = await client.download_media(message, file=str(partial), progress_callback=progress)
                    if path is None:
                        raise ValueError('Telegram не вернул файл вложения')
                    downloaded = Path(path)
                    expected_size = data['size_bytes']
                    if expected_size is not None and downloaded.stat().st_size != expected_size:
                        raise OSError('Неполный файл вложения')
                    os.replace(downloaded, target)
                    break
                except (OSError, ConnectionError, asyncio.TimeoutError):
                    partial.unlink(missing_ok=True)
                    if attempt >= retries:
                        raise
                    await asyncio.sleep(min(attempt + 1, 3))
            data.update(status='saved', saved_size=target.stat().st_size)
        except (OSError, ValueError) as exc:
            failures += 1
            data.update(status='failed', error=str(exc))
        finally:
            partial.unlink(missing_ok=True)
        saved[key] = data
        tg_data.atomic_write(manifest_path, json.dumps(list(saved.values()), ensure_ascii=False, indent=2) + '\n')
        items.append(data)
    return dict(items=items, failed=failures, output=str(directory), dry_run=dry_run)


async def selected_history(client, entity, args):
    kinds = set(args.type.replace('-', '_').split(','))
    async for message in tg_data.iter_history(client, entity, args):
        if type(getattr(message, 'media', None)).__name__ == 'MessageMediaWebPage':
            continue
        if 'all' in kinds or tg_utils.detect_media_type(message) in kinds:
            yield message


async def from_list(messages):
    for message in messages:
        yield message
