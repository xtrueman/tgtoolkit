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
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from telegram import Update
from telegram.ext import ContextTypes

import db_chats
import db_embeddings
import db_members
import db_messages
import embeddings as emb
import llm
import tg_utils
from config import cfg

MAX_CHARS      = cfg.bot.max_chars_context
FTS_LIMIT      = cfg.bot.fts_results_limit
VEC_LIMIT      = cfg.bot.vector_results_limit
VEC_MIN_SCORE  = cfg.bot.vector_min_score
DEFAULT_PERIOD_TEXT = "последние 3 месяца"

# Таймаут ожидания всех элементов media group (секунды)
MEDIA_GROUP_WAIT = 0.5

# Буфер для группировки media group сообщений
_pending_groups: dict[str, list] = {}
_pending_tasks: dict[str, asyncio.Task] = {}

_MONTH_NAME_TO_NUM = {
    "январь": 1, "января": 1,
    "февраль": 2, "февраля": 2,
    "март": 3, "марта": 3,
    "апрель": 4, "апреля": 4,
    "май": 5, "мая": 5,
    "июнь": 6, "июня": 6,
    "июль": 7, "июля": 7,
    "август": 8, "августа": 8,
    "сентябрь": 9, "сентября": 9,
    "октябрь": 10, "октября": 10,
    "ноябрь": 11, "ноября": 11,
    "декабрь": 12, "декабря": 12,
}
_MONTH_NUM_TO_GENITIVE = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}


# ---------------------------------------------------------------------------
# Форматирование сообщений для LLM
# ---------------------------------------------------------------------------

def _format_messages(rows: list[dict[str, Any]]) -> str:
    lines = []
    for row in rows:
        date_str = row["date"].strftime("%Y-%m-%d %H:%M") if row.get("date") else "?"
        sender = row.get("username") or row.get("first_name") or "Unknown"
        text   = (row.get("text") or "").strip()
        if text:
            lines.append(f"[{date_str}] {sender}: {text}")
    return "\n".join(lines)


def _trim_context(text: str) -> str:
    """Обрезает контекст до MAX_CHARS символов, сохраняя целые строки."""
    if len(text) <= MAX_CHARS:
        return text
    lines = text.splitlines()
    result, total = [], 0
    for line in lines:
        if total + len(line) + 1 > MAX_CHARS:
            break
        result.append(line)
        total += len(line) + 1
    return "\n".join(result)


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


_ALL_TIME_PHRASES = (
    "вся история", "всю историю", "за всю историю", "вся историю",
    "все время", "всё время", "за все время", "за всё время",
    "всегда", "за всегда", "с начала", "с самого начала",
    "за весь период", "за всё", "за все", "all time", "all_time",
)


def _normalize_period_text(period_text: str) -> str:
    t = _normalize_ws(period_text).lower().replace("ё", "е")
    if not t:
        return DEFAULT_PERIOD_TEXT

    if t in _ALL_TIME_PHRASES or any(t.startswith(p) for p in ("вся истор", "всю истор")):
        return "all_time"

    t = re.sub(r"^(за\s+)?последн(?:ие|их|ий|юю|яя|ему|его|ем)\s+", "последние ", t)

    # "последнюю неделю" → "последние 7 дней" и т.п. (после нормализации префикса)
    t = re.sub(r"^последние\s+недел(?:ю|ь)$", "последние 7 дней", t)
    t = re.sub(r"^последние\s+месяц$",         "последние 30 дней", t)
    t = re.sub(r"^последние\s+год$",            "последние 365 дней", t)
    t = re.sub(r"^последние\s+день$",           "последние 1 дней", t)

    month_match = re.fullmatch(
        r"(?:за\s+)?([а-я]+)\s+(\d{4})(?:\s*г(?:\.|од|ода)?)?",
        t,
    )
    if month_match:
        month_raw = month_match.group(1)
        year = int(month_match.group(2))
        month = _MONTH_NAME_TO_NUM.get(month_raw)
        if month:
            return f"{_MONTH_NUM_TO_GENITIVE[month]} {year} года"

    year_match = re.fullmatch(r"(?:за\s+)?(\d{4})(?:\s*г(?:\.|од|ода)?)?", t)
    if year_match:
        return f"{year_match.group(1)} год"

    unit_match = re.fullmatch(
        r"(?:за\s+)?(\d+)\s*(час(?:а|ов)?|день|дня|дней|недел(?:я|и|ь)|месяц(?:а|ев)?|год(?:а|ов)?)",
        t,
    )
    if unit_match:
        qty = int(unit_match.group(1))
        unit = unit_match.group(2)
        if unit.startswith("час"):
            u = "часов"
        elif unit.startswith("д"):
            u = "дней"
        elif unit.startswith("нед"):
            u = "недель"
        elif unit.startswith("месяц"):
            u = "месяцев"
        else:
            u = "лет"
        return f"последние {qty} {u}"

    if t == "вчера":
        return "вчера"

    if t.startswith("за "):
        t = t[3:].strip()
    return t or DEFAULT_PERIOD_TEXT


