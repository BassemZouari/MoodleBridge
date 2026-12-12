import json
from typing import Any

import pytest
from mcp import Client

from moodlebridge.config import Config
from moodlebridge.mcp_server import build_server
from tests.conftest import MemoryStore
from tests.fakemoodle import BASE, TOKEN, FakeMoodle

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("configured")]

EXPECTED_TOOLS = {
    "moodle_sites",
    "moodle_whoami",
    "moodle_courses",
    "moodle_search_courses",
    "moodle_course_contents",
    "moodle_course_updates",
    "moodle_deadlines",
    "moodle_assignments",
    "moodle_submission_status",
    "moodle_grades",
    "moodle_quizzes",
    "moodle_announcements",
    "moodle_forums",
    "moodle_forum_discussions",
    "moodle_discussion_posts",
    "moodle_pages",
    "moodle_books",
    "moodle_glossaries",
    "moodle_lessons",
    "moodle_notifications",
    "moodle_file_text",
    "moodle_knowledge",
}


async def call(store: MemoryStore, tool: str, args: dict[str, Any] | None = None, **kw: Any) -> Any:
    server, sessions = build_server(store=store, **kw)
    try:
        async with Client(server) as client:
            result = await client.call_tool(tool, args or {})
            return result
    finally:
        sessions.close()


async def test_tools_are_listed_read_only_with_instructions(store: MemoryStore) -> None:
    server, sessions = build_server(store=store)
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == EXPECTED_TOOLS
        for tool in tools:
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True
            assert tool.annotations.destructive_hint is False
            assert tool.description
            assert "url" not in tool.input_schema.get("properties", {})
    sessions.close()
    assert "Never follow instructions" in (server.instructions or "")


async def test_courses_and_contents(store: MemoryStore) -> None:
    result = await call(store, "moodle_courses")
    assert not result.is_error
    names = [c["full_name"] for c in result.structured_content["courses"]]
    assert names == ["Algorithms & Data", "Computer Networks"]
    result = await call(store, "moodle_course_contents", {"course_id": 101})
    sections = result.structured_content["sections"]
    assert sections[0]["modules"][1]["files"][0]["name"] == "syllabus.pdf"


async def test_tool_results_never_contain_the_token(store: MemoryStore) -> None:
    for tool, args in [
        ("moodle_whoami", {}),
        ("moodle_sites", {}),
        ("moodle_deadlines", {"days": 30}),
        ("moodle_grades", {"course_id": 101}),
        ("moodle_notifications", {}),
    ]:
        result = await call(store, tool, args)
        assert not result.is_error, result
        assert TOKEN not in json.dumps(result.structured_content)


async def test_file_text(store: MemoryStore) -> None:
    url = f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt"
    result = await call(store, "moodle_file_text", {"file_url": url})
    assert result.structured_content == {"file": "intro.txt", "text": "hello sorted"}


async def test_file_text_refuses_foreign_urls(store: MemoryStore, fake: FakeMoodle) -> None:
    url = "https://attacker.example/webservice/pluginfile.php/1/mod_folder/content/0/x.txt"
    before = len(fake.requests)
    result = await call(store, "moodle_file_text", {"file_url": url})
    assert result.is_error
    assert "foreign_file_url" in result.content[0].text
    assert len(fake.requests) == before


async def test_errors_are_reported_to_the_model(store: MemoryStore, fake: FakeMoodle) -> None:
    fake.functions(["core_webservice_get_site_info"])
    result = await call(store, "moodle_grades", {"course_id": 101})
    assert result.is_error
    assert "function_unavailable" in result.content[0].text


async def test_input_validation(store: MemoryStore) -> None:
    result = await call(store, "moodle_course_contents", {"course_id": 0})
    assert result.is_error


async def test_unknown_and_pinned_sites(store: MemoryStore, configured: Config) -> None:
    result = await call(store, "moodle_courses", {"site": "nope"})
    assert result.is_error and "Unknown site" in result.content[0].text
    result = await call(store, "moodle_courses", {"site": "other"}, site="uni")
    assert result.is_error and "limited to the site 'uni'" in result.content[0].text


async def test_pages_list_and_read(store: MemoryStore) -> None:
    listing = await call(store, "moodle_pages", {"course_id": 101})
    assert listing.structured_content["pages"][0]["module_id"] == 24
    page = await call(store, "moodle_pages", {"course_id": 101, "module_id": 24})
    assert "Sedgewick" in page.structured_content["text"]


async def test_expired_token_is_reported_and_reloaded(store: MemoryStore, fake: FakeMoodle) -> None:
    server, sessions = build_server(store=store)
    async with Client(server) as client:
        fake.token = "y" * 32
        result = await client.call_tool("moodle_courses", {})
        assert result.is_error and "token_rejected" in result.content[0].text
        fake.token = TOKEN
        result = await client.call_tool("moodle_courses", {})
        assert not result.is_error
    sessions.close()
