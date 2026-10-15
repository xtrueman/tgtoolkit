"""Операции над конкретным диалогом."""

import asyncio
import copy
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from telethon import errors, functions, types, utils

import tg_chats
import tg_client
import tg_data
import tg_export
import tg_media


async def unread(client, peer, args):
    raw = await client(functions.messages.GetPeerDialogsRequest(peers=[types.InputDialogPeer(peer)]))
    dialog = raw.dialogs[0]
    settings = getattr(dialog, 'notify_settings', None)
    if not args.include_muted and tg_chats.muted(settings):
        return {'messages': []}
    cache, rows = {}, []
    async for message in client.iter_messages(peer, limit=None, min_id=dialog.read_inbox_max_id):
        if message.out:
            continue
        reply = getattr(message, 'reply_to', None)
        topic_id = getattr(reply, 'reply_to_top_id', None)
        if not topic_id and getattr(reply, 'forum_topic', False):
            topic_id = getattr(reply, 'reply_to_msg_id', None)
        if topic_id and not args.include_muted:
            if topic_id not in cache:
                cache[topic_id] = await client(functions.account.GetNotifySettingsRequest(
                    peer=types.InputNotifyForumTopic(peer=peer, top_msg_id=topic_id)))
            if tg_chats.muted(cache[topic_id]):
                continue
        rows.append(tg_data.message_data(message))
        if args.limit and len(rows) >= args.limit:
            break
    return {'messages': rows}


async def participants(client, peer, args):
    rows = []
    async for user in client.iter_participants(peer, limit=args.limit):
        record = tg_data.user_data(user)
        participant = getattr(user, 'participant', None)
        record['joined_date'] = tg_data.serialize(getattr(participant, 'date', None))
        rows.append(record)
    return {'participants': rows}


async def invite(client, peer, args):
    users = list(args.user_ids or []) + list(args.usernames or [])
    if args.users_file:
        for row in tg_data.read_records(args.users_file):
            if isinstance(row, int):
                users.append(row)
            elif row.get('user_id') or row.get('telegram_id') or row.get('id'):
                users.append(tg_data.record_id(row))
            elif row.get('username'):
                users.append(row['username'])
            else:
                raise ValueError('В users-file нужны ID или username')
    resolved = []
    for value in dict.fromkeys(users):
        user_peer = await tg_client.resolve(client, value, 'user' if isinstance(value, int) else None)
        if not isinstance(user_peer, types.InputPeerUser):
            raise ValueError('Приглашать можно только пользователей')
        resolved.append(user_peer)
    resolved = list({peer.user_id: peer for peer in resolved}.values())
    if not isinstance(peer, (types.InputPeerChannel, types.InputPeerChat)):
        raise ValueError('Целью приглашения должна быть группа или канал')
    rows = []
    for index, user_peer in enumerate(resolved):
        if index and not args.dry_run:
            await asyncio.sleep(args.delay)
        item = dict(user_id=user_peer.user_id, status='planned' if args.dry_run else 'invited')
        if not args.dry_run:
            try:
                if isinstance(peer, types.InputPeerChannel):
                    response = await client(functions.channels.InviteToChannelRequest(
                        channel=peer, users=[utils.get_input_user(user_peer)]))
                    if any(user.user_id == user_peer.user_id for user in getattr(response, 'missing_invitees', [])):
                        item.update(status='failed', error='Telegram не разрешил приглашение пользователя')
                elif isinstance(peer, types.InputPeerChat):
                    await client(functions.messages.AddChatUserRequest(
                        chat_id=peer.chat_id, user_id=utils.get_input_user(user_peer), fwd_limit=0))
                else:
                    raise ValueError('Целью приглашения должна быть группа или канал')
            except errors.UserAlreadyParticipantError:
                item['status'] = 'already_participant'
            except (errors.FloodWaitError, errors.PeerFloodError) as exc:
                item.update(status='failed', error=type(exc).__name__, retry_after=getattr(exc, 'seconds', None))
                rows.append(item)
                return dict(users=rows, failed=1, stopped=True)
            except errors.RPCError as exc:
                item.update(status='failed', error=type(exc).__name__)
        rows.append(item)
    return dict(users=rows, failed=sum(item['status'] == 'failed' for item in rows), dry_run=args.dry_run)


