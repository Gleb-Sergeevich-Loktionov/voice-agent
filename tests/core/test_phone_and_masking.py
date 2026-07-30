"""M1: валидация E.164 (DoD: невалидный номер -> 422) и маскирование PII в логах."""
import json
import logging

from app.core.phone import is_valid_e164, mask_phone, mask_phones_in_text, normalize_phone
from app.logging_setup import JsonFormatter


def test_valid_e164():
    for phone in ("+79261234567", "+14155552671", "+442071838750"):
        assert is_valid_e164(phone), phone


def test_invalid_e164():
    for phone in ("79261234567", "+0926123", "8-926-123-45-67", "+7926", "", "+7926123456789012"):
        assert not is_valid_e164(phone), phone


def test_normalize_then_validate():
    assert normalize_phone("+7 (926) 123-45-67") == "+79261234567"
    assert is_valid_e164(normalize_phone("+7 926 123 45 67"))


def test_mask_phone():
    masked = mask_phone("+79261234567")
    assert "1234567" not in masked and masked.startswith("+7926") and masked.endswith("67")


def test_mask_phones_in_text():
    text = "звоним на +79261234567 и +14155552671"
    masked = mask_phones_in_text(text)
    assert "+79261234567" not in masked and "+14155552671" not in masked


def test_json_formatter_masks_pii_in_message_and_ctx():
    record = logging.LogRecord("test", logging.INFO, __file__, 1,
                               "call to +79261234567", None, None)
    record.ctx = {"phone": "+79261234567", "note": "lead +14155552671"}
    entry = json.loads(JsonFormatter().format(record))
    dumped = json.dumps(entry, ensure_ascii=False)
    assert "+79261234567" not in dumped and "+14155552671" not in dumped
    assert entry["level"] == "INFO"
