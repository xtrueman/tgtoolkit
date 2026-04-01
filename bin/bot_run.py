#!/usr/bin/env python3
"""Запуск Telegram-бота."""

import asyncio
import signal
import sys
sys.path.insert(0, "src")

from loguru import logger
from telegram import Update
from telegram.ext import (
    Application,
    ChatMemberHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

import bot_handlers
import logsetup
from config import cfg

logsetup.setup_logger("bot")
logsetup.intercept_stdlib_logging(["httpx", "telegram"])

logger.info("Starting tgsummarizer bot...")


async def error_handler(update: object, context) -> None:
    logger.error(f"Bot error: {context.error}", exc_info=context.error)


proxy_cfg = cfg.get("proxy", {})
proxy_enabled = bool(proxy_cfg.get("enabled"))
proxy_url = str(proxy_cfg.get("url") or "").strip()

builder = Application.builder().token(cfg.telegram.bot_token)
if proxy_enabled and proxy_url:
    logger.info(f"Telegram proxy enabled: {proxy_url}")
    builder = builder.proxy(proxy_url).get_updates_proxy(proxy_url)

app = builder.build()

# --- Личные сообщения ---
app.add_handler(CommandHandler("start",      bot_handlers.cmd_start,      filters=filters.ChatType.PRIVATE))
app.add_handler(CommandHandler("help",       bot_handlers.cmd_start,      filters=filters.ChatType.PRIVATE))
app.add_handler(CommandHandler("chatlist",   bot_handlers.cmd_chatlist,   filters=filters.ChatType.PRIVATE))
app.add_handler(CommandHandler("changechat", bot_handlers.cmd_changechat, filters=filters.ChatType.PRIVATE))
app.add_handler(CommandHandler("period",     bot_handlers.cmd_period,     filters=filters.ChatType.PRIVATE))
app.add_handler(MessageHandler(
    filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
    bot_handlers.handle_private_text,
))

# --- Групповые сообщения ---
app.add_handler(MessageHandler(
    filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND,
    bot_handlers.handle_group_message,
))
# Команды в группе через @botname тоже попадают в текстовый хендлер выше,
# но /cmd@botname Telegram сам парсит как команду — ловим и их:
app.add_handler(MessageHandler(
    filters.ChatType.GROUPS & filters.COMMAND,
    bot_handlers.handle_group_message,
))

# --- Отслеживание участников ---
app.add_handler(ChatMemberHandler(
    bot_handlers.handle_chat_member_update,
    ChatMemberHandler.CHAT_MEMBER,
))

app.add_error_handler(error_handler)


async def _run_bot() -> None:
    logger.info("Bot polling started")
    await app.initialize()
    logger.info(f"Bot username: @{app.bot.username}")
    await app.start()
    await app.updater.start_polling(allowed_updates=Update.ALL_TYPES)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            # Fallback for platforms/event loops without signal handlers.
            pass

    try:
        await stop_event.wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()


if __name__ == "__main__":
    asyncio.run(_run_bot())
