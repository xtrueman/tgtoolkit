"""Парсеры и запуск CLI по Telegram-сущностям."""

import argparse
import asyncio
import json
import logging
import math
import sys
from pathlib import Path

from loguru import logger
from telethon import errors

import config
import logsetup
import tg_chats
import tg_client
import tg_contacts
import tg_data
import tg_dialog
import tg_media
import tg_message
import tg_send


def positive(value):
    value = int(value)
    if value <= 0:
        raise argparse.ArgumentTypeError('Ожидается положительное число')
    return value


def seconds(value):
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError('Ожидается конечное неотрицательное число секунд')
    return value


def boolean(value):
    if value.lower() not in ('true', 'false'):
        raise argparse.ArgumentTypeError('Ожидается true или false')
    return value.lower() == 'true'


def date(value):
    try:
        return tg_data.parse_date(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def common(parser, output=True):
    parser.add_argument('--format', choices=('json', 'text'), default='json')
    if output:
        parser.add_argument('--output')
    logs = parser.add_mutually_exclusive_group()
    logs.add_argument('--quiet', action='store_true')
    logs.add_argument('--verbose', action='store_true')
    parser.add_argument('--timeout', type=seconds, default=config.cfg.get('toolkit', {}).get('timeout', 600))


def target(parser, required=True):
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument('--chat-id', type=int)
    group.add_argument('--channel-id', type=positive)
    group.add_argument('--user-id', type=positive)
    group.add_argument('--username')
    parser.add_argument('--access-hash', type=int)
    return group


def selection(parser):
    parser.add_argument('--since', type=date)
    parser.add_argument('--until', type=date)
    parser.add_argument('--after-id', type=int, default=0)
    parser.add_argument('--before-id', type=int, default=0)
    parser.add_argument('--limit', type=positive)
    parser.add_argument('--topic', type=positive)


def dialog_filters(parser):
    parser.add_argument('--search', default='')
    parser.add_argument('--type', choices=('all', 'user', 'group', 'channel'), default='all')
    parser.add_argument('--archived', type=boolean)
    parser.add_argument('--unread', action='store_true')
    parser.add_argument('--exclude-muted', action='store_true')
    parser.add_argument('--limit', type=positive)


def make_parser(script):
    parser = argparse.ArgumentParser(description=f'Telegram toolkit: {script}')
    if script == 'send_msgs':
        common(parser)
        group = target(parser, required=False)
        group.add_argument('--user-ids', type=positive, nargs='+')
        group.add_argument('--usernames', nargs='+')
        parser.add_argument('legacy_text', nargs='?')
        parser.add_argument('legacy_users', nargs='*')
        text = parser.add_mutually_exclusive_group()
        text.add_argument('--text')
        text.add_argument('--text-file')
        parser.add_argument('--files', nargs='+')
        parser.add_argument('--caption')
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--album', action='store_true')
        mode.add_argument('--voice', action='store_true')
        mode.add_argument('--video-note', action='store_true')
        parser.add_argument('--as-file', action='store_true')
        parser.add_argument('--reply-to', type=positive)
        parser.add_argument('--parse-mode', choices=('plain', 'html', 'markdown'), default='plain')
        parser.add_argument('--entities-file')
        parser.add_argument('--delay', type=seconds, default=3)
        parser.add_argument('--dry-run', action='store_true')
        return parser
    subparsers = parser.add_subparsers(dest='action', required=True)
    actions = {
        'chats': ('list', 'clean-empty', 'create'),
        'dialog': ('export', 'unread', 'participants', 'invite', 'clean-service', 'mark-read',
                   'transfer', 'download', 'settings'),
        'message': ('dump', 'download', 'transcribe', 'react', 'pin'),
        'contacts': ('list', 'compare', 'add', 'delete'),
    }[script]
    for action in actions:
        sub = subparsers.add_parser(action)
        payload = (script == 'dialog' and action in ('export', 'download'))
        payload = payload or (script == 'message' and action == 'download')
        common(sub, output=not payload)
        if script == 'chats':
            if action == 'create':
                sub.add_argument('--type', choices=('supergroup', 'channel'), default='supergroup')
                sub.add_argument('--title')
                sub.add_argument('--about')
                sub.add_argument('--from-chat-id', type=int)
                sub.add_argument('--dry-run', action='store_true')
            else:
                dialog_filters(sub)
                if action == 'clean-empty':
                    sub.add_argument('--dry-run', action='store_true')
        elif script == 'dialog':
            target(sub)
            if action in ('export', 'clean-service', 'transfer', 'download'):
                selection(sub)
            if action in ('invite', 'clean-service', 'mark-read', 'transfer', 'download', 'settings'):
                sub.add_argument('--dry-run', action='store_true')
            if action in ('export', 'download'):
                sub.add_argument('--output', required=True)
            if action == 'export':
                sub.add_argument('--export-format', choices=('markdown', 'jsonl'), default='markdown')
            elif action == 'unread':
                sub.add_argument('--include-muted', action='store_true')
                sub.add_argument('--limit', type=positive)
            elif action == 'participants':
                sub.add_argument('--only-usernames', action='store_true')
                sub.add_argument('--limit', type=positive)
            elif action == 'invite':
                users = sub.add_mutually_exclusive_group(required=True)
                users.add_argument('--user-ids', type=positive, nargs='+')
                users.add_argument('--usernames', nargs='+')
                users.add_argument('--users-file')
                sub.add_argument('--delay', type=seconds, default=1)
            elif action == 'mark-read':
                sub.add_argument('--through-message-id', type=int)
            elif action == 'transfer':
                sub.add_argument('--to-chat-id', type=int, required=True)
                sub.add_argument('--mode', choices=('forward', 'copy'), default='forward')
                sub.add_argument('--original-date', action='store_true')
                sub.add_argument('--delay', type=seconds, default=3)
            elif action == 'download':
                sub.add_argument('--type', default='all')
                sub.add_argument('--overwrite', action='store_true')
            elif action == 'settings':
                sub.add_argument('--archived', type=boolean)
                sub.add_argument('--muted', type=boolean)
        elif script == 'message':
            target(sub, required=action != 'transcribe')
            sub.add_argument('--message-id', type=positive, required=action != 'transcribe')
            if action == 'transcribe':
                sub.add_argument('--file')
                audio = config.cfg.get('toolkit', {}).get('audio', {})
                for name, default in (('model', 'large-v3'), ('language', ''), ('device', 'auto'), ('compute-type', 'auto')):
                    sub.add_argument(f'--{name}', default=audio.get(name.replace('-', '_'), default))
            if action in ('download', 'react', 'pin'):
                sub.add_argument('--dry-run', action='store_true')
            if action == 'download':
                sub.add_argument('--output', required=True)
                sub.add_argument('--album', action='store_true')
                sub.add_argument('--overwrite', action='store_true')
            elif action == 'react':
                reaction = sub.add_mutually_exclusive_group(required=True)
                reaction.add_argument('--emoji')
                reaction.add_argument('--custom-emoji-id', type=positive)
                reaction.add_argument('--remove', action='store_true')
            elif action == 'pin':
                sub.add_argument('--unpin', action='store_true')
                sub.add_argument('--notify', action='store_true')
        elif script == 'contacts':
            if action == 'list':
                sub.add_argument('--with-dialog', action='store_true')
            elif action == 'compare':
                sub.add_argument('--contacts', required=True)
                sub.add_argument('--participants', required=True)
                sub.add_argument('--mode', choices=('missing', 'common'), default='missing')
            else:
                target(sub)
                sub.add_argument('--dry-run', action='store_true')
                if action == 'add':
                    sub.add_argument('--first-name', required=True)
                    sub.add_argument('--last-name', default='')
                    sub.add_argument('--phone', default='')
    return parser


def validate(script, args):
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
    async with tg_client.session(args.timeout) as client:
        return await {'chats': tg_chats.run, 'dialog': tg_dialog.run, 'message': tg_message.run,
                      'contacts': tg_contacts.run, 'send_msgs': tg_send.run}[script](client, args)


def output(script, args, result):
    if script == 'message' and args.action == 'transcribe':
        text = result['text'] + '\n'
    elif getattr(args, 'only_usernames', False):
        text = '\n'.join(item['username'] or f"<{item['user_id']}>" for item in result['participants']) + '\n'
    elif args.format == 'json':
        text = json.dumps(tg_data.serialize(result), ensure_ascii=False, indent=2) + '\n'
    else:
        rows = next((result[key] for key in ('dialogs', 'messages', 'participants', 'contacts', 'items', 'users')
                     if isinstance(result.get(key), list)), [result])
        text = '\n'.join('\t'.join(f'{key}={value}' for key, value in item.items()) if isinstance(item, dict)
                         else str(item) for item in rows) + '\n'
    is_payload = script == 'dialog' and args.action in ('export', 'download') or script == 'message' and args.action == 'download'
    if args.output and not is_payload:
        tg_data.atomic_write(args.output, text)
    else:
        sys.stdout.write(text)


def main(script):
    parser = make_parser(script)
    args = parser.parse_args()
    try:
        validate(script, args)
    except (ValueError, TypeError, OSError) as exc:
        parser.error(str(exc))
    if args.quiet:
        logger.remove()
        logging.disable(logging.CRITICAL)
    else:
        if args.verbose:
            config.cfg.logging.loglevel = 'debug'
        logsetup.setup_logger(script)
    try:
        result = asyncio.run(execute(script, args))
        output(script, args, result)
        return int(bool(result.get('failed') or result.get('skipped')))
    except KeyboardInterrupt:
        return 130
    except errors.FloodWaitError as exc:
        sys.stderr.write(json.dumps(dict(error='FloodWait', retry_after=exc.seconds)) + '\n')
        return 1
    except Exception as exc:
        logger.error('{}: {}', type(exc).__name__, exc)
        if args.quiet:
            sys.stderr.write(f'{type(exc).__name__}: {exc}\n')
        return 1
