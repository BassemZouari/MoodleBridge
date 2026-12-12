import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest

from moodlebridge import index
from moodlebridge.errors import MoodleBridgeError
from moodlebridge.index import IndexScope, index_activity, search_index
from moodlebridge.knowledge import read_activity
from tests.fakemoodle import BASE, TOKEN, USER_ID

SCOPE = IndexScope(BASE, USER_ID, 101)


def add(client, path):
    return index_activity(client, 101, path, 21, file="/intro.txt")


def test_add_search_and_refresh(client, fake, tmp_path):
    path = tmp_path / "course.sqlite"
    first = add(client, path)
    assert first.source_count == 1
    assert first.scope == SCOPE
    before = len(fake.requests)
    result = search_index(path, SCOPE, "HELLO sorted")
    assert len(fake.requests) == before
    assert not result.current_access_verified
    (hit,) = result.hits
    assert hit.source_id == first.source_id
    assert hit.text_sha256 == first.text_sha256
    assert hit.activity_url == BASE + "/mod/folder/view.php?id=21"
    assert hit.snippet == "hello sorted"
    assert TOKEN not in json.dumps(result.to_dict())
    assert "pluginfile.php" not in json.dumps(result.to_dict())
    fake.files["/31/mod_folder/content/0/intro.txt"] = b"changed content"
    second = add(client, path)
    assert second.source_count == 1
    assert second.source_id == first.source_id
    assert second.text_sha256 != first.text_sha256
    assert not search_index(path, SCOPE, "sorted").hits
    assert search_index(path, SCOPE, "changed").hits[0].snippet == "changed content"


@pytest.mark.parametrize(
    "scope",
    [
        IndexScope("https://other.example", USER_ID, 101),
        IndexScope(BASE, USER_ID + 1, 101),
        IndexScope(BASE, USER_ID, 102),
    ],
)
def test_wrong_scope(client, tmp_path, scope):
    path = tmp_path / "course.sqlite"
    add(client, path)
    before = path.read_bytes()
    with pytest.raises(MoodleBridgeError, match="another site, account or course"):
        search_index(path, scope, "hello")
    assert path.read_bytes() == before


def test_wrong_account_before_read(client, fake, tmp_path, monkeypatch):
    path = tmp_path / "course.sqlite"
    add(client, path)
    identity = client.info()
    monkeypatch.setattr(client, "info", lambda: replace(identity, user_id=USER_ID + 1))
    before = len(fake.requests)
    with pytest.raises(MoodleBridgeError, match="another site, account or course"):
        add(client, path)
    assert len(fake.requests) == before


def test_hidden_source_does_not_create_index(client, fake, tmp_path):
    sections = fake.handlers["core_course_get_contents"]({})
    sections[1]["modules"][0]["uservisible"] = False
    fake.handlers["core_course_get_contents"] = lambda p: sections
    path = tmp_path / "course.sqlite"
    with pytest.raises(MoodleBridgeError, match="visible"):
        add(client, path)
    assert not path.exists()


def test_literal_query_and_limit(client, tmp_path):
    path = tmp_path / "course.sqlite"
    add(client, path)
    assert search_index(path, SCOPE, "hello - sorted").hits
    assert not search_index(path, SCOPE, "hello OR missing").hits
    assert not search_index(path, SCOPE, "body:hello").hits
    for limit in (0, 21, True):
        with pytest.raises(MoodleBridgeError, match="Result limit"):
            search_index(path, SCOPE, "hello", limit=limit)


@pytest.mark.parametrize("query", ["", "***", "x" * 257, "x " * 17])
def test_invalid_query(tmp_path, query):
    with pytest.raises(MoodleBridgeError, match="Query"):
        search_index(tmp_path / "missing.sqlite", SCOPE, query)


