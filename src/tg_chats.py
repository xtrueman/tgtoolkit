"""Список диалогов, создание и очистка пустых личных чатов."""

import re
from datetime import datetime, timezone

from telethon import functions, types

import tg_client
import tg_data

SIGNUP_TEXT = re.compile(r'^.+(теперь в (telegram|телеграм)!?|присоединил\w* к (telegram|телеграм)!?)$', re.I)


def muted(settings):
    until = getattr(settings, 'mute_until', None)
    if isinstance(until, datetime):
        until = until.timestamp()
    return bool(until and int(until) > datetime.now(timezone.utc).timestamp())


async def matching_dialogs(client, args):
    count = 0
    async for dialog in client.iter_dialogs(archived=getattr(args, 'archived', None)):
        entity = dialog.entity
        kind = 'user' if isinstance(entity, types.User) else 'channel' if getattr(entity, 'broadcast', False) else 'group'
        query = args.search.casefold()
        if args.type != 'all' and args.type != kind:
            continue
        if query and query not in f"{dialog.name} {getattr(entity, 'username', '') or ''}".casefold():
            continue
        if args.unread and not dialog.unread_count:
            continue
        if args.exclude_muted and muted(getattr(getattr(dialog, 'dialog', None), 'notify_settings', None)):
            continue
        yield dialog
        count += 1
        if args.limit and count >= args.limit:
            break


async def empty_signup_dialog(client, dialog):
    if not isinstance(dialog.entity, types.User) or getattr(dialog.entity, 'is_self', False):
        return False
    found = False
    async for message in client.iter_messages(dialog.entity, limit=None):
        if getattr(message, 'media', None):
            return False
        if isinstance(getattr(message, 'action', None), types.MessageActionContactSignUp):
            found = True
        elif not getattr(message, 'action', None) and SIGNUP_TEXT.fullmatch((message.message or '').strip()):
            found = True
        else:
            return False
    return found


async def run(client, args):
    if args.action == 'create':
        title, about = args.title, args.about
        if args.from_chat_id is not None:
            peer = await tg_client.resolve(client, args.from_chat_id)
            source = await client.get_entity(peer)
            title = title or tg_data.display_name(source)
            if about is None:
                if isinstance(source, types.Channel):
                    full = await client(functions.channels.GetFullChannelRequest(channel=peer))
                elif isinstance(source, types.Chat):
                    full = await client(functions.messages.GetFullChatRequest(chat_id=source.id))
                else:
                    raise ValueError('Образцом должна быть группа или канал')
                about = full.full_chat.about or ''
        if not title:
            raise ValueError('Нужно --title или --from-chat-id')
        result = dict(title=title, about=about or '', type=args.type, dry_run=args.dry_run)
        if not args.dry_run:
            response = await client(functions.channels.CreateChannelRequest(
                title=title, about=about or '', megagroup=args.type == 'supergroup', broadcast=args.type == 'channel'))
            result['chat_id'] = tg_data.chat_id(response.chats[0])
        return result
    rows = []
    async for dialog in matching_dialogs(client, args):
        if args.action == 'clean-empty':
            if not await empty_signup_dialog(client, dialog):
                continue
            if not args.dry_run:
                await client.delete_dialog(dialog.entity, revoke=False)
        entity = dialog.entity
        rows.append(dict(chat_id=dialog.id, entity_id=entity.id, title=dialog.name,
                         username=getattr(entity, 'username', None), unread_count=dialog.unread_count,
                         type='user' if isinstance(entity, types.User) else
                         'channel' if getattr(entity, 'broadcast', False) else 'group',
                         last_message_id=dialog.message.id if dialog.message else None,
                         has_topics=bool(getattr(entity, 'forum', False))))
    return dict(dialogs=rows, dry_run=getattr(args, 'dry_run', False))
