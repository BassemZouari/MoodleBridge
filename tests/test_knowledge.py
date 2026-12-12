import hashlib
import json

import pytest

from moodlebridge.errors import MoodleBridgeError, NotSupported, ProtocolError, UnsafeURL
from moodlebridge.knowledge import MAX_TEXT, read_activity
from tests.fakemoodle import BASE, TOKEN


def with_page(fake):
    old = fake.handlers["core_course_get_contents"]

    def contents(p):
        sections = old(p)
        sections[0]["modules"].append(
            {"id": 24, "name": "Reading list", "modname": "page", "uservisible": True}
        )
        return sections

    fake.handlers["core_course_get_contents"] = contents


def test_file_provenance(client, fake):
    result = read_activity(client, 101, 21, file="/intro.txt")
    assert result.text == "hello sorted"
    assert result.kind == "file" and result.selector == "/intro.txt"
    assert result.activity_url == BASE + "/mod/folder/view.php?id=21"
    assert result.text_sha256 == hashlib.sha256(result.text.encode()).hexdigest()
    assert result.source_id == read_activity(client, 101, 21, file="/intro.txt").source_id
    assert result.source_id != read_activity(client, 101, 21, file="/extra/deep.txt").source_id
    assert TOKEN not in json.dumps(result.to_dict())
    assert "pluginfile.php" not in json.dumps(result.to_dict())


def test_page(client, fake):
    with_page(fake)
    result = read_activity(client, 101, 24)
    assert result.kind == "page" and result.selector == "4"
    assert "Sedgewick" in result.text and "x()" not in result.text
    assert not any(r.method == "GET" for r in fake.requests)


def test_book(client, fake):
    fake.with_book()
    result = read_activity(client, 101, 80, chapter_id=502)
    assert result.kind == "book_chapter" and result.selector == "502"
    assert result.text == "Chapter text\n\nVisible."
    with pytest.raises(MoodleBridgeError):
        read_activity(client, 101, 80, chapter_id=503)


@pytest.mark.parametrize("visibility", [False, None, 0, "true"])
def test_hidden_or_ambiguous_visibility(client, fake, visibility):
    sections = fake.handlers["core_course_get_contents"]({})
    if visibility is None:
        del sections[1]["modules"][0]["uservisible"]
    else:
        sections[1]["modules"][0]["uservisible"] = visibility
    fake.handlers["core_course_get_contents"] = lambda p: sections
    with pytest.raises(MoodleBridgeError, match="visible"):
        read_activity(client, 101, 21, file="/intro.txt")
    assert not any(r.method == "GET" for r in fake.requests)


@pytest.mark.parametrize(
    ("module", "kwargs"),
    [
        (21, {}),
        (21, {"file": "/missing.txt"}),
        (22, {}),
        (23, {}),
        (999, {}),
        (21, {"file": "intro.txt"}),
        (21, {"file": "/intro.txt", "chapter_id": 1}),
    ],
)
def test_bad_selection(client, fake, module, kwargs):
    with pytest.raises(MoodleBridgeError):
        read_activity(client, 101, module, **kwargs)
    assert not any(r.method == "GET" for r in fake.requests)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt",
        BASE + "/webservice/pluginfile.php/31/mod_assign/submission/0/intro.txt",
    ],
)
def test_unsafe_file_route(client, fake, url):
    sections = fake.handlers["core_course_get_contents"]({})
    sections[1]["modules"][0]["contents"][0]["fileurl"] = url
    fake.handlers["core_course_get_contents"] = lambda p: sections
    with pytest.raises((UnsafeURL, ProtocolError)):
        read_activity(client, 101, 21, file="/intro.txt")
    assert not any(r.method == "GET" for r in fake.requests)


def test_bounded_output(client, fake):
    fake.files["/31/mod_folder/content/0/intro.txt"] = b"x" * (MAX_TEXT + 100)
    result = read_activity(client, 101, 21, file="/intro.txt")
    assert result.text_capped and len(result.text) == MAX_TEXT


def test_oversize_refused(client, fake):
    sections = fake.handlers["core_course_get_contents"]({})
    sections[1]["modules"][0]["contents"][0]["filesize"] = 9 * 1024 * 1024
    fake.handlers["core_course_get_contents"] = lambda p: sections
    with pytest.raises(NotSupported):
        read_activity(client, 101, 21, file="/intro.txt")
    assert not any(r.method == "GET" for r in fake.requests)


def test_cli(configured, run_json):
    result = run_json("knowledge", "ALG", "--module", "21", "--file", "/intro.txt")
    assert result["text"] == "hello sorted" and result["kind"] == "file"


@pytest.mark.anyio
async def test_mcp(configured, store):
    from tests.test_mcp import call

    result = await call(
        store, "moodle_knowledge", {"course_id": 101, "module_id": 21, "file": "/intro.txt"}
    )
    assert not result.is_error and result.structured_content["text"] == "hello sorted"


def test_hidden_section_refused(client, fake):
    sections = fake.handlers["core_course_get_contents"]({})
    sections[1]["uservisible"] = False
    fake.handlers["core_course_get_contents"] = lambda p: sections
    with pytest.raises(MoodleBridgeError, match="visible"):
        read_activity(client, 101, 21, file="/intro.txt")
    assert not any(r.method == "GET" for r in fake.requests)


def test_duplicate_file_refused(client, fake):
    sections = fake.handlers["core_course_get_contents"]({})
    contents = sections[1]["modules"][0]["contents"]
    contents.append(dict(contents[0]))
    fake.handlers["core_course_get_contents"] = lambda p: sections
    with pytest.raises(MoodleBridgeError, match="unique file"):
        read_activity(client, 101, 21, file="/intro.txt")
    assert not any(r.method == "GET" for r in fake.requests)


@pytest.mark.parametrize(
    "route",
    [
        "/31/mod_folder/content/0/other.txt",
        "/31/mod_folder/content/0/other/intro.txt",
        "/not-a-context/mod_folder/content/0/intro.txt",
        "/31/mod_folder/content/not-an-item/intro.txt",
    ],
)
def test_file_route_must_match_selection(client, fake, route):
    sections = fake.handlers["core_course_get_contents"]({})
    sections[1]["modules"][0]["contents"][0]["fileurl"] = (
        BASE + "/webservice/pluginfile.php" + route
    )
    fake.handlers["core_course_get_contents"] = lambda p: sections
    with pytest.raises(ProtocolError, match="File route"):
        read_activity(client, 101, 21, file="/intro.txt")
    assert not any(r.method == "GET" for r in fake.requests)


@pytest.mark.parametrize(("length", "capped"), [(MAX_TEXT, False), (MAX_TEXT + 1, True)])
def test_exact_cap_boundary(client, fake, monkeypatch, length, capped):
    from moodlebridge import knowledge

    def extractor(data, name, mime_type, *, max_chars):
        assert max_chars == MAX_TEXT + 1
        return "x" * min(length, max_chars)

    monkeypatch.setattr(knowledge, "extract_text", extractor)
    result = read_activity(client, 101, 21, file="/intro.txt")
    assert result.text_capped is capped
    assert len(result.text) == MAX_TEXT
    assert result.text_sha256 == hashlib.sha256(result.text.encode()).hexdigest()
