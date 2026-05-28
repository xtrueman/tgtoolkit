"""
Обработчики команд и сообщений Telegram-бота.

Команды в личке:
  /start                   — приветствие, инструкция
  /chatlist                — список зарегистрированных чатов
  /changechat <username>   — выбор активного чата
  /period [period_text]    — показать/установить период по умолчанию

В группе: реагирует только на сообщения с упоминанием @botname.
Также отслеживает участников, события join/leave и сохраняет все сообщения.
Mediagroup (альбомы) буферизуются и схлопываются в одну запись (AS IS из tgchanneltrackbot).
"""

import asyncio
import html
import re

from loguru import logger
from telegram import Update
from telegram.ext import ContextTypes

import db_chats
import db_members
import db_messages
import db_user_dialogs
import talkbot.message_parse
import query_engine
import tg_utils
from config import cfg

# Таймаут ожидания всех элементов media group (секунды)
MEDIA_GROUP_WAIT = 0.5

# Буфер для группировки media group сообщений
_pending_groups: dict[str, list] = {}
_pending_tasks: dict[str, asyncio.Task] = {}
# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _nws(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def _get_user_period(chat_id: int, user_id: int) -> str:
    period = db_members.member_get_period(chat_id, user_id)
    if not period:
        return query_engine.DEFAULT_PERIOD_TEXT
    return query_engine.normalize_period_text(period)


def _sanitize_html(text: str) -> str:
    """Безопасная нормализация HTML для Telegram.

    1) Внутри <code>/<pre> экранирует спецсимволы.
    2) Весь остальной текст экранирует полностью.
    3) Возвращает только whitelist тегов без атрибутов.
    """
    protected_blocks: dict[str, str] = {}

    def protect_code_block(m: re.Match) -> str:
        tag = m.group(1).lower()
        inner = html.escape(m.group(2), quote=False)
        key = f"@@TG_PROTECTED_{len(protected_blocks)}@@"
        protected_blocks[key] = f"<{tag}>{inner}</{tag}>"
        return key

    text = re.sub(
        r"<(code|pre)(?:\s+[^>]*)?>(.*?)</\1>",
        protect_code_block,
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )

    def protect_anchor(m: re.Match) -> str:
        attrs = m.group(1) or ""
        inner = m.group(2) or ""
        href_match = re.search(
            r'href\s*=\s*("([^"]*)"|\'([^\']*)\'|([^\s>]+))',
            attrs,
            flags=re.IGNORECASE,
        )
        if not href_match:
            return html.escape(inner, quote=False)

        href = href_match.group(2) or href_match.group(3) or href_match.group(4) or ""
        href = href.strip()
        if not re.match(r"^(https?://|tg://)", href, flags=re.IGNORECASE):
            return html.escape(inner, quote=False)

        href_safe = html.escape(href, quote=True)
        inner_safe = html.escape(inner, quote=False)
        key = f"@@TG_PROTECTED_{len(protected_blocks)}@@"
        protected_blocks[key] = f'<a href="{href_safe}">{inner_safe}</a>'
        return key

    text = re.sub(
        r"<a([^>]*)>(.*?)</a>",
        protect_anchor,
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )

    text = html.escape(text, quote=False)

    allowed_tags = ("b", "strong", "i", "em", "u", "s", "strike", "del", "blockquote")
    for tag in allowed_tags:
        text = text.replace(f"&lt;{tag}&gt;", f"<{tag}>")
        text = text.replace(f"&lt;/{tag}&gt;", f"</{tag}>")

    for key, value in protected_blocks.items():
        text = text.replace(html.escape(key, quote=False), value)

    return text