def _parse_period(period_text: str) -> tuple[datetime, datetime]:
    now = datetime.now(tz=timezone.utc)
    t = _normalize_period_text(period_text)

    if t == "all_time":
        return datetime(2000, 1, 1, tzinfo=timezone.utc), now

    m = re.fullmatch(r"последние\s+(\d+)\s+часов", t)
    if m:
        return now - timedelta(hours=int(m.group(1))), now

    m = re.fullmatch(r"последние\s+(\d+)\s+дней", t)
    if m:
        return now - timedelta(days=int(m.group(1))), now

    m = re.fullmatch(r"последние\s+(\d+)\s+недель", t)
    if m:
        return now - timedelta(days=7 * int(m.group(1))), now

    m = re.fullmatch(r"последние\s+(\d+)\s+месяцев", t)
    if m:
        return now - timedelta(days=30 * int(m.group(1))), now

    m = re.fullmatch(r"последние\s+(\d+)\s+лет", t)
    if m:
        return now - timedelta(days=365 * int(m.group(1))), now

    m = re.fullmatch(r"([а-я]+)\s+(\d{4})\s+года", t)
    if m:
        month = _MONTH_NAME_TO_NUM.get(m.group(1))
        year = int(m.group(2))
        if month:
            d_from = datetime(year, month, 1, tzinfo=timezone.utc)
            if month == 12:
                d_to = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
            else:
                d_to = datetime(year, month + 1, 1, tzinfo=timezone.utc)
            return d_from, d_to

    m = re.fullmatch(r"(\d{4})\s+год", t)
    if m:
        year = int(m.group(1))
        return (
            datetime(year, 1, 1, tzinfo=timezone.utc),
            datetime(year + 1, 1, 1, tzinfo=timezone.utc),
        )

    if t == "вчера":
        yesterday = (now - timedelta(days=1)).date()
        d_from = datetime(yesterday.year, yesterday.month, yesterday.day, tzinfo=timezone.utc)
        return d_from, d_from + timedelta(days=1)

    return now - timedelta(days=90), now


def _extract_period_override(query_text: str) -> str | None:
    q = _normalize_ws(query_text).lower().replace("ё", "е")
    for phrase in _ALL_TIME_PHRASES:
        if phrase in q:
            return "all_time"
    if re.search(r"вс[юя]\s+истор", q):
        return "all_time"
    patterns = [
        r"последн(?:ие|их|ий)\s+\d+\s*(?:час(?:а|ов)?|день|дня|дней|недел(?:я|и|ь)|месяц(?:а|ев)?|год(?:а|ов)?)",
        r"(?:за\s+)?\d+\s*(?:час(?:а|ов)?|день|дня|дней|недел(?:я|и|ь)|месяц(?:а|ев)?|год(?:а|ов)?)",
        r"(?:за\s+)?\d{4}(?:\s*г(?:\.|од|ода)?)?",
    ]
    for pattern in patterns:
        m = re.search(pattern, q)
        if m:
            return _normalize_period_text(m.group(0))

    month_pattern = r"(?:за\s+)?([а-я]+)\s+(\d{4})(?:\s*г(?:\.|од|ода)?)?"
    m = re.search(month_pattern, q)
    if m and m.group(1) in _MONTH_NAME_TO_NUM:
        return _normalize_period_text(m.group(0))
    return None


def _estimate_rows_limit(date_from: datetime, date_to: datetime, *, for_search: bool) -> int:
    hours = max((date_to - date_from).total_seconds() / 3600.0, 1.0)
    if for_search:
        return min(max(int(hours * 2), FTS_LIMIT), 5000)
    return min(max(int(hours * 10), 1000), 50000)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_active_chat(user_id: int) -> int | None:
    return db_chats.user_active_chat_get(user_id)


async def _reply(update: Update, text: str) -> None:
    await update.message.reply_text(text, parse_mode=None)


async def _reply_html(update: Update, text: str) -> None:
    """Отправить ответ с HTML-форматированием. Длинные сообщения разбиваются на части."""
    limit = 4096
    parts = []
    while len(text) > limit:
        split_at = text.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = limit
        parts.append(text[:split_at])
        text = text[split_at:].lstrip("\n")
    parts.append(text)

    for part in parts:
        try:
            await update.message.reply_text(part, parse_mode="HTML")
        except Exception:
            await update.message.reply_text(part, parse_mode=None)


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


