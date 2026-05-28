"""Универсальная генерация ответа для личного talkbot."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

import db_embeddings
import db_personal_messages
import embeddings
import llm
from config import cfg


def _summary_context_cfg() -> tuple[Path, str, str]:
    talkbot_cfg = cfg.get("talkbot", {})
    summary_dir = Path(str(talkbot_cfg.get("summary_dir") or "data"))
    if not summary_dir.is_absolute():
        summary_dir = Path(__file__).resolve().parent.parent.parent / summary_dir
    summary_prefix = str(talkbot_cfg.get("summary_prefix") or "summary")
    style_prefix = str(talkbot_cfg.get("style_prefix") or "mystyle")
    return summary_dir.resolve(), summary_prefix, style_prefix


def _read_context_file(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


def _build_context_payload(telegram_id: int) -> dict[str, str]:
    summary_dir, summary_prefix, style_prefix = _summary_context_cfg()
    summary_path = summary_dir / f"{summary_prefix}_{telegram_id}.md"
    style_path = summary_dir / f"{style_prefix}_{telegram_id}.md"
    return {
        "summary": _read_context_file(summary_path),
        "style": _read_context_file(style_path),
    }


def _vector_context_cfg() -> tuple[int, float, int]:
    talkbot_cfg = cfg.get("talkbot", {})
    top_k = int(talkbot_cfg.get("vector_top_k") or 12)
    min_score = float(talkbot_cfg.get("vector_min_score") or 0.30)
    neighbor_radius = int(talkbot_cfg.get("vector_context_radius") or 2)
    if top_k <= 0:
        top_k = 12
    if min_score < 0:
        min_score = 0.0
    if min_score > 1:
        min_score = 1.0
    if neighbor_radius < 0:
        neighbor_radius = 0
    return top_k, min_score, neighbor_radius


def _format_history(dialog_rows: list[dict[str, object]]) -> str:
    if not dialog_rows:
        return ""
    lines: list[str] = []
    for row in dialog_rows:
        created_at = row.get("created_at")
        created_txt = created_at.strftime("%Y-%m-%d %H:%M") if isinstance(created_at, datetime) else ""
        role = str(row.get("role") or "").lower()
        if role == "bot":
            speaker = "owner"
        elif role == "user":
            speaker = "partner"
        else:
            speaker = role or "unknown"
        text = str(row.get("message_text") or "").strip()
        if not text:
            continue
        lines.append(f"[{created_txt}] {speaker}: {text}")
    return "\n".join(lines)


def _format_vector_context_rows(rows: list[dict[str, object]]) -> str:
    if not rows:
        return ""
    lines: list[str] = []
    for row in rows:
        created_at = row.get("created_at")
        created_txt = created_at.strftime("%Y-%m-%d %H:%M") if isinstance(created_at, datetime) else ""
        role = str(row.get("role") or "").lower()
        speaker = "owner" if role == "bot" else "partner"
        text = str(row.get("message_text") or "").strip()
        if not text:
            continue
        score = row.get("vector_score")
        prefix = f"{score:.2f} | " if isinstance(score, (float, int)) else ""
        telegram_id = str(row.get("telegram_id") or "")
        lines.append(f"[{created_txt}] ({telegram_id}) {speaker}: {prefix}{text}")
    return "\n".join(lines)


def _history_role_to_llm(role: str) -> str:
    return "assistant" if role == "bot" else "user"


def _as_llm_history_messages(dialog_rows: list[dict[str, object]]) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for row in dialog_rows:
        created_at = row.get("created_at")
        created_txt = created_at.strftime("%Y-%m-%d %H:%M") if isinstance(created_at, datetime) else ""
        role = str(row.get("role") or "").lower()
        text = str(row.get("message_text") or "").strip()
        if not text:
            continue
        content = f"{created_txt}: {text}" if created_txt else text
        messages.append(
            {
                "role": _history_role_to_llm(role),
                "content": content,
            },
        )
    return messages


def _query_type(query: str) -> str:
    normalized = (query or "").strip().lower()
    if not normalized:
        return "general"
    if re.search(
        r"\b(план|планы|чем\s+занимаешься|что\s+делаешь|"
        r"как\s+прош(ел|лa)\s+день|как\s+сегодня|что\s+произойдет|"
        r"чем\s+ты|чем\s+занима|что\s+сегодня|статус)",
        normalized,
    ):
        return "status_check"
    return "general"


async def _build_vector_context(chat_id: int, query: str) -> list[dict[str, object]]:
    top_k, min_score, radius = _vector_context_cfg()
    query_vec = await embeddings.async_embed_text(query)
    raw_hits = db_embeddings.personal_embeddings_search(
        chat_id=chat_id,
        query_embedding=query_vec,
        limit=top_k,
    )
    if not raw_hits:
        return []

    by_entry_id: dict[int, dict[str, object]] = {}
    relevant_ids: list[int] = []
    for hit in raw_hits:
        score = float(hit.get("score") or 0.0)
        if score < min_score:
            continue
        entry_id = hit.get("id")
        if not isinstance(entry_id, int):
            continue
        row: dict[str, object] = dict(hit)
        row["id"] = int(entry_id)
        row["vector_score"] = score
        by_entry_id[int(entry_id)] = row
        relevant_ids.append(int(entry_id))

    if not by_entry_id:
        return []

    related: dict[int, dict[str, object]] = {}
    for entry_id in relevant_ids:
        nearby_rows = db_personal_messages.personal_messages_get_nearby_rows(chat_id, entry_id, radius=radius)
        for row in nearby_rows:
            rid = row.get("id")
            if isinstance(rid, int):
                related[int(rid)] = row
        hit_row = by_entry_id.get(entry_id)
        if not hit_row:
            continue
        reply_to_id = hit_row.get("reply_to_id")
        if isinstance(reply_to_id, int):
            parent = db_personal_messages.personal_message_get_by_id(reply_to_id)
            if parent and isinstance(parent.get("id"), int):
                related[int(parent["id"])] = parent
    children = db_personal_messages.personal_messages_get_children(chat_id, relevant_ids)
    for child in children:
        cid = child.get("id")
        if isinstance(cid, int):
            related[int(cid)] = child

    for item in by_entry_id.values():
        related[int(item["id"])] = item

    result = list(related.values())
    result.sort(key=lambda item: (item["created_at"], item["id"]))
    return result


async def _build_prompt(
    query: str,
    history_rows: list[dict[str, object]],
    default_telegram_id: int,
    template_name: str,
    *,
    chat_id: int,
    query_from: str = "partner",
) -> list[dict[str, str]]:
    prompt_path = Path(__file__).resolve().parent.parent.parent / "config" / template_name
    context_payload = _build_context_payload(
        int(history_rows[0]["telegram_id"]) if history_rows else int(default_telegram_id)
    )
    context_text = _format_history(history_rows)
    detected_query_type = _query_type(query)
    history_messages = _as_llm_history_messages(history_rows)
    if detected_query_type == "status_check":
        history_messages = []
    vector_rows = await _build_vector_context(chat_id, query)
    vector_text = _format_vector_context_rows(vector_rows)

    if not prompt_path.exists():
        raise RuntimeError(f"Talkbot prompt template not found: {prompt_path}")
    prompt_env = Environment(
        loader=FileSystemLoader(str(prompt_path.parent)),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = prompt_env.get_template(prompt_path.name)
    module = template.make_module(
        {
            "query": query,
            "query_from": query_from,
            "summary": context_payload.get("summary", ""),
            "style": context_payload.get("style", ""),
            "history": context_text,
            "has_history": bool(context_text),
            "history_has_owner_messages": "owner" in context_text,
            "history_has_partner_messages": "partner" in context_text,
            "vector_context": vector_text,
            "vector_count": len(vector_rows),
        }
    )
    system_prompt = str(module.system_prompt()).strip()
    user_content = str(
        module.user_prompt(
            query,
            context_payload.get("summary", ""),
            context_payload.get("style", ""),
            "",
            bool(history_messages),
            query_from,
            detected_query_type,
            vector_text,
            bool(vector_text),
            len(vector_rows),
        ),
    ).strip()
    history_intro = (
        "История диалога передана отдельными сообщениями в формате ролей: "
        "owner -> assistant, partner -> user."
        if history_messages
        else ""
    )
    vector_intro = (
        "Найденный векторный контекст передаётся отдельными сообщениями `system`."
        if vector_text
        else ""
    )

    extra_messages = []
    if history_intro:
        extra_messages.append({"role": "system", "content": history_intro})
    if vector_intro:
        extra_messages.append({"role": "system", "content": vector_intro})

    return [
        {"role": "system", "content": system_prompt},
        *extra_messages,
        *history_messages,
        {"role": "user", "content": user_content},
    ]


async def build_prompt(
    query: str,
    history_rows: list[dict[str, object]],
    telegram_id: int,
    template_name: str,
    *,
    chat_id: int,
    query_from: str = "partner",
) -> list[dict[str, str]]:
    return await _build_prompt(
        query=query,
        history_rows=history_rows,
        default_telegram_id=int(telegram_id),
        template_name=template_name,
        chat_id=chat_id,
        query_from=query_from,
    )


def format_prompt_for_print(messages: list[dict[str, str]]) -> str:
    return json.dumps(messages, ensure_ascii=False, indent=2)


async def generate_talkbot_answer(
    query: str,
    history_rows: list[dict[str, object]],
    *,
    telegram_id: int,
    chat_id: int,
    model: str,
    prompt_template: str,
    query_from: str = "partner",
) -> str:
    request_messages = await _build_prompt(
        query=query,
        history_rows=history_rows,
        default_telegram_id=int(telegram_id),
        template_name=prompt_template,
        chat_id=chat_id,
        query_from=query_from,
    )
    return await llm.llm_request(
        messages=request_messages,
        parse_json=False,
        temperature=cfg.ai.openrouter.temperature,
        model=model,
    )
