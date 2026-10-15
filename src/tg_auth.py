"""Интерактивная авторизация существующих Telegram-аккаунтов."""

import argparse
import asyncio
import getpass
import logging
import math
import os
import re
import sys
import tempfile
from pathlib import Path

import omegaconf
from loguru import logger
from telethon import TelegramClient, errors, types
from telethon.sessions import StringSession


def parse_timeout(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError('Нужно конечное положительное число секунд')
    return value


def parse_phone(value):
    phone = re.sub(r'[\s()-]', '', value)
    if not re.fullmatch(r'\+[1-9][0-9]{6,14}', phone):
        raise argparse.ArgumentTypeError('Нужен номер телефона в международном формате +...')
    return phone


def parse_api_id(value):
    if not re.fullmatch(r'[0-9]+', value) or int(value) <= 0:
        raise argparse.ArgumentTypeError('API ID должен быть положительным целым числом')
    return int(value)


def parse_api_hash(value):
    if not re.fullmatch(r'[0-9a-fA-F]{32}', value):
        raise argparse.ArgumentTypeError('API hash должен содержать 32 шестнадцатеричных символа')
    return value


def make_parser():
    parser = argparse.ArgumentParser(description='Получить StringSession существующего Telegram-аккаунта')
    parser.add_argument('phone', nargs='?', type=parse_phone, help='Номер +79991234567; без аргумента запрашивается')
    parser.add_argument('api_id', nargs='?', type=parse_api_id, help='API ID; без аргумента запрашивается')
    parser.add_argument('api_hash', nargs='?', type=parse_api_hash, help='API hash; без аргумента запрашивается скрыто')
    parser.add_argument('--output', type=Path, help='YAML с tgaccreds; по умолчанию data/accounts/tgaccreds-USER_ID.yaml')
    parser.add_argument('--overwrite', action='store_true', help='Разрешить замену указанного выходного файла')
    parser.add_argument('--timeout', type=parse_timeout, default=60, help='Таймаут каждого запроса Telegram, секунд')
    return parser


def check_output(path, overwrite):
    if path is None:
        return
    path = path.expanduser().absolute()
    if path.is_symlink():
        raise ValueError('Выходной файл не должен быть символической ссылкой')
    if path.exists() and not overwrite:
        raise FileExistsError('Выходной файл уже существует; используйте --overwrite или другой --output')
    if path.exists() and not path.is_file():
        raise ValueError('Выходной путь должен быть файлом')


def app_credentials(api_id=None, api_hash=None):
    if api_id is None or api_hash is None:
        print('Получите api_id и api_hash в API development tools: https://my.telegram.org/apps', file=sys.stderr)
    if api_id is None:
        api_id = parse_api_id(input('API ID: ').strip())
    if api_hash is None:
        api_hash = parse_api_hash(getpass.getpass('API hash (ввод скрыт): ').strip())
    return dict(api_id=api_id, api_hash=api_hash)


async def sign_in(client, phone, timeout):
    sent = await asyncio.wait_for(client.send_code_request(phone), timeout)
    if isinstance(sent, types.auth.SentCodeSuccess):
        return sent.authorization.user
    for attempt in range(3):
        code = getpass.getpass('Код входа (ввод скрыт): ').strip().replace(' ', '')
        if not code.isdigit():
            logger.warning('Код должен состоять из цифр')
            continue
        try:
            return await asyncio.wait_for(client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash), timeout)
        except errors.PhoneCodeInvalidError:
            logger.warning('Неверный код; осталось попыток: {}', 2 - attempt)
        except errors.SessionPasswordNeededError:
            for password_attempt in range(3):
                password = getpass.getpass('Пароль 2FA (ввод скрыт): ')
                if not password:
                    logger.warning('Пароль не должен быть пустым')
                    continue
                try:
                    return await asyncio.wait_for(client.sign_in(password=password), timeout)
                except errors.PasswordHashInvalidError:
                    logger.warning('Неверный пароль; осталось попыток: {}', 2 - password_attempt)
            raise ValueError('Не удалось пройти 2FA за три попытки')
    raise ValueError('Не удалось войти за три попытки')


def default_output(user_id):
    directory = Path(__file__).resolve().parents[1] / 'data' / 'accounts'
    candidate = directory / f'tgaccreds-{user_id}.yaml'
    index = 1
    while candidate.exists():
        candidate = directory / f'tgaccreds-{user_id}-{index}.yaml'
        index += 1
    return candidate


def build_client(credentials):
    return TelegramClient(StringSession(), credentials['api_id'], credentials['api_hash'],
                          receive_updates=False, connection_retries=1, request_retries=0, flood_sleep_threshold=0)


def save_credentials(path, credentials, overwrite=False):
    path = Path(path).expanduser().absolute()
    check_output(path, overwrite)
    value = omegaconf.OmegaConf.create({'tgaccreds': credentials})
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            output.write(omegaconf.OmegaConf.to_yaml(value, resolve=False))
        os.chmod(temporary, 0o600)
        if overwrite:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path


async def authorize(args, credentials):
    phone = args.phone if args.phone is not None else parse_phone(input('Телефон в международном формате (+...): '))
    client = build_client(credentials)
    try:
        await asyncio.wait_for(client.connect(), args.timeout)
        user = await sign_in(client, phone, args.timeout)
        if not user or getattr(user, 'bot', False):
            raise ValueError('Нужен существующий пользовательский аккаунт Telegram')
        if not await asyncio.wait_for(client.is_user_authorized(), args.timeout):
            raise RuntimeError('Telegram не подтвердил авторизацию')
        session_string = client.session.save()
        if not session_string:
            raise RuntimeError('Не удалось получить StringSession')
        result = dict(api_id=credentials['api_id'], api_hash=credentials['api_hash'], session_string=session_string)
        path = args.output or default_output(user.id)
        check_output(path, args.overwrite)
        saved = save_credentials(path, result, overwrite=args.overwrite)
        logger.info('Credentials сохранены с правами 0600; аккаунт user_id={}', user.id)
        return saved
    finally:
        await client.disconnect()


def main():
    parser = make_parser()
    args = parser.parse_args()
    logger.remove()
    logger.add(sys.stderr, format='{level}: {message}', level='INFO')
    logging.getLogger('telethon').setLevel(logging.WARNING)
    try:
        check_output(args.output, args.overwrite)
        if not sys.stdin.isatty():
            raise ValueError('Запустите скрипт в интерактивном терминале для ввода кода входа и пароля 2FA')
        credentials = app_credentials(args.api_id, args.api_hash)
        path = asyncio.run(authorize(args, credentials))
        print(path)
        return 0
    except KeyboardInterrupt:
        logger.info('Авторизация прервана')
        return 130
    except errors.FloodWaitError as exc:
        logger.error('Telegram требует паузу {} секунд; запросы не повторяются автоматически', exc.seconds)
    except errors.PhoneNumberUnoccupiedError:
        logger.error('Аккаунт не существует; сначала зарегистрируйте его в официальном Telegram')
    except errors.PhoneCodeExpiredError:
        logger.error('Код входа истёк; запустите авторизацию заново')
    except errors.RPCError as exc:
        logger.error('Telegram отклонил авторизацию: {}', type(exc).__name__)
    except EOFError:
        logger.error('Интерактивный ввод закрыт')
    except Exception as exc:
        logger.error('{}: {}', type(exc).__name__, exc)
    return 1
