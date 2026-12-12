import hashlib
import json
import sqlite3
from dataclasses import replace

import pytest

from moodlebridge import index
from moodlebridge.errors import MoodleBridgeError
from moodlebridge.index import (
    IndexScope,
    index_activity,
    list_index,
    remove_index_source,
    search_index,
)
from moodlebridge.knowledge import read_activity
from tests.fakemoodle import BASE, USER_ID

SCOPE = IndexScope(BASE, USER_ID, 101)


def add(client, path):
    receipt = index_activity(client, 101, path, 21, file="/intro.txt")
    return next(e for e in list_index(path, SCOPE).entries if e.source_id == receipt.source_id)


def test_list_and_remove(client, fake, tmp_path):
    path = tmp_path / "course.sqlite"
    first = add(client, path)
    second = index_activity(client, 101, path, 21, file="/extra/deep.txt")
    before = len(fake.requests)
    page = list_index(path, SCOPE, limit=1)
    assert page.source_count == 2 and page.next_offset == 1
    assert not page.current_access_verified
    other = list_index(path, SCOPE, offset=1, limit=1)
    assert other.next_offset is None
    assert [page.entries[0].source_id, other.entries[0].source_id] == sorted(
        [first.source_id, second.source_id]
    )
    assert "hello sorted" not in json.dumps(page.to_dict())
    removed = remove_index_source(path, SCOPE, first.source_id, snapshot_token=first.snapshot_token)
    assert removed.removed and not removed.secure_erasure and removed.source_count == 1
    assert not search_index(path, SCOPE, "sorted").hits
    assert list_index(path, SCOPE).entries[0].source_id == second.source_id
    assert len(fake.requests) == before
    with pytest.raises(MoodleBridgeError, match="Source not found"):
        remove_index_source(path, SCOPE, first.source_id, snapshot_token=first.snapshot_token)
    add(client, path)
    assert list_index(path, SCOPE).source_count == 2


def test_stale_selection_refused(client, fake, tmp_path):
    path = tmp_path / "course.sqlite"
    first = add(client, path)
    fake.files["/31/mod_folder/content/0/intro.txt"] = b"changed content"
    new = add(client, path)
    assert first.retrieved_at != new.retrieved_at
    with pytest.raises(MoodleBridgeError, match="Snapshot changed"):
        remove_index_source(path, SCOPE, first.source_id, snapshot_token=first.snapshot_token)
    assert search_index(path, SCOPE, "changed").hits[0].text_sha256 == new.text_sha256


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
    first = add(client, path)
    before = path.read_bytes()
    with pytest.raises(MoodleBridgeError, match="another site, account or course"):
        list_index(path, scope)
    with pytest.raises(MoodleBridgeError, match="another site, account or course"):
        remove_index_source(path, scope, first.source_id, snapshot_token=first.snapshot_token)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("offset", "limit"), [(-1, 20), (True, 20), (1001, 20), (0, 0), (0, 21), (0, True)]
)
def test_bad_pagination(tmp_path, offset, limit):
    path = tmp_path / "missing.sqlite"
    with pytest.raises(MoodleBridgeError, match=r"Offset|Result limit"):
        list_index(path, SCOPE, offset=offset, limit=limit)
    assert not path.exists()


@pytest.mark.parametrize("source_id", ["", "abc", "A" * 64, "*" * 64])
def test_bad_selector(tmp_path, source_id):
    path = tmp_path / "missing.sqlite"
    with pytest.raises(MoodleBridgeError, match="exact 64-character"):
        remove_index_source(path, SCOPE, source_id, snapshot_token="a" * 64)
    assert not path.exists()


def test_missing_index_is_not_created(tmp_path):
    path = tmp_path / "missing.sqlite"
    with pytest.raises(MoodleBridgeError, match="does not exist"):
        list_index(path, SCOPE)
    with pytest.raises(MoodleBridgeError, match="does not exist"):
        remove_index_source(path, SCOPE, "a" * 64, snapshot_token="a" * 64)
    assert not path.exists()


def test_remove_transaction_rolls_back(client, tmp_path):
    path = tmp_path / "course.sqlite"
    first = add(client, path)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TRIGGER reject_delete BEFORE DELETE ON sources BEGIN SELECT RAISE(ABORT, 'no'); END"
        )
    with pytest.raises(MoodleBridgeError, match="Cannot use the index"):
        remove_index_source(path, SCOPE, first.source_id, snapshot_token=first.snapshot_token)
    assert search_index(path, SCOPE, "sorted").hits[0].source_id == first.source_id
    assert list_index(path, SCOPE).source_count == 1


def test_missing_document_refused(client, tmp_path):
    path = tmp_path / "course.sqlite"
    first = add(client, path)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM documents")
    with pytest.raises(MoodleBridgeError, match="missing document"):
        list_index(path, SCOPE)
    with pytest.raises(MoodleBridgeError, match="missing document"):
        remove_index_source(path, SCOPE, first.source_id, snapshot_token=first.snapshot_token)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 1


def test_cli_confirmation_and_offline(configured, fake, run_json, run, tmp_path):
    path = str(tmp_path / "course.sqlite")
    first = run_json("index-add", "ALG", path, "--module", "21", "--file", "/intro.txt")
    before = len(fake.requests)
    listed = run_json("index-list", "101", path)
    assert listed["entries"][0]["source_id"] == first["source_id"]
    args = (
        "index-remove",
        "101",
        path,
        first["source_id"],
        "--snapshot-token",
        listed["entries"][0]["snapshot_token"],
    )
    code, _, err = run(*args)
    assert code != 0 and "--confirm" in err
    assert run_json("index-list", "101", path)["source_count"] == 1
    result = run_json(*args, "--confirm")
    assert result["removed"] and not result["secure_erasure"]
    assert run_json("index-list", "101", path)["entries"] == []
    assert len(fake.requests) == before


@pytest.mark.parametrize("change", ["text", "title"])
def test_same_timestamp_replacement_refused(client, tmp_path, change):
    path = tmp_path / "course.sqlite"
    source = read_activity(client, 101, 21, file="/intro.txt")
    index._store(path, SCOPE, source)
    first = list_index(path, SCOPE).entries[0]
    if change == "text":
        text = "replacement text"
        changed = replace(source, text=text, text_sha256=hashlib.sha256(text.encode()).hexdigest())
    else:
        changed = replace(source, title="Replacement title")
    index._store(path, SCOPE, changed)
    second = list_index(path, SCOPE).entries[0]
    assert first.retrieved_at == second.retrieved_at
    assert first.snapshot_token != second.snapshot_token
    with pytest.raises(MoodleBridgeError, match="Snapshot changed"):
        remove_index_source(path, SCOPE, first.source_id, snapshot_token=first.snapshot_token)
    assert list_index(path, SCOPE).entries == (second,)
    assert remove_index_source(
        path, SCOPE, second.source_id, snapshot_token=second.snapshot_token
    ).removed


@pytest.mark.parametrize("token", ["", "a" * 63, "A" * 64])
def test_bad_token(tmp_path, token):
    path = tmp_path / "missing.sqlite"
    with pytest.raises(MoodleBridgeError, match="exact snapshot token"):
        remove_index_source(path, SCOPE, "a" * 64, snapshot_token=token)
    assert not path.exists()
