"""Obtaining a Moodle mobile web service token.

Three methods are supported, all of them official Moodle mechanisms:

``browser``
    Single sign-on through the browser via ``admin/tool/mobile/launch.php``,
    the same flow the official Moodle app uses. Works with SSO and MFA. After
    signing in, Moodle shows a "launch the app" link to ``moodlemobile://token=...``
    whose address the user copies back into a hidden local prompt.
``password``
    Username and password exchanged at ``login/token.php``. The password is
    sent only to the configured site over HTTPS and is never stored.
``token``
    An existing token, e.g. from *Preferences → Security keys* in Moodle.

Token entry is only possible from an interactive terminal, so an AI
assistant using the MCP server can never perform or observe a login.
"""

from __future__ import annotations

import base64
import binascii
import getpass
import hashlib
import hmac
import json
import secrets
import sys
import warnings
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlencode

import httpx

from .config import Site
from .credentials import check_token
from .errors import AuthenticationError, MoodleBridgeError, ProtocolError, TransportError
from .siteurl import BaseURL, same_site
from .text import plain
from .transport import clean_server_text, http_client

SERVICE = "moodle_mobile_app"
_PASSPORT_BYTES = 16


@dataclass(frozen=True)
class PublicConfig:
    """Unauthenticated site description from ``tool_mobile_get_public_config``."""

    site_name: str
    wwwroot: str
    login_type: int | None
    release: str

    @property
    def recommended_method(self) -> str:
        # 1 = credentials in the app, 2 = browser, 3 = embedded browser (both SSO).
        return "password" if self.login_type == 1 else "browser"


