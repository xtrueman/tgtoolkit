"""Общие проверки и выполнение операций Telegram."""

import asyncio
from pathlib import Path

import config
import tg_chats
import tg_client
import tg_contacts
import tg_data
import tg_dialog
import tg_media
import tg_message
import tg_send


def validate(script, args):
    if getattr(args, 'account', None) is not None:
        config.telegram_account(args.account)
    if args.timeout <= 0:
        raise ValueError('--timeout должен быть больше нуля')
    typed_target = getattr(args, 'user_id', None) or getattr(args, 'channel_id', None)
    if getattr(args, 'access_hash', None) is not None and not typed_target:
        raise ValueError('access-hash требует user-id или channel-id')
    if getattr(args, 'chat_id', None) == 0:
        raise ValueError('chat-id не может быть нулём')
    if getattr(args, 'since', None) and getattr(args, 'until', None) and args.since >= args.until:
        raise ValueError('since должен быть раньше until')
    if getattr(args, 'before_id', 0) < 0 or getattr(args, 'after_id', 0) < 0:
        raise ValueError('Границы ID не могут быть отрицательными')
    if getattr(args, 'before_id', 0) and args.before_id <= args.after_id:
        raise ValueError('before-id должен быть больше after-id')
    if script == 'dialog' and args.action == 'download':
        kinds = set(args.type.replace('-', '_').split(','))
        if not kinds <= tg_media.FILE_TYPES | {'all'}:
            raise ValueError('Неизвестный тип вложений')
    if script == 'dialog' and args.action == 'settings' and args.archived is None and args.muted is None:
        raise ValueError('Нужны archived или muted')
    if script == 'dialog' and args.action == 'mark-read' and args.through_message_id is not None:
        if args.through_message_id < 0:
            raise ValueError('through-message-id не может быть отрицательным')
    if script == 'dialog' and args.action == 'transfer' and args.to_chat_id == 0:
        raise ValueError('to-chat-id не может быть нулём')
    if script == 'dialog' and args.action == 'transfer' and args.original_date and args.mode != 'copy':
        raise ValueError('original-date используется только в режиме copy')
    if script == 'chats' and args.action == 'create' and not args.title and args.from_chat_id is None:
        raise ValueError('Нужны title или from-chat-id')
    if script == 'message' and args.action == 'transcribe':
        has_target = any(getattr(args, name, None) is not None for name in ('chat_id', 'channel_id', 'user_id', 'username'))
        if args.file:
            if has_target or args.message_id:
                raise ValueError('file нельзя сочетать с ID Telegram-сообщения')
            if not Path(args.file).expanduser().is_file():
                raise ValueError('Аудиофайл не найден')
        elif not has_target or not args.message_id:
            raise ValueError('Нужен file или адресат вместе с message-id')
    if script == 'contacts' and args.action == 'compare':
        tg_contacts.compare(args)
    if script == 'dialog' and args.action == 'invite' and args.users_file:
        for row in tg_data.read_records(args.users_file):
            if not isinstance(row, dict) or not row.get('username'):
                tg_data.record_id(row)
    if script == 'send_msgs':
        has_target = any(getattr(args, name, None) for name in
                         ('chat_id', 'channel_id', 'user_id', 'username', 'user_ids', 'usernames'))
        if args.legacy_text and has_target:
            raise ValueError('Старые получатели и новые аргументы нельзя смешивать')
        if not args.legacy_users and not has_target:
            raise ValueError('Укажите получателей')
        tg_send.prepare(args)


async def execute(script, args):
    if script == 'contacts' and args.action == 'compare':
        return tg_contacts.compare(args)
    if script == 'message' and args.action == 'transcribe' and args.file:
        async with asyncio.timeout(args.timeout):
            return await tg_message.transcribe(Path(args.file).expanduser(), args)
    async with tg_client.session(args.timeout, getattr(args, 'account', None)) as client:
        return await {'chats': tg_chats.run, 'dialog': tg_dialog.run, 'message': tg_message.run,
                      'contacts': tg_contacts.run, 'send_msgs': tg_send.run}[script](client, args)
