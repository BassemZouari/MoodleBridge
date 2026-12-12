import json

import pytest

from moodlebridge.errors import NotSupported, ProtocolError

FUNCTION = "core_course_get_updates_since"
SINCE = 1_700_000_000


def test_update_hints(client, fake):
    result = client.course_update_hints(101, SINCE)
    assert result.module_ids == (11, 12)
    assert result.warning_count == 1 and result.complete is False
    assert result.course_id == 101 and result.since == SINCE
    assert fake.calls[-1] == (
        FUNCTION,
        {
            "courseid": "101",
            "since": str(SINCE),
            "filter": ["configuration", "fileareas"],
        },
    )
    assert all(name != "core_course_get_contents" for name, _ in fake.calls)
    assert "999" not in json.dumps(result.to_dict())
    assert "not projected" not in json.dumps(result.to_dict())


@pytest.mark.parametrize("since", [-1, True, 1.5, "1700000000", 253402300799])
def test_bad_since(client, fake, since):
    with pytest.raises(ProtocolError):
        client.course_update_hints(101, since)
    assert not fake.requests


@pytest.mark.parametrize("kind", ["missing", "warnings", "context", "duplicate", "empty", "area"])
def test_malformed_hints(client, fake, kind):
    raw = fake.handlers[FUNCTION]({})
    if kind == "missing":
        del raw["instances"]
    elif kind == "warnings":
        del raw["warnings"]
    elif kind == "context":
        raw["instances"][0]["contextlevel"] = "course"
    elif kind == "duplicate":
        raw["instances"].append(raw["instances"][0])
    elif kind == "empty":
        raw["instances"][0]["updates"] = []
    else:
        raw["instances"][0]["updates"][0]["name"] = None
    fake.handlers[FUNCTION] = lambda p: raw
    with pytest.raises(ProtocolError):
        client.course_update_hints(101, SINCE)


def test_empty_is_not_complete(client, fake):
    fake.handlers[FUNCTION] = lambda p: {"instances": [], "warnings": []}
    result = client.course_update_hints(101, SINCE)
    assert result.module_ids == () and not result.complete


def test_missing_function(client, fake):
    fake.functions(["core_webservice_get_site_info"])
    with pytest.raises(NotSupported):
        client.course_update_hints(101, SINCE)
    assert all(name != FUNCTION for name, _ in fake.calls)


def test_cli(configured, run_json):
    result = run_json("updates", "ALG", "--since", str(SINCE))
    assert result["module_ids"] == [11, 12] and result["complete"] is False


@pytest.mark.anyio
async def test_mcp(configured, store):
    from tests.test_mcp import call

    result = await call(store, "moodle_course_updates", {"course_id": 101, "since": SINCE})
    assert not result.is_error
    assert result.structured_content["module_ids"] == [11, 12]
    assert result.structured_content["complete"] is False
