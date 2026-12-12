import json

import pytest

from moodlebridge.client import FUNCTIONS, MoodleClient
from moodlebridge.errors import MoodleBridgeError, NotSupported, ProtocolError
from tests.fakemoodle import FakeMoodle

LIST = "mod_lesson_get_lessons_by_courses"
ACCESS = "mod_lesson_get_lesson_access_information"


def test_list_and_access(client: MoodleClient, fake: FakeMoodle) -> None:
    ready, locked = client.lessons(101)
    assert (ready.id, ready.module_id, ready.name) == (71, 92, "Systems lesson")
    assert ready.description == "Lesson overview."
    assert ready.time_limit_seconds == 600 and ready.practice is False
    assert locked.description is None and locked.practice is None
    result = client.lesson_access(101, 71)
    assert result.attempts == 0 and result.restrictions == ()
    locked_status = client.lesson_access(101, 72)
    assert locked_status.restrictions[0].reason == "passwordprotectedlesson"
    assert locked_status.restrictions[0].message == "Password required."
    output = json.dumps([ready.to_dict(), locked_status.to_dict()])
    for forbidden in (
        "synthetic-private-password",
        "not exposed",
        "synthetic-raw-field",
        "firstpageid",
    ):
        assert forbidden not in output
    assert {name for name, _ in fake.calls} <= {LIST, ACCESS, "core_webservice_get_site_info"}


@pytest.mark.parametrize(("course", "lesson"), [(101, 73), (101, 999), (102, 71)])
def test_wrong_scope(client, fake, course, lesson):
    with pytest.raises(MoodleBridgeError, match="No unique lesson"):
        client.lesson_access(course, lesson)
    assert all(name != ACCESS for name, _ in fake.calls)


@pytest.mark.parametrize("kind", ["missing", "duplicate", "practice", "timelimit"])
def test_bad_listing(client, fake, kind):
    raw = fake.handlers[LIST]({})
    if kind == "missing":
        del raw["lessons"]
    elif kind == "duplicate":
        raw["lessons"].append(raw["lessons"][0])
    elif kind == "practice":
        raw["lessons"][0]["practice"] = "false"
    else:
        raw["lessons"][0]["timelimit"] = True
    fake.handlers[LIST] = lambda p: raw
    with pytest.raises(ProtocolError):
        client.lessons(101)


@pytest.mark.parametrize("kind", ["attempts", "review", "missing", "reason", "too_many"])
def test_bad_access(client, fake, kind):
    raw = fake.handlers[ACCESS]({"lessonid": "72"})
    if kind == "attempts":
        raw["attemptscount"] = -1
    elif kind == "review":
        raw["reviewmode"] = "false"
    elif kind == "missing":
        del raw["preventaccessreasons"]
    elif kind == "reason":
        raw["preventaccessreasons"][0]["reason"] = "<bad>"
    else:
        raw["preventaccessreasons"] *= 101
    fake.handlers[ACCESS] = lambda p: raw
    with pytest.raises(ProtocolError):
        client.lesson_access(101, 72)


def test_missing_access_and_no_write_functions(client, fake):
    fake.functions(["core_webservice_get_site_info", LIST])
    assert client.lessons(101)
    with pytest.raises(NotSupported):
        client.lesson_access(101, 71)
    assert {name for name in FUNCTIONS if name.startswith("mod_lesson_")} == {LIST, ACCESS}
    assert all(name != ACCESS for name, _ in fake.calls)


def test_cli(configured, run_json):
    assert run_json("lessons", "ALG")[0]["id"] == 71
    assert (
        run_json("lessons", "ALG", "--lesson", "72")["restrictions"][0]["reason"]
        == "passwordprotectedlesson"
    )


@pytest.mark.anyio
async def test_mcp(configured, store):
    from tests.test_mcp import call

    listing = await call(store, "moodle_lessons", {"course_id": 101})
    assert not listing.is_error and len(listing.structured_content["lessons"]) == 2
    status = await call(store, "moodle_lessons", {"course_id": 101, "lesson_id": 72})
    assert not status.is_error and status.structured_content["attempts"] == 0
    denied = await call(store, "moodle_lessons", {"course_id": 101, "lesson_id": 999})
    assert denied.is_error
