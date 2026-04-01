"""
Основная логика ответа на вопросы по архиву чата:
  query planning → гибридный retrieval → thread expansion → LLM synthesis.

Публичный API:
  DEFAULT_PERIOD_TEXT  — строка периода по умолчанию
  normalize_period_text(text) -> str
  resolve_period_text(text, current_period) -> (normalized_period, date_from, date_to)   (async)
  run_query(chat_id, query_text, default_period, dialog_rows) -> str   (async)
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

import db_chats
import db_embeddings
import db_members
import db_messages
import embeddings as emb
import llm
from config import cfg

DEFAULT_PERIOD_TEXT = "последние 3 месяца"

FTS_LIMIT     = cfg.bot.fts_results_limit
VEC_LIMIT     = cfg.bot.vector_results_limit
VEC_MIN_SCORE = cfg.bot.vector_min_score
MAX_CHARS     = cfg.bot.max_chars_context

def _nws(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def normalize_period_text(period_text: str) -> str:
    text = _nws(period_text)
    return text or DEFAULT_PERIOD_TEXT


def parse_period(period_text: str) -> tuple[datetime, datetime]:
    now = datetime.now(tz=timezone.utc)
    _ = period_text
    return now - timedelta(days=90), now


def _default_period_window() -> tuple[datetime, datetime]:
    now = datetime.now(tz=timezone.utc)
    return now - timedelta(days=90), now


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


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
        user_id = row.get("user_id")
        sender_tag = f"{sender} [uid={user_id}]" if user_id is not None else sender
        text   = (row.get("text") or "").strip()
        if text:
            lines.append(f"[{date_str}] {sender_tag}: {text}")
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


def _format_member_profiles(chat_id: int, rows: list[dict[str, Any]]) -> str:
    members = db_members.members_list(chat_id)
    if not members:
        return ""

    row_uids = {r.get("user_id") for r in rows if r.get("user_id") is not None}
    lines: list[str] = []
    for m in members:
        uid = m.get("user_id")
        if uid not in row_uids:
            continue
        username = m.get("username") or "—"
        first_name = m.get("first_name") or "—"
        last_name = m.get("last_name") or "—"
        lines.append(f"uid={uid} username={username} first_name={first_name} last_name={last_name}")
        if len(lines) >= 200:
            break
    return "\n".join(lines)


def _expand_search_queries(query_text: str, search_queries: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def add(q: str) -> None:
        norm = _nws(q).lower()
        if not norm or norm in seen:
            return
        seen.add(norm)
        out.append(_nws(q))

    for q in search_queries:
        add(str(q))

    ql = query_text.lower()
    if "нов" in ql and "разработ" in ql:
        for extra in (
            "присоединился к команде",
            "вышел на проект",
            "онбординг разработчика",
            "новый участник разработки",
            "подключили",
        ):
            add(extra)

    return out[:8]


_PLANNER_SYSTEM = """\
Ты — планировщик поиска по архиву Telegram-чата.
Проанализируй запрос и верни ТОЛЬКО JSON-объект без пояснений и markdown-блоков.

Поля:
- "intent": одно из:
    "list"     — перечислить конкретные объекты (PR, ссылки, решения, имена, задачи)
    "factoid"  — найти конкретный факт или ответ на вопрос
    "summary"  — краткая сводка / обзор за период
    "timeline" — хронология событий
    Если пользователь просит "в порядке появления", "по хронологии", "сначала... потом..." — выбирай "timeline".
- "period": период поиска строкой.
    Нормализованный период для отображения ("за март 2026", "последние 6 месяцев" и т.п.).
- "date_from_utc": нижняя граница периода в UTC, ISO-8601 (например "2026-03-01T00:00:00Z").
- "date_to_utc": верхняя граница периода в UTC, ISO-8601 (например "2026-04-01T00:00:00Z").
    Если в запросе период не указан — используй текущий период пользователя: {current_period}
- "search_queries": массив 1-3 поисковых запросов для семантического и полнотекстового поиска.
    Используй разные формулировки одного смысла, синонимы, аббревиатуры.
- "notes": одна строка — подсказка финальному LLM: что именно искать, как отвечать, на что обратить внимание.
- "use_dialog_context": true/false — нужно ли учитывать предыдущие реплики этого пользователя для ответа на текущий запрос.

