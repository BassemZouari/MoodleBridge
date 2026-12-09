"""Token storage.

Tokens are kept in the operating system credential store through ``keyring``
(Windows Credential Manager, macOS Keychain, Secret Service on Linux). They are
keyed by the canonical site URL, so renaming a site keeps its token while
pointing an alias at a different server never reuses one.

For headless use (CI, containers) a token can instead be supplied in the
environment variable ``MOODLEBRIDGE_TOKEN_<SITE>``, where ``<SITE>`` is the
site name in upper case with hyphens replaced by underscores. There is no
plain-text file fallback.
"""

from __future__ import annotations

import os
import re
from typing import Any, Protocol

from .config import Site
from .errors import CredentialError

SERVICE = "moodlebridge"
TOKEN = re.compile(r"[A-Za-z0-9]{20,128}")


def env_var(alias: str) -> str:
    return "MOODLEBRIDGE_TOKEN_" + alias.upper().replace("-", "_")


def check_token(token: str) -> str:
    token = token.strip() if isinstance(token, str) else ""
    if not TOKEN.fullmatch(token):
        raise CredentialError(
            "invalid_token_format",
            "That does not look like a Moodle web service token "
            "(expected 20-128 letters and digits).",
        )
    return token


class TokenStore(Protocol):
    def get(self, site: Site) -> str | None:
        """Return the stored token for *site*, or ``None``."""

    def set(self, site: Site, token: str) -> None:
        """Store *token* for *site*, replacing any previous one."""

    def delete(self, site: Site) -> bool:
        """Delete the token for *site*; return whether one existed."""


class KeyringStore:
    """Default store backed by the system keyring."""

    def _keyring(self) -> Any:
        import keyring
        import keyring.errors

        return keyring, keyring.errors

    def get(self, site: Site) -> str | None:
        keyring, errors = self._keyring()
        try:
            value = keyring.get_password(SERVICE, site.url.value)
        except errors.KeyringError as exc:
            raise _unavailable(exc) from None
        return value or None

    def set(self, site: Site, token: str) -> None:
        keyring, errors = self._keyring()
        try:
            keyring.set_password(SERVICE, site.url.value, check_token(token))
        except errors.KeyringError as exc:
            raise _unavailable(exc) from None

    def delete(self, site: Site) -> bool:
        keyring, errors = self._keyring()
        try:
            keyring.delete_password(SERVICE, site.url.value)
        except errors.PasswordDeleteError:
            return False
        except errors.KeyringError as exc:
            raise _unavailable(exc) from None
        return True


def _unavailable(exc: Exception) -> CredentialError:
    return CredentialError(
        "keyring_unavailable",
        "No usable system credential store was found "
        f"({type(exc).__name__}). On Linux, install and unlock a Secret Service "
        "provider such as GNOME Keyring or KWallet, or provide the token through the "
        "MOODLEBRIDGE_TOKEN_<SITE> environment variable.",
    )


def resolve_token(site: Site, store: TokenStore) -> str:
    """Return the token for *site*: environment override first, then the store."""
    from_env = os.environ.get(env_var(site.alias))
    if from_env:
        return check_token(from_env)
    token = store.get(site)
    if token is None:
        raise CredentialError(
            "not_logged_in",
            f"No token is stored for '{site.alias}'. Run: moodlebridge login --site {site.alias}",
        )
    return check_token(token)