def _get_user_period(chat_id: int, user_id: int) -> str:
    period = db_members.member_get_period(chat_id, user_id)
    if not period:
        return DEFAULT_PERIOD_TEXT
    return _normalize_period_text(period)


def _is_summary_like_query(query: str) -> bool:
    q = query.lower()
    return bool(re.search(r"(сводк|саммар|summary|кратк|обзор|итог)", q))


_PLANNER_SYSTEM = """\
Ты — планировщик поиска по архиву Telegram-чата.
Проанализируй запрос и верни ТОЛЬКО JSON-объект без пояснений и markdown-блоков.

Поля:
- "intent": одно из:
    "list"     — перечислить конкретные объекты (PR, ссылки, решения, имена, задачи)
    "factoid"  — найти конкретный факт или ответ на вопрос
    "summary"  — краткая сводка / обзор за период
    "timeline" — хронология событий
- "period": период поиска строкой.
    Если в запросе явно указано "вся история" / "за всё время" / "с самого начала" — верни "all_time".
    Если период указан иначе — извлеки его точно ("последние 6 месяцев", "март 2026", "2026 год" и т.п.).
    Если период не указан — используй текущий период пользователя: {current_period}
- "search_queries": массив 1-3 поисковых запросов для семантического и полнотекстового поиска.
    Используй разные формулировки одного смысла, синонимы, аббревиатуры.
- "notes": одна строка — подсказка финальному LLM: что именно искать, как отвечать, на что обратить внимание.

Пример:
{"intent":"list","period":"all_time","search_queries":["PR pull request","github pull","пул реквест"],\
"notes":"перечислять только ссылки вида github.com/.../pull/..., не коммиты и не документы"}\
"""


async def _plan_query(query_text: str, current_period: str) -> dict:
    system = _PLANNER_SYSTEM.replace("{current_period}", current_period)
    messages = [
        {"role": "system", "content": system},
        {"role": "user",   "content": query_text},
    ]
    try:
        plan = await llm.llm_request(
            messages,
            parse_json=True,
            model=cfg.ai.openrouter.planner_model,
            temperature=0.0,
        )
        if not isinstance(plan, dict):
            raise ValueError("plan is not a dict")
    except Exception as exc:
        logger.warning("Query planner failed ({}), using fallback plan", exc)
        plan = {}

    plan.setdefault("intent", "factoid")
    plan.setdefault("period", current_period)
    plan.setdefault("search_queries", [query_text])
    plan.setdefault("notes", "")
    if not isinstance(plan.get("search_queries"), list) or not plan["search_queries"]:
        plan["search_queries"] = [query_text]
    return plan


async def _do_period(update: Update, chat_id: int, user_id: int, args_text: str) -> None:
    args_text = _normalize_ws(args_text)
    if not args_text:
        current = _get_user_period(chat_id, user_id)
        await _reply(update, f"Текущий период: {current}")
        return

    normalized = _normalize_period_text(args_text)
    db_members.member_set_period(chat_id, user_id, normalized)
    date_from, date_to = _parse_period(normalized)
    await _reply(
        update,
        (
            f"Период сохранен: {normalized}\n"
            f"Диапазон: {date_from.strftime('%Y-%m-%d')} .. {date_to.strftime('%Y-%m-%d')}"
        ),
    )


