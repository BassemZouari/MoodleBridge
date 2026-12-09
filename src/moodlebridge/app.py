"""Shared composition helpers used by the CLI and the MCP server."""

from __future__ import annotations

from pathlib import Path

from . import config as config_module
from .client import MoodleClient
from .config import Config
from .credentials import KeyringStore, TokenStore, resolve_token
from .errors import ProtocolError


def open_client(
    alias: str | None,
    *,
    config: Config | None = None,
    store: TokenStore | None = None,
    config_path: Path | None = None,
) -> MoodleClient:
    cfg = config or config_module.load(config_path)
    site = cfg.site(alias)
    token = resolve_token(site, store or KeyringStore())
    return MoodleClient(site, token)


def resolve_course(client: MoodleClient, ref: str | int) -> int:
    """Accept a course ID or an unambiguous part of a course's short or full name."""
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        value = int(ref)
        if value < 1:
            raise ProtocolError("invalid_argument", "Course IDs are positive integers.")
        return value
    needle = ref.strip().casefold()
    if not needle:
        raise ProtocolError("invalid_argument", "Give a course ID or name.")
    courses = client.courses()
    exact = [c for c in courses if needle in (c.short_name.casefold(), c.full_name.casefold())]
    matches = exact or [
        c for c in courses if needle in c.short_name.casefold() or needle in c.full_name.casefold()
    ]
    if len(matches) == 1:
        return matches[0].id
    if not matches:
        raise ProtocolError("unknown_course", f"No enrolled course matches '{ref}'.")
    names = ", ".join(f"{c.short_name} ({c.id})" for c in matches[:8])
    raise ProtocolError("ambiguous_course", f"'{ref}' matches several courses: {names}")
