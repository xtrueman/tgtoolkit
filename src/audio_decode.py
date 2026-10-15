"""Расшифровка локальных аудиофайлов, в том числе голосовых сообщений Telegram."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from loguru import logger


_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
_OPENAI_WHISPER_MODEL_CACHE: dict[tuple[str, str], Any] = {}
_MPS_SELECTION_LOGGED = False


def _normalize_device(device: str) -> str:
    requested = str(device or "auto").strip().lower()
    if requested not in ("auto", "cpu", "cuda", "auto_cpu"):
        return requested
    if requested == "auto":
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda"
            if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                global _MPS_SELECTION_LOGGED
                if not _MPS_SELECTION_LOGGED:
                    logger.info("CUDA not available for audio decoding, using MPS")
                    _MPS_SELECTION_LOGGED = True
                return "mps"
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
    if device in ("cuda", "mps"):
        return "float16"
    return "int8"


def _get_openai_whisper_model(model_name: str, device: str):
    normalized_model = _normalize_model_name(model_name)
    cache_key = (normalized_model, device)
    if cache_key in _OPENAI_WHISPER_MODEL_CACHE:
        return _OPENAI_WHISPER_MODEL_CACHE[cache_key]

    try:
        import whisper
    except Exception as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "Для расшифровки аудио на MPS требуется пакет openai-whisper: pip install openai-whisper"
        ) from exc

    model = whisper.load_model(normalized_model, device=device)
    _OPENAI_WHISPER_MODEL_CACHE[cache_key] = model
    logger.info(
        "Loaded OpenAI Whisper model for audio transcription: model={}, device={}",
        normalized_model,
        device,
    )
    return model


def _transcribe_with_openai_whisper(
    model,
    audio_path: Path,
    language: str | None = None,
    beam_size: int = 5,
) -> str:
    result = model.transcribe(
        str(audio_path),
        language=(language or None),
        beam_size=beam_size,
    )
    return str(result.get("text") or "").strip()


def _is_unsupported_device_error(exc: BaseException) -> bool:
    message = str(exc).lower()
    return "unsupported device" in message or "not supported" in message


def _is_compute_type_error(exc: BaseException) -> bool:
    message = str(exc).lower()
    return "float16" in message and "computation" in message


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
    actual_device = device
    actual_compute_type = compute_type
    if model_key in _MODEL_CACHE:
        return _MODEL_CACHE[model_key]

    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # pragma: no cover - import-time optional dependency
        raise RuntimeError(
            "Для расшифровки аудио требуется faster-whisper: pip install faster-whisper"
        ) from exc

    try:
        model = WhisperModel(model_name, device=actual_device, compute_type=actual_compute_type)
    except Exception as exc:
        if device == "mps" and _is_compute_type_error(exc) and actual_compute_type == "float16":
            logger.warning("faster-whisper on MPS does not support float16; trying int8")
            actual_compute_type = "int8"
            model_key = (model_name, actual_device, actual_compute_type)
            if model_key in _MODEL_CACHE:
                return _MODEL_CACHE[model_key]
            model = WhisperModel(model_name, device=actual_device, compute_type=actual_compute_type)
        elif device == "mps" and _is_unsupported_device_error(exc):
            logger.warning("faster-whisper does not support mps device; falling back to CPU")
            actual_device = "cpu"
            actual_compute_type = _normalize_compute_type("auto", actual_device)
            model_key = (model_name, actual_device, actual_compute_type)
            if model_key in _MODEL_CACHE:
                return _MODEL_CACHE[model_key]
            try:
                model = WhisperModel(model_name, device=actual_device, compute_type=actual_compute_type)
            except Exception as cpu_exc:
                if _is_unsupported_device_error(cpu_exc) and actual_compute_type != "int8":
                    logger.warning("faster-whisper does not support requested compute type on CPU; using int8")
                    actual_compute_type = "int8"
                    model_key = (model_name, actual_device, actual_compute_type)
                    if model_key in _MODEL_CACHE:
                        return _MODEL_CACHE[model_key]
                    model = WhisperModel(model_name, device=actual_device, compute_type=actual_compute_type)
                else:
                    raise
        else:
            raise
    _MODEL_CACHE[model_key] = model
    logger.info(
        "Loaded Whisper model for audio transcription: model={}, device={}, compute_type={}",
        model_name,
        actual_device,
        actual_compute_type,
    )
    return model


def transcribe_audio_file(
    audio_path: str,
    model_name: str,
    language: str | None = None,
    device: str = "auto",
    compute_type: str = "auto",
    beam_size: int = 5,
    max_segment_chars: int = 0,
) -> str:
    model_name = _normalize_model_name(model_name)
    audio_file = Path(audio_path)
    if not audio_file.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_file}")

    normalized_device = _normalize_device(device)
    if normalized_device == "mps":
        model = _get_openai_whisper_model(model_name, normalized_device)
        mps_result = _transcribe_with_openai_whisper(
            model,
            audio_file,
            language=language,
            beam_size=beam_size,
        )
        if not mps_result:
            return ""
        if max_segment_chars <= 0:
            return mps_result
        return mps_result[:max_segment_chars]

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
        0,
    )