def _split_reply_text(text: str, limit: int = 3800) -> list[str]:
    if not text:
        return []

    token_re = re.compile(r"<[^>]+>|[^<]+", re.DOTALL)
    tag_re = re.compile(r"^<\\s*/?\\s*([a-zA-Z0-9]+)(?:\\s+[^>]*)?>$")

    open_tags: list[tuple[str, str]] = []
    parts: list[str] = []
    current = ""

    def _open_tags_markup(tags: list[tuple[str, str]]) -> str:
        return "".join(open_tag for _, open_tag in tags)

    def _close_tags_markup(tags: list[tuple[str, str]]) -> str:
        return "".join(f"</{tag}>" for tag, _ in reversed(tags))

    def _can_take(token: str) -> bool:
        return len(current) + len(token) <= limit

    def _flush_current() -> None:
        nonlocal current
        if not current:
            return
        parts.append(current + _close_tags_markup(open_tags))
        current = _open_tags_markup(open_tags)

    def _update_stack(token: str) -> None:
        match = tag_re.match(token)
        if not match:
            return
        tag = match.group(1).lower()
        if token.startswith("</"):
            if open_tags and open_tags[-1][0] == tag:
                open_tags.pop()
            return
        if token.endswith("/>"):
            return
        open_tags.append((tag, token))

    for token_match in token_re.finditer(text):
        token = token_match.group(0)
        if token.startswith("<"):
            if not _can_take(token):
                _flush_current()
                if not _can_take(token):
                    # Защитный путь: для очень длинного токена лучше отправить как есть,
                    # чем потерять структуру.
                    parts.append(token)
                    current = ""
                    continue
            current += token
            _update_stack(token)
            continue

        text_pos = 0
        while text_pos < len(token):
            if not current:
                current = _open_tags_markup(open_tags)
            available = limit - len(current)
            if available <= 0:
                _flush_current()
                available = limit - len(current)
            take = token[text_pos : text_pos + available]
            current += take
            text_pos += available
            if text_pos < len(token):
                _flush_current()

    if current:
        parts.append(current + _close_tags_markup(open_tags))

    return parts


async def _reply(update: Update, text: str) -> None:
    await update.message.reply_text(text, parse_mode=None)


async def _reply_html(update: Update, text: str) -> None:
    """Отправить ответ с HTML-форматированием. Длинные сообщения разбиваются на части."""
    safe = _sanitize_html(text)
    for raw_part in _split_reply_text(safe):
        part = raw_part
        try:
            await update.message.reply_text(part, parse_mode="HTML")
        except Exception:
            await update.message.reply_text(html.unescape(part), parse_mode=None)


def _is_bot_mentioned(update: Update, bot_username: str) -> bool:
    msg = update.message
    if not msg or not msg.entities:
        return False
    for entity in msg.entities:
        if entity.type in ("mention", "text_mention"):
            mention_text = msg.text[entity.offset: entity.offset + entity.length]
            if mention_text.lstrip("@").lower() == bot_username.lower():
                return True
    return False


def _extract_command_text(update: Update, bot_username: str) -> str:
    text = (update.message.text or "").strip()
    pattern_start = re.compile(r"^@" + re.escape(bot_username) + r"\s*", re.IGNORECASE)
    text = pattern_start.sub("", text).strip()
    pattern_cmd = re.compile(r"@" + re.escape(bot_username), re.IGNORECASE)
    text = pattern_cmd.sub("", text).strip()
    return text


# ---------------------------------------------------------------------------
# /period
# ---------------------------------------------------------------------------

async def _do_period(update: Update, chat_id: int, user_id: int, args_text: str) -> None:
    args_text = _nws(args_text)
    if not args_text:
        current = _get_user_period(chat_id, user_id)
        await _reply(update, f"Текущий период: {current}")
        return

    normalized, date_from, date_to = await query_engine.resolve_period_text(
        args_text,
        _get_user_period(chat_id, user_id),
    )
    db_members.member_set_period(chat_id, user_id, normalized)
    await _reply(
        update,
        (
            f"Период сохранен: {normalized}\n"
            f"Диапазон: {date_from.strftime('%Y-%m-%d')} .. {date_to.strftime('%Y-%m-%d')}"
        ),
    )


# ---------------------------------------------------------------------------
# Query
# ---------------------------------------------------------------------------

