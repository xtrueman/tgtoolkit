"""Отправка текста, файлов и formatting entities."""

import asyncio
import json
import mimetypes
from pathlib import Path

from telethon import errors, types

import tg_client
import tg_data


def utf16_length(text):
    return len(text.encode('utf-16-le')) // 2


def read_entities(path, text):
    values = json.loads(Path(path).expanduser().read_text())
    if not isinstance(values, list):
        raise ValueError('entities-file должен содержать JSON-массив')
    boundaries, offset = {0}, 0
    for character in text:
        offset += utf16_length(character)
        boundaries.add(offset)
    result = []
    for value in values:
        if not isinstance(value, dict):
            raise ValueError('Formatting entity должна быть JSON-объектом')
        fields = value.copy()
        name = fields.pop('_', '')
        entity_type = getattr(types, name, None) if name.startswith('MessageEntity') else None
        if entity_type is None:
            raise ValueError('Неизвестный тип formatting entity')
        begin, length = fields.get('offset'), fields.get('length')
        if not isinstance(begin, int) or not isinstance(length, int) or length <= 0:
            raise ValueError('Entity offset/length должны быть целыми, length > 0')
        if begin not in boundaries or begin + length not in boundaries:
            raise ValueError('Entity выходит за границы текста или разрезает UTF-16 символ')
        result.append(entity_type(**fields))
    return result


def prepare(args):
    args.content = Path(args.text_file).expanduser().read_text() if args.text_file else args.text or args.legacy_text or ''
    args.content = args.caption if args.caption is not None else args.content
    args.file_paths = [str(Path(path).expanduser().resolve()) for path in args.files or []]
    for path in args.file_paths:
        if not Path(path).is_file():
            raise ValueError(f'Файл не найден: {path}')
    if not args.file_paths and not args.content.strip():
        raise ValueError('Нужны непустой текст или --files')
    if utf16_length(args.content) > (1024 if args.file_paths else 4096):
        raise ValueError('Текст превышает лимит Telegram: 1024 для подписи, 4096 для сообщения')
    args.entities = read_entities(args.entities_file, args.content) if args.entities_file else None
    if args.entities is not None and args.parse_mode != 'plain':
        raise ValueError('entities-file используется с --parse-mode plain')
    if args.caption is not None and not args.file_paths:
        raise ValueError('--caption требует --files')
    if args.caption is not None and (args.text or args.text_file or args.legacy_text):
        raise ValueError('Используйте только один источник подписи: caption, text или text-file')
    if args.album and (not 2 <= len(args.file_paths) <= 10 or args.as_file or args.voice or args.video_note):
        raise ValueError('--album требует 2–10 фото/видео и несовместим с as-file/voice/video-note')
    if args.album:
        if any(not (mimetypes.guess_type(path)[0] or '').startswith(('image/', 'video/')) for path in args.file_paths):
            raise ValueError('В альбом можно передать только фото и видео')
    if args.voice or args.video_note:
        if len(args.file_paths) != 1 or args.as_file or args.album:
            raise ValueError('voice/video-note требуют один файл и несовместимы с album/as-file')
    if args.video_note and args.content:
        raise ValueError('Кружок не поддерживает подпись')
    if args.legacy_text and (args.text or args.text_file or args.files):
        raise ValueError('Старый и новый интерфейсы отправки нельзя смешивать')
    if args.legacy_text and not args.legacy_users:
        raise ValueError('В старом интерфейсе нужны @username получателей')
    if any(not value.startswith('@') for value in args.legacy_users):
        raise ValueError('В старом интерфейсе получатели задаются как @username')


async def run(client, args):
    if args.legacy_users or args.usernames or args.user_ids:
        values = list(args.legacy_users or args.usernames or args.user_ids)
        peers = [await tg_client.resolve(client, value, 'user' if isinstance(value, int) else None) for value in values]
        if any(not isinstance(peer, types.InputPeerUser) for peer in peers):
            raise ValueError('Массовые получатели должны быть пользователями')
    else:
        peers = [await tg_client.target(client, args)]
    peers = list({tg_data.chat_id(peer): peer for peer in peers}.values())
    rows, stopped = [], False
    parse_mode = None if args.parse_mode == 'plain' else args.parse_mode
    for index, peer in enumerate(peers):
        item = dict(chat_id=tg_data.chat_id(peer), status='planned' if args.dry_run else 'sent')
        if args.dry_run:
            item.update(text=args.content, files=args.file_paths, reply_to=args.reply_to)
            rows.append(item)
            continue
        if index and args.delay:
            await asyncio.sleep(args.delay)
        try:
            kwargs = dict(reply_to=args.reply_to, parse_mode=parse_mode, formatting_entities=args.entities)
            sent = []
            if args.file_paths:
                batches = [args.file_paths] if args.album else [[path] for path in args.file_paths]
                for batch_index, batch in enumerate(batches):
                    if batch_index and args.delay:
                        await asyncio.sleep(args.delay)
                    value = await client.send_file(peer, batch if args.album else batch[0], caption=args.content,
                                                   force_document=args.as_file, voice_note=args.voice,
                                                   video_note=args.video_note, **kwargs)
                    values = value if isinstance(value, list) else [value]
                    if len(values) != len(batch) or any(item is None for item in values):
                        raise ValueError('Telegram вернул неполный результат отправки файлов')
                    sent.extend(values)
                    item['message_ids'] = [message.id for message in sent]
            else:
                value = await client.send_message(peer, args.content, **kwargs)
                if value is None:
                    raise ValueError('Telegram не вернул отправленное сообщение')
                item['message_ids'] = [value.id]
        except (errors.FloodWaitError, errors.PeerFloodError) as exc:
            item.update(status='failed', error=type(exc).__name__, retry_after=getattr(exc, 'seconds', None))
            stopped = True
        except (errors.RPCError, ValueError) as exc:
            item.update(status='failed', error=str(exc))
        rows.append(item)
        if args.output:
            tg_data.atomic_write(args.output, json.dumps(dict(items=rows), ensure_ascii=False, indent=2) + '\n')
        if stopped:
            break
    return dict(items=rows, failed=sum(item['status'] == 'failed' for item in rows),
                skipped=len(peers) - len(rows), stopped=stopped, dry_run=args.dry_run)
