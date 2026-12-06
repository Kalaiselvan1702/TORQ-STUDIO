"""Structured logging utilities for TORQ STUDIO.

Provides a clean logger namespace (``torq_studio.*``) with automatic secret
redaction and single-registration handler protection.
"""

from __future__ import annotations

import logging
from contextlib import suppress
from logging.handlers import RotatingFileHandler
from pathlib import Path

from torq_code.ui.session_store import scrub_secrets


class SecretRedactionFilter(logging.Filter):
    """Logging filter that scrubs credentials and API tokens from log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        with suppress(Exception):
            rendered = record.getMessage()
            scrubbed = str(scrub_secrets(rendered))
            if scrubbed != rendered:
                record.msg = scrubbed
                record.args = ()
        return True


def configure_studio_logging(
    *,
    level: str = "INFO",
    log_dir: Path | None = None,
    enable_file_log: bool = False,
) -> logging.Logger:
    """Configure the ``torq_studio`` logger idempotently without duplicate handlers."""
    studio_logger = logging.getLogger("torq_studio")
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    studio_logger.setLevel(numeric_level)
    studio_logger.propagate = False

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    has_stream = any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in studio_logger.handlers
    )
    if not has_stream:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(SecretRedactionFilter())
        studio_logger.addHandler(stream_handler)

    if enable_file_log and log_dir is not None:
        resolved_dir = Path(log_dir).resolve()
        resolved_dir.mkdir(parents=True, exist_ok=True)
        log_file = resolved_dir / "torq_studio.log"
        has_file = any(
            isinstance(h, RotatingFileHandler)
            and Path(getattr(h, "baseFilename", "")).resolve() == log_file
            for h in studio_logger.handlers
        )
        if not has_file:
            file_handler = RotatingFileHandler(
                log_file,
                maxBytes=2 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            file_handler.addFilter(SecretRedactionFilter())
            studio_logger.addHandler(file_handler)

    return studio_logger


def get_studio_logger(name: str) -> logging.Logger:
    """Return a child logger under the ``torq_studio`` hierarchy."""
    clean_name = name if name.startswith("torq_studio") else f"torq_studio.{name.lstrip('.')}"
    logger = logging.getLogger(clean_name)
    if not any(isinstance(f, SecretRedactionFilter) for f in logger.filters):
        logger.addFilter(SecretRedactionFilter())
    return logger


__all__ = [
    "SecretRedactionFilter",
    "configure_studio_logging",
    "get_studio_logger",
]