Пример:
{"intent":"list","period":"последние 6 месяцев","date_from_utc":"2025-10-01T00:00:00Z",\
"date_to_utc":"2026-04-01T00:00:00Z","search_queries":["PR pull request","github pull","пул реквест"],\
"notes":"перечислять только ссылки вида github.com/.../pull/..., не коммиты и не документы","use_dialog_context":false}\
"""


_PERIOD_SYSTEM = """\
Ты — нормализатор периода для поиска по архиву Telegram.
Верни ТОЛЬКО JSON:
- "period": нормализованный текст периода на русском.
- "date_from_utc": ISO-8601 UTC lower bound.
- "date_to_utc": ISO-8601 UTC upper bound.

Текущее время (UTC): {now_utc}
Период по умолчанию пользователя: {current_period}
"""


def _format_dialog_rows_for_planner(dialog_rows: list[dict[str, Any]] | None, *, max_rows: int = 14) -> str:
    if not dialog_rows:
        return ""
    lines: list[str] = []
    for row in dialog_rows[-max_rows:]:
        role = str(row.get("role") or "?")
        row_id = row.get("id")
        reply_to = row.get("reply_to_id")
        created_at = row.get("created_at")
        created_at_str = created_at.strftime("%Y-%m-%d %H:%M") if created_at else "?"
        msg = _nws(str(row.get("message_text") or ""))
        if len(msg) > 500:
            msg = msg[:500] + "..."
        lines.append(f"[{created_at_str}] id={row_id} role={role} reply_to={reply_to}: {msg}")
    return "\n".join(lines)


def _format_dialog_rows_for_answer(dialog_rows: list[dict[str, Any]] | None, *, max_rows: int = 8) -> str:
    if not dialog_rows:
        return ""
    lines: list[str] = []
    for row in dialog_rows[-max_rows:]:
        role = str(row.get("role") or "?")
        created_at = row.get("created_at")
        created_at_str = created_at.strftime("%Y-%m-%d %H:%M") if created_at else "?"
        msg = _nws(str(row.get("message_text") or ""))
        if len(msg) > 1200:
            msg = msg[:1200] + "..."
        lines.append(f"[{created_at_str}] {role}: {msg}")
    return "\n".join(lines)


async def resolve_period_text(period_text: str, current_period: str = DEFAULT_PERIOD_TEXT) -> tuple[str, datetime, datetime]:
    now_utc = datetime.now(tz=timezone.utc)
    messages = [
        {
            "role": "system",
            "content": _PERIOD_SYSTEM.format(now_utc=now_utc.isoformat(), current_period=_nws(current_period)),
        },
        {
            "role": "user",
            "content": f"Определи период для запроса: {_nws(period_text)}",
        },
    ]
    try:
        data = await llm.llm_request(
            messages,
            parse_json=True,
            model=cfg.ai.openrouter.planner_model,
            temperature=0.0,
        )
        if not isinstance(data, dict):
            raise ValueError("period resolver output is not a dict")
        label = _nws(str(data.get("period") or "")) or _nws(period_text) or _nws(current_period) or DEFAULT_PERIOD_TEXT
        date_from = _parse_iso_utc(data.get("date_from_utc"))
        date_to = _parse_iso_utc(data.get("date_to_utc"))
        if date_from and date_to and date_from < date_to:
            return label, date_from, date_to
    except Exception as exc:
        logger.warning("Period resolver failed ({}), using default period window", exc)

    fallback_from, fallback_to = _default_period_window()
    label = _nws(period_text) or _nws(current_period) or DEFAULT_PERIOD_TEXT
    return label, fallback_from, fallback_to


async def _plan_query(query_text: str, current_period: str, dialog_context: str) -> dict:
    system = _PLANNER_SYSTEM.replace("{current_period}", current_period)
    system += f"\nТекущее время (UTC): {datetime.now(tz=timezone.utc).isoformat()}\n"
    if dialog_context:
        system += (
            "\n\nКонтекст диалога пользователя (хронология + reply_to) дан ниже. "
            "Если текущий вопрос зависит от него (уточнение, местоимения, 'их', 'это', "
            "'как их зовут', 'а что потом') — выстави use_dialog_context=true.\n"
        )
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"Контекст диалога пользователя:\n{dialog_context}\n\n"
                f"Текущий запрос:\n{query_text}"
            ) if dialog_context else query_text,
        },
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
    plan.setdefault("use_dialog_context", False)
    if not isinstance(plan.get("search_queries"), list):
        plan["search_queries"] = [query_text]
    plan["search_queries"] = [str(q).strip() for q in plan["search_queries"] if str(q).strip()][:3]
    if not plan["search_queries"]:
        plan["search_queries"] = [query_text]
    return plan


async def _extract_period_from_plan(plan: dict[str, Any], fallback_period: str) -> tuple[str, datetime, datetime]:
    period_text = _nws(str(plan.get("period") or "")) or _nws(fallback_period) or DEFAULT_PERIOD_TEXT
    resolved_text, resolved_from, resolved_to = await resolve_period_text(period_text, fallback_period)
    if resolved_from < resolved_to:
        return resolved_text, resolved_from, resolved_to

    date_from = _parse_iso_utc(plan.get("date_from_utc"))
    date_to = _parse_iso_utc(plan.get("date_to_utc"))
    if date_from and date_to and date_from < date_to:
        return period_text, date_from, date_to
    return period_text, *_default_period_window()


async def run_query(
    chat_id: int,
    query_text: str,
    default_period: str = DEFAULT_PERIOD_TEXT,
    dialog_rows: list[dict[str, Any]] | None = None,
) -> str:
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
    dialog_ctx_for_planner = _format_dialog_rows_for_planner(dialog_rows)
    plan = await _plan_query(query_text, default_period, dialog_ctx_for_planner)
    intent         = plan["intent"]
    period_text, date_from, date_to = await _extract_period_from_plan(plan, default_period)
    search_queries = plan["search_queries"]
    search_queries = _expand_search_queries(query_text, search_queries)
    notes          = plan.get("notes", "")
    use_dialog_context = bool(plan.get("use_dialog_context", False))

    logger.info(
        "Query plan: intent={}, period={}, from={}, to={}, use_dialog_context={}, queries={}, notes={!r}",
        intent, period_text, date_from.isoformat(), date_to.isoformat(), use_dialog_context, search_queries, notes,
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
        dynamic_fts_limit = _estimate_rows_limit(date_from, date_to, for_search=True)
        dynamic_vec_limit = min(max(dynamic_fts_limit // 2, VEC_LIMIT), 2000)

        for sq in search_queries:
            fts = db_messages.messages_search_fts_by_period(
                chat_id, sq, date_from, date_to, limit=max(FTS_LIMIT, dynamic_fts_limit),
            )
            for r in fts:
                merged.setdefault(r["message_id"], r)

            if have_embeddings:
                raw_vec = db_embeddings.embeddings_search(
                    chat_id, await emb.async_embed_text(sq), date_from, date_to, limit=dynamic_vec_limit,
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
    member_profiles = _format_member_profiles(chat_id, rows)
    chat_title   = chat.get("title") or str(chat_id)
    notes_line   = f"\nОсобое внимание: {notes}" if notes else ""
    dialog_ctx_for_answer = _format_dialog_rows_for_answer(dialog_rows) if use_dialog_context else ""

    messages_for_llm = [
        {
            "role": "system",
            "content": (
                "Ты помощник по истории Telegram-чата. "
                "Отвечай строго на основе предоставленного контекста. "
                "Если данных недостаточно, явно так и скажи.\n\n"
                "Важно: один и тот же человек может иметь разные username/first_name. "
                "Считай сообщения принадлежащими одному человеку, если совпадает uid (user_id). "
                "При перечислении людей не дублируй их по разным никам при одном uid.\n\n"
                "Важно для запросов про 'новых разработчиков':\n"
                "- НЕ считай человека новым только потому, что это его первое сообщение в периоде.\n"
                "- Считай новым только при явных признаках в сообщениях (например: 'новый разработчик', "
                "'присоединился', 'вышел на проект', 'онбординг', 'подключили').\n"
                "- Если явных признаков нет, укажи это и не добавляй человека в список.\n\n"
                "Для каждого упомянутого человека укажи имя. Используй профиль участника "
                "(first_name/last_name) и явные упоминания имени в контексте. "
                "Если имя точно восстановить нельзя, явно пиши: 'имя: не найдено'.\n\n"
                "Если пользователь просит порядок появления/хронологию — строго сортируй сущности "
                "по самой ранней подтверждаемой дате в контексте (возрастание) и не противоречь датам.\n\n"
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
                f"{('Профили участников (uid -> username/first_name/last_name):\\n' + member_profiles + '\\n\\n') if member_profiles else ''}"
                f"{('Контекст предыдущего диалога:\\n' + dialog_ctx_for_answer + '\\n\\n') if dialog_ctx_for_answer else ''}"
                f"Контекст (формат: [дата] имя [uid=ID]: текст):\n\n{context_text}\n\n"
                "Дай ответ на запрос."
            ),
        },
    ]

    logger.info("Retrieval: rows={}, context_chars={}", len(rows), len(context_text))
    answer = await llm.llm_request(messages_for_llm)
    return str(answer)
