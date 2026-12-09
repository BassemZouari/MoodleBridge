"""Fixtures for tests against a real Moodle site created by ``integration/lab.py``.

These tests only run when ``MOODLEBRIDGE_IT_LAB`` points at the lab's
``lab.json``; otherwise they are skipped.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from moodlebridge import auth
from moodlebridge import config as config_module
from moodlebridge import transport as transport_module
from moodlebridge.client import MoodleClient
from moodlebridge.config import Config, Site
from moodlebridge.siteurl import BaseURL
from tests.conftest import MemoryStore

LAB_ENV = "MOODLEBRIDGE_IT_LAB"
_tokens: dict[str, str] = {}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def lab() -> dict[str, Any]:
    path = os.environ.get(LAB_ENV)
    if not path:
        pytest.skip(f"set {LAB_ENV} to run tests against a real Moodle (see integration/lab.py)")
    data: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
    return data


@pytest.fixture(autouse=True)
def _real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo the unit-test network guard: these tests talk to the lab site."""
    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", None)


@pytest.fixture
def lab_site(lab: dict[str, Any]) -> Site:
    return Site(
        alias="lab", url=BaseURL(lab["url"]), user_id=lab["user_id"], ca_file=Path(lab["ca_file"])
    )


@pytest.fixture
def token(lab: dict[str, Any], lab_site: Site) -> str:
    if "password" not in _tokens:
        _tokens["password"] = auth.token_from_password(lab_site, lab["username"], lab["password"])
    return _tokens["password"]


@pytest.fixture
def live(lab_site: Site, token: str) -> Iterator[MoodleClient]:
    with MoodleClient(lab_site, token) as client:
        yield client


@pytest.fixture
def lab_store(lab_site: Site, token: str) -> MemoryStore:
    store = MemoryStore()
    store.set(lab_site, token)
    config_module.save(Config().with_site(lab_site))
    return store