async def _do_query(
    update: Update,
    chat_id: int,
    user_id: int,
    query_text: str,
) -> None:
    current_period = _get_user_period(chat_id, user_id)
    dialog_rows = db_user_dialogs.dialogs_get_recent(chat_id, user_id, limit=24)
    prev_dialog_id = db_user_dialogs.dialog_get_last_entry_id(chat_id, user_id)
    user_dialog_id = db_user_dialogs.dialog_add(
        user_id=user_id,
        chat_id=chat_id,
        role="user",
        message_text=query_text,
        reply_to_id=prev_dialog_id,
        period_text=current_period,
    )
    answer = await query_engine.run_query(
        chat_id,
        query_text,
        default_period=current_period,
        dialog_rows=dialog_rows,
    )
    db_user_dialogs.dialog_add(
        user_id=user_id,
        chat_id=chat_id,
        role="bot",
        message_text=answer,
        reply_to_id=user_dialog_id,
        period_text=current_period,
        llm_model=cfg.ai.openrouter.model,
        response_bytes=len(answer.encode("utf-8")),
    )
    await _reply_html(update, answer)


# ---------------------------------------------------------------------------
# Mediagroup buffering (AS IS из tgchanneltrackbot/bot.py)
# ---------------------------------------------------------------------------

async def _process_media_group(group_key: str, chat_id: int) -> None:
    """Сохранить накопленные сообщения media group в БД как одну запись."""
    await asyncio.sleep(MEDIA_GROUP_WAIT)
    messages = _pending_groups.pop(group_key, [])
    _pending_tasks.pop(group_key, None)
    if not messages:
        return

    messages.sort(key=lambda m: m.message_id)
    first = messages[0]
    user  = first.from_user

    media_items = talkbot.message_parse.media_group_payload(messages)["media_group"]
    extra_data = {'media_group': media_items}

    msg_text = next(
        (tg_utils.extract_post_text_markdown(m) for m in messages
         if m.text or m.caption),
        None,
    ) or tg_utils.extract_post_text_markdown(first)

    reply_to_id = first.reply_to_message.message_id if first.reply_to_message else None

    db_messages.message_upsert(
        chat_id             = chat_id,
        message_id          = first.message_id,
        user_id             = user.id if user else None,
        username            = user.username if user else None,
        first_name          = user.first_name if user else None,
        text                = msg_text,
        date                = first.date,
        reply_to_message_id = reply_to_id,
        has_media_group     = True,
        media_group_id      = first.media_group_id,
        media_type          = talkbot.message_parse.detect_media_type(first),
        extra_data          = extra_data,
    )
    logger.debug(
        f"Media group saved: chat_id={chat_id}, "
        f"first_message_id={first.message_id}, items={len(messages)}"
    )


async def _buffer_media_group(message, chat_id: int) -> None:
    """Добавить сообщение в буфер media group и запустить таймер обработки."""
    group_key = f"{chat_id}:{message.media_group_id}"
    _pending_groups.setdefault(group_key, []).append(message)
    if group_key not in _pending_tasks:
        _pending_tasks[group_key] = asyncio.create_task(
            _process_media_group(group_key, chat_id)
        )


# ---------------------------------------------------------------------------
# Общий диспетчер для группового чата
# ---------------------------------------------------------------------------

