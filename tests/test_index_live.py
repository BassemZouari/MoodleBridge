import json

import pytest
from mcp import Client

from moodlebridge.errors import MoodleBridgeError
from moodlebridge.index import IndexScope, index_activity, list_index, read_index_source
from moodlebridge.mcp_server import build_server
from tests.fakemoodle import BASE, TOKEN, USER_ID
from tests.test_mcp import EXPECTED_TOOLS, call

SCOPE = IndexScope(BASE, USER_ID, 101)


def setup_index(client, path):
    index_activity(client, 101, path, 21, file="/intro.txt")
    entry = list_index(path, SCOPE).entries[0]
    return {"source_id": entry.source_id, "snapshot_token": entry.snapshot_token}


@pytest.mark.anyio
async def test_opt_in_and_live_content(configured, client, fake, store, tmp_path):
    path = tmp_path / "course.sqlite"
    args = setup_index(client, path)
    before = path.read_bytes()
    fake.files["/31/mod_folder/content/0/intro.txt"] = b"fresh replacement"
    server, sessions = build_server(store=store, site="uni", index_path=path, index_course_id=101)
    try:
        async with Client(server) as mcp:
            tools = (await mcp.list_tools()).tools
            assert {t.name for t in tools} == EXPECTED_TOOLS | {"moodle_index_source"}
            tool = next(t for t in tools if t.name == "moodle_index_source")
            assert set(tool.input_schema["properties"]) == {"source_id", "snapshot_token"}
            assert tool.annotations.read_only_hint
            result = await mcp.call_tool("moodle_index_source", args)
            assert not result.is_error
            assert result.structured_content["text"] == "fresh replacement"
            assert result.structured_content["source_id"] == args["source_id"]
            assert TOKEN not in json.dumps(result.structured_content)
            assert "hello sorted" not in json.dumps(result.structured_content)
            assert path.read_bytes() == before
    finally:
        sessions.close()


@pytest.mark.anyio
async def test_hidden_source_no_cached_fallback(configured, client, fake, store, tmp_path):
    path = tmp_path / "course.sqlite"
    args = setup_index(client, path)
    sections = fake.handlers["core_course_get_contents"]({})
    sections[1]["modules"][0]["uservisible"] = False
    fake.handlers["core_course_get_contents"] = lambda p: sections
    before = len(fake.requests)
    result = await call(
        store, "moodle_index_source", args, site="uni", index_path=path, index_course_id=101
    )
    assert result.is_error
    assert "hello sorted" not in result.content[0].text
    assert not any(r.method == "GET" for r in fake.requests[before:])


def test_partial_opt_in_and_wrong_scope(configured, client, store, tmp_path):
    path = tmp_path / "course.sqlite"
    setup_index(client, path)
    for kwargs in ({"index_path": path}, {"site": "uni", "index_course_id": 101}):
        with pytest.raises(MoodleBridgeError, match="requires"):
            build_server(store=store, **kwargs)
    with pytest.raises(MoodleBridgeError, match="another site, account or course"):
        build_server(store=store, site="uni", index_path=path, index_course_id=102)


def test_stale_selection_no_network(client, fake, tmp_path):
    path = tmp_path / "course.sqlite"
    args = setup_index(client, path)
    fake.files["/31/mod_folder/content/0/intro.txt"] = b"replacement"
    index_activity(client, 101, path, 21, file="/intro.txt")
    before = len(fake.requests)
    with pytest.raises(MoodleBridgeError, match="Snapshot changed"):
        read_index_source(client, path, SCOPE, **args)
    assert len(fake.requests) == before


def test_scope_mismatch_no_network(client, fake, tmp_path):
    path = tmp_path / "course.sqlite"
    args = setup_index(client, path)
    before = len(fake.requests)
    with pytest.raises(MoodleBridgeError, match="changed"):
        read_index_source(client, path, IndexScope(BASE, USER_ID + 1, 101), **args)
    assert len(fake.requests) == before


@pytest.mark.anyio
async def test_missing_source_and_default_no_index_tool(configured, client, store, tmp_path):
    path = tmp_path / "course.sqlite"
    args = setup_index(client, path)
    server, sessions = build_server(store=store)
    try:
        async with Client(server) as mcp:
            assert {t.name for t in (await mcp.list_tools()).tools} == EXPECTED_TOOLS
    finally:
        sessions.close()
    result = await call(
        store,
        "moodle_index_source",
        {**args, "source_id": "0" * 64},
        site="uni",
        index_path=path,
        index_course_id=101,
    )
    assert result.is_error
    assert "Source not found" in result.content[0].text


@pytest.mark.anyio
async def test_authentication_reverified_on_every_call(configured, client, fake, store, tmp_path):
    path = tmp_path / "course.sqlite"
    args = setup_index(client, path)
    server, sessions = build_server(store=store, site="uni", index_path=path, index_course_id=101)
    try:
        async with Client(server) as mcp:
            first = await mcp.call_tool("moodle_index_source", args)
            assert not first.is_error
            info = fake.handlers["core_webservice_get_site_info"]({})
            info["userid"] = USER_ID + 1
            fake.handlers["core_webservice_get_site_info"] = lambda p: info
            before = len(fake.requests)
            result = await mcp.call_tool("moodle_index_source", args)
            assert result.is_error
            assert "account_changed" in result.content[0].text
            assert "hello sorted" not in result.content[0].text
            assert len(fake.requests) == before + 1
    finally:
        sessions.close()


@pytest.mark.parametrize("kind", ["page", "book_chapter"])
def test_other_source_kinds(client, fake, tmp_path, kind):
    from tests.test_knowledge import with_page

    path = tmp_path / "course.sqlite"
    if kind == "page":
        with_page(fake)
        index_activity(client, 101, path, 24)
    else:
        fake.with_book()
        index_activity(client, 101, path, 80, chapter_id=502)
    entry = list_index(path, SCOPE).entries[0]
    result = read_index_source(
        client, path, SCOPE, entry.source_id, snapshot_token=entry.snapshot_token
    )
    assert result.source_id == entry.source_id and result.kind == kind
    assert result.text


def test_cli_passes_only_explicit_owner_options(run, monkeypatch, tmp_path):
    from moodlebridge import mcp_server

    seen = []
    monkeypatch.setattr(mcp_server, "serve", lambda **kwargs: seen.append(kwargs))
    path = tmp_path / "course.sqlite"
    code, _, _ = run("--site", "uni", "mcp", "--index", str(path), "--index-course", "101")
    assert code == 0
    assert seen[0]["site"] == "uni"
    assert seen[0]["index_path"] == path and seen[0]["index_course_id"] == 101
    code, _, _ = run("mcp")
    assert code == 0
    assert seen[1]["index_path"] is None and seen[1]["index_course_id"] is None
