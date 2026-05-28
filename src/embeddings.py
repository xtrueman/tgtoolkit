"""Генерация текстовых эмбеддингов.

Поддерживает два провайдера (cfg.ai.embeddings.provider):
  api   — HTTP-запрос к embedding-серверу (по умолчанию).
          sentence-transformers не импортируется и не загружается в память.
  local — локальная модель через sentence-transformers.
"""

import asyncio

import httpx

from config import cfg

# Ленивый инстанс для local-провайдера; при api не создаётся совсем.
# Может быть переопределён для текущего процесса (например, в talkbot).
_local_model = None
_provider_override: str | None = None


def _provider() -> str:
    if isinstance(_provider_override, str) and _provider_override:
        return _provider_override
    return str(cfg.ai.embeddings.provider or "api")


def configure_provider(provider: str) -> None:
    global _provider_override
    normalized = str(provider or "").strip().lower()
    if normalized == "":
        _provider_override = None
        return
    if normalized not in {"api", "local"}:
        raise ValueError(f"Unsupported embeddings provider: {provider!r}")
    _provider_override = normalized


def _get_local_model():
    global _local_model
    if _local_model is None:
        from sentence_transformers import SentenceTransformer
        _local_model = SentenceTransformer(cfg.ai.embeddings.model)
    return _local_model


def _embed_via_api(texts: list[str]) -> list[list[float]]:
    max_len = cfg.ai.embeddings.max_text_length
    texts = [t[:max_len] for t in texts]
    url = cfg.ai.embeddings.api_url.rstrip("/") + "/v1/embeddings"
    response = httpx.post(url, json={"input": texts}, timeout=cfg.ai.embeddings.api_timeout)
    response.raise_for_status()
    data = response.json()["data"]
    return [item["embedding"] for item in sorted(data, key=lambda x: x["index"])]


def _embed_via_local(texts: list[str]) -> list[list[float]]:
    max_len = cfg.ai.embeddings.max_text_length
    texts = [t[:max_len] for t in texts]
    return _get_local_model().encode(texts, normalize_embeddings=True).tolist()


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Синхронная версия — для скриптов (chat_reindex.py и т.п.)."""
    if _provider() == "local":
        return _embed_via_local(texts)
    return _embed_via_api(texts)


def embed_text(text: str) -> list[float]:
    """Синхронная версия — для скриптов."""
    return embed_texts([text])[0]


async def async_embed_texts(texts: list[str]) -> list[list[float]]:
    """Асинхронная версия — для бота (не блокирует event loop)."""
    if _provider() == "local":
        return await asyncio.to_thread(_embed_via_local, texts)
    max_len = cfg.ai.embeddings.max_text_length
    texts = [t[:max_len] for t in texts]
    url = cfg.ai.embeddings.api_url.rstrip("/") + "/v1/embeddings"
    async with httpx.AsyncClient(timeout=cfg.ai.embeddings.api_timeout) as client:
        response = await client.post(url, json={"input": texts})
        response.raise_for_status()
    data = response.json()["data"]
    return [item["embedding"] for item in sorted(data, key=lambda x: x["index"])]


async def async_embed_text(text: str) -> list[float]:
    """Асинхронная версия — для бота."""
    return (await async_embed_texts([text]))[0]


def warmup() -> None:
    """Прогрев: для local — загружает модель; для api — проверяет доступность сервера."""
    if _provider() == "local":
        _get_local_model()
    else:
        url = cfg.ai.embeddings.api_url.rstrip("/") + "/health"
        response = httpx.get(url, timeout=10)
        response.raise_for_status()
