import io
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from moodlebridge.client import FUNCTIONS, MoodleClient
from moodlebridge.errors import AuthenticationError, NotSupported, ProtocolError, UnsafeURL
from tests.fakemoodle import BASE, NOW, TOKEN, USER_ID, FakeMoodle


def test_identity_is_verified_once(client: MoodleClient, fake: FakeMoodle) -> None:
    info = client.info()
    assert info.user_id == USER_ID
    assert info.site_name == "Example University"
    client.courses()
    client.courses()
    names = [name for name, _ in fake.calls]
    assert names.count("core_webservice_get_site_info") == 1


def test_site_mismatch_is_refused(fake: FakeMoodle, site) -> None:  # type: ignore[no-untyped-def]
    info = fake.handlers["core_webservice_get_site_info"]({})
    info["siteurl"] = "https://moodle.example.test"
    fake.handlers["core_webservice_get_site_info"] = lambda p: info
    with (
        MoodleClient(site, TOKEN, http_transport=fake.transport) as c,
        pytest.raises(AuthenticationError) as e,
    ):
        c.courses()
    assert e.value.code == "site_mismatch"
    assert [n for n, _ in fake.calls] == ["core_webservice_get_site_info"]


def test_account_change_is_refused(fake: FakeMoodle, site) -> None:  # type: ignore[no-untyped-def]
    with MoodleClient(replace(site, user_id=7), TOKEN, http_transport=fake.transport) as c:
        with pytest.raises(AuthenticationError) as e:
            c.info()
    assert e.value.code == "account_changed"


def test_unavailable_function_fails_before_calling(fake: FakeMoodle, client: MoodleClient) -> None:
    fake.functions(["core_webservice_get_site_info", "core_enrol_get_users_courses"])
    with pytest.raises(NotSupported, match="mod_assign_get_assignments"):
        client.assignments()
    assert "mod_assign_get_assignments" not in [n for n, _ in fake.calls]


def test_only_allowlisted_functions_can_be_called(client: MoodleClient) -> None:
    with pytest.raises(ProtocolError):
        client._call("core_user_update_users", {})
    assert all(
        name.split("_")[-1] not in {"save", "update", "delete", "create", "submit"}
        for name in FUNCTIONS
    )


def test_courses(client: MoodleClient, fake: FakeMoodle) -> None:
    courses = client.courses()
    assert [c.id for c in courses] == [101, 102, 103]
    alg = courses[0]
    assert alg.full_name == "Algorithms & Data"
    assert alg.progress == 37.5
    assert alg.url == f"{BASE}/course/view.php?id=101"
    assert courses[2].hidden
    assert fake.calls[-1] == ("core_enrol_get_users_courses", {"userid": str(USER_ID)})


def test_course_contents(client: MoodleClient) -> None:
    sections = client.course_contents(101)
    assert [s.name for s in sections] == ["General", "Week 1: Sorting"]
    syllabus = sections[0].modules[1]
    assert syllabus.kind == "resource"
    assert syllabus.files[0].name == "syllabus.pdf"
    assert syllabus.files[0].modified == datetime.fromtimestamp(NOW - 7200, UTC)
    week = sections[1]
    folder, assign, link = week.modules
    assert [f.folder for f in folder.files] == ["/", "/extra/"]
    assert assign.description == "Implement merge sort."
    assert assign.dates[0].label == "Due:"
    assert link.links == ("https://visualgo.example/sorting",)
    assert sections[0].to_dict()["modules"][1]["files"][0]["modified"].endswith("Z")


def test_invalid_ids_are_rejected_locally(client: MoodleClient) -> None:
    for bad in (0, -1, True, 2**60):
        with pytest.raises(ProtocolError):
            client.course_contents(bad)  # type: ignore[arg-type]


def test_assignments_and_submission(client: MoodleClient, fake: FakeMoodle) -> None:
    (a,) = client.assignments([101])
    assert a.name == "Exercise 1"
    assert a.due == datetime.fromtimestamp(NOW + 86400 * 3, UTC)
    assert a.cutoff is None
    assert a.url.endswith("/mod/assign/view.php?id=22")
    assert fake.calls[-1][1] == {"courseids": ["101"]}
    status = client.submission_status(8)
    assert status.status == "submitted"
    assert status.grading_status == "graded"
    assert status.grade == "18.00 / 20.00"
    assert status.feedback == "Good work."


