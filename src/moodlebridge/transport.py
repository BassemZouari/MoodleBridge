"""HTTP transport for the Moodle REST web service and token-authenticated files.

Security properties:

* only the registered installation is contacted; redirects are never followed;
* TLS certificates are always verified (optionally against a site-specific CA);
* proxy and other settings from the environment are ignored;
* the token is sent in the POST body for API calls and is never part of an
  error message, exception chain or log record;
* response sizes are bounded and JSON is parsed defensively.
"""

from __future__ import annotations

import json
import logging
import re
import ssl
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import IO, Any

import httpx
import truststore

from . import __version__
from .errors import (
    AccessDenied,
    AuthenticationError,
    MoodleBridgeError,
    NotSupported,
    ProtocolError,
    RemoteError,
    TransportError,
)
from .siteurl import BaseURL

MAX_JSON_BYTES = 32 * 1024 * 1024
MAX_RETRY_AFTER = 10.0
USER_AGENT = f"MoodleBridge/{__version__} (+https://github.com/bassemzouari/MoodleBridge)"
_IDENTIFIER = re.compile(r"[A-Za-z0-9_]{1,80}")
_TOKEN_IN_TEXT = re.compile(r"(?i)((?:ws)?token=)[A-Za-z0-9]+")

_REAUTH_CODES = frozenset({"invalidtoken", "tokenexpired", "invalidtokenexception"})
_DENIED_CODES = frozenset(
    {"accessexception", "nopermissions", "requireloginerror", "accessdenied", "notingroup"}
)
_UNSUPPORTED_CODES = frozenset({"invalidfunction", "wsfunctionnotavailable", "servicenotavailable"})


class _RedactTokens(logging.Filter):
    """Keep tokens out of third-party HTTP library log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed third-party record
            return False
        if "token=" in message.lower():
            record.msg = _TOKEN_IN_TEXT.sub(r"\1[redacted]", message)
            record.args = None
        return True


for _name in ("httpx", "httpcore"):
    _logger = logging.getLogger(_name)
    _logger.addFilter(_RedactTokens())
    if _logger.level == logging.NOTSET:
        _logger.setLevel(logging.WARNING)


def flatten(params: Mapping[str, Any]) -> dict[str, str]:
    """Serialize parameters in Moodle's bracket notation, refusing unexpected types."""
    result: dict[str, str] = {}

    def visit(key: str, value: Any) -> None:
        if isinstance(value, Mapping):
            for name, item in value.items():
                if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
                    raise ProtocolError("invalid_parameter_name")
                visit(f"{key}[{name}]" if key else name, item)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                visit(f"{key}[{index}]", item)
        elif isinstance(value, bool):
            result[key] = "1" if value else "0"
        elif type(value) in (str, int):
            result[key] = str(value)
        else:
            raise ProtocolError("invalid_parameter_type")

    visit("", params)
    return result


def ssl_context(ca_file: Path | None) -> ssl.SSLContext:
    """Verify servers with the operating system's trust store (plus *ca_file*, if given).

    Using the OS store means certificates that an institution installs on managed
    machines are trusted exactly as in the browser.
    """
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if ca_file is not None:
        try:
            context.load_verify_locations(cafile=str(ca_file))
        except (OSError, ssl.SSLError):
            raise TransportError(
                "ca_file_unusable", f"The configured CA file {ca_file} could not be loaded."
            ) from None
    return context


#: Test seam: an ``httpx`` transport used when none is passed explicitly.
DEFAULT_TRANSPORT: httpx.BaseTransport | None = None


def http_client(
    ca_file: Path | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30.0,
) -> httpx.Client:
    return httpx.Client(
        transport=transport or DEFAULT_TRANSPORT,
        verify=ssl_context(ca_file),
        timeout=httpx.Timeout(timeout, connect=10.0),
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )


def _tls_failure(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLError):
            return True
        current = current.__cause__ or current.__context__
    return "CERTIFICATE_VERIFY_FAILED" in str(exc)


def _retry_delay(header: str | None, attempt: int) -> float | None:
    if header is None:
        return 0.5 * (1 << attempt)
    try:
        delay = float(int(header))
    except ValueError:
        try:
            delay = (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, float(delay)) if delay <= MAX_RETRY_AFTER else None


def clean_server_text(value: object, *, limit: int = 300) -> str:
    """Make server-provided error text safe to display."""
    if not isinstance(value, str):
        return ""
    text = _TOKEN_IN_TEXT.sub(r"\1[redacted]", value)
    text = "".join(c if c.isprintable() else " " for c in text)
    text = " ".join(text.split())
    return text[:limit]


def moodle_error(payload: Mapping[str, Any], token: str = "") -> MoodleBridgeError:
    raw_code = payload.get("errorcode")
    code = raw_code if isinstance(raw_code, str) and _IDENTIFIER.fullmatch(raw_code) else "unknown"
    detail = clean_server_text(payload.get("message"))
    if token:
        detail = detail.replace(token, "[redacted]")
    if code in _REAUTH_CODES:
        return AuthenticationError(
            "token_rejected",
            "The site rejected the stored token (it may have expired or been revoked). "
            "Run: moodlebridge login",
        )
    if code in _DENIED_CODES:
        return AccessDenied(code, detail or "The site denied access to this data.")
    if code in _UNSUPPORTED_CODES:
        return NotSupported(code, detail or "The site does not offer this function.")
    return RemoteError(code, f"Moodle error '{code}'" + (f": {detail}" if detail else ""))


