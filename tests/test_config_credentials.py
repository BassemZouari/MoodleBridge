from pathlib import Path

import pytest

from moodlebridge import config as config_module
from moodlebridge.config import Config, Site, check_alias, default_config_path
from moodlebridge.credentials import KeyringStore, check_token, env_var, resolve_token
from moodlebridge.errors import ConfigError, CredentialError
from moodlebridge.siteurl import BaseURL
from tests.conftest import MemoryStore
from tests.fakemoodle import TOKEN


def site(alias: str = "uni", url: str = "https://moodle.example.org", **kw: object) -> Site:
    return Site(alias=alias, url=BaseURL(url), **kw)  # type: ignore[arg-type]


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    cfg = Config(path=path).with_site(site(user_id=7, ca_file=tmp_path / 'ca "x".pem'))
    cfg = cfg.with_site(site("work", "https://lms.example.org/moodle"))
    config_module.save(cfg)
    loaded = config_module.load(path)
    assert loaded.sites == cfg.sites
    assert loaded.default_site == "uni"
    assert "token" not in path.read_text().lower().replace("tokens are stored", "")


def test_missing_file_is_empty(tmp_path: Path) -> None:
    cfg = config_module.load(tmp_path / "missing.toml")
    assert cfg.sites == {}
    with pytest.raises(ConfigError, match="site add"):
        cfg.site()


def test_default_resolution() -> None:
    cfg = Config().with_site(site())
    assert cfg.site().alias == "uni"
    cfg = cfg.with_site(site("b", "https://b.example.org"))
    assert cfg.site().alias == "uni"  # first site became the default
    cfg = cfg.without_site("uni")
    assert cfg.site().alias == "b"  # single remaining site
    with pytest.raises(ConfigError, match="Unknown site"):
        cfg.site("nope")


def test_multiple_sites_without_default_require_choice() -> None:
    cfg = Config(sites={"a": site("a"), "b": site("b", "https://b.example.org")})
    with pytest.raises(ConfigError, match="--site"):
        cfg.site()


def test_same_url_twice_is_refused() -> None:
    cfg = Config().with_site(site("a"))
    with pytest.raises(ConfigError, match="already configured"):
        cfg.with_site(site("b"))


@pytest.mark.parametrize("alias", ["Uni", "1uni", "uni_x", "", "a" * 33, "uni/../x"])
def test_invalid_alias(alias: str) -> None:
    with pytest.raises(ConfigError):
        check_alias(alias)


@pytest.mark.parametrize(
    "content",
    [
        "sites = 3",
        "[sites.uni]\nurl = 'http://insecure.example'",
        "[sites.uni]\nurl = 'https://a.example'\nuser_id = -1",
        "[sites.Bad]\nurl = 'https://a.example'",
        "default_site = 'x'\n[sites.uni]\nurl = 'https://a.example'",
        "[sites.a]\nurl = 'https://a.example'\n[sites.b]\nurl = 'https://a.example/'",
        "not toml ===",
    ],
)
def test_invalid_files(tmp_path: Path, content: str) -> None:
    path = tmp_path / "c.toml"
    path.write_text(content)
    with pytest.raises(ConfigError):
        config_module.load(path)


def test_config_path_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOODLEBRIDGE_CONFIG", str(tmp_path / "x.toml"))
    assert default_config_path() == tmp_path / "x.toml"


def test_token_resolution_prefers_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    store = MemoryStore()
    s = site("my-uni")
    with pytest.raises(CredentialError, match="login"):
        resolve_token(s, store)
    store.set(s, TOKEN)
    assert resolve_token(s, store) == TOKEN
    other = "f" * 32
    monkeypatch.setenv(env_var("my-uni"), other)
    assert env_var("my-uni") == "MOODLEBRIDGE_TOKEN_MY_UNI"
    assert resolve_token(s, store) == other


@pytest.mark.parametrize("bad", ["", "short", "x" * 129, "abc def ghi jkl mno pqr", "tok;en" * 5])
def test_token_format(bad: str) -> None:
    with pytest.raises(CredentialError):
        check_token(bad)


def test_keyring_store_maps_backend_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyring
    from keyring.backends import fail

    monkeypatch.setattr(keyring, "get_keyring", lambda: fail.Keyring())
    keyring.set_keyring(fail.Keyring())
    store = KeyringStore()
    with pytest.raises(CredentialError, match="credential store"):
        store.get(site())
    with pytest.raises(CredentialError):
        store.set(site(), TOKEN)


def test_keyring_store_uses_canonical_url(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyring
    from keyring.backend import KeyringBackend

    class Memory(KeyringBackend):
        priority = 1  # type: ignore[assignment]

        def __init__(self) -> None:
            self.data: dict[tuple[str, str], str] = {}

        def get_password(self, service: str, username: str) -> str | None:
            return self.data.get((service, username))

        def set_password(self, service: str, username: str, password: str) -> None:
            self.data[(service, username)] = password

        def delete_password(self, service: str, username: str) -> None:
            from keyring.errors import PasswordDeleteError

            if (service, username) not in self.data:
                raise PasswordDeleteError("missing")
            del self.data[(service, username)]

    backend = Memory()
    keyring.set_keyring(backend)
    store = KeyringStore()
    s = site(url="https://MOODLE.example.org/")
    store.set(s, TOKEN)
    assert backend.data == {("moodlebridge", "https://moodle.example.org"): TOKEN}
    assert store.get(site("renamed")) == TOKEN
    first, second = store.delete(s), store.delete(s)
    assert (first, second) == (True, False)
