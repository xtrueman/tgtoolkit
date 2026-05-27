"""Сбор и суммаризация истории диалогов из personal_messages."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from loguru import logger

import db_personal_messages
import llm
from config import cfg


def _format_messages(rows: list[dict], owner_tag: str = "owner") -> list[str]:
    lines: list[str] = []
    for row in rows:
        created = row.get("created_at")
        created_txt = created.strftime("%Y-%m-%d %H:%M") if isinstance(created, datetime) else ""
        role = row.get("role")
        speaker = owner_tag if role == "bot" else "partner"
        text = str(row.get("message_text") or "").strip()
        if not text:
            continue
        lines.append(f"[{created_txt}] {speaker}: {text}")
    return lines


def _chunk_blocks(lines: list[str], max_chars: int = 12000) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    total = 0
    for line in lines:
        add = len(line) + 1
        if current and total + add > max_chars:
            chunks.append("\n".join(current))
            current = [line]
            total = add
            continue
        current.append(line)
        total += add
    if current:
        chunks.append("\n".join(current))
    return chunks


async def _summarize_block(prompt_text: str) -> str:
    messages = [
        {
            "role": "system",
            "content": (
                "Ты — аналитик диалогов. Сформируй понятную и ёмкую выдержку "
                "на русском в формате Markdown, без воды."
            ),
        },
        {"role": "user", "content": prompt_text},
    ]
    return await llm.llm_request(
        messages=messages,
        parse_json=False,
        temperature=cfg.ai.openrouter.temperature,
        model=cfg.ai.openrouter.model,
    )


async def _summarize_dialog(lines: list[str], telegram_id: int, chat_id: int) -> str:
    if not lines:
        return "Диалог не содержит текстовых сообщений."
    block_summaries = []
    for chunk in _chunk_blocks(lines, 14000):
        block_prompt = (
            f"Суммаризируй диалог (telegram_id={telegram_id}, chat_id={chat_id}) по сути:\n"
            f"{chunk}\n\n"
            "Нужно: 1) кто с кем, 2) ключевые темы, 3) решения/результаты, "
            "4) открытые вопросы, 5) важные факты."
        )
        block_summaries.append(await _summarize_block(block_prompt))
    if len(block_summaries) == 1:
        return block_summaries[0]
    final_prompt = (
        "Объедини частичные саммари ниже в одно итоговое без потери ключевой информации:\n\n"
        + "\n\n".join(f"{idx+1}. {summary}" for idx, summary in enumerate(block_summaries))
    )
    return await _summarize_block(final_prompt)


async def _analyze_style(style_lines: list[str], telegram_id: int) -> str:
    if not style_lines:
        return "Недостаточно данных твоих сообщений для анализа стиля."
    prompt = (
        f"Проанализируй стиль ответов владельца диалога (telegram_id={telegram_id}). "
        "Только по его сообщениям. Определи и выдай в Markdown:\n"
        "- тональность, типичный тон (формальный/дружелюбный/жёсткий/нейтральный)\n"
        "- типичные фразы и формулировки\n"
        "- характер ответов (краткий/развёрнутый, с какими конструкциями)\n"
        "- как обычно реагирует на уточнения и неоднозначность\n"
        "- типовые реакции на повторяющиеся вопросы\n"
        "- отношение к собеседнику и паттерны вежливости/давления\n"
        "\nТексты владельца:\n"
        + "\n".join(style_lines)
    )
    return await _summarize_block(prompt)


async def run_summarize_history(telegram_ids: list[int]) -> dict[int, tuple[str, str]]:
    if not telegram_ids:
        return {}
    data_dir = Path(__file__).resolve().parent.parent / "data"
    data_dir.mkdir(exist_ok=True)
    results: dict[int, tuple[str, str]] = {}

    for telegram_id in telegram_ids:
        rows = db_personal_messages.personal_messages_get_all(telegram_id=telegram_id, limit=1000000)
        if not rows:
            results[telegram_id] = ("Нет данных для саммари.", "Недостаточно данных для анализа.")
            summary_path = data_dir / f"summary_{telegram_id}.md"
            style_path = data_dir / f"mystyle_{telegram_id}.md"
            summary_path.write_text(results[telegram_id][0], encoding="utf-8")
            style_path.write_text(results[telegram_id][1], encoding="utf-8")
            continue

        by_chat: dict[int, list[dict]] = {}
        style_lines: list[str] = []
        for row in rows:
            by_chat.setdefault(int(row["chat_id"]), []).append(row)
            if row.get("role") == "bot":
                created = row.get("created_at")
                created_txt = created.strftime("%Y-%m-%d %H:%M") if isinstance(created, datetime) else ""
                text = str(row.get("message_text") or "").strip()
                if text:
                    style_lines.append(f"[{created_txt}] {text}")

        summary_parts: list[str] = []
        for chat_id, chat_rows in sorted(by_chat.items()):
            lines = _format_messages(chat_rows)
            if not lines:
                continue
            chat_summary = await _summarize_dialog(lines, telegram_id, chat_id)
            summary_parts.append(f"## Диалог с чатом {chat_id}\n\n{chat_summary}\n")

        style_profile = await _analyze_style(style_lines, telegram_id)
        summary_text = "\n\n".join(summary_parts) or "Нет текстовых сообщений в диалогах."
        results[telegram_id] = (summary_text, style_profile)

        summary_path = data_dir / f"summary_{telegram_id}.md"
        style_path = data_dir / f"mystyle_{telegram_id}.md"
        summary_path.write_text(summary_text, encoding="utf-8")
        style_path.write_text(style_profile, encoding="utf-8")
        logger.info(
            "Saved history summary for telegram_id={} in {} and {}",
            telegram_id,
            summary_path,
            style_path,
        )

    return results
