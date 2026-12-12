"""End-to-end checks against a real Moodle site seeded by ``integration/seed.php``."""

from __future__ import annotations

import html
import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp import Client

from moodlebridge import auth
from moodlebridge.cli import main
from moodlebridge.client import FUNCTIONS, MoodleClient
from moodlebridge.config import Site
from moodlebridge.errors import AuthenticationError
from moodlebridge.mcp_server import build_server
from moodlebridge.sync import sync_course
from moodlebridge.transport import ssl_context
from tests.conftest import MemoryStore


def all_files(client: MoodleClient, course_id: int) -> dict[str, Any]:
    return {
        f.name: f
        for section in client.course_contents(course_id)
        for module in section.modules
        for f in module.files
    }


def test_public_config_probe(lab: dict[str, Any], lab_site: Site) -> None:
    public = auth.probe(lab_site.url, ca_file=lab_site.ca_file)
    assert public.site_name == "MoodleBridge Lab"
    assert public.recommended_method == "browser"
    auth.check_wwwroot(lab_site.url, public)


def test_password_login(lab: dict[str, Any], lab_site: Site, token: str) -> None:
    with MoodleClient(lab_site, token) as client:
        info = client.info()
    assert info.user_id == lab["user_id"]
    assert info.username == "student1"
    assert info.full_name == "Sam Student"
    assert lab["release"].startswith(info.moodle_release.split()[0])
    with pytest.raises(AuthenticationError) as excinfo:
        auth.token_from_password(lab_site, "student1", "wrong-password")
    assert excinfo.value.code == "invalidlogin"


def test_browser_launch_flow(lab: dict[str, Any], lab_site: Site) -> None:
    """Sign in through the web form exactly as a user would, then parse the app link."""
    launch = auth.BrowserLaunch.create(lab_site.url)
    with httpx.Client(
        verify=ssl_context(lab_site.ca_file), follow_redirects=True, timeout=30
    ) as web:
        login_page = web.get(launch.url)
        assert "/login/index.php" in str(login_page.url)
        found = re.search(r'name="logintoken" value="([^"]+)"', login_page.text)
        assert found, "login form not found"
        landing = web.post(
            lab_site.url.endpoint("/login/index.php"),
            data={"username": "student1", "password": lab["password"], "logintoken": found[1]},
        )
    link = re.search(
        r'id="launchapp"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*id="launchapp"', landing.text
    )
    assert link, f"no launch link on {landing.url}"
    callback = html.unescape(link[1] or link[2])
    assert callback.startswith("moodlemobile://token=")
    token = launch.parse(callback)
    with MoodleClient(lab_site, token) as client:
        assert client.info().user_id == lab["user_id"]
    with pytest.raises(AuthenticationError):
        auth.BrowserLaunch.create(lab_site.url).parse(callback)  # bound to its own passport


def test_site_offers_every_function(live: MoodleClient) -> None:
    assert live.info().functions >= FUNCTIONS


def test_courses_and_search(lab: dict[str, Any], live: MoodleClient) -> None:
    courses = {c.short_name: c for c in live.courses()}
    assert set(courses) == {"ALG", "NET"}
    assert courses["ALG"].id == lab["courses"]["alg"]
    assert courses["ALG"].full_name == "Algorithms and Data Structures"
    found = live.search_courses("Machine Learning")
    assert [c.id for c in found] == [lab["courses"]["ml"]]
    assert found[0].self_enrolment is True


def test_knowledge_sources(lab: dict[str, Any], live: MoodleClient) -> None:
    from moodlebridge.knowledge import read_activity

    alg = lab["courses"]["alg"]
    net = lab["courses"]["net"]
    page = read_activity(live, alg, lab["page_module"])
    assert "CLRS" in page.text and page.kind == "page"
    chapter = read_activity(live, net, lab["book_module"], chapter_id=lab["book_chapters"][1])
    assert "Sequence numbers." in chapter.text
    assert chapter.kind == "book_chapter" and chapter.source_id != page.source_id
    sections = live.course_contents(alg)
    module, file = next(
        (m, f)
        for s in sections
        for m in s.modules
        for f in m.files
        if f.name == "slides.txt" and m.kind == "folder"
    )
    result = read_activity(live, alg, module.id, file=file.folder.rstrip("/") + "/" + file.name)
    assert result.text == lab["files"]["slides.txt"] and result.kind == "file"


def test_course_update_hints(lab: dict[str, Any], live: MoodleClient) -> None:
    course_id = lab["courses"]["alg"]
    result = live.course_update_hints(course_id, 0)
    sections = live.course_contents(course_id)
    visible = {m.id for s in sections if s.visible for m in s.modules if m.visible}
    assert result.course_id == course_id and result.since == 0
    assert result.module_ids and set(result.module_ids) <= visible
    assert not result.complete