async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обрабатывает все текстовые и медиа-сообщения в группах."""
    msg = update.message
    if not msg or not msg.from_user:
        return

    user    = msg.from_user
    chat_id = msg.chat.id

    if not db_chats.chat_get(chat_id):
        return

    db_members.member_upsert(
        chat_id,
        user.id,
        user.username,
        user.first_name,
        user.last_name,
    )

    if tg_utils.is_service_message(msg):
        return

    if msg.media_group_id:
        await _buffer_media_group(msg, chat_id)
    else:
        msg_text    = tg_utils.extract_post_text_markdown(msg)
        media_type  = talkbot.message_parse.detect_media_type(msg)
        reply_to_id = msg.reply_to_message.message_id if msg.reply_to_message else None

        db_messages.message_upsert(
            chat_id             = chat_id,
            message_id          = msg.message_id,
            user_id             = user.id,
            username            = user.username,
            first_name          = user.first_name,
            text                = msg_text,
            date                = msg.date,
            reply_to_message_id = reply_to_id,
            has_media_group     = False,
            media_group_id      = None,
            media_type          = media_type,
            extra_data          = None,
        )

    bot_username = context.bot.username
    if not _is_bot_mentioned(update, bot_username):
        return

    text = _extract_command_text(update, bot_username)
    if not text:
        await _reply(update, "Чем могу помочь? Напиши /period или сформулируй запрос текстом.")
        return

    lowered = text.lower()
    if lowered.startswith("/period") or lowered.startswith("period"):
        args = re.sub(r"^/?period\s*", "", text, flags=re.IGNORECASE).strip()
        await _do_period(update, chat_id, user.id, args)
    elif lowered.startswith("/help") or lowered.startswith("help") or lowered.startswith("/start"):
        await cmd_start(update, context)
    elif lowered.startswith("/chatlist") or lowered.startswith("chatlist"):
        await _do_chatlist(update)
    else:
        query = re.sub(r"^/?(?:ask|summary)\s*", "", text, flags=re.IGNORECASE).strip() or text
        await _do_query(update, chat_id, user.id, query)


# ---------------------------------------------------------------------------
# Обработчики join/leave
# ---------------------------------------------------------------------------

async def handle_chat_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_member = update.chat_member
    if not chat_member:
        return

    chat_id = chat_member.chat.id
    if not db_chats.chat_get(chat_id):
        return

    user   = chat_member.new_chat_member.user
    status = chat_member.new_chat_member.status

    if status in ("member", "administrator", "creator"):
        db_members.member_upsert(chat_id, user.id, user.username, user.first_name, user.last_name)
        logger.debug(f"Member joined: {user.id} in chat {chat_id}")
    elif status in ("left", "kicked", "banned", "restricted"):
        db_members.member_deactivate(chat_id, user.id)
        logger.debug(f"Member left: {user.id} in chat {chat_id}")


# ---------------------------------------------------------------------------
# /start
# ---------------------------------------------------------------------------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(
        update,
        "Привет! Я бот для анализа истории чатов.\n\n"
        "Доступные команды:\n"
        "  /chatlist — список доступных чатов\n"
        "  /changechat <username> — выбрать активный чат\n"
        "  /period [period_text] — показать/задать период по умолчанию\n\n"
        "После выбора чата просто пиши текстовый запрос в личке.\n"
        "В группе обращайся ко мне через @упоминание.",
    )


# ---------------------------------------------------------------------------
# /chatlist
# ---------------------------------------------------------------------------

async def _do_chatlist(update: Update) -> None:
    chats = db_chats.chats_list()
    if not chats:
        await _reply(update, "Нет зарегистрированных чатов.")
        return
    lines = ["Зарегистрированные чаты:"]
    for chat in chats:
        username = chat.get("username") or "—"
        title    = chat.get("title") or "без названия"
        lines.append(f"  {username} — {title}")
    await _reply(update, "\n".join(lines))


async def cmd_chatlist(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _do_chatlist(update)


# ---------------------------------------------------------------------------
# /changechat
# ---------------------------------------------------------------------------

async def cmd_changechat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await _reply(update, "Использование: /changechat <username>\nСписок чатов: /chatlist")
        return

    username = context.args[0].strip()
    chat = db_chats.chat_get_by_username(username)
    if not chat:
        await _reply(update, f"Чат '{username}' не найден. Используй /chatlist.")
        return

    db_chats.user_active_chat_set(update.effective_user.id, chat["chat_id"])
    title = chat.get("title") or username
    await _reply(update, f"Активный чат: {username} — {title}")


# ---------------------------------------------------------------------------
# /period и произвольные запросы в личке
# ---------------------------------------------------------------------------

async def cmd_period(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    chat_id = db_chats.user_active_chat_get(user_id)
    if not chat_id:
        await _reply(update, "Сначала выбери чат командой /changechat <username>.")
        return
    args_text = " ".join(context.args) if context.args else ""
    await _do_period(update, chat_id, user_id, args_text)


async def handle_private_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if not msg:
        return

    query_text = (msg.text or "").strip()
    if not query_text:
        return

    user_id = update.effective_user.id
    chat_id = db_chats.user_active_chat_get(user_id)
    if not chat_id:
        await _reply(update, "Сначала выбери чат командой /changechat <username>.")
        return

    await _do_query(update, chat_id, user_id, query_text)
