"""
Основная логика ответа на вопросы по архиву чата:
  query planning → гибридный retrieval → thread expansion → LLM synthesis.

Публичный API:
  DEFAULT_PERIOD_TEXT  — строка периода по умолчанию
  normalize_period_text(text) -> str
  parse_period(text) -> (date_from, date_to)
  run_query(chat_id, query_text, default_period) -> str   (async)
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

import db_chats
import db_embeddings
import db_messages
import embeddings as emb
import llm
from config import cfg

DEFAULT_PERIOD_TEXT = "последние 3 месяца"

FTS_LIMIT     = cfg.bot.fts_results_limit
VEC_LIMIT     = cfg.bot.vector_results_limit
VEC_MIN_SCORE = cfg.bot.vector_min_score
MAX_CHARS     = cfg.bot.max_chars_context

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
    1: "января", 2: "февраля", 3: "марта", 4: "апреля",
    5: "мая", 6: "июня", 7: "июля", 8: "августа",
    9: "сентября", 10: "октября", 11: "ноября", 12: "декабря",
}

_ALL_TIME_PHRASES = (
    "вся история", "всю историю", "за всю историю", "вся историю",
    "все время", "всё время", "за все время", "за всё время",
    "всегда", "за всегда", "с начала", "с самого начала",
    "за весь период", "за всё", "за все", "all time", "all_time",
)


def _nws(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def normalize_period_text(period_text: str) -> str:
    t = _nws(period_text).lower().replace("ё", "е")
    if not t:
        return DEFAULT_PERIOD_TEXT

    if t in _ALL_TIME_PHRASES or any(t.startswith(p) for p in ("вся истор", "всю истор")):
        return "all_time"

    t = re.sub(r"^(за\s+)?последн(?:ие|их|ий|юю|яя|ему|его|ем)\s+", "последние ", t)
    t = re.sub(r"^последние\s+недел(?:ю|ь)$", "последние 7 дней", t)
    t = re.sub(r"^последние\s+месяц$",         "последние 30 дней", t)
    t = re.sub(r"^последние\s+год$",            "последние 365 дней", t)
    t = re.sub(r"^последние\s+день$",           "последние 1 дней", t)

    month_match = re.fullmatch(
        r"(?:за\s+)?([а-я]+)\s+(\d{4})(?:\s*г(?:\.|од|ода)?)?", t,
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


def parse_period(period_text: str) -> tuple[datetime, datetime]:
    now = datetime.now(tz=timezone.utc)
    t = normalize_period_text(period_text)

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
            d_to = datetime(year + 1, 1, 1, tzinfo=timezone.utc) if month == 12 \
                else datetime(year, month + 1, 1, tzinfo=timezone.utc)
            return d_from, d_to

    m = re.fullmatch(r"(\d{4})\s+год", t)
    if m:
        year = int(m.group(1))
        return datetime(year, 1, 1, tzinfo=timezone.utc), datetime(year + 1, 1, 1, tzinfo=timezone.utc)

    if t == "вчера":
        yesterday = (now - timedelta(days=1)).date()
        d_from = datetime(yesterday.year, yesterday.month, yesterday.day, tzinfo=timezone.utc)
        return d_from, d_from + timedelta(days=1)

    return now - timedelta(days=90), now


def _estimate_rows_limit(date_from: datetime, date_to: datetime, *, for_search: bool) -> int:
    hours = max((date_to - date_from).total_seconds() / 3600.0, 1.0)
    if for_search:
        return min(max(int(hours * 2), FTS_LIMIT), 5000)
    return min(max(int(hours * 10), 1000), 50000)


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


async def run_query(chat_id: int, query_text: str, default_period: str = DEFAULT_PERIOD_TEXT) -> str:
    """
    Выполняет полный pipeline: planning → retrieval → LLM synthesis.
    Возвращает строку с ответом (Telegram HTML) или сообщение об ошибке.
    """
    query_text = _nws(query_text)
    if not query_text:
        return "Пустой запрос."

    chat = db_chats.chat_get(chat_id)
    if not chat:
        return f"Чат {chat_id} не зарегистрирован."

    # --- Query planning ---
    plan           = await _plan_query(query_text, default_period)
    intent         = plan["intent"]
    period_text    = plan["period"]
    search_queries = plan["search_queries"]
    notes          = plan.get("notes", "")
    date_from, date_to = parse_period(period_text)

    logger.info(
        "Query plan: intent={}, period={}, queries={}, notes={!r}",
        intent, period_text, search_queries, notes,
    )

    # --- Retrieval ---
    rows: list[dict[str, Any]]
    if intent == "summary":
        rows = db_messages.messages_get_by_period(
            chat_id, date_from, date_to,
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

        if len(rows) < 30:
            period_rows = db_messages.messages_get_by_period(
                chat_id, date_from, date_to,
                limit=_estimate_rows_limit(date_from, date_to, for_search=False),
            )
            for r in period_rows:
                merged.setdefault(r["message_id"], r)
            rows = sorted(merged.values(), key=lambda r: r["date"])

    if not rows:
        return f"Сообщений за период '{period_text}' не найдено."

    # --- Thread expansion ---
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
    notes_line   = f"\nОсобое внимание: {notes}" if notes else ""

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
    return str(answer)
