"""Общее соединение и разрешение Telegram-сущностей."""

import asyncio
import re
from contextlib import asynccontextmanager
from urllib.parse import unquote, urlparse

from telethon import TelegramClient, functions, types, utils
from telethon.network import connection
from telethon.sessions import StringSession

import config


def build_client(account=None):
    settings = config.telegram_account(account)
    required = ('api_id', 'api_hash', 'session_string')
    if any(settings.get(key) in (None, '', '!!!') for key in required):
        raise ValueError('Заполните api_id, api_hash и session_string выбранного аккаунта в config/local.yaml')
    api_id = int(settings['api_id'])
    if api_id <= 0:
        raise ValueError('api_id выбранного аккаунта должен быть положительным числом')
    options = dict(receive_updates=False, connection_retries=1, request_retries=0, flood_sleep_threshold=0)
    proxy = config.cfg.get('proxy', {})
    if proxy.get('enabled'):
        kind = str(proxy.get('type', '')).lower()
        if kind == 'mtproto':
            host = proxy.get('mtproto_host') or proxy.get('host')
            port = proxy.get('mtproto_port') or proxy.get('port')
            secret = proxy.get('mtproto_secret') or proxy.get('secret')
            if not host or not port or not secret:
                raise ValueError('Для MTProto нужны host, port, secret')
            options.update(connection=connection.ConnectionTcpMTProxyAbridged, proxy=(host, int(port), secret))
        else:
            parsed = urlparse(proxy.get('url', ''))
            if parsed.scheme not in ('http', 'socks4', 'socks5') or not parsed.hostname or not parsed.port:
                raise ValueError('Нужен корректный proxy.url: http://host:port или socks5://host:port')
            options['proxy'] = dict(proxy_type=parsed.scheme, addr=parsed.hostname, port=parsed.port, rdns=True,
                                    username=unquote(parsed.username) if parsed.username else None,
                                    password=unquote(parsed.password) if parsed.password else None)
    stored_session = StringSession(settings['session_string'])
    return TelegramClient(stored_session, api_id, settings['api_hash'], **options)


@asynccontextmanager
async def session(timeout=600, account=None):
    client = build_client(account) if account is not None else build_client()
    try:
        async with asyncio.timeout(timeout):
            await client.connect()
            if not await client.is_user_authorized():
                raise RuntimeError('Сессия не авторизована; обновите session_string в config/local.yaml')
            yield client
    finally:
        await client.disconnect()


async def resolve(client, value, kind=None, access_hash=None):
    if isinstance(value, str):
        value = value.strip()
        if value.lower() in ('me', 'self'):
            return await client.get_me(input_peer=True)
        if not value.lstrip('-').isdigit():
            if re.fullmatch(r'@?[A-Za-z][A-Za-z0-9_]*', value):
                value = '@' + value.lstrip('@')
            elif not value.startswith(('https://t.me/', 'http://t.me/', 't.me/', 'tg://', 'https://telegram.me/')):
                raise ValueError('Нужен username или Telegram-ссылка, не название диалога')
            return await client.get_input_entity(value)
        value = int(value)
    if kind == 'channel':
        if access_hash is not None:
            return types.InputPeerChannel(value, access_hash)
        value = utils.get_peer_id(types.PeerChannel(value))
    elif kind == 'user' and access_hash is not None:
        return types.InputPeerUser(value, access_hash)
    try:
        lookup = types.PeerUser(value) if value > 0 else value
        peer = await client.get_input_entity(lookup)
        if utils.get_peer_id(peer) != value:
            raise ValueError('Тип возвращённой сущности не соответствует ID')
        return peer
    except ValueError:
        async for dialog in client.iter_dialogs():
            if dialog.id == value:
                return dialog.input_entity
        if value > 0 and kind != 'channel':
            result = await client(functions.contacts.GetContactsRequest(hash=0))
            for user in result.users:
                if user.id == value:
                    return utils.get_input_peer(user)
    raise ValueError(f'Сущность {value} не найдена: передайте username или ID с access_hash')


async def target(client, args):
    for name, kind in (('chat_id', None), ('channel_id', 'channel'), ('user_id', 'user'), ('username', None)):
        value = getattr(args, name, None)
        if value is not None:
            return await resolve(client, value, kind, getattr(args, 'access_hash', None))
    raise ValueError('Укажите --chat-id, --channel-id, --user-id или --username')
