"""Модуль расшифровки аудио сообщений для talkbot."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from loguru import logger


_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}


def _normalize_device(device: str) -> str:
    requested = str(device or "auto").strip().lower()
    if requested not in ("auto", "cpu", "cuda", "auto_cpu"):
        return requested
    if requested == "auto":
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda"
            logger.info("CUDA not available for audio decoding, using CPU")
            return "cpu"
        except Exception:
            logger.warning("torch not available for audio decoding; using CPU")
            return "cpu"
    if requested == "cuda":
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
            logger.warning("CUDA requested for audio decoding but not available, fallback to CPU")
            return "cpu"
        except Exception:
            logger.warning("torch not available for audio decoding; fallback to CPU")
            return "cpu"
    if requested == "auto_cpu":
        return "cpu"
    return requested


def _normalize_compute_type(compute_type: str, device: str) -> str:
    requested = str(compute_type or "auto").strip().lower()
    if requested != "auto":
        return requested
    if device == "cuda":
        return "float16"
    return "int8"


def _normalize_model_name(model_name: str) -> str:
    normalized = str(model_name or "").strip().lower()
    if not normalized:
        return "large-v3"
    if normalized == "whisper-large-v3":
        return "large-v3"
    return normalized


def _get_model(model_name: str, device: str, compute_type: str):
    model_name = _normalize_model_name(model_name)
    model_key = (model_name, device, compute_type)
    if model_key in _MODEL_CACHE:
        return _MODEL_CACHE[model_key]

    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # pragma: no cover - import-time optional dependency
        raise RuntimeError(
            "Для расшифровки аудио требуется faster-whisper: pip install faster-whisper"
        ) from exc

    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    _MODEL_CACHE[model_key] = model
    logger.info(
        "Loaded Whisper model for talkbot history import: model={}, device={}, compute_type={}",
        model_name,
        device,
        compute_type,
    )
    return model


def transcribe_audio_file(
    audio_path: str,
    model_name: str,
    language: str | None = None,
    device: str = "auto",
    compute_type: str = "auto",
    beam_size: int = 5,
    max_segment_chars: int = 4000,
) -> str:
    model_name = _normalize_model_name(model_name)
    audio_file = Path(audio_path)
    if not audio_file.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_file}")

    normalized_device = _normalize_device(device)
    normalized_compute_type = _normalize_compute_type(compute_type, normalized_device)
    model = _get_model(model_name, normalized_device, normalized_compute_type)

    segments, _ = model.transcribe(
        str(audio_file),
        language=(language or None),
        beam_size=beam_size,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
    )
    parts: list[str] = []
    for segment in segments:
        text = str(getattr(segment, "text", "")).strip()
        if not text:
            continue
        parts.append(text)
    result = " ".join(parts).strip()
    if not result:
        return ""
    if max_segment_chars <= 0:
        return result
    return result[:max_segment_chars]


async def async_transcribe_audio_file(
    audio_path: str,
    model_name: str,
    language: str | None = None,
    device: str = "auto",
    compute_type: str = "auto",
    beam_size: int = 5,
) -> str:
    return await asyncio.to_thread(
        transcribe_audio_file,
        audio_path,
        model_name,
        language,
        device,
        compute_type,
        beam_size,
        4000,
    )
