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
from datetime import datetime, timezone
from pathlib import Path

import omegaconf
from loguru import logger
from telethon import TelegramClient, errors, functions, types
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
    parser.add_argument('--output', type=Path, help='YAML с tgaccs; по умолчанию data/accounts/tgaccreds-USER_ID.yaml')
    parser.add_argument('--account', help='Имя нового аккаунта для сохранения в YAML; по умолчанию username или user_ID')
    parser.add_argument('--overwrite', action='store_true', help='Разрешить замену указанного выходного файла')
    parser.add_argument('--timeout', type=parse_timeout, default=60, help='Таймаут каждого запроса Telegram, секунд')
    parser.add_argument('--qr', action='store_true', help='Вход через QR-код вместо отправки кода входа')
    parser.add_argument('--qr-timeout', type=parse_timeout, default=180, help='Время на подтверждение QR-кода, секунд')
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


def report_code_delivery(sent):
    if not isinstance(sent, types.auth.SentCode):
        raise ValueError(f'Telegram не подтвердил отправку кода: {type(sent).__name__}')
    delivery_type = type(sent.type).__name__
    delivery = {
        'SentCodeTypeApp': 'служебный чат Telegram на устройстве с активной сессией',
        'SentCodeTypeSms': 'SMS на указанный номер',
        'SentCodeTypeCall': 'телефонный звонок',
        'SentCodeTypeFlashCall': 'короткий телефонный звонок',
        'SentCodeTypeMissedCall': 'пропущенный телефонный звонок',
        'SentCodeTypeEmailCode': 'электронная почта',
        'SentCodeTypeFragmentSms': 'Fragment',
        'SentCodeTypeFirebaseSms': 'SMS через Firebase',
        'SentCodeTypeSmsWord': 'SMS со словом',
        'SentCodeTypeSmsPhrase': 'SMS с фразой',
    }.get(delivery_type, delivery_type)
    if isinstance(sent.type, types.auth.SentCodeTypeSetUpEmailRequired):
        raise ValueError('Telegram требует настроить email для входа; завершите настройку в официальном приложении')
    logger.info('Telegram подтвердил запрос кода. Способ доставки: {} ({})', delivery, delivery_type)
    if sent.next_type is None:
        logger.info('Telegram не предложил запасной способ доставки кода')
    else:
        next_type = type(sent.next_type).__name__
        logger.info('Запасной способ: {}; повторный запрос доступен через {} с; введите resend вместо кода',
                    next_type, sent.timeout or 0)


async def sign_in(client, phone, timeout):
    logger.info('Отправляем в Telegram запрос кода входа для {}', phone)
    sent = await asyncio.wait_for(client.send_code_request(phone), timeout)
    if isinstance(sent, types.auth.SentCodeSuccess):
        logger.info('Telegram подтвердил авторизацию без ввода кода')
        return sent.authorization.user
    report_code_delivery(sent)
    loop = asyncio.get_running_loop()
    resend_at = loop.time() + max(sent.timeout or 0, 0)
    attempt = 0
    resends = 0
    while attempt < 3:
        code = (await asyncio.to_thread(input, 'Код входа: ')).strip()
        if code.lower() == 'resend':
            if sent.next_type is None:
                logger.warning('Повторный запрос недоступен: Telegram не предложил запасной способ доставки')
                continue
            remaining = math.ceil(resend_at - loop.time())
            if remaining > 0:
                logger.warning('До повторного запроса нужно подождать ещё {} с', remaining)
                continue
            if resends >= 2:
                raise ValueError('Достигнут лимит двух повторных запросов кода за запуск')
            logger.info('Отправляем в Telegram повторный запрос кода входа для {}', phone)
            sent = await asyncio.wait_for(client(functions.auth.ResendCodeRequest(
                phone_number=phone, phone_code_hash=sent.phone_code_hash)), timeout)
            resends += 1
            if isinstance(sent, types.auth.SentCodeSuccess):
                logger.info('Telegram подтвердил авторизацию без ввода кода')
                return sent.authorization.user
            report_code_delivery(sent)
            resend_at = loop.time() + max(sent.timeout or 0, 0)
            continue
        code = code.replace(' ', '')
        attempt += 1
        if not code.isdigit():
            logger.warning('Код должен состоять из цифр')
            continue
        try:
            return await asyncio.wait_for(client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash), timeout)
        except errors.PhoneCodeInvalidError:
            logger.warning('Неверный код; осталось попыток: {}', 3 - attempt)
        except errors.SessionPasswordNeededError:
            return await sign_in_password(client, timeout)
    raise ValueError('Не удалось войти за три попытки')


