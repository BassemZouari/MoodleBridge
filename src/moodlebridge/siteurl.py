"""Strict canonical Moodle site URLs and same-site file URL checks.

A Moodle installation is identified by its ``wwwroot``: an HTTPS origin plus an
optional base path (for example ``https://lms.example.org/moodle``). Requests
and file downloads are only ever sent to the registered installation, so any
URL that arrives from a server response is validated against it first.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from .errors import UnsafeURL

MAX_URL_LENGTH = 768
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")
_PERCENT = re.compile(r"%[0-9A-Fa-f]{2}")


def _fail(code: str, message: str) -> UnsafeURL:
    return UnsafeURL(code, message)


def _host(raw: str) -> str:
    host = raw.lower()
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        pass
    if len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.split(".")):
        raise _fail("invalid_site_host", "The site URL does not contain a valid host name.")
    # Reject legacy numeric forms such as 0x7f.1 that parsers interpret differently.
    if re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]*)", host.rsplit(".", 1)[-1]):
        raise _fail("ambiguous_site_host", "The site host name is ambiguous.")
    return host


def _authority(raw: str) -> str:
    if raw.startswith("["):
        match = re.fullmatch(r"\[([0-9a-fA-F:.]+)\](?::([0-9]+))?", raw)
        if match is None:
            raise _fail("invalid_site_authority", "The site URL has an invalid host or port.")
        try:
            host = "[" + ipaddress.IPv6Address(match[1]).compressed + "]"
        except ValueError:
            raise _fail("invalid_site_host", "The site URL has an invalid IPv6 address.") from None
    else:
        match = re.fullmatch(r"([A-Za-z0-9.-]+)(?::([0-9]+))?", raw)
        if match is None:
            raise _fail("invalid_site_authority", "The site URL has an invalid host or port.")
        host = _host(match[1])
    port = match[2]
    if port is not None:
        if len(port) > 5 or port.startswith("0") or not 1 <= int(port) <= 65535:
            raise _fail("invalid_site_port", "The site URL has an invalid port.")
        if port != "443":
            host += ":" + port
    return host


@dataclass(frozen=True, slots=True)
class BaseURL:
    """Canonical HTTPS Moodle installation URL (``wwwroot``), including any base path."""

    value: str

    def __post_init__(self) -> None:
        raw = self.value
        if (
            type(raw) is not str
            or not 1 <= len(raw) <= MAX_URL_LENGTH
            or any(not 33 <= ord(c) <= 126 for c in raw)
        ):
            raise _fail("invalid_site_url", "The site URL contains unsupported characters.")
        if any(c in raw for c in ("%", "\\", "?", "#", "@")):
            raise _fail(
                "invalid_site_url",
                "Use the plain site address without credentials, query or fragment.",
            )
        match = re.fullmatch(r"https://([^/]+)(/.*)?", raw, flags=re.IGNORECASE | re.ASCII)
        if match is None:
            raise _fail("https_required", "The site URL must start with https://.")
        authority = _authority(match[1])
        path = (match[2] or "").rstrip("/")
        if path and any(
            part in (".", "..") or not _SEGMENT.fullmatch(part) for part in path[1:].split("/")
        ):
            raise _fail("invalid_site_path", "The site URL path is not a plain directory path.")
        object.__setattr__(self, "value", "https://" + authority + path)

    @classmethod
    def from_user_input(cls, text: str) -> BaseURL:
        """Accept common user input forms such as a bare host or a copied login page URL."""
        if not isinstance(text, str):
            raise _fail("invalid_site_url", "The site URL must be text.")
        value = text.strip()
        if value.lower().startswith("http://"):
            raise _fail(
                "https_required",
                "MoodleBridge only connects over HTTPS. Use the https:// address of your site.",
            )
        if "://" not in value:
            value = "https://" + value
        for suffix in (
            "/login/index.php",
            "/my/courses.php",
            "/my/index.php",
            "/my/",
            "/my",
            "/index.php",
        ):
            if value.lower().endswith(suffix):
                value = value[: -len(suffix)]
                break
        return cls(value)

    @property
    def origin(self) -> str:
        return "https://" + self.value[len("https://") :].split("/", 1)[0]

    @property
    def path(self) -> str:
        return self.value[len(self.origin) :]

    @property
    def host(self) -> str:
        return self.origin[len("https://") :]

    def endpoint(self, relative: str) -> str:
        if not relative.startswith("/"):
            raise ValueError("relative endpoint must start with '/'")
        return self.value + relative

    def __str__(self) -> str:
        return self.value


def same_site(base: BaseURL, url: str) -> bool:
    """True if *url* (as reported by the server) is exactly this installation's wwwroot."""
    try:
        return BaseURL(url.rstrip("/")).value == base.value
    except UnsafeURL:
        return False


def file_download_url(base: BaseURL, url: str) -> str:
    """Validate a file URL from a server response and return the URL to download.

    Only ``pluginfile.php`` URLs below the registered installation are accepted.
    They are rewritten to the token-authenticated ``webservice/pluginfile.php``
    form and stripped of any query string; the caller adds its own token.
    """
    try:
        if not isinstance(url, str) or len(url) > 4096:
            raise ValueError
        parts = urlsplit(url)
        if parts.scheme.lower() != "https" or parts.fragment or parts.username or parts.password:
            raise ValueError
        if _authority(parts.netloc) != base.host:
            raise ValueError
        path = parts.path
        prefix = base.path
        if path.startswith(prefix + "/pluginfile.php/"):
            path = prefix + "/webservice" + path[len(prefix) :]
        if not path.startswith(prefix + "/webservice/pluginfile.php/"):
            raise ValueError
        tail = path[len(prefix + "/webservice/pluginfile.php/") :]
        if not tail:
            raise ValueError
        for segment in tail.split("/"):
            decoded = unquote(segment, errors="strict")
            if (
                not decoded
                or decoded in (".", "..")
                or any(c in decoded for c in "/\\\0")
                or any(ord(c) < 32 or ord(c) == 127 for c in decoded)
                or _PERCENT.search(decoded)
            ):
                raise ValueError
        return base.origin + path
    except (ValueError, UnicodeError, UnsafeURL):
        raise _fail(
            "foreign_file_url",
            "Refusing a file URL that does not belong to the configured Moodle site.",
        ) from None