def test_course_contents(lab: dict[str, Any], live: MoodleClient) -> None:
    sections = live.course_contents(lab["courses"]["alg"])
    modules = {m.name: m for s in sections for m in s.modules}
    assert modules["Syllabus"].kind == "resource"
    assert [f.name for f in modules["Syllabus"].files] == ["syllabus.txt"]
    assert {f.name for f in modules["Week 1 slides"].files} == {"slides.txt", "extra.txt"}
    assert "https://example.org/sorting" in modules["Sorting visualizer"].links
    assert modules["Exercise 1"].kind == "assign"
    assert any(d.date.timestamp() == lab["assignment"]["due"] for d in modules["Exercise 1"].dates)


def test_file_download(lab: dict[str, Any], live: MoodleClient) -> None:
    files = all_files(live, lab["courses"]["alg"])
    for name in ("syllabus.txt", "slides.txt", "extra.txt"):
        assert live.read_file(files[name].url).decode() == lab["files"][name]
    sink = io.BytesIO()
    assert live.download(files["syllabus.txt"].url, sink) == len(lab["files"]["syllabus.txt"])


def test_sync(lab: dict[str, Any], live: MoodleClient, tmp_path: Path) -> None:
    first = sync_course(live, lab["courses"]["alg"], tmp_path)
    assert first.count("failed") == 0
    assert first.count("new") == 4  # three files plus the page's index.html
    synced = {p.name: p.read_text() for p in tmp_path.rglob("*.txt")}
    assert synced == {
        name: lab["files"][name] for name in ("syllabus.txt", "slides.txt", "extra.txt")
    }
    assert "CLRS" in next(tmp_path.rglob("index.html")).read_text()
    second = sync_course(live, lab["courses"]["alg"], tmp_path)
    assert second.count("unchanged") == 4


def test_assignments_and_submission(lab: dict[str, Any], live: MoodleClient) -> None:
    assignments = {a.name: a for a in live.assignments([lab["courses"]["alg"]])}
    exercise = assignments["Exercise 1"]
    assert exercise.id == lab["assignment"]["id"]
    assert exercise.due == datetime.fromtimestamp(lab["assignment"]["due"], UTC)
    assert "merge sort" in exercise.description
    status = live.submission_status(exercise.id)
    assert status.assignment_id == exercise.id
    assert status.grade is None
    graded = live.submission_status(lab["graded_assignment"])
    assert graded.grade is not None and "18" in graded.grade
    assert graded.feedback is not None and "Good work" in graded.feedback


def test_deadlines(lab: dict[str, Any], live: MoodleClient) -> None:
    deadlines = live.deadlines(days=14)
    names = {d.name: d for d in deadlines}
    exercise = next(d for name, d in names.items() if "Exercise 1" in name)
    assert exercise.course_id == lab["courses"]["alg"]
    assert not exercise.overdue
    assert any("Quiz 1" in name for name in names)


def test_grades(lab: dict[str, Any], live: MoodleClient) -> None:
    items = {i.name: i for i in live.grades(lab["courses"]["alg"]).items}
    assert "18" in items["Exercise 0"].grade
    assert "Good work" in items["Exercise 0"].feedback
    overview = live.grade_overview()
    assert {g["course_id"] for g in overview} >= {lab["courses"]["alg"], lab["courses"]["net"]}


def test_quizzes(lab: dict[str, Any], live: MoodleClient) -> None:
    quizzes = live.quizzes([lab["courses"]["net"]])
    assert [q.id for q in quizzes] == [lab["quiz"]]
    assert quizzes[0].time_limit_minutes == 30
    assert quizzes[0].attempts_allowed == 2


def test_forums(lab: dict[str, Any], live: MoodleClient) -> None:
    news = live.announcements(lab["courses"]["alg"])
    assert [d.subject for d in news] == ["Room change"]
    assert "room 1 (https://example.org/room)" in news[0].message
    forums = {f.id: f for f in live.forums(lab["courses"]["alg"])}
    assert forums[lab["news_forum"]].kind == "news"
    discussions = live.discussions(lab["qa_forum"])
    assert [d.id for d in discussions] == [lab["discussion"]]
    assert discussions[0].replies == 1
    posts = live.discussion_posts(lab["discussion"])
    assert [p.message for p in posts if p.parent_id] == ["Yes, it is."]


def test_pages(lab: dict[str, Any], live: MoodleClient) -> None:
    pages = live.pages(lab["courses"]["alg"])
    assert [p.module_id for p in pages] == [lab["page_module"]]
    assert "- CLRS" in pages[0].text