def probe(
    site_url: BaseURL, *, ca_file: Any = None, transport: httpx.BaseTransport | None = None
) -> PublicConfig:
    """Check that *site_url* is a Moodle site with the mobile web service enabled."""
    body = [{"index": 0, "methodname": "tool_mobile_get_public_config", "args": {}}]
    endpoint = site_url.endpoint("/lib/ajax/service-nologin.php?info=tool_mobile_get_public_config")
    try:
        with http_client(ca_file, transport=transport, timeout=20) as http:
            response = http.post(
                endpoint,
                content=json.dumps(body),
                headers={"Content-Type": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise TransportError(
            "site_unreachable", f"Could not reach {site_url.host}: {type(exc).__name__}."
        ) from None
    if response.status_code != 200 or "json" not in response.headers.get("Content-Type", ""):
        raise ProtocolError(
            "not_moodle",
            f"{site_url} did not answer like a Moodle site (HTTP {response.status_code}). "
            "Check the address; it must be the site's root (wwwroot).",
        )
    try:
        payload = response.json()
        entry = payload[0]
    except (ValueError, LookupError, TypeError):
        raise ProtocolError(
            "not_moodle", f"{site_url} did not answer like a Moodle site."
        ) from None
    if not isinstance(entry, dict) or entry.get("error"):
        exception = entry.get("exception") if isinstance(entry, dict) else None
        code = exception.get("errorcode") if isinstance(exception, dict) else None
        raise ProtocolError(
            "mobile_service_disabled",
            "The site does not offer the Moodle mobile web service"
            + (f" ({clean_server_text(code, limit=60)})" if code else "")
            + ". Ask the site administrator to enable 'Web services for mobile devices'.",
        )
    raw_data = entry.get("data")
    data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
    raw_root = data.get("wwwroot")
    wwwroot = raw_root if isinstance(raw_root, str) else ""
    login_type = data.get("typeoflogin")
    return PublicConfig(
        site_name=plain(data.get("sitename")),
        wwwroot=wwwroot,
        login_type=login_type if type(login_type) is int else None,
        release=plain(data.get("release")),
    )


def check_wwwroot(site_url: BaseURL, public: PublicConfig) -> None:
    if public.wwwroot and not same_site(site_url, public.wwwroot):
        raise ProtocolError(
            "site_mismatch",
            f"The site reports its address as {plain(public.wwwroot, limit=200)}. "
            "Register that exact address instead.",
        )


@dataclass(frozen=True)
class BrowserLaunch:
    site_url: BaseURL
    passport: str

    @classmethod
    def create(cls, site_url: BaseURL) -> BrowserLaunch:
        return cls(site_url, secrets.token_hex(_PASSPORT_BYTES))

    @property
    def url(self) -> str:
        query = urlencode(
            {
                "service": SERVICE,
                "passport": self.passport,
                "urlscheme": "moodlemobile",
                # Show a page with a copyable link instead of a bare redirect.
                "confirmed": "1",
            }
        )
        return self.site_url.endpoint("/admin/tool/mobile/launch.php?" + query)

    def parse(self, callback: str) -> str:
        """Extract the token from the ``moodlemobile://token=...`` link."""
        callback = callback.strip() if isinstance(callback, str) else ""
        prefix = "moodlemobile://token="
        if not callback.startswith(prefix) or len(callback) > 4096:
            raise AuthenticationError(
                "invalid_callback",
                "Expected a link starting with moodlemobile://token=",
            )
        try:
            raw = base64.b64decode(unquote(callback[len(prefix) :]), validate=True)
            fields = raw.decode("ascii").split(":::")
        except (ValueError, UnicodeError, binascii.Error):
            raise AuthenticationError(
                "invalid_callback", "The link could not be decoded."
            ) from None
        # Moodle's correlation value is md5(wwwroot . passport); it binds the response
        # to this launch and site. It is a protocol check, not a cryptographic signature.
        expected = hashlib.md5(
            (self.site_url.value + self.passport).encode(), usedforsecurity=False
        ).hexdigest()
        if len(fields) not in (2, 3) or not hmac.compare_digest(fields[0], expected):
            raise AuthenticationError(
                "callback_mismatch",
                "The link does not belong to this login attempt or site. Start the login again.",
            )
        # The optional third field (private token) is deliberately discarded.
        return check_token(fields[1])


def token_from_password(
    site: Site, username: str, password: str, *, transport: httpx.BaseTransport | None = None
) -> str:
    try:
        with http_client(site.ca_file, transport=transport, timeout=30) as http:
            response = http.post(
                site.url.endpoint("/login/token.php"),
                data={"username": username, "password": password, "service": SERVICE},
            )
    except httpx.HTTPError as exc:
        raise TransportError(
            "site_unreachable", f"Could not reach {site.url.host}: {type(exc).__name__}."
        ) from None
    if response.status_code != 200:
        raise ProtocolError(
            "login_failed", f"The login endpoint answered HTTP {response.status_code}."
        )
    try:
        data = response.json()
    except ValueError:
        raise ProtocolError("login_failed", "The login endpoint did not return JSON.") from None
    if not isinstance(data, dict):
        raise ProtocolError("login_failed", "Unexpected login response.")
    if "token" not in data:
        code = clean_server_text(data.get("errorcode"), limit=60) or "unknown"
        message = clean_server_text(data.get("error"), limit=300)
        if code in ("invalidlogin", "usernotconfirmed", "suspended"):
            raise AuthenticationError(code, message or "Invalid username or password.")
        raise AuthenticationError(
            code,
            (message or "Password login failed.")
            + " If your site uses single sign-on, use: moodlebridge login --method browser",
        )
    return check_token(str(data["token"]))


def require_terminal() -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise MoodleBridgeError(
            "interactive_terminal_required",
            "Logging in requires an interactive terminal; secrets are never read from pipes.",
        )


def hidden_input(prompt: str) -> str:
    require_terminal()
    with warnings.catch_warnings():
        # getpass falls back to echoing input when it cannot disable echo; refuse that.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except (getpass.GetPassWarning, EOFError):
            raise MoodleBridgeError(
                "secure_input_unavailable", "Hidden input is not available in this terminal."
            ) from None
