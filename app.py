"""Dependency-free HTTP server for the 3x-ui usage portal."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlparse

from usage import UsageError, lookup_from_environment


ROOT = Path(__file__).resolve().parent
STATIC_ROOT = ROOT / "static"
MAX_NAME_LENGTH = 128
ENV_KEYS = {
    "XUI_CLIENT_URL_TEMPLATE",
    "XUI_API_TOKEN",
    "APP_HOST",
    "APP_PORT",
    "XUI_REQUEST_TIMEOUT",
    "XUI_CACHE_SECONDS",
    "XUI_RATE_LIMIT_PER_MINUTE",
    "USAGE_AUDIT_LOG",
}


def load_local_env(path: Path = ROOT / ".env") -> None:
    """Load this project's .env without replacing explicitly set variables."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        key, separator, value = line.strip().partition("=")
        if not separator or key not in ENV_KEYS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if not os.environ.get(key):
            os.environ[key] = value


load_local_env()


class TTLCache:
    def __init__(self, seconds: int) -> None:
        self.seconds = seconds
        self._items: dict[str, tuple[float, dict]] = {}
        self._lock = Lock()

    def get(self, key: str) -> dict | None:
        now = time.monotonic()
        with self._lock:
            item = self._items.get(key)
            if not item:
                return None
            expires, value = item
            if expires <= now:
                self._items.pop(key, None)
                return None
            return value

    def put(self, key: str, value: dict) -> None:
        with self._lock:
            self._items[key] = (time.monotonic() + self.seconds, value)
            if len(self._items) > 1000:
                now = time.monotonic()
                self._items = {key: item for key, item in self._items.items() if item[0] > now}


class RateLimiter:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, client: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60
        with self._lock:
            entries = self._requests[client]
            while entries and entries[0] < cutoff:
                entries.popleft()
            if len(entries) >= self.limit:
                return False
            entries.append(now)
            return True


CACHE = TTLCache(max(0, int(os.getenv("XUI_CACHE_SECONDS", "15"))))
RATE_LIMITER = RateLimiter(max(1, int(os.getenv("XUI_RATE_LIMIT_PER_MINUTE", "30"))))
AUDIT_LOG_PATH = Path(os.getenv("USAGE_AUDIT_LOG", str(ROOT / "usage-checks.jsonl")))
AUDIT_LOG_LOCK = Lock()


def log_usage_check(name: str) -> None:
    """Append one username lookup event to the local JSON Lines audit log."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "username": name,
    }
    try:
        with AUDIT_LOG_LOCK:
            with AUDIT_LOG_PATH.open("a", encoding="utf-8") as audit_log:
                audit_log.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        logging.getLogger(__name__).exception("Could not append usage audit log")


class PortalHandler(BaseHTTPRequestHandler):
    server_version = "UsagePortal/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        # Avoid logging query strings because they contain user identifiers.
        path = urlparse(self.path).path
        print(f'{self.address_string()} - "{self.command} {path}" {args[-2] if len(args) >= 2 else ""}')

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def _send_json(self, status: int, payload: dict, *, cache: str = "no-store") -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        try:
            body = path.read_bytes()
        except FileNotFoundError:
            self._send_json(404, {"error": {"code": "not_found", "message": "صفحه پیدا نشد."}})
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Cache-Control", "public, max-age=300" if path.name != "index.html" else "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _client_ip(self) -> str:
        # Intentionally do not trust X-Forwarded-For unless the deployment's
        # reverse proxy rewrites the socket address.
        return self.client_address[0]

    def _usage(self, query: str) -> None:
        if not RATE_LIMITER.allow(self._client_ip()):
            self._send_json(
                429,
                {"error": {"code": "rate_limited", "message": "تعداد درخواست‌ها زیاد است. یک دقیقه دیگر تلاش کنید."}},
            )
            return
        name = parse_qs(query, keep_blank_values=True).get("name", [""])[0].strip()
        if not name or len(name) > MAX_NAME_LENGTH:
            self._send_json(
                400,
                {"error": {"code": "invalid_name", "message": "نام کاربر معتبر وارد کنید."}},
            )
            return

        log_usage_check(name)
        cached = CACHE.get(name)
        if cached:
            self._send_json(200, {"data": cached}, cache="private, max-age=5")
            return
        try:
            snapshot = lookup_from_environment(name).public_dict()
        except UsageError as exc:
            self._send_json(exc.status, {"error": {"code": exc.code, "message": str(exc)}})
            return
        except Exception:
            self._send_json(
                500,
                {"error": {"code": "internal_error", "message": "دریافت اطلاعات انجام نشد."}},
            )
            return
        CACHE.put(name, snapshot)
        self._send_json(200, {"data": snapshot}, cache="private, max-age=5")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._send_json(200, {"status": "ok"})
        elif parsed.path == "/api/usage":
            self._usage(parsed.query)
        elif parsed.path in {"/", "/index.html"}:
            self._send_file(STATIC_ROOT / "index.html")
        elif parsed.path.startswith("/static/"):
            relative = parsed.path.removeprefix("/static/")
            candidate = (STATIC_ROOT / relative).resolve()
            if STATIC_ROOT.resolve() not in candidate.parents:
                self._send_json(404, {"error": {"code": "not_found", "message": "صفحه پیدا نشد."}})
            else:
                self._send_file(candidate)
        else:
            self._send_json(404, {"error": {"code": "not_found", "message": "صفحه پیدا نشد."}})

    def do_HEAD(self) -> None:
        self.do_GET()


def main() -> None:
    host = os.getenv("APP_HOST", "127.0.0.1")
    port = int(os.getenv("APP_PORT", "3000"))
    server = ThreadingHTTPServer((host, port), PortalHandler)
    print(f"3x-ui usage portal listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

