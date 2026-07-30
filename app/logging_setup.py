"""Структурированные JSON-логи в ./logs/*.log + stdout; маскирование телефонов (PII)."""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from .core.phone import mask_phones_in_text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": mask_phones_in_text(record.getMessage()),
        }
        ctx = getattr(record, "ctx", None)
        if isinstance(ctx, dict):
            entry["ctx"] = json.loads(mask_phones_in_text(json.dumps(ctx, ensure_ascii=False, default=str)))
        if record.exc_info:
            entry["exc"] = mask_phones_in_text(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False, default=str)


def setup_logging(log_dir: str, service: str = "api", level: int = logging.INFO) -> None:
    os.makedirs(log_dir, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    formatter = JsonFormatter()
    file_handler = logging.FileHandler(os.path.join(log_dir, f"{service}.log"), encoding="utf-8")
    stream_handler = logging.StreamHandler()
    for handler in (file_handler, stream_handler):
        handler.setFormatter(formatter)
        root.addHandler(handler)
