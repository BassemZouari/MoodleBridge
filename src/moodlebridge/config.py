"""Local configuration: registered Moodle sites and their non-secret settings.

The configuration file is TOML. It never contains tokens; those live in the
operating system credential store (see :mod:`moodlebridge.credentials`).
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from .errors import ConfigError, UnsafeURL
from .siteurl import BaseURL

ALIAS = re.compile(r"[a-z][a-z0-9-]{0,31}")
MAX_SITES = 32
CONFIG_ENV = "MOODLEBRIDGE_CONFIG"


def default_config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    platform = sys.platform  # a variable keeps type checkers platform-neutral
    if platform == "win32":
        root = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(root) / "MoodleBridge" / "config.toml"
    if platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MoodleBridge" / "config.toml"
    root = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(root) / "moodlebridge" / "config.toml"


def check_alias(alias: str) -> str:
    if not isinstance(alias, str) or not ALIAS.fullmatch(alias):
        raise ConfigError(
            "invalid_alias",
            "Site names must start with a letter and contain only lowercase letters, "
            "digits and hyphens (at most 32 characters).",
        )
    return alias


@dataclass(frozen=True)
class Site:
    alias: str
    url: BaseURL
    user_id: int | None = None
    ca_file: Path | None = None


@dataclass(frozen=True)
class Config:
    sites: dict[str, Site] = field(default_factory=dict)
    default_site: str | None = None
    path: Path | None = None

    def site(self, alias: str | None = None) -> Site:
        if not self.sites:
            raise ConfigError(
                "no_sites",
                "No Moodle site is configured. Run: moodlebridge site add <name> <url>",
            )
        if alias is None:
            if self.default_site is not None:
                alias = self.default_site
            elif len(self.sites) == 1:
                alias = next(iter(self.sites))
            else:
                raise ConfigError(
                    "site_required",
                    "Several sites are configured; choose one with --site "
                    f"({', '.join(sorted(self.sites))}) or set a default.",
                )
        site = self.sites.get(alias)
        if site is None:
            raise ConfigError(
                "unknown_site",
                f"Unknown site '{alias}'. Configured sites: {', '.join(sorted(self.sites))}.",
            )
        return site

    def with_site(self, site: Site) -> Config:
        for other in self.sites.values():
            if other.alias != site.alias and other.url == site.url:
                raise ConfigError(
                    "duplicate_site_url",
                    f"{site.url} is already configured as '{other.alias}'.",
                )
        if site.alias not in self.sites and len(self.sites) >= MAX_SITES:
            raise ConfigError("too_many_sites", f"At most {MAX_SITES} sites can be configured.")
        sites = dict(self.sites)
        sites[site.alias] = site
        default = self.default_site or (site.alias if len(sites) == 1 else None)
        return replace(self, sites=sites, default_site=default)

    def without_site(self, alias: str) -> Config:
        self.site(alias)
        sites = {k: v for k, v in self.sites.items() if k != alias}
        default = self.default_site if self.default_site != alias else None
        if default is None and len(sites) == 1:
            default = next(iter(sites))
        return replace(self, sites=sites, default_site=default)


def load(path: Path | None = None) -> Config:
    path = path or default_config_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return Config(path=path)
    except OSError as exc:
        raise ConfigError("config_unreadable", f"Cannot read {path}: {exc.strerror}") from None
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError("config_invalid", f"{path} is not valid TOML: {exc}") from None
    return _parse(data, path)


def _parse(data: dict[str, object], path: Path) -> Config:
    raw_sites = data.get("sites", {})
    if not isinstance(raw_sites, dict):
        raise ConfigError("config_invalid", f"{path}: [sites] must be a table.")
    sites: dict[str, Site] = {}
    for alias, entry in raw_sites.items():
        check_alias(alias)
        if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
            raise ConfigError("config_invalid", f"{path}: site '{alias}' needs a url.")
        user_id = entry.get("user_id")
        if user_id is not None and (type(user_id) is not int or user_id < 1):
            raise ConfigError("config_invalid", f"{path}: site '{alias}' has an invalid user_id.")
        ca_file = entry.get("ca_file")
        if ca_file is not None and not isinstance(ca_file, str):
            raise ConfigError("config_invalid", f"{path}: site '{alias}' has an invalid ca_file.")
        try:
            url = BaseURL(entry["url"])
        except UnsafeURL as exc:
            raise ConfigError("config_invalid", f"{path}: site '{alias}': {exc.message}") from None
        sites[alias] = Site(
            alias=alias,
            url=url,
            user_id=user_id,
            ca_file=Path(ca_file).expanduser() if ca_file else None,
        )
    urls = [s.url for s in sites.values()]
    if len(set(urls)) != len(urls):
        raise ConfigError("config_invalid", f"{path}: the same URL is configured twice.")
    default = data.get("default_site")
    if default is not None and (not isinstance(default, str) or default not in sites):
        raise ConfigError("config_invalid", f"{path}: default_site does not name a site.")
    return Config(sites=sites, default_site=default, path=path)


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    if any(ord(c) < 32 or ord(c) == 127 for c in escaped):
        raise ConfigError("config_invalid", "Configuration values cannot contain control text.")
    return '"' + escaped + '"'


def dumps(config: Config) -> str:
    lines = ["# MoodleBridge configuration. Tokens are stored in the system keyring.", ""]
    if config.default_site:
        lines += [f"default_site = {_quote(config.default_site)}", ""]
    for alias in sorted(config.sites):
        site = config.sites[alias]
        lines.append(f"[sites.{alias}]")
        lines.append(f"url = {_quote(site.url.value)}")
        if site.user_id is not None:
            lines.append(f"user_id = {site.user_id}")
        if site.ca_file is not None:
            lines.append(f"ca_file = {_quote(str(site.ca_file))}")
        lines.append("")
    return "\n".join(lines)


def save(config: Config) -> Path:
    path = config.path or default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = dumps(config)
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path
