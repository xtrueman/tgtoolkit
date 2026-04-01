"""
Модуль для работы с LLM через OpenRouter API.

Основные функции:
- llm_request: асинхронный запрос к LLM и получение ответа
- extract_json: извлечение JSON из ответа модели
"""

import json
import re
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

from config import cfg

_llm_sink_initialized = False


def _ensure_llm_sink() -> None:
    global _llm_sink_initialized
    if _llm_sink_initialized:
        return
    project_root = Path(__file__).parent.parent
    logs_dir = project_root / cfg.logging.dir
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_filename = logs_dir / "llm.log"
    logger.add(
        log_filename,
        rotation=cfg.logging.rotation,
        retention=cfg.logging.retention,
        format="{time:YYYY-MM-DD HH:mm:ss} | {message}",
        level="INFO",
        filter=lambda record: record["extra"].get("llm_trace", False),
    )
    _llm_sink_initialized = True


def _format_llm_messages(messages: list[dict[str, str]]) -> str:
    lines: list[str] = []
    for idx, msg in enumerate(messages, start=1):
        role = msg.get("role", "unknown")
        content = msg.get("content", "")
        lines.append(f"[{idx}] role={role}")
        lines.append(content)
    return "\n".join(lines)


def _log_llm_request(messages: list[dict[str, str]], model: str, temperature: float, parse_json: bool) -> None:
    llm_logger = logger.bind(llm_trace=True)
    llm_logger.info("=== LLM REQUEST BEGIN ===")
    llm_logger.info(
        "meta: model={}, temperature={}, parse_json={}, messages_count={}",
        model, temperature, parse_json, len(messages),
    )
    llm_logger.info(_format_llm_messages(messages))
    llm_logger.info("=== LLM REQUEST END ===")


def _log_llm_response(response_text: str) -> None:
    llm_logger = logger.bind(llm_trace=True)
    llm_logger.info("=== LLM RESPONSE BEGIN ===")
    llm_logger.info(response_text)
    llm_logger.info("=== LLM RESPONSE END ===")


def _log_llm_error(err: Exception) -> None:
    llm_logger = logger.bind(llm_trace=True)
    llm_logger.info("=== LLM RESPONSE BEGIN ===")
    llm_logger.info("error: {}", repr(err))
    llm_logger.info("=== LLM RESPONSE END ===")


def extract_json(response_text: str) -> dict[str, Any]:
    if not response_text or not response_text.strip():
        raise ValueError("Empty response from LLM")

    cleaned = response_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Failed to extract JSON from LLM response: {response_text[:200]}")


async def llm_request(
    messages: list[dict[str, str]],
    parse_json: bool = False,
    temperature: float = cfg.ai.openrouter.temperature,
    model: str = cfg.ai.openrouter.model,
    timeout: float = cfg.ai.openrouter.timeout,
) -> dict[str, Any] | str:
    _ensure_llm_sink()
    _log_llm_request(messages, model, temperature, parse_json)

    headers = {
        "Authorization": f"Bearer {cfg.ai.openrouter.api_key}",
        "Content-Type": "application/json",
        "X-Title": cfg.ai.openrouter.app_name,
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    request_bytes = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    logger.info(
        "LLM request: model={}, messages={}, request_bytes={}",
        model, len(messages), request_bytes,
    )

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            response_text = response.json()["choices"][0]["message"]["content"].strip()
            response_bytes = len(response_text.encode("utf-8"))
            logger.info(
                "LLM response: model={}, response_bytes={}",
                model, response_bytes,
            )
    except Exception as err:
        logger.warning(
            "LLM response error: model={}, error={}",
            model, err.__class__.__name__,
        )
        _log_llm_error(err)
        raise

    _log_llm_response(response_text)

    if parse_json:
        return extract_json(response_text)
    return response_text