async def clean_service(client, peer, args):
    ids = [message.id async for message in tg_data.iter_history(client, peer, args) if message.action is not None]
    result = dict(chat_id=tg_data.chat_id(peer), message_ids=ids, deleted=0, dry_run=args.dry_run)
    if not args.dry_run:
        for offset in range(0, len(ids), 100):
            try:
                await client.delete_messages(peer, ids[offset:offset + 100], revoke=True)
            except errors.RPCError as exc:
                result.update(failed=1, error=type(exc).__name__, retry_after=getattr(exc, 'seconds', None))
                break
            result['deleted'] += len(ids[offset:offset + 100])
            if args.output:
                tg_data.atomic_write(args.output, json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    return result


def copy_text(message, original_date):
    text = message.message or ''
    entities = copy.deepcopy(message.entities or [])
    if original_date:
        prefix = f'Дата исходного сообщения: {message.date.isoformat()}\n\n'
        shift = len(prefix.encode('utf-16-le')) // 2
        for entity in entities:
            entity.offset += shift
        text = prefix + text
    return text, entities


async def transfer(client, source, args):
    destination = await tg_client.resolve(client, args.to_chat_id)
    if tg_data.chat_id(destination) == tg_data.chat_id(source):
        raise ValueError('Исходный и целевой диалоги должны различаться')
    rows, buffer = [], []
    stopped = False

    async def flush():
        nonlocal stopped
        if not buffer:
            return
        if buffer[0].grouped_id:
            full_album = await tg_media.album_messages(client, source, buffer[0])
            buffer[:] = full_album
        item = dict(source_message_ids=[message.id for message in buffer],
                    grouped_id=buffer[0].grouped_id, status='planned' if args.dry_run else 'sent')
        if not args.dry_run:
            if rows and args.delay:
                await asyncio.sleep(args.delay)
            try:
                if args.mode == 'forward':
                    sent = await client.forward_messages(destination, item['source_message_ids'], from_peer=source)
                else:
                    contents = [copy_text(message, args.original_date) for message in buffer]
                    if buffer[0].grouped_id:
                        sent = await client.send_file(destination, [message.media for message in buffer],
                                                      caption=[text for text, _ in contents],
                                                      formatting_entities=[entities for _, entities in contents], parse_mode=None)
                    elif tg_utils_media(buffer[0]):
                        text, entities = contents[0]
                        sent = await client.send_file(destination, buffer[0].media, caption=text,
                                                      formatting_entities=entities, parse_mode=None,
                                                      voice_note=bool(getattr(buffer[0], 'voice', None)),
                                                      video_note=bool(getattr(buffer[0], 'video_note', None)))
                    else:
                        text, entities = contents[0]
                        sent = await client.send_message(destination, text, formatting_entities=entities, parse_mode=None)
                sent = sent if isinstance(sent, list) else [sent]
                if any(message is None for message in sent) or len(sent) != len(buffer):
                    raise ValueError('Telegram вернул неполный результат переноса')
                item['destination_message_ids'] = [message.id for message in sent]
            except (errors.FloodWaitError, errors.PeerFloodError) as exc:
                item.update(status='failed', error=type(exc).__name__, retry_after=getattr(exc, 'seconds', None))
                stopped = True
            except (errors.RPCError, ValueError) as exc:
                item.update(status='failed', error=str(exc))
        rows.append(item)
        buffer.clear()
        if args.output and not args.dry_run:
            tg_data.atomic_write(args.output, json.dumps(dict(items=rows, stopped=stopped), ensure_ascii=False, indent=2) + '\n')

    try:
        async for message in tg_data.iter_history(client, source, args, reverse=True):
            if message.action:
                continue
            if buffer and (not message.grouped_id or message.grouped_id != buffer[0].grouped_id):
                await flush()
                if stopped:
                    break
            buffer.append(message)
            if not message.grouped_id:
                await flush()
                if stopped:
                    break
        if not stopped:
            await flush()
    except (errors.RPCError, OSError) as exc:
        rows.append(dict(status='failed', source_message_ids=[], error=type(exc).__name__))
        stopped = True
    return dict(items=rows, failed=sum(item['status'] == 'failed' for item in rows), stopped=stopped, dry_run=args.dry_run)


def tg_utils_media(message):
    return message.media and not isinstance(message.media, types.MessageMediaWebPage)


async def settings(client, peer, args):
    result = dict(chat_id=tg_data.chat_id(peer), archived=args.archived, muted=args.muted,
                  dry_run=args.dry_run, applied=[])
    if not args.dry_run:
        try:
            if args.archived is not None:
                await client.edit_folder(peer, folder=1 if args.archived else 0)
                result['applied'].append('archived')
            if args.muted is not None:
                until = datetime(2038, 1, 1, tzinfo=timezone.utc) if args.muted else datetime(1970, 1, 1, tzinfo=timezone.utc)
                await client(functions.account.UpdateNotifySettingsRequest(
                    peer=types.InputNotifyPeer(peer), settings=types.InputPeerNotifySettings(mute_until=until)))
                result['applied'].append('muted')
        except errors.RPCError as exc:
            result.update(failed=1, error=type(exc).__name__, retry_after=getattr(exc, 'seconds', None))
    return result


async def run(client, args):
    peer = await tg_client.target(client, args)
    if args.action == 'export':
        if args.export_format == 'jsonl':
            target = Path(args.output).expanduser().resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(dir=target.parent)
            count = 0
            try:
                with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                    async for message in tg_data.iter_history(client, peer, args, reverse=True):
                        output.write(json.dumps(tg_data.serialize(message), ensure_ascii=False) + '\n')
                        count += 1
                os.replace(temporary, target)
            finally:
                Path(temporary).unlink(missing_ok=True)
            return dict(output=str(target), messages=count)
        return await tg_export.export(client, peer, args)
    if args.action == 'download':
        return await tg_media.download(client, tg_media.selected_history(client, peer, args),
                                       args.output, args.overwrite, args.dry_run)
    if args.action == 'mark-read':
        maximum = args.through_message_id
        if maximum is None:
            messages = await client.get_messages(peer, limit=1)
            maximum = messages[0].id if messages else 0
        if not args.dry_run:
            await client.send_read_acknowledge(peer, max_id=maximum)
        return dict(chat_id=tg_data.chat_id(peer), through_message_id=maximum, dry_run=args.dry_run)
    return await {'unread': unread, 'participants': participants, 'invite': invite,
                  'clean-service': clean_service, 'transfer': transfer, 'settings': settings}[args.action](client, peer, args)
