from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from moodlebridge import config as config_module
from moodlebridge import transport as transport_module
from moodlebridge.cli import main
from moodlebridge.client import MoodleClient
from moodlebridge.config import Config, Site
from moodlebridge.siteurl import BaseURL
from tests.fakemoodle import BASE, NOW, TOKEN, USER_ID, FakeMoodle


class MemoryStore:
    def __init__(self) -> None:
        self.tokens: dict[str, str] = {}

    def get(self, site: Site) -> str | None:
        return self.tokens.get(site.url.value)

    def set(self, site: Site, token: str) -> None:
        self.tokens[site.url.value] = token

    def delete(self, site: Site) -> bool:
        return self.tokens.pop(site.url.value, None) is not None


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def fake() -> FakeMoodle:
    return FakeMoodle()


@pytest.fixture
def site() -> Site:
    return Site(alias="uni", url=BaseURL(BASE), user_id=USER_ID)


@pytest.fixture
def client(fake: FakeMoodle, site: Site) -> Iterator[MoodleClient]:
    with MoodleClient(
        site,
        TOKEN,
        http_transport=fake.transport,
        sleep=lambda _: None,
        clock=lambda: datetime.fromtimestamp(NOW, UTC),
    ) as c:
        yield c


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Never touch the real configuration, keyring or network."""
    monkeypatch.setenv(config_module.CONFIG_ENV, str(tmp_path / "config" / "config.toml"))
    for name in list(__import__("os").environ):
        if name.startswith("MOODLEBRIDGE_TOKEN_"):
            monkeypatch.delenv(name)

    def no_network(request):  # type: ignore[no-untyped-def]
        raise AssertionError(f"unexpected network access: {request.url.host}")

    import httpx
    import keyring
    from keyring.backends import fail

    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", httpx.MockTransport(no_network))
    keyring.set_keyring(fail.Keyring())  # any accidental real keyring use fails loudly


@pytest.fixture
def configured(
    monkeypatch: pytest.MonkeyPatch, fake: FakeMoodle, site: Site, store: MemoryStore
) -> Config:
    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", fake.transport)
    cfg = Config().with_site(site)
    config_module.save(cfg)
    store.set(site, TOKEN)
    return cfg


@pytest.fixture
def run(
    store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> Callable[..., tuple[int, str, str]]:
    def invoke(*argv: str) -> tuple[int, str, str]:
        code = main(list(argv), store=store)
        out, err = capsys.readouterr()
        return code, out, err

    return invoke


@pytest.fixture
def run_json(run: Callable[..., tuple[int, str, str]]) -> Callable[..., object]:
    def invoke(*argv: str) -> object:
        code, out, err = run("--json", *argv)
        assert code == 0, err
        return json.loads(out)

    return invoke