async def sign_in_password(client, timeout):
    for attempt in range(3):
        password = await asyncio.to_thread(getpass.getpass, 'Пароль 2FA (ввод скрыт): ')
        if not password:
            logger.warning('Пароль не должен быть пустым')
            continue
        try:
            return await asyncio.wait_for(client.sign_in(password=password), timeout)
        except errors.PasswordHashInvalidError:
            logger.warning('Неверный пароль; осталось попыток: {}', 2 - attempt)
    raise ValueError('Не удалось пройти 2FA за три попытки')


def display_qr(url):
    import qrcode

    code = qrcode.QRCode(border=4)
    code.add_data(url)
    code.make(fit=True)
    code.print_ascii(out=sys.stderr, invert=True)
    sys.stderr.flush()


async def sign_in_qr(client, timeout, qr_timeout):
    logger.info('Запрашиваем QR-код входа; код подтверждения отправляться не будет')
    qr = await asyncio.wait_for(client.qr_login(), timeout)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + qr_timeout
    while loop.time() < deadline:
        lifetime = (qr.expires - datetime.now(timezone.utc)).total_seconds()
        scan_timeout = min(deadline - loop.time(), lifetime)
        if scan_timeout > 0:
            waiter = asyncio.create_task(qr.wait(timeout=scan_timeout))
            try:
                await asyncio.sleep(0)
                logger.info('На телефоне: Telegram → Настройки → Устройства → Подключить устройство; отсканируйте QR-код')
                display_qr(qr.url)
                return await asyncio.wait_for(waiter, scan_timeout + timeout)
            except errors.SessionPasswordNeededError:
                return await sign_in_password(client, timeout)
            except asyncio.TimeoutError:
                logger.info('Срок ожидания QR-кода истёк')
            finally:
                if not waiter.done():
                    waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
        if loop.time() >= deadline:
            break
        logger.info('Обновляем QR-код')
        await asyncio.wait_for(qr.recreate(), timeout)
    raise ValueError('QR-код не подтверждён за отведённое время; запустите вход заново')


def default_output(user_id):
    directory = Path(__file__).resolve().parents[1] / 'data' / 'accounts'
    candidate = directory / f'tgaccreds-{user_id}.yaml'
    index = 1
    while candidate.exists():
        candidate = directory / f'tgaccreds-{user_id}-{index}.yaml'
        index += 1
    return candidate


def build_client(credentials, receive_updates=False):
    return TelegramClient(StringSession(), credentials['api_id'], credentials['api_hash'],
                          receive_updates=receive_updates, connection_retries=1, request_retries=0, flood_sleep_threshold=0)


def save_credentials(path, credentials, account, overwrite=False):
    path = Path(path).expanduser().absolute()
    check_output(path, overwrite)
    value = omegaconf.OmegaConf.create({'tgaccs': {account: credentials}})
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
    client = build_client(credentials, receive_updates=True) if args.qr else build_client(credentials)
    try:
        await asyncio.wait_for(client.connect(), args.timeout)
        if args.qr:
            user = await sign_in_qr(client, args.timeout, args.qr_timeout)
        else:
            user = await sign_in(client, phone, args.timeout)
        if not user or getattr(user, 'bot', False):
            raise ValueError('Нужен существующий пользовательский аккаунт Telegram')
        if args.qr and '+' + (user.phone or '').lstrip('+') != phone:
            revoked = await asyncio.wait_for(client.log_out(), args.timeout)
            if not revoked:
                raise RuntimeError('QR подтверждён другим аккаунтом; не удалось отозвать созданную сессию')
            raise ValueError('QR подтверждён другим аккаунтом; созданная сессия отозвана, credentials не сохранены')
        if not await asyncio.wait_for(client.is_user_authorized(), args.timeout):
            raise RuntimeError('Telegram не подтвердил авторизацию')
        session_string = client.session.save()
        if not session_string:
            raise RuntimeError('Не удалось получить StringSession')
        result = dict(api_id=credentials['api_id'], api_hash=credentials['api_hash'], session_string=session_string)
        account = getattr(args, 'account', None) or user.username or f'user_{user.id}'
        path = args.output or default_output(user.id)
        check_output(path, args.overwrite)
        saved = save_credentials(path, result, account, overwrite=args.overwrite)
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
