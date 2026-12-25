from __future__ import annotations

import logging
import re
from typing import Any

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_SECRET_KV_RE = re.compile(
    r"(?i)(api[_-]?key|password|secret|token|authorization|database_url)\s*([=:])\s*([^\s,;'\"]+)"
)
_DSN_PASS_RE = re.compile(r"(postgres(?:ql)?://[^:/\s]+:)[^@\s]+(@)")


def redact_text(value: str) -> str:
    """Redact emails, API keys, passwords, tokens, and DSN credentials from log text."""
    text = _EMAIL_RE.sub("[REDACTED_EMAIL]", value)
    text = _DSN_PASS_RE.sub(r"\1[REDACTED]\2", text)
    text = _SECRET_KV_RE.sub(r"\1\2[REDACTED]", text)
    return text


def redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        sensitive_keys = {"password", "api_key", "secret", "token", "email", "database_url"}
        return {
            k: ("[REDACTED]" if k.lower() in sensitive_keys else redact_obj(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    return obj


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        formatted = super().format(record)
        return redact_text(formatted)


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("text_to_sql")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler()
    handler.setFormatter(
        RedactingFormatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    )
    logger.addHandler(handler)
    logger.propagate = False
    return logger
