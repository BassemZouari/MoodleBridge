import json

import pytest

from moodlebridge.client import MoodleClient
from moodlebridge.errors import MoodleBridgeError, NotSupported, ProtocolError
from tests.fakemoodle import TOKEN, FakeMoodle

LIST = "mod_glossary_get_glossaries_by_courses"
ENTRIES = "mod_glossary_get_entries_by_letter"


def test_list_and_read(client: MoodleClient, fake: FakeMoodle) -> None:
    (glossary,) = client.glossaries(101)
    assert (glossary.id, glossary.module_id, glossary.name) == (61, 91, "Systems terms")
    assert glossary.show_all and glossary.show_alphabet and not glossary.show_special
    result = client.glossary_entries(101, 61)
    assert result.total == 2 and result.next_page is None
    assert [e.concept for e in result.entries] == ["Atomicity", "Buffer"]
    assert result.entries[0].definition == "All or nothing."
    assert result.entries[1].approved is False
    assert fake.calls[-1] == (
        ENTRIES,
        {
            "id": "61",
            "letter": "ALL",
            "from": "0",
            "limit": "20",
            "options": {"includenotapproved": "0"},
        },
    )
    payload = json.dumps(result.to_dict())
    assert TOKEN not in payload and "userid" not in payload


@pytest.mark.parametrize(
    ("letter", "page"), [("", 0), ("ABC", 0), ("A", -1), ("ALL", 501), ("ALL", True), ("1", 0)]
)
def test_bad_arguments_refused_without_requests(client, fake, letter, page):
    with pytest.raises(ProtocolError):
        client.glossary_entries(101, 61, letter=letter, page=page)
    assert not fake.requests


@pytest.mark.parametrize(("course", "glossary"), [(102, 61), (101, 999)])
def test_outside_course_refused(client, fake, course, glossary):
    with pytest.raises(MoodleBridgeError, match="No unique glossary"):
        client.glossary_entries(course, glossary)
    assert all(name != ENTRIES for name, _ in fake.calls)


def test_disabled_mode_refused(client, fake):
    with pytest.raises(NotSupported, match="disables"):
        client.glossary_entries(101, 61, letter="SPECIAL")
    assert all(name != ENTRIES for name, _ in fake.calls)


@pytest.mark.parametrize("kind", ["scope", "approval", "duplicate", "oversize", "count", "flag"])
def test_bad_response(client, fake, kind):
    raw = fake.handlers[ENTRIES]({})
    if kind == "scope":
        raw["entries"][0]["glossaryid"] = 999
    elif kind == "approval":
        raw["entries"][0]["approved"] = False
    elif kind == "duplicate":
        raw["entries"][1]["id"] = raw["entries"][0]["id"]
    elif kind == "oversize":
        raw["entries"] *= 11
        raw["count"] = 22
    elif kind == "count":
        raw["count"] = -1
    else:
        raw["entries"][0]["approved"] = "false"
    fake.handlers[ENTRIES] = lambda p: raw
    with pytest.raises(ProtocolError):
        client.glossary_entries(101, 61)


def test_pagination(client, fake):
    entry = fake.handlers[ENTRIES]({})["entries"][0]
    fake.handlers[ENTRIES] = lambda p: {
        "count": 63,
        "entries": [dict(entry, id=1000 + i) for i in range(20)],
    }
    result = client.glossary_entries(101, 61, letter="a", page=1)
    assert result.letter == "A" and result.next_page == 2
    assert len(result.entries) == 20
    assert fake.calls[-1][1]["from"] == "20"
    assert fake.calls[-1][1]["limit"] == "20"


def test_optional_function_unavailable(client, fake):
    fake.functions(["core_webservice_get_site_info", LIST])
    assert client.glossaries(101)
    with pytest.raises(NotSupported):
        client.glossary_entries(101, 61)
    assert all(name != ENTRIES for name, _ in fake.calls)


def test_cli(configured, run_json, run):
    assert run_json("glossaries", "ALG")[0]["id"] == 61
    result = run_json("glossaries", "ALG", "--glossary", "61")
    assert result["entries"][0]["definition"] == "All or nothing."
    code, _, err = run("glossaries", "ALG", "--page", "2")
    assert code != 0 and "require --glossary" in err


@pytest.mark.anyio
async def test_mcp(configured, store):
    from tests.test_mcp import call

    listing = await call(store, "moodle_glossaries", {"course_id": 101})
    assert not listing.is_error and listing.structured_content["glossaries"][0]["id"] == 61
    page = await call(store, "moodle_glossaries", {"course_id": 101, "glossary_id": 61})
    assert not page.is_error and page.structured_content["entries"][0]["concept"] == "Atomicity"
    missing = await call(store, "moodle_glossaries", {"course_id": 101, "page": 1})
    assert missing.is_error


@pytest.mark.parametrize(
    ("page", "count", "size", "truncated"),
    [
        (500, 10021, 20, True),
        (500, 10020, 20, False),
        (1, 45, 5, True),
        (1, 25, 5, False),
        (0, 0, 0, False),
    ],
)
def test_pagination_truncation(client, fake, page, count, size, truncated):
    entry = fake.handlers[ENTRIES]({})["entries"][0]
    fake.handlers[ENTRIES] = lambda p: {
        "count": count,
        "entries": [dict(entry, id=1000 + i) for i in range(size)],
    }
    result = client.glossary_entries(101, 61, page=page)
    assert result.next_page is None and result.truncated is truncated


def test_missing_entries_is_invalid(client, fake):
    fake.handlers[ENTRIES] = lambda p: {"count": 1}
    with pytest.raises(ProtocolError, match="Missing or invalid"):
        client.glossary_entries(101, 61)
