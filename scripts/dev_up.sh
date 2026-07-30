#!/usr/bin/env bash
# Одна команда для полного стенда (M0): сборка, запуск, ожидание healthcheck.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Создан .env из .env.example (режим mock)"
fi

mkdir -p logs
docker compose up --build -d

echo -n "Ожидание healthcheck"
for i in $(seq 1 60); do
  if curl -fsS http://localhost:8000/healthz >/dev/null 2>&1; then
    echo
    echo "✓ Стенд поднят: http://localhost:8000 (логин/пароль — см. .env)"
    echo "  Тестовый звонок через CLI: python scripts/simulate_call.py --api-url http://localhost:8000"
    exit 0
  fi
  echo -n "."
  sleep 2
done
echo
echo "✗ API не ответил за 120 секунд. Логи: docker compose logs api"
exit 1
