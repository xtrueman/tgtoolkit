#!/usr/bin/env python3

import argparse
import asyncio
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loguru import logger
from telethon import TelegramClient, errors
from telethon.sessions import StringSession
from telethon.tl.types import User

from config import cfg

DEFAULT_DELAY_SECONDS = 3.0


async def main(message_text, usernames, delay):
    telethon_cfg = cfg.telegram.telethon
    client = TelegramClient(
        StringSession(telethon_cfg.session_string),
        int(telethon_cfg.api_id),
        telethon_cfg.api_hash,
        flood_sleep_threshold=0,
    )
    sent = 0
    failed = 0

    try:
        await client.connect()
        if not await client.is_user_authorized():
            logger.error("Сессия из конфига не авторизована")
            return 1

        for index, username in enumerate(usernames):
            if index > 0 and delay > 0:
                await asyncio.sleep(delay)
            try:
                entity = await client.get_entity(username)
                if not isinstance(entity, User):
                    raise ValueError("username принадлежит группе или каналу, а не пользователю")
                await client.send_message(entity, message_text, parse_mode=None)
            except errors.FloodWaitError as exc:
                logger.error("Telegram требует паузу {} с; отправка остановлена на {}", exc.seconds, username)
                break
            except errors.PeerFloodError:
                logger.error("Telegram ограничил отправку сообщений; отправка остановлена на {}", username)
                break
            except (errors.RPCError, ValueError) as exc:
                failed += 1
                logger.error("Не удалось отправить {}: {}", username, exc)
            else:
                sent += 1
                logger.info("Отправлено {}", username)
    finally:
        await client.disconnect()

    skipped = len(usernames) - sent - failed
    logger.info("Отправлено: {}; ошибок: {}; не обработано: {}", sent, failed, skipped)
    return int(failed > 0 or skipped > 0)


parser = argparse.ArgumentParser(description="Отправить сообщение пользователям от Telegram-аккаунта из конфига")
parser.add_argument("message_text", help="Текст сообщения")
parser.add_argument("usernames", nargs="+", help="Telegram usernames с обязательным префиксом @")
parser.add_argument(
    "--delay",
    type=float,
    default=DEFAULT_DELAY_SECONDS,
    help=f"Пауза между получателями в секундах (по умолчанию: {DEFAULT_DELAY_SECONDS}; 0 — без паузы)",
)
args = parser.parse_args()

if not math.isfinite(args.delay) or args.delay < 0:
    parser.error("--delay должен быть конечным неотрицательным числом секунд")

if not args.message_text.strip():
    parser.error("Текст сообщения не должен быть пустым")

usernames = []
seen = set()
for value in args.usernames:
    if not re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]*", value):
        parser.error(f"Некорректный username: {value}. Ожидается @username")
    if value.lower() not in seen:
        seen.add(value.lower())
        usernames.append(value)

try:
    exit_code = asyncio.run(main(args.message_text, usernames, args.delay))
except KeyboardInterrupt:
    logger.warning("Отправка прервана")
    exit_code = 130
except Exception as exc:
    logger.error("Ошибка отправки: {}", exc)
    exit_code = 1

sys.exit(exit_code)