async def _do_query(
    update: Update,
    chat_id: int,
    user_id: int,
    query_text: str,
) -> None:
    query_text = _normalize_ws(query_text)
    if not query_text:
        await _reply(update, "Напиши запрос. Например: Какие возражения были при переходе на ORM?")
        return

    chat = db_chats.chat_get(chat_id)
    if not chat:
        await _reply(update, f"Чат {chat_id} не зарегистрирован.")
        return

    current_period = _get_user_period(chat_id, user_id)

    # --- Query planning ---
    plan           = await _plan_query(query_text, current_period)
    intent         = plan["intent"]
    period_text    = plan["period"]
    search_queries = plan["search_queries"]
    notes          = plan.get("notes", "")
    date_from, date_to = _parse_period(period_text)

    logger.info(
        "Query plan: intent={}, period={}, queries={}, notes={!r}",
        intent, period_text, search_queries, notes,
    )

    # --- Retrieval ---
    rows: list[dict[str, Any]]
    if intent == "summary":
        rows = db_messages.messages_get_by_period(
            chat_id,
            date_from,
            date_to,
            limit=_estimate_rows_limit(date_from, date_to, for_search=False),
        )
    else:
        have_embeddings = db_embeddings.embeddings_count(chat_id) > 0
        merged: dict[int, dict[str, Any]] = {}

        for sq in search_queries:
            fts = db_messages.messages_search_fts_by_period(
                chat_id, sq, date_from, date_to, limit=FTS_LIMIT,
            )
            for r in fts:
                merged.setdefault(r["message_id"], r)

            if have_embeddings:
                raw_vec = db_embeddings.embeddings_search(
                    chat_id, await emb.async_embed_text(sq), date_from, date_to, limit=VEC_LIMIT,
                )
                filtered = [r for r in raw_vec if float(r.get("score") or 0) >= VEC_MIN_SCORE]
                logger.debug("sq={!r}: fts={}, vec raw={} filtered={}", sq, len(fts), len(raw_vec), len(filtered))
                for r in filtered:
                    merged.setdefault(r["message_id"], r)

        rows = sorted(merged.values(), key=lambda r: r["date"])

        if not have_embeddings and len(rows) < 30:
            period_rows = db_messages.messages_get_by_period(
                chat_id, date_from, date_to,
                limit=_estimate_rows_limit(date_from, date_to, for_search=False),
            )
            for r in period_rows:
                merged.setdefault(r["message_id"], r)
            rows = sorted(merged.values(), key=lambda r: r["date"])

    if not rows:
        await _reply(update, f"Сообщений за период '{period_text}' не найдено.")
        return

    # --- Thread expansion (только для не-summary) ---
    if intent != "summary":
        found_ids  = [r["message_id"] for r in rows]
        thread_map = {r["message_id"]: r for r in rows}
        added      = 0
        for row in db_messages.messages_get_thread_context(chat_id, found_ids):
            if row["message_id"] not in thread_map:
                thread_map[row["message_id"]] = row
                added += 1
        if added:
            rows = sorted(thread_map.values(), key=lambda r: r["date"])
            logger.debug("Thread expansion: +{} messages, total {}", added, len(rows))

    context_text = _trim_context(_format_messages(rows))
    chat_title   = chat.get("title") or str(chat_id)

    notes_line = f"\nОсобое внимание: {notes}" if notes else ""

    messages_for_llm = [
        {
            "role": "system",
            "content": (
                "Ты помощник по истории Telegram-чата. "
                "Отвечай строго на основе предоставленного контекста. "
                "Если данных недостаточно, явно так и скажи.\n\n"
                "Форматируй ответ в Telegram HTML. Доступные теги:\n"
                "  <b>жирный</b>, <i>курсив</i>, <code>код</code>, <u>подчёркнутый</u>\n"
                "  <blockquote>цитата</blockquote> — для дословного цитирования из контекста.\n"
                "Не используй markdown (* ** # [ ] и т.д.) — только HTML-теги выше."
            ),
        },
        {
            "role": "user",
            "content": (
                f'Чат: "{chat_title}"\n'
                f"Период: {period_text}\n"
                f"Запрос: {query_text}{notes_line}\n\n"
                f"Контекст (формат: [дата] имя: текст):\n\n{context_text}\n\n"
                "Дай ответ на запрос."
            ),
        },
    ]

    logger.info("Retrieval: rows={}, context_chars={}", len(rows), len(context_text))
    answer = await llm.llm_request(messages_for_llm)
    await _reply_html(update, str(answer))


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

    media_items = [
        {'message_id': m.message_id, 'media_type': tg_utils.extract_media_type(m)}
        for m in messages
    ]
    extra_data = {'media_group': media_items}

    # Текст с форматированием: первый элемент с text/caption, иначе fallback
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
        media_type          = tg_utils.extract_media_type(first),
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

    # Всегда обновляем участника
    db_members.member_upsert(
        chat_id,
        user.id,
        user.username,
        user.first_name,
        user.last_name,
    )

    # Сервисные сообщения не сохраняем
    if tg_utils.is_service_message(msg):
        return

    # Сохраняем сообщение в БД
    if msg.media_group_id:
        # Media group — буферизуем, схлопываем после получения всех элементов
        await _buffer_media_group(msg, chat_id)
    else:
        msg_text    = tg_utils.extract_post_text_markdown(msg)
        media_type  = tg_utils.extract_media_type(msg)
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

    # Реагируем только на @mention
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
    chat_id = _get_active_chat(user_id)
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
    chat_id = _get_active_chat(user_id)
    if not chat_id:
        await _reply(update, "Сначала выбери чат командой /changechat <username>.")
        return

    await _do_query(update, chat_id, user_id, query_text)
