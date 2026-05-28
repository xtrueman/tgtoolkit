"""Универсальная генерация ответа для личного talkbot."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from loguru import logger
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
    neighbor_radius = int(talkbot_cfg.get("vector_context_radius") or 1)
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


def _dedupe_context_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    by_id: dict[int, dict[str, object]] = {}
    for row in rows:
        row_id = row.get("id")
        if isinstance(row_id, int):
            by_id[row_id] = row
    return sorted(by_id.values(), key=lambda item: (item["created_at"], item["id"]))


def _media_group_size(row: dict[str, object]) -> int:
    extra_data = row.get("extra_data")
    if not isinstance(extra_data, dict):
        return 0
    media_group = extra_data.get("media_group")
    if not isinstance(media_group, list):
        return 0
    return len(media_group)


def _media_context_label(media_type: str | None) -> str:
    if media_type == "photo":
        return "Картинка"
    if media_type == "video":
        return "Видео"
    if media_type == "document":
        return "Документ"
    if media_type == "audio":
        return "Аудиофайл"
    if media_type == "voice":
        return "Аудиособщение"
    if media_type == "video_note":
        return "Видеособщение"
    if media_type == "sticker":
        return "Стикер"
    return "Медиа"


def _plural_media_group_label(media_type: str) -> str:
    if media_type == "photo":
        return "картинок"
    if media_type == "video":
        return "видео"
    if media_type == "document":
        return "документов"
    if media_type in ("audio", "voice", "video_note"):
        return "сообщений"
    return "элементов"


def _strip_transcription_prefix(text: str) -> str:
    if not text:
        return ""
    normalized = text.strip()
    idx = normalized.find(":")
    if idx < 0:
        return ""
    return normalized[idx + 1 :].strip()


def _format_media_message_text(row: dict[str, object], fallback_text: str) -> str:
    media_type = row.get("media_type")
    if media_type is None and fallback_text == "Медиа":
        return "[Медиа]"
    if media_type is None:
        return fallback_text

    media_type_str = str(media_type)
    is_audio_like = media_type_str in ("voice", "video_note", "audio")
    has_group = bool(row.get("has_media_group"))
    if has_group:
        group_size = _media_group_size(row)
        if group_size > 1:
            media_unit = _plural_media_group_label(media_type_str)
            return f"[Группа из {group_size}-х {media_unit}]"

    label = f"[{_media_context_label(media_type_str)}]"
    transcription = _strip_transcription_prefix(fallback_text)
    if is_audio_like and transcription:
        lowercase = transcription.lower()
        if "распознавание не удалось" not in lowercase and "ошибка" not in lowercase:
            return f"{label} : {transcription}"
    return label


def _format_vector_context_rows(blocks: list[list[dict[str, object]]]) -> str:
    if not blocks:
        return ""
    block_texts: list[str] = []
    for block_rows in blocks:
        lines: list[str] = []
        for row in block_rows:
            created_at = row.get("created_at")
            created_txt = created_at.strftime("%Y-%m-%d %H:%M") if isinstance(created_at, datetime) else ""
            role = str(row.get("role") or "").lower()
            speaker = "owner" if role == "bot" else "partner"
            raw_text = str(row.get("message_text") or "").strip()
            text = _format_media_message_text(row, raw_text)
            if not text:
                continue
            telegram_id = str(row.get("telegram_id") or "")
            lines.append(f"[{created_txt}] ({telegram_id}) {speaker}: {text}")
        block = "\n".join(lines)
        if block:
            block_texts.append(block)
    return "\n---\n".join(block_texts)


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


async def _build_vector_context(chat_id: int, query: str) -> list[list[dict[str, object]]]:
    top_k, min_score, radius = _vector_context_cfg()
    try:
        query_vec = await embeddings.async_embed_text(query)
        raw_hits = db_embeddings.personal_embeddings_search(
            chat_id=chat_id,
            query_embedding=query_vec,
            limit=top_k,
        )
    except Exception as exc:
        logger.warning("Vector context skipped for chat_id={} due to embedding/search error: {}", chat_id, exc)
        return []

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

    blocks: list[list[dict[str, object]]] = []
    for entry_id in relevant_ids:
        block_rows: list[dict[str, object]] = []
        nearby_rows = db_personal_messages.personal_messages_get_nearby_rows(
            chat_id,
            entry_id,
            radius=radius,
        )
        block_rows.extend(dict(row) for row in nearby_rows)
        hit_row = by_entry_id.get(entry_id)
        if not hit_row:
            continue
        reply_to_id = hit_row.get("reply_to_id")
        if isinstance(reply_to_id, int):
            parent = db_personal_messages.personal_message_get_by_id(reply_to_id)
            if parent and isinstance(parent.get("id"), int):
                block_rows.append(dict(parent))
        children = db_personal_messages.personal_messages_get_children(chat_id, [entry_id])
        for child in children:
            block_rows.append(dict(child))
        block_rows.append(dict(hit_row))
        block = _dedupe_context_rows(block_rows)
        if block:
            blocks.append(block)
    return blocks


async def _build_prompt(
    query: str,
    history_rows: list[dict[str, object]],
    default_telegram_id: int,
    template_name: str,
    *,
    chat_id: int,
    query_from: str = "partner",
) -> list[dict[str, str]]:
    root = Path(__file__).resolve().parent.parent.parent
    path_obj = Path(template_name)
    if path_obj.is_absolute():
        prompt_path = path_obj
    else:
        if path_obj.parts and path_obj.parts[0] == "templates":
            prompt_candidates = (
                root / path_obj,
                root / "templates" / path_obj.relative_to("templates"),
                root / "config" / path_obj,
                root / path_obj.name,
            )
        else:
            prompt_candidates = (
                root / path_obj,
                root / "templates" / path_obj,
                root / "config" / path_obj,
            )
        prompt_path = next((candidate for candidate in prompt_candidates if candidate.exists()), None)
        if prompt_path is None:
            prompt_path = prompt_candidates[0]
    context_payload = _build_context_payload(
        int(history_rows[0]["telegram_id"]) if history_rows else int(default_telegram_id)
    )
    context_text = _format_history(history_rows)
    detected_query_type = _query_type(query)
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
            context_text,
            bool(context_text),
            query_from,
            detected_query_type,
            vector_text,
            bool(vector_text),
            len(vector_rows),
        ),
    ).strip()
    return [
        {"role": "system", "content": system_prompt},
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
    for message in reversed(messages):
        if message.get("role") == "user":
            content = str(message.get("content", ""))
            return content.replace("\\n", "\n")
    return ""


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
