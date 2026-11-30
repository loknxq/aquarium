"""CSRF protection, bounded per-process throttling and request observability."""

import hmac
import logging
import math
import time
from collections import OrderedDict, deque
from urllib.parse import urlsplit

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings


logger = logging.getLogger("aquarium.requests")
MAX_REQUEST_BYTES = 3 * 1024 * 1024
AUTH_PATHS = frozenset({"/api/login", "/api/register", "/api/profile/change-password"})


class AuthRateLimiter:
    """A bounded in-memory limiter; use a shared gateway for multiple workers."""

    def __init__(self, limit: int, window_seconds: int, max_keys: int):
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._buckets = OrderedDict()

    def reset(self) -> None:
        """Reset state explicitly for isolated tests, without bypassing checks."""
        self._buckets.clear()

    def check(self, key: tuple[str, str]) -> int:
        now = time.monotonic()
        # Remove expired keys from the least recently used end.
        while self._buckets:
            first_key, attempts = next(iter(self._buckets.items()))
            if attempts and attempts[-1] > now - self.window_seconds:
                break
            self._buckets.pop(first_key)
        attempts = self._buckets.get(key)
        if attempts is None:
            if len(self._buckets) >= self.max_keys:
                self._buckets.popitem(last=False)
            attempts = deque()
            self._buckets[key] = attempts
        while attempts and attempts[0] <= now - self.window_seconds:
            attempts.popleft()
        self._buckets.move_to_end(key)
        if len(attempts) >= self.limit:
            return max(1, math.ceil(attempts[0] + self.window_seconds - now))
        attempts.append(now)
        return 0


auth_rate_limiter = AuthRateLimiter(
    settings.AUTH_RATE_LIMIT,
    settings.AUTH_RATE_WINDOW_SECONDS,
    settings.AUTH_RATE_MAX_KEYS,
)


def origin_matches(origin: str, request: Request) -> bool:
    try:
        actual = urlsplit(origin)
        expected = urlsplit(str(request.base_url))
        if actual.scheme not in {"http", "https"} or not actual.hostname:
            return False
        if actual.username or actual.password or actual.path or actual.query or actual.fragment:
            return False
        actual_port = actual.port or (443 if actual.scheme == "https" else 80)
        expected_scheme = "https" if settings.vercel_deployed else expected.scheme
        expected_port = expected.port or (443 if expected_scheme == "https" else 80)
        return (actual.scheme, actual.hostname, actual_port) == (
            expected_scheme, expected.hostname, expected_port
        )
    except ValueError:
        return False


class RequestSecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive=receive)
        started = time.perf_counter()
        response_status = 500
        path = scope.get("path", "")

        async def secured_send(message):
            nonlocal response_status
            if message["type"] == "http.response.start":
                response_status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "same-origin"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                headers["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
                if path not in {"/docs", "/redoc"}:
                    headers["Content-Security-Policy"] = (
                        "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
                        "style-src 'self' 'unsafe-inline'; img-src 'self' data: https: http:; "
                        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
                        "object-src 'none'; form-action 'self'"
                    )
                if path.startswith("/api/") or path.startswith("/health"):
                    headers["Cache-Control"] = "no-store"
                if settings.vercel_deployed or (settings.secure_cookies and request.url.scheme == "https"):
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        async def reject(code, message, headers=None):
            response = JSONResponse({"error": message}, status_code=code, headers=headers)
            await response(scope, receive, secured_send)

        try:
            unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
            if path.startswith("/api/") and unsafe:
                origin = request.headers.get("origin")
                if origin is not None and not origin_matches(origin, request):
                    await reject(403, "Недопустимый Origin запроса")
                    return
                expected = request.session.get("csrf_token")
                submitted = request.headers.get("x-csrf-token", "")
                if not isinstance(expected, str) or not expected or not hmac.compare_digest(
                    expected.encode("utf-8"), submitted.encode("utf-8")
                ):
                    await reject(403, "Отсутствует или неверен CSRF-токен")
                    return
                if path in AUTH_PATHS:
                    client_host = request.client.host if request.client else "unknown"
                    retry_after = auth_rate_limiter.check((path, client_host))
                    if retry_after:
                        await reject(429, "Слишком много попыток. Повторите позже", {"Retry-After": str(retry_after)})
                        return
                # Bound multipart/base64 input even when Content-Length is absent.
                try:
                    declared_length = int(request.headers.get("content-length", "0"))
                except ValueError:
                    await reject(400, "Некорректный Content-Length")
                    return
                if declared_length < 0 or declared_length > MAX_REQUEST_BYTES:
                    await reject(413, "Слишком большой запрос")
                    return
                chunks = []
                total = 0
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    total += len(chunk)
                    if total > MAX_REQUEST_BYTES:
                        await reject(413, "Слишком большой запрос")
                        return
                    chunks.append(chunk)
                    if not message.get("more_body", False):
                        break
                body = b"".join(chunks)
                delivered = False

                async def buffered_receive():
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()

                await self.app(scope, buffered_receive, secured_send)
            else:
                await self.app(scope, receive, secured_send)
        finally:
            # Only method/path/status/timing; never cookies, credentials or bodies.
            logger.info(
                "method=%s path=%r status=%d duration_ms=%.2f",
                request.method, path, response_status,
                (time.perf_counter() - started) * 1000,
            )
