#!/usr/bin/env python3
"""Эталонный приёмник webhook (допущение 5): проверяет HMAC-подпись и печатает payload.

stdlib-only — можно запустить на любой машине без зависимостей.
Использование:
  WEBHOOK_SECRET=change-me python scripts/webhook_receiver.py --port 9000
  затем в запросе callback_url=http://host.docker.internal:9000/webhook
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

SIGNATURE_HEADER = "X-Signature-SHA256"


def verify(body: bytes, secret: str, header_value: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value or "")


class Handler(BaseHTTPRequestHandler):
    secret = "change-me"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        signature = self.headers.get(SIGNATURE_HEADER, "")
        ok = verify(body, self.secret, signature)
        print(f"\n--- webhook получен ({self.path}) ---")
        print(f"подпись валидна: {ok}")
        try:
            print(json.dumps(json.loads(body), ensure_ascii=False, indent=2))
        except json.JSONDecodeError:
            print(body.decode("utf-8", errors="replace"))
        status = 200 if ok else 401
        self.send_response(status)
        self.end_headers()
        self.wfile.write(b'{"ok": true}' if ok else b'{"ok": false, "error": "bad signature"}')

    def log_message(self, *args) -> None:  # тише шум в консоли
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--secret", default=os.environ.get("WEBHOOK_SECRET", "change-me"))
    args = parser.parse_args()
    Handler.secret = args.secret
    server = HTTPServer(("0.0.0.0", args.port), Handler)
    print(f"Приёмник слушает на :{args.port}, секрет из {'--secret/WEBHOOK_SECRET'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