def test_deadlines_from_timeline(client: MoodleClient, fake: FakeMoodle) -> None:
    (d,) = client.deadlines(days=7)
    assert d.name == "Exercise 1"
    assert d.course_name == "Algorithms & Data"
    assert d.action == "Add submission"
    assert not d.overdue
    params = fake.calls[-1][1]
    assert int(params["timesortto"]) - int(params["timesortfrom"]) == 14 * 86400
    assert client.deadlines(course_id=999) == []


def test_timeline_paging_stops(client: MoodleClient, fake: FakeMoodle) -> None:
    def page(p):  # type: ignore[no-untyped-def]
        start = int(p.get("aftereventid", 0))
        events = [
            {
                "id": start + i + 1,
                "name": f"E{start + i + 1}",
                "timesort": NOW + i,
                "course": {"id": 1},
            }
            for i in range(50)
        ]
        return {"events": events, "lastid": start + 50}

    fake.handlers["core_calendar_get_action_events_by_timesort"] = page
    items = client.deadlines()
    assert len(items) == 400  # bounded number of pages
    assert len({d.event_id for d in items}) == 400


def test_deadlines_fall_back_without_timeline(client: MoodleClient, fake: FakeMoodle) -> None:
    fake.functions([n for n in FUNCTIONS if n != "core_calendar_get_action_events_by_timesort"])
    items = client.deadlines(days=7)
    assert [(d.activity, d.name) for d in items] == [("assign", "Exercise 1"), ("quiz", "Quiz 1")]
    assert items[1].course_name == "Computer Networks"


def test_grades(client: MoodleClient) -> None:
    grades = client.grades(101)
    assert [g.name for g in grades.items] == ["Exercise 1", "Course total"]
    assert grades.items[0].range == "0–20"
    assert grades.items[0].feedback == "Good work."
    assert client.grade_overview() == [{"course_id": 101, "grade": "18.00"}]


def test_forums_announcements_and_posts(client: MoodleClient) -> None:
    forums = client.forums(101)
    assert [(f.kind, f.name) for f in forums] == [("news", "Announcements"), ("general", "Q&A")]
    news = client.announcements(101, limit=1)
    assert len(news) == 1
    assert news[0].subject == "Room change"
    assert news[0].id == 7
    assert news[0].message == "Lecture moves to room 1 (https://maps.example/r1)."
    posts = client.discussion_posts(8)
    assert [p.author for p in posts] == ["Prof. Example", "Sam Student"]
    assert posts[1].parent_id == 80
    assert posts[1].attachments[0].name == "notes.txt"


def test_pages_strip_scripts(client: MoodleClient) -> None:
    (page,) = client.pages(101)
    assert page.text == "Books\n\n- CLRS\n- Sedgewick"


def test_notifications_and_quizzes(client: MoodleClient) -> None:
    n = client.notifications(limit=5)
    assert n.unread == 1
    assert n.items[0].text == "Room change"
    (q,) = client.quizzes()
    assert q.time_limit_minutes == 30
    assert q.attempts_allowed == 2


def test_search(client: MoodleClient) -> None:
    (r,) = client.search_courses("machine")
    assert r.self_enrolment
    assert r.summary == "Intro to ML"
    with pytest.raises(ProtocolError):
        client.search_courses("x")


def test_download_only_from_the_configured_site(client: MoodleClient, fake: FakeMoodle) -> None:
    data = client.read_file(f"{BASE}/pluginfile.php/31/mod_folder/content/0/intro.txt")
    assert data == b"hello sorted"
    before = len(fake.requests)
    with pytest.raises(UnsafeURL):
        client.read_file(
            "https://evil.example/lms/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt"
        )
    assert len(fake.requests) == before
    sink = io.BytesIO()
    with pytest.raises(UnsafeURL):
        client.download(f"{BASE}/webservice/pluginfile.php/31/../../../login/token.php", sink)


def test_revoked_token(fake: FakeMoodle, site) -> None:  # type: ignore[no-untyped-def]
    fake.token = "f" * 32
    with (
        MoodleClient(site, TOKEN, http_transport=fake.transport) as c,
        pytest.raises(AuthenticationError, match="login"),
    ):
        c.info()


def test_announcements_ask_for_newest_first(client: MoodleClient, fake: FakeMoodle) -> None:
    client.announcements(101, limit=1)
    calls = [r for r in fake.requests if b"mod_forum_get_forum_discussions" in r.content]
    assert calls
    assert all(b"sortorder=3" in r.content and b"perpage=50" in r.content for r in calls)
