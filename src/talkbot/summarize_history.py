"""Сбор и суммаризация истории диалогов из personal_messages."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from loguru import logger
from jinja2 import Environment, FileSystemLoader, TemplateNotFound

import db_personal_messages
import llm
from config import cfg


def _summary_cfg() -> tuple[Path, str, str, int]:
    talkbot_cfg = cfg.get("talkbot", {})
    output_dir = Path(str(talkbot_cfg.get("summary_dir") or "data"))
    if not output_dir.is_absolute():
        output_dir = Path(__file__).resolve().parent.parent.parent / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_prefix = str(talkbot_cfg.get("summary_prefix") or "summary")
    style_prefix = str(talkbot_cfg.get("style_prefix") or "mystyle")
    chunk_chars = int(talkbot_cfg.get("chunk_chars", 100_000))
    if chunk_chars <= 0:
        chunk_chars = 100_000
    return output_dir.resolve(), summary_prefix, style_prefix, chunk_chars


def _resolve_template_path(template_name: str) -> Path:
    templates_root = Path(__file__).resolve().parent.parent.parent / "templates"
    config_root = Path(__file__).resolve().parent.parent.parent / "config"
    repo_root = Path(__file__).resolve().parent.parent.parent
    path_obj = Path(str(template_name or "").strip())
    if path_obj.is_absolute():
        return path_obj
    if path_obj.parts and path_obj.parts[0] == "templates":
        candidates = (
            repo_root / path_obj,
            templates_root / path_obj.relative_to("templates"),
            config_root / path_obj,
            repo_root / path_obj.name,
        )
    else:
        candidates = (
            templates_root / path_obj,
            repo_root / path_obj,
            config_root / path_obj,
        )
    return next((candidate for candidate in candidates if candidate.exists()), candidates[0])


def _talkbot_summarize_templates() -> dict:
    return dict(cfg.get("talkbot", {}).get("summarize_templates", {}))


def _render_template(template_name: str, context: dict[str, object]) -> str:
    template_path = _resolve_template_path(template_name)
    env = Environment(loader=FileSystemLoader(str(template_path.parent)), trim_blocks=True, lstrip_blocks=True)
    try:
        template = env.get_template(template_path.name)
    except TemplateNotFound as exc:
        raise RuntimeError(f"Template not found: {template_path}") from exc
    return str(template.render(**context)).strip()


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _read_text_if_exists(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


def _merge_partial_texts(paths: list[Path]) -> str:
    return "\n\n".join(
        text
        for text in (_read_text_if_exists(path) for path in paths)
        if text
    )


def _load_partial_paths(
    output_dir: Path,
    prefix: str,
    telegram_id: int,
) -> list[Path]:
    pattern = re.compile(
        rf"^{re.escape(prefix)}_{re.escape(str(telegram_id))}_([0-9]+)-([0-9]+)\.md$"
    )
    partials: list[tuple[int, int, Path]] = []
    for path in output_dir.glob(f"{prefix}_{telegram_id}_*.md"):
        match = pattern.match(path.name)
        if not match:
            continue
        from_id = int(match.group(1))
        to_id = int(match.group(2))
        partials.append((from_id, to_id, path))
    partials.sort(key=lambda item: item[0])
    return [path for _, _, path in partials]


def _fallback_from_rows_for_final(rows: list[dict]) -> tuple[str, str]:
    if not rows:
        return "Нет данных для саммари.", "Недостаточно данных для анализа."
    summary_lines: list[str] = []
    style_lines: list[str] = []
    for row in rows:
        created = row.get("created_at")
        created_txt = created.strftime("%Y-%m-%d %H:%M") if isinstance(created, datetime) else ""
        role = row.get("role")
        speaker = "owner" if role == "bot" else "partner"
        text = str(row.get("message_text") or "").strip()
        if not text:
            continue
        formatted = f"[{created_txt}] {speaker}: {text}"
        summary_lines.append(formatted)
        if role == "bot":
            style_lines.append(formatted)
    summary_text = "\n".join(summary_lines) if summary_lines else "Нет текстовых сообщений в диалогах."
    if style_lines:
        return summary_text, "\n".join(style_lines)
    return summary_text, "Недостаточно данных для анализа."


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


def _chunk_by_chars(
    rows: list[dict],
    max_chars: int,
) -> list[tuple[int, int, list[dict]]]:
    current_lines: list[str] = []
    current_chars = 0
    current_first_id: int | None = None
    current_last_id: int | None = None
    chunks: list[tuple[int, int, list[dict]]] = []
    current_rows: list[dict] = []

    for row in rows:
        text = str(row.get("message_text") or "").strip()
        if not text:
            continue
        role = row.get("role")
        speaker = "owner" if role == "bot" else "partner"
        created = row.get("created_at")
        created_txt = created.strftime("%Y-%m-%d %H:%M") if isinstance(created, datetime) else ""
        line = f"[{created_txt}] {speaker}: {text}"
        line_size = len(line) + 1

        if current_lines and current_chars + line_size > max_chars:
            chunks.append((current_first_id or 0, current_last_id or 0, current_rows))
            current_lines = []
            current_rows = []
            current_chars = 0
            current_first_id = None
            current_last_id = None

        current_lines.append(line)
        current_rows.append(row)
        current_chars += line_size
        row_id = int(row["id"])
        if current_first_id is None:
            current_first_id = row_id
        current_last_id = row_id

    if current_lines:
        chunks.append((current_first_id or 0, current_last_id or 0, current_rows))
    return chunks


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


def _rows_text_chars(rows: list[dict]) -> int:
    total = 0
    for row in rows:
        text = str(row.get("message_text") or "").strip()
        if not text:
            continue
        role = row.get("role")
        speaker = "owner" if role == "bot" else "partner"
        created = row.get("created_at")
        created_txt = created.strftime("%Y-%m-%d %H:%M") if isinstance(created, datetime) else ""
        total += len(f"[{created_txt}] {speaker}: {text}") + 1
    return total


async def _summarize_block(prompt_text: str, model: str) -> str:
    summarize_templates = _talkbot_summarize_templates()
    system_prompt = _render_template(
        str(summarize_templates.get("block_system") or "templates/talkbot-summary-block-system.j2"),
        {},
    )
    user_prompt = _render_template(
        str(summarize_templates.get("block") or "templates/talkbot-summary-block.j2"),
        {"dialog_text": prompt_text},
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    return await llm.llm_request(
        messages=messages,
        parse_json=False,
        temperature=cfg.ai.openrouter.temperature,
        model=model,
    )


async def _summarize_dialog(
    lines: list[str],
    model: str,
    max_chunk_chars: int,
    telegram_id: int,
) -> str:
    if not lines:
        return "Диалог не содержит текстовых сообщений."
    summarize_templates = _talkbot_summarize_templates()
    block_summaries = []
    for chunk in _chunk_blocks(lines, max_chunk_chars):
        block_prompt = _render_template(
            str(summarize_templates.get("block_prompt") or "templates/talkbot-summary-block-prompt.j2"),
            {"chunk": "\n".join(chunk), "telegram_id": telegram_id},
        )
        block_summaries.append(await _summarize_block(block_prompt, model=model))
    if len(block_summaries) == 1:
        return block_summaries[0]
    final_prompt = _render_template(
        str(summarize_templates.get("final") or "templates/talkbot-summary-final.j2"),
        {
            "partials": [
                {
                    "index": idx + 1,
                    "text": text,
                }
                for idx, text in enumerate(block_summaries)
            ],
            "telegram_id": telegram_id,
        },
    )
    return await _summarize_block(final_prompt, model=model)


async def _analyze_style(style_lines: list[str], telegram_id: int, model: str) -> str:
    summarize_templates = _talkbot_summarize_templates()
    if not style_lines:
        return "Недостаточно данных твоих сообщений для анализа стиля."
    prompt = _render_template(
        str(summarize_templates.get("style") or "templates/talkbot-style-analysis.j2"),
        {
            "telegram_id": telegram_id,
            "owner_lines": "\n".join(style_lines),
        },
    )
    return await _summarize_block(prompt, model=model)


def _build_final_from_partials(
    output_dir: Path,
    prefix: str,
    telegram_id: int,
    default_text: str,
) -> str:
    partial_paths = _load_partial_paths(output_dir, prefix, telegram_id)
    merged = _merge_partial_texts(partial_paths)
    return merged if merged else default_text


async def run_summarize_history(
    telegram_ids: list[int],
    model: str,
    *,
    resummarize: bool = False,
) -> dict[int, tuple[str, str]]:
    if not telegram_ids:
        return {}
    output_dir, summary_prefix, style_prefix, chunk_chars = _summary_cfg()
    results: dict[int, tuple[str, str]] = {}

    for telegram_id in telegram_ids:
        rows = db_personal_messages.personal_messages_get_all(telegram_id=telegram_id, limit=1000000)
        summary_path = output_dir / f"{summary_prefix}_{telegram_id}.md"
        style_path = output_dir / f"{style_prefix}_{telegram_id}.md"

        if not rows:
            fallback_summary, fallback_style = _fallback_from_rows_for_final([])
            _write_text(summary_path, fallback_summary)
            _write_text(style_path, fallback_style)
            results[telegram_id] = (fallback_summary, fallback_style)
            continue

        if resummarize:
            fallback_summary, fallback_style = _fallback_from_rows_for_final(rows)
            summary_text = _build_final_from_partials(
                output_dir,
                summary_prefix,
                telegram_id,
                fallback_summary,
            )
            style_text = _build_final_from_partials(
                output_dir,
                style_prefix,
                telegram_id,
                fallback_style,
            )
            _write_text(summary_path, summary_text)
            _write_text(style_path, style_text)
            results[telegram_id] = (summary_text, style_text)
            continue

        summary_chunks = _chunk_by_chars(rows, 200_000)
        logger.info(
            "Summarize pipeline for telegram_id={}: rows={}, total_chars={}",
            telegram_id,
            len(rows),
            _rows_text_chars(rows),
        )
        logger.info(
            "Summarize pipeline for telegram_id={}: summary_chunks={}",
            telegram_id,
            len(summary_chunks),
        )
        chunk_summaries: list[str] = []
        chunk_styles: list[str] = []

        for from_id, to_id, chunk_rows in summary_chunks:
            chunk_lines = _format_messages(chunk_rows)
            logger.info(
                "Summarize chunk for telegram_id={} range={}..{} lines={}",
                telegram_id,
                from_id,
                to_id,
                len(chunk_lines),
            )
            chunk_summary = await _summarize_dialog(
                chunk_lines,
                model=model,
                max_chunk_chars=chunk_chars,
                telegram_id=telegram_id,
            )
            chunk_summaries.append(chunk_summary)
            chunk_summary_path = output_dir / f"{summary_prefix}_{telegram_id}_{from_id}-{to_id}.md"
            _write_text(chunk_summary_path, chunk_summary)

            chunk_style_rows = [row for row in chunk_rows if row.get("role") == "bot"]
            if chunk_style_rows:
                style_from_lines = _format_messages(chunk_style_rows, owner_tag="owner")
                if style_from_lines:
                    chunk_style = await _analyze_style(style_from_lines, telegram_id, model=model)
                    chunk_styles.append(chunk_style)
                    chunk_style_path = output_dir / f"{style_prefix}_{telegram_id}_{from_id}-{to_id}.md"
                    _write_text(chunk_style_path, chunk_style)

        fallback_summary, fallback_style = _fallback_from_rows_for_final(rows)
        if chunk_summaries:
            summary_text = _build_final_from_partials(
                output_dir,
                summary_prefix,
                telegram_id,
                fallback_summary,
            )
        else:
            summary_text = fallback_summary
        if chunk_styles:
            style_text = _build_final_from_partials(
                output_dir,
                style_prefix,
                telegram_id,
                fallback_style,
            )
        else:
            style_text = fallback_style
        results[telegram_id] = (summary_text, style_text)
        _write_text(summary_path, summary_text)
        _write_text(style_path, style_text)
        logger.info(
            "Saved history summary for telegram_id={} in {} and {}",
            telegram_id,
            summary_path,
            style_path,
        )

    return results