def test_books(lab: dict[str, Any], live: MoodleClient) -> None:
    course_id = lab["courses"]["net"]
    (book,) = live.books(course_id)
    assert book.module_id == lab["book_module"]
    assert [c.id for c in book.chapters] == lab["book_chapters"]
    assert [c.level for c in book.chapters] == [0, 1]
    result = live.book_chapter(course_id, book.module_id, book.chapters[1].id)
    assert "Sequence numbers." in result.text


def test_glossaries(lab: dict[str, Any], live: MoodleClient) -> None:
    assert live.info().user_id == lab["user_id"]
    assert live.info().username == lab["username"] == "student1"
    course_id = lab["courses"]["net"]
    (glossary,) = live.glossaries(course_id)
    assert glossary.id == lab["glossary"]
    assert glossary.name == "Networking terms"
    page = live.glossary_entries(course_id, glossary.id)
    assert [e.concept for e in page.entries] == ["Buffer", "Packet"]
    assert page.entries[0].approved is False
    assert page.entries[1].approved is True
    assert "Unit of network data." in page.entries[1].definition
    assert page.total == 2


def test_lessons(lab: dict[str, Any], live: MoodleClient) -> None:
    course_id = lab["courses"]["net"]
    lessons = {item.id: item for item in live.lessons(course_id)}
    lesson = lessons[lab["lesson"]]
    assert lesson.name == "Networking lesson"
    assert "Transport overview." in (lesson.description or "")
    assert lesson.practice is True
    status = live.lesson_access(course_id, lesson.id)
    assert status.attempts == 0 and status.restrictions == ()
    locked = live.lesson_access(course_id, lab["lockedlesson"])
    assert locked.attempts == 0
    assert "passwordprotectedlesson" in {r.reason for r in locked.restrictions}
    assert locked.lesson.description is None
    assert live.lesson_access(course_id, lesson.id).attempts == 0


def test_notifications(lab: dict[str, Any], live: MoodleClient) -> None:
    notifications = live.notifications()
    assert notifications.unread >= 1
    assert any(n.subject == "Feedback released" for n in notifications.items)


def test_cli(
    lab: dict[str, Any], lab_store: MemoryStore, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def run(*argv: str) -> Any:
        assert main(["--json", *argv], store=lab_store) == 0, capsys.readouterr().err
        return json.loads(capsys.readouterr().out)

    assert run("whoami")["user_id"] == lab["user_id"]
    doctor = run("doctor")
    assert all(doctor["features"].values()), doctor
    assert {c["short_name"] for c in run("courses")} == {"ALG", "NET"}
    assert any("Exercise 1" in d["name"] for d in run("deadlines"))
    calendar_path = tmp_path / "deadlines.ics"
    result = run("calendar", str(calendar_path), "-c", "ALG")
    assert result["events"] >= 1
    calendar = calendar_path.read_bytes()
    assert b"SUMMARY:Exercise 1" in calendar
    assert b"SUMMARY:Quiz 1" not in calendar
    assert calendar.endswith(b"END:VCALENDAR\r\n")
    assert "- CLRS" in run("pages", "ALG")[0]["text"]
    lessons = run("lessons", "NET")
    assert {item["id"] for item in lessons} == {lab["lesson"], lab["lockedlesson"]}
    assert run("lessons", "NET", "--lesson", str(lab["lesson"]))["attempts"] == 0
    glossary = run("glossaries", "NET")[0]
    assert glossary["id"] == lab["glossary"]
    entries = run("glossaries", "NET", "--glossary", str(lab["glossary"]))
    assert [e["concept"] for e in entries["entries"]] == ["Buffer", "Packet"]
    books = run("books", "NET")
    assert books[0]["module_id"] == lab["book_module"]
    assert (
        "Sequence numbers."
        in run(
            "books",
            "NET",
            "--module",
            str(lab["book_module"]),
            "--chapter",
            str(lab["book_chapters"][1]),
        )["text"]
    )


@pytest.mark.anyio
async def test_mcp_tools(lab: dict[str, Any], lab_store: MemoryStore) -> None:
    server, sessions = build_server(store=lab_store)
    try:
        async with Client(server) as client:
            result = await client.call_tool("moodle_courses", {})
            assert not result.is_error, result
            courses = result.structured_content["courses"]  # type: ignore[index]
            assert {c["short_name"] for c in courses} == {"ALG", "NET"}
            contents = await client.call_tool(
                "moodle_course_contents", {"course_id": lab["courses"]["alg"]}
            )
            urls = [
                f["url"]
                for s in contents.structured_content["sections"]  # type: ignore[index]
                for m in s["modules"]
                for f in m["files"]
                if f["name"] == "syllabus.txt"
            ]
            text = await client.call_tool("moodle_file_text", {"file_url": urls[0]})
            assert text.structured_content == {
                "file": "syllabus.txt",
                "text": lab["files"]["syllabus.txt"],
            }
    finally:
        sessions.close()
