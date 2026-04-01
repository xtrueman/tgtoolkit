"""
Модуль настройки логирования через loguru.

Использует параметры из config.logging:
- dir: директория для логов (относительно корня проекта)
- rotation: условие ротации (например, "10 MB")
- retention: срок хранения старых логов (например, "7 days")
"""

import logging
import sys
from pathlib import Path
from typing import Any

from loguru import logger

from config import cfg


class InterceptHandler(logging.Handler):
    """Handler для перехвата стандартного logging в loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame = logging.currentframe()
        depth = 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def setup_logger(service_name: str = "", script_name: str = "") -> None:
    logger.remove()

    if not service_name:
        import inspect
        frame = inspect.currentframe()
        if frame and frame.f_back:
            caller_file = frame.f_back.f_code.co_filename
            service_name = Path(caller_file).stem

    def name_filter(record: Any) -> bool:
        if script_name and record["name"] == "__main__":
            record["name"] = script_name
        return True

    def main_filter(record: Any) -> bool:
        if not name_filter(record):
            return False
        return not record["extra"].get("llm_trace", False)

    loglevel = cfg.logging.loglevel.upper()

    logger.add(
        sys.stderr,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | <level>{message}</level>"
        ),
        level=loglevel,
        filter=main_filter,
    )

    project_root = Path(__file__).parent.parent
    logs_dir = project_root / cfg.logging.dir
    logs_dir.mkdir(parents=True, exist_ok=True)

    log_filename = logs_dir / f"{service_name}.log"

    logger.add(
        log_filename,
        rotation=cfg.logging.rotation,
        retention=cfg.logging.retention,
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} | {message}",
        level="DEBUG",
        filter=main_filter,
    )

    logger.info(f"Logger initialized for service: {service_name}")


def intercept_stdlib_logging(loggers: list[str] | None = None) -> None:
    if loggers is None:
        logging.basicConfig(handlers=[InterceptHandler()], level=0)
    else:
        for logger_name in loggers:
            _logger = logging.getLogger(logger_name)
            _logger.handlers = [InterceptHandler()]
            _logger.propagate = False
