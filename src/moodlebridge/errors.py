"""Error hierarchy.

Every error carries a stable machine-readable ``code`` and a human-readable
message. Messages are composed by MoodleBridge itself; they never contain an
access token, and text received from a server is sanitized before it is shown.
"""

from __future__ import annotations


class MoodleBridgeError(Exception):
    """Base class for all expected failures."""

    exit_code = 1

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message or code.replace("_", " ")
        super().__init__(self.message)

    def to_dict(self) -> dict[str, str]:
        return {"error": self.code, "message": self.message}


class ConfigError(MoodleBridgeError):
    """The local configuration is missing, invalid or inconsistent."""


class CredentialError(MoodleBridgeError):
    """No usable credential is stored, or the credential store is unavailable."""


class AuthenticationError(MoodleBridgeError):
    """The server rejected the token, or it belongs to another account or site."""

    exit_code = 3


class AccessDenied(MoodleBridgeError):
    """The server refused access to the requested data."""

    exit_code = 4


class NotSupported(MoodleBridgeError):
    """The site does not offer a required web service function to this token."""

    exit_code = 5


class RemoteError(MoodleBridgeError):
    """Moodle reported an error that has no more specific category."""


class TransportError(MoodleBridgeError):
    """The server could not be reached reliably."""

    exit_code = 6


class ProtocolError(MoodleBridgeError):
    """The server sent a response that MoodleBridge refuses to interpret."""


class UnsafeURL(MoodleBridgeError):
    """A URL is not an acceptable Moodle base URL or does not belong to the site."""


class SyncError(MoodleBridgeError):
    """A local synchronization step could not be completed safely."""