class Transport:
    """Authenticated access to one Moodle installation."""

    def __init__(
        self,
        base: BaseURL,
        token: str,
        *,
        ca_file: Path | None = None,
        http_transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
        max_attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(base, BaseURL):
            raise TypeError("base must be a BaseURL")
        self.base = base
        self._token = token
        self._sleep = sleep
        self._attempts = max(1, max_attempts)
        self._http = http_client(ca_file, transport=http_transport, timeout=timeout)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Transport:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def call(self, function: str, params: Mapping[str, Any] | None = None) -> Any:
        if not _IDENTIFIER.fullmatch(function):
            raise ProtocolError("invalid_function_name")
        data = flatten(params or {})
        data.update(wstoken=self._token, wsfunction=function, moodlewsrestformat="json")
        endpoint = self.base.endpoint("/webservice/rest/server.php")
        payload = self._with_retries(lambda: self._post_json(endpoint, data))
        if isinstance(payload, dict) and ("exception" in payload or "errorcode" in payload):
            raise moodle_error(payload, self._token)
        return payload

    def download(self, url: str, sink: IO[bytes], *, max_bytes: int) -> int:
        """Stream a validated ``webservice/pluginfile.php`` URL into *sink*."""

        def attempt() -> int:
            written = 0
            with self._http.stream("GET", url, params={"token": self._token}) as response:
                self._check_status(response)
                # Moodle reports file errors (such as an invalid token) as a small JSON
                # document with status 200; check the first chunk of JSON bodies for that.
                may_be_error = (
                    response.headers.get("Content-Type", "").lower().startswith("application/json")
                )
                head = bytearray()
                for chunk in response.iter_bytes(65536):
                    written += len(chunk)
                    if written > max_bytes:
                        raise ProtocolError(
                            "file_too_large",
                            f"The file is larger than the {max(1, max_bytes >> 20)} MiB limit.",
                        )
                    if may_be_error and len(head) < 65536:
                        head.extend(chunk)
                        if len(head) < 65536:
                            continue
                        sink.write(head)
                        may_be_error = False
                        continue
                    sink.write(chunk)
                if may_be_error:
                    try:
                        payload = json.loads(head)
                    except (ValueError, RecursionError):
                        payload = None
                    if isinstance(payload, dict) and "errorcode" in payload:
                        raise moodle_error(payload, self._token)
                    sink.write(head)
            return written

        start = sink.tell() if sink.seekable() else None

        def restartable() -> int:
            if start is not None:
                sink.seek(start)
                sink.truncate()
            return attempt()

        return self._with_retries(restartable)

    def _check_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if 300 <= status < 400:
            raise ProtocolError(
                "redirect_refused",
                "The site answered with a redirect; MoodleBridge does not follow redirects. "
                "Check that the configured URL is the exact site address.",
            )
        if status == 401:
            raise AuthenticationError("http_unauthorized", "The site rejected the credentials.")
        if status == 403:
            raise AccessDenied("http_forbidden", "The site denied access (HTTP 403).")
        if status == 404:
            raise RemoteError(
                "http_not_found", "The site reported that the resource was not found."
            )
        if status in (429, 502, 503, 504):
            raise _Retryable(status, response.headers.get("Retry-After"))
        if status != 200:
            raise TransportError("unexpected_http_status", f"Unexpected HTTP status {status}.")

    def _post_json(self, endpoint: str, data: dict[str, str]) -> Any:
        with self._http.stream("POST", endpoint, data=data) as response:
            self._check_status(response)
            kind = response.headers.get("Content-Type", "").lower()
            if "json" not in kind:
                raise ProtocolError(
                    "non_json_response",
                    "The site did not return JSON. Is this the correct Moodle address, and "
                    "are web services enabled?",
                )
            body = bytearray()
            for chunk in response.iter_bytes(65536):
                body.extend(chunk)
                if len(body) > MAX_JSON_BYTES:
                    raise ProtocolError("response_too_large", "The response is too large.")
        try:
            return json.loads(body)
        except (ValueError, RecursionError):
            raise ProtocolError("malformed_json", "The site returned malformed JSON.") from None

    def _with_retries[T](self, operation: Callable[[], T]) -> T:
        for attempt in range(self._attempts):
            last = attempt == self._attempts - 1
            try:
                return operation()
            except _Retryable as exc:
                delay = _retry_delay(exc.retry_after, attempt)
                if last or delay is None:
                    raise TransportError(
                        "rate_limited" if exc.status == 429 else "service_unavailable",
                        "The site is rate limiting requests."
                        if exc.status == 429
                        else f"The site is temporarily unavailable (HTTP {exc.status}).",
                    ) from None
                self._sleep(delay)
            except httpx.TimeoutException:
                if last:
                    raise TransportError("timeout", "The site did not respond in time.") from None
                self._sleep(0.5 * 2**attempt)
            except httpx.TransportError as exc:
                if _tls_failure(exc):
                    raise TransportError(
                        "tls_failure",
                        "The site's TLS certificate could not be verified. If your institution "
                        "uses a private certificate authority, set ca_file for this site.",
                    ) from None
                if last:
                    raise TransportError(
                        "network_failure", f"Could not connect to {self.base.host}."
                    ) from None
                self._sleep(0.5 * 2**attempt)
            except httpx.HTTPError:
                raise TransportError("http_failure", "The HTTP request failed.") from None
        raise AssertionError("unreachable")  # pragma: no cover


class _Retryable(Exception):
    def __init__(self, status: int, retry_after: str | None) -> None:
        self.status = status
        self.retry_after = retry_after
