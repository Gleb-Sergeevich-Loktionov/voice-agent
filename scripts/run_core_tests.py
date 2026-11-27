#!/usr/bin/env python3
"""Запуск тестов ядра без pytest (stdlib-only). В CI/локально используйте pytest —
те же файлы совместимы с ним. Этот раннер нужен для сред без зависимостей."""
from __future__ import annotations

import importlib
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEST_MODULES = [
    "tests.core.test_state_machine",
    "tests.core.test_phone_and_masking",
    "tests.core.test_prompts",
    "tests.core.test_webhooks",
    "tests.core.test_e2e_mock",
    "tests.core.test_openai_realtime",
]


def main() -> int:
    passed, failed = 0, 0
    for module_name in TEST_MODULES:
        module = importlib.import_module(module_name)
        for name in sorted(dir(module)):
            if not name.startswith("test_"):
                continue
            fn = getattr(module, name)
            if not callable(fn):
                continue
            try:
                fn()
                passed += 1
                print(f"PASS {module_name}::{name}")
            except Exception:  # noqa: BLE001
                failed += 1
                print(f"FAIL {module_name}::{name}")
                traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
