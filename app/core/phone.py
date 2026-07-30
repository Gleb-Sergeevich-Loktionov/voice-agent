"""Валидация E.164 и маскирование телефонов (PII) для логов."""
from __future__ import annotations

import re

E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
_PHONE_IN_TEXT_RE = re.compile(r"\+[1-9]\d{7,14}")


def normalize_phone(raw: str) -> str:
    """Убирает пробелы, скобки и дефисы; не меняет цифры и '+'."""
    return re.sub(r"[\s\-()]", "", (raw or "").strip())


def is_valid_e164(phone: str) -> bool:
    return bool(E164_RE.match(phone or ""))


def mask_phone(phone: str) -> str:
    """+79261234567 -> +7926*****67 (телефоны в логах маскируются, допущение 6)."""
    if not phone or len(phone) < 7:
        return "***"
    return phone[:5] + "*" * (len(phone) - 7) + phone[-2:]


def mask_phones_in_text(text: str) -> str:
    """Маскирует все E.164-номера внутри произвольного текста (для лог-фильтра)."""
    return _PHONE_IN_TEXT_RE.sub(lambda m: mask_phone(m.group(0)), text or "")