def test_missing_and_foreign_database(client, tmp_path):
    path = tmp_path / "index.sqlite"
    with pytest.raises(MoodleBridgeError, match="does not exist"):
        search_index(path, SCOPE, "hello")
    assert not path.exists()
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unrelated (message TEXT)")
        db.execute("INSERT INTO unrelated VALUES ('keep')")
    before = path.read_bytes()
    with pytest.raises(MoodleBridgeError, match="Not a supported"):
        add(client, path)
    assert path.read_bytes() == before


def test_corrupt_database_refused(client, tmp_path):
    path = tmp_path / "index.sqlite"
    path.write_bytes(b"not sqlite")
    with pytest.raises(MoodleBridgeError, match="Cannot use the index"):
        add(client, path)
    assert path.read_bytes() == b"not sqlite"


def test_unsupported_schema(client, tmp_path):
    path = tmp_path / "index.sqlite"
    add(client, path)
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=9")
    with pytest.raises(MoodleBridgeError, match="Not a supported"):
        search_index(path, SCOPE, "hello")


def test_stale_write_rejected(client, tmp_path):
    path = tmp_path / "index.sqlite"
    source = read_activity(client, 101, 21, file="/intro.txt")
    index._store(path, SCOPE, source)
    older = replace(source, retrieved_at=source.retrieved_at - timedelta(seconds=1))
    with pytest.raises(MoodleBridgeError, match="newer snapshot"):
        index._store(path, SCOPE, older)
    assert (
        search_index(path, SCOPE, "hello").hits[0].retrieved_at == source.retrieved_at.isoformat()
    )


def test_concurrent_updates_do_not_duplicate(client, tmp_path):
    path = tmp_path / "index.sqlite"
    source = read_activity(client, 101, 21, file="/intro.txt")
    index._store(path, SCOPE, source)
    with ThreadPoolExecutor(max_workers=4) as executor:
        receipts = list(executor.map(lambda _: index._store(path, SCOPE, source), range(8)))
    assert all(r.source_count == 1 for r in receipts)
    assert len(search_index(path, SCOPE, "hello").hits) == 1


def test_limit_and_digest(client, tmp_path, monkeypatch):
    path = tmp_path / "index.sqlite"
    source = read_activity(client, 101, 21, file="/intro.txt")
    monkeypatch.setattr(index, "MAX_SOURCES", 1)
    index._store(path, SCOPE, source)
    with pytest.raises(MoodleBridgeError, match="source limit"):
        index._store(path, SCOPE, replace(source, source_id="another"))
    with pytest.raises(MoodleBridgeError, match="digest"):
        index._store(path, SCOPE, replace(source, text="different"))
    assert len(search_index(path, SCOPE, "hello").hits) == 1


def test_failed_update_rolls_back(client, fake, tmp_path):
    path = tmp_path / "index.sqlite"
    first = add(client, path)
    # Inject a failure after metadata upsert, by removing the FTS table.
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE documents")
    fake.files["/31/mod_folder/content/0/intro.txt"] = b"changed content"
    with pytest.raises(MoodleBridgeError, match="Cannot use the index"):
        add(client, path)
    with sqlite3.connect(path) as db:
        row = db.execute("SELECT text_sha256 FROM sources").fetchone()
    assert row == (first.text_sha256,)


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_linked_path_rejected(client, tmp_path):
    path = tmp_path / "index.sqlite"
    add(client, path)
    link = tmp_path / "linked.sqlite"
    link.symlink_to(path)
    with pytest.raises(MoodleBridgeError, match="Linked index"):
        search_index(link, SCOPE, "hello")


def test_cli_offline_search(configured, fake, run_json, tmp_path):
    path = str(tmp_path / "course.sqlite")
    first = run_json("index-add", "ALG", path, "--module", "21", "--file", "/intro.txt")
    assert first["source_count"] == 1
    before = len(fake.requests)
    result = run_json("index-search", "101", path, "hello")
    assert len(fake.requests) == before
    assert result["current_access_verified"] is False
    assert result["hits"][0]["source_id"] == first["source_id"]
