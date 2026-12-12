"""An in-process fake of the Moodle endpoints MoodleBridge uses.

Response shapes follow Moodle 4.5/5.x web service definitions, trimmed to the
fields that matter. Everything here is synthetic.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx

BASE = "https://moodle.example.test/lms"
TOKEN = "0123456789abcdef0123456789abcdef"
USER_ID = 42
NOW = 1_800_000_000  # 2027-01-15T08:00:00Z


def unflatten(form: dict[str, str]) -> dict[str, Any]:
    """Parse Moodle bracket notation back into nested structures."""
    result: dict[str, Any] = {}
    for key, value in form.items():
        parts = re.findall(r"[^\[\]]+", key)
        node: Any = result
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            if last:
                node[part] = value
            else:
                node = node.setdefault(part, {})
    return _lists(result)


def _lists(node: Any) -> Any:
    if isinstance(node, dict):
        node = {k: _lists(v) for k, v in node.items()}
        if node and all(k.isdigit() for k in node):
            return [node[k] for k in sorted(node, key=int)]
    return node


def default_handlers() -> dict[str, Callable[[dict[str, Any]], Any]]:
    return {
        "core_webservice_get_site_info": lambda p: {
            "sitename": "Example University",
            "username": "student1",
            "fullname": "Sam Student",
            "userid": USER_ID,
            "siteurl": BASE,
            "release": "4.5.16 (Build: 20261110)",
            "version": "2024100716",
            "functions": [{"name": n, "version": "1"} for n in ALL_FUNCTIONS],
        },
        "core_enrol_get_users_courses": lambda p: [
            {
                "id": 101,
                "shortname": "ALG",
                "fullname": "Algorithms &amp; Data",
                "visible": 1,
                "hidden": False,
                "progress": 37.5,
                "startdate": NOW - 86400 * 30,
                "enddate": 0,
                "lastaccess": NOW - 3600,
            },
            {
                "id": 102,
                "shortname": "NET",
                "fullname": "Computer Networks",
                "visible": 1,
                "hidden": False,
                "progress": None,
                "startdate": NOW - 86400 * 30,
                "enddate": 0,
            },
            {
                "id": 103,
                "shortname": "OLD",
                "fullname": "Archived Seminar",
                "visible": 0,
                "hidden": True,
            },
        ],
        "core_course_get_updates_since": lambda p: {
            "instances": [
                {
                    "contextlevel": "module",
                    "id": 12,
                    "updates": [{"name": "contentfiles", "itemids": [999]}],
                },
                {
                    "contextlevel": "module",
                    "id": 11,
                    "updates": [{"name": "configuration", "timeupdated": NOW}],
                },
            ],
            "warnings": [{"warningcode": "synthetic", "message": "not projected"}],
        },
        "core_course_get_contents": lambda p: [
            {
                "id": 1,
                "section": 0,
                "name": "General",
                "summary": "<p>Welcome!</p>",
                "uservisible": True,
                "modules": [
                    {
                        "id": 11,
                        "name": "Announcements",
                        "modname": "forum",
                        "instance": 5,
                        "url": f"{BASE}/mod/forum/view.php?id=11",
                        "uservisible": True,
                    },
                    {
                        "id": 12,
                        "name": "Syllabus",
                        "modname": "resource",
                        "instance": 6,
                        "url": f"{BASE}/mod/resource/view.php?id=12",
                        "uservisible": True,
                        "contents": [
                            {
                                "type": "file",
                                "filename": "syllabus.pdf",
                                "filepath": "/",
                                "filesize": 11,
                                "mimetype": "application/pdf",
                                "fileurl": f"{BASE}/webservice/pluginfile.php/30/mod_resource/content/1/syllabus.pdf?forcedownload=1",
                                "timemodified": NOW - 7200,
                            },
                        ],
                    },
                ],
            },
            {
                "id": 2,
                "section": 1,
                "name": "Week 1: Sorting",
                "summary": "",
                "uservisible": True,
                "modules": [
                    {
                        "id": 21,
                        "name": "Slides",
                        "modname": "folder",
                        "instance": 7,
                        "url": f"{BASE}/mod/folder/view.php?id=21",
                        "uservisible": True,
                        "contents": [
                            {
                                "type": "file",
                                "filename": "intro.txt",
                                "filepath": "/",
                                "filesize": 12,
                                "mimetype": "text/plain",
                                "fileurl": f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt",
                                "timemodified": NOW - 7200,
                            },
                            {
                                "type": "file",
                                "filename": "deep.txt",
                                "filepath": "/extra/",
                                "filesize": 4,
                                "mimetype": "text/plain",
                                "fileurl": f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/extra/deep.txt",
                                "timemodified": NOW - 7200,
                            },
                        ],
                    },
                    {
                        "id": 22,
                        "name": "Exercise 1",
                        "modname": "assign",
                        "instance": 8,
                        "url": f"{BASE}/mod/assign/view.php?id=22",
                        "uservisible": True,
                        "description": "<p>Implement <b>merge sort</b>.</p>",
                        "dates": [{"label": "Due:", "timestamp": NOW + 86400 * 3}],
                    },
                    {
                        "id": 23,
                        "name": "Visualizer",
                        "modname": "url",
                        "instance": 9,
                        "url": f"{BASE}/mod/url/view.php?id=23",
                        "uservisible": True,
                        "contents": [
                            {"type": "url", "fileurl": "https://visualgo.example/sorting"}
                        ],
                    },
                ],
            },
        ],
        "mod_assign_get_assignments": lambda p: {
            "courses": [
                {
                    "id": 101,
                    "assignments": [
                        {
                            "id": 8,
                            "cmid": 22,
                            "course": 101,
                            "name": "Exercise 1",
                            "intro": "<p>Implement <b>merge sort</b>.</p>",
                            "allowsubmissionsfromdate": NOW - 86400,
                            "duedate": NOW + 86400 * 3,
                            "cutoffdate": 0,
                            "introattachments": [],
                        },
                    ],
                },
            ],
            "warnings": [],
        },
        "mod_assign_get_submission_status": lambda p: {
            "lastattempt": {
                "submission": {"status": "submitted", "timemodified": NOW - 600},
                "gradingstatus": "graded",
                "extensionduedate": None,
            },
            "feedback": {
                "gradefordisplay": "<span>18.00 / 20.00</span>",
                "gradeddate": NOW - 300,
                "plugins": [
                    {
                        "type": "comments",
                        "editorfields": [{"name": "comments", "text": "<p>Good work.</p>"}],
                    }
                ],
            },
            "warnings": [],
        },
        "core_calendar_get_action_events_by_timesort": lambda p: {
            "events": [
                {
                    "id": 900,
                    "name": "Exercise 1 is due",
                    "activityname": "Exercise 1",
                    "modulename": "assign",
                    "timesort": NOW + 86400 * 3,
                    "overdue": False,
                    "course": {"id": 101, "fullname": "Algorithms &amp; Data"},
                    "action": {"name": "Add submission", "actionable": True},
                    "url": f"{BASE}/mod/assign/view.php?id=22",
                },
            ],
            "firstid": 900,
            "lastid": 900,
        },
        "mod_quiz_get_quizzes_by_courses": lambda p: {
            "quizzes": [
                {
                    "id": 3,
                    "coursemodule": 31,
                    "course": 102,
                    "name": "Quiz 1",
                    "timeopen": NOW,
                    "timeclose": NOW + 86400 * 5,
                    "timelimit": 1800,
                    "attempts": 2,
                },
            ],
            "warnings": [],
        },
        "gradereport_user_get_grade_items": lambda p: {
            "usergrades": [
                {
                    "courseid": int(p["courseid"]),
                    "userid": USER_ID,
                    "gradeitems": [
                        {
                            "itemname": "Exercise 1",
                            "itemtype": "mod",
                            "itemmodule": "assign",
                            "gradeformatted": "18.00",
                            "rangeformatted": "0&ndash;20",
                            "percentageformatted": "90.00 %",
                            "feedback": "<p>Good work.</p>",
                            "gradedategraded": NOW - 300,
                            "gradeishidden": False,
                        },
                        {"itemname": "Secret", "itemtype": "mod", "gradeishidden": True},
                        {
                            "itemname": None,
                            "itemtype": "course",
                            "gradeformatted": "18.00",
                            "rangeformatted": "0&ndash;20",
                            "percentageformatted": "90.00 %",
                        },
                    ],
                },
            ],
            "warnings": [],
        },
        "gradereport_overview_get_course_grades": lambda p: {
            "grades": [{"courseid": 101, "grade": "18.00", "rawgrade": "18"}],
            "warnings": [],
        },
        "mod_forum_get_forums_by_courses": lambda p: [
            {
                "id": 5,
                "cmid": 11,
                "course": 101,
                "type": "news",
                "name": "Announcements",
                "intro": "",
                "numdiscussions": 2,
            },
            {
                "id": 6,
                "cmid": 13,
                "course": 101,
                "type": "general",
                "name": "Q&amp;A",
                "intro": "<p>Ask here</p>",
                "numdiscussions": 1,
            },
        ],
        "mod_forum_get_forum_discussions": lambda p: {
            "discussions": [
                {
                    "id": 70,
                    "discussion": 7,
                    "name": "Room change",
                    "subject": "Room change",
                    "userfullname": "Prof. Example",
                    "created": NOW - 100,
                    "timemodified": NOW - 100,
                    "numreplies": 0,
                    "pinned": True,
                    "message": '<p>Lecture moves to <a href="https://maps.example/r1">room 1</a>.</p>',
                },
                {
                    "id": 80,
                    "discussion": 8,
                    "name": "Welcome",
                    "subject": "Welcome",
                    "userfullname": "Prof. Example",
                    "created": NOW - 1000,
                    "timemodified": NOW - 1000,
                    "numreplies": 1,
                    "pinned": False,
                    "message": "<p>Hello all</p>",
                },
            ],
            "warnings": [],
        },
        "mod_forum_get_discussion_posts": lambda p: {
            "posts": [
                {
                    "id": 80,
                    "subject": "Welcome",
                    "message": "<p>Hello all</p>",
                    "author": {"fullname": "Prof. Example"},
                    "parentid": 0,
                    "timecreated": NOW - 1000,
                    "isdeleted": False,
                    "attachments": [],
                },
                {
                    "id": 81,
                    "subject": "Re: Welcome",
                    "message": "<p>Thanks!</p>",
                    "author": {"fullname": "Sam Student"},
                    "parentid": 80,
                    "timecreated": NOW - 900,
                    "isdeleted": False,
                    "attachments": [
                        {
                            "filename": "notes.txt",
                            "filepath": "/",
                            "filesize": 5,
                            "mimetype": "text/plain",
                            "url": f"{BASE}/webservice/pluginfile.php/40/mod_forum/attachment/81/notes.txt",
                        }
                    ],
                },
                {
                    "id": 82,
                    "subject": "deleted",
                    "message": "",
                    "author": {},
                    "parentid": 80,
                    "isdeleted": True,
                },
            ],
            "warnings": [],
        },
        "mod_page_get_pages_by_courses": lambda p: {
            "pages": [
                {
                    "id": 4,
                    "coursemodule": 24,
                    "course": 101,
                    "name": "Reading list",
                    "content": "<h2>Books</h2><ul><li>CLRS</li><li>Sedgewick</li></ul><script>x()</script>",
                    "timemodified": NOW - 50,
                },
            ],
            "warnings": [],
        },
        "mod_glossary_get_glossaries_by_courses": lambda p: {
            "glossaries": [
                {
                    "id": 61,
                    "coursemodule": 91,
                    "course": 101,
                    "name": "Systems terms",
                    "intro": "<p>Key terms</p>",
                    "showall": 1,
                    "showalphabet": 1,
                    "showspecial": 0,
                }
            ],
            "warnings": [],
        },
        "mod_glossary_get_entries_by_letter": lambda p: {
            "count": 2,
            "entries": [
                {
                    "id": 701,
                    "glossaryid": 61,
                    "userid": 77,
                    "approved": True,
                    "concept": "Atomicity",
                    "definition": "<p>All or nothing.</p><script>hidden</script>",
                    "timemodified": NOW,
                },
                {
                    "id": 702,
                    "glossaryid": 61,
                    "userid": USER_ID,
                    "approved": False,
                    "concept": "Buffer",
                    "definition": "<p>Temporary storage.</p>",
                    "timemodified": NOW,
                },
            ],
            "warnings": [],
        },
        "mod_lesson_get_lessons_by_courses": lambda p: {
            "lessons": [
                {
                    "id": 71,
                    "coursemodule": 92,
                    "course": 101,
                    "name": "Systems lesson",
                    "intro": "<p>Lesson overview.</p><script>hidden</script>",
                    "practice": False,
                    "timelimit": 600,
                    "password": "synthetic-private-password",
                    "answers": ["not exposed"],
                },
                {"id": 72, "coursemodule": 93, "course": 101, "name": "Locked lesson"},
                {"id": 73, "coursemodule": 94, "course": 102, "name": "Other course"},
            ],
            "warnings": [],
        },
        "mod_lesson_get_lesson_access_information": lambda p: {
            "attemptscount": 0,
            "reviewmode": False,
            "leftduringtimedsession": False,
            "preventaccessreasons": [
                {
                    "reason": "passwordprotectedlesson",
                    "message": "<p>Password required.</p><script>hidden</script>",
                    "data": "synthetic-raw-field",
                }
            ]
            if p["lessonid"] == "72"
            else [],
            "canmanage": False,
            "firstpageid": 999,
            "warnings": [],
        },
        "message_popup_get_popup_notifications": lambda p: {
            "notifications": [
                {
                    "id": 1000,
                    "subject": "New announcement",
                    "fullmessagehtml": "<p>Room change</p>",
                    "timecreated": NOW - 100,
                    "read": False,
                    "component": "mod_forum",
                    "contexturl": f"{BASE}/mod/forum/discuss.php?d=7",
                },
            ],
            "unreadcount": 1,
        },
        "core_course_search_courses": lambda p: {
            "total": 1,
            "courses": [
                {
                    "id": 200,
                    "shortname": "ML",
                    "fullname": "Machine Learning",
                    "categoryname": "Computer Science",
                    "summary": "<p>Intro to ML</p>",
                    "enrollmentmethods": ["self", "manual"],
                },
            ],
            "warnings": [],
        },
    }


ALL_FUNCTIONS = sorted(default_handlers())


@dataclass
class FakeMoodle:
    token: str = TOKEN
    base: str = BASE
    handlers: dict[str, Callable[[dict[str, Any]], Any]] = field(default_factory=default_handlers)
    files: dict[str, bytes] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)
    password: str = "correct horse"
    login_type: int = 2
    fail_next: list[httpx.Response] = field(default_factory=list)
    reported_wwwroot: str | None = None

    def __post_init__(self) -> None:
        self.files.setdefault("/30/mod_resource/content/1/syllabus.pdf", b"%PDF-fake!!")
        self.files.setdefault("/31/mod_folder/content/0/intro.txt", b"hello sorted")
        self.files.setdefault("/31/mod_folder/content/0/extra/deep.txt", b"deep")
        self.files.setdefault("/40/mod_forum/attachment/81/notes.txt", b"notes")

    def with_book(self) -> dict[str, Any]:
        """Install a synthetic book export without changing unrelated fixtures."""

        def chapter(cid: int, title: str, level: int, hidden: int = 0, children=None):
            return {
                "title": title,
                "href": f"{cid}/index.html",
                "level": level,
                "hidden": hidden,
                "subitems": children or [],
            }

        tree = [
            chapter(501, "First &amp; foremost", 0, children=[chapter(502, "Details", 1)]),
            chapter(503, "Hidden chapter", 0, hidden=1),
            chapter(504, "Second", 0),
        ]
        contents = [{"type": "content", "filename": "structure", "content": json.dumps(tree)}]
        for item in (501, 502, 503, 504):
            path = f"/91/mod_book/chapter/{item}/index.html"
            contents.append(
                {
                    "type": "file",
                    "filename": "index.html",
                    "filepath": f"/{item}/",
                    "filesize": 0,
                    "fileurl": self.base + "/webservice/pluginfile.php" + path,
                }
            )
            self.files[path] = b"<h2>Chapter text</h2><p>Visible.</p><script>hidden</script>"
        module = {
            "id": 80,
            "modname": "book",
            "name": "Systems handbook",
            "uservisible": True,
            "contents": contents,
        }
        original = self.handlers["core_course_get_contents"]

        def course_contents(params: dict[str, Any]) -> Any:
            sections = original(params)
            if str(params.get("courseid")) == "101":
                sections[0]["modules"].append(module)
            return sections

        self.handlers["core_course_get_contents"] = course_contents
        return module

    def functions(self, names: list[str]) -> None:
        info = self.handlers["core_webservice_get_site_info"]({})
        info["functions"] = [{"name": n} for n in names]
        self.handlers["core_webservice_get_site_info"] = lambda p, info=info: info

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_next:
            return self.fail_next.pop(0)
        url = urlsplit(str(request.url))
        origin = f"{url.scheme}://{url.netloc}"
        base = urlsplit(self.base)
        if origin != f"{base.scheme}://{base.netloc}":
            return httpx.Response(404)
        path = url.path[len(base.path) :] if url.path.startswith(base.path) else None
        if path == "/webservice/rest/server.php" and request.method == "POST":
            form = dict(parse_qsl(request.content.decode()))
            return self._rest(form)
        if path and path.startswith("/webservice/pluginfile.php/") and request.method == "GET":
            query = dict(parse_qsl(url.query))
            if query.get("token") != self.token:
                return httpx.Response(
                    200, json={"error": "Invalid token", "errorcode": "invalidtoken"}
                )
            body = self.files.get(unquote(path[len("/webservice/pluginfile.php") :]))
            if body is None:
                return httpx.Response(404)
            return httpx.Response(
                200, content=body, headers={"Content-Type": "application/octet-stream"}
            )
        if path == "/login/token.php" and request.method == "POST":
            form = dict(parse_qsl(request.content.decode()))
            if form.get("password") == self.password and form.get("service") == "moodle_mobile_app":
                return httpx.Response(
                    200, json={"token": self.token, "privatetoken": "secret-private"}
                )
            return httpx.Response(
                200, json={"error": "Invalid login, please try again", "errorcode": "invalidlogin"}
            )
        if path == "/lib/ajax/service-nologin.php":
            return httpx.Response(
                200,
                json=[
                    {
                        "error": False,
                        "data": {
                            "wwwroot": self.reported_wwwroot or self.base,
                            "sitename": "Example University",
                            "typeoflogin": self.login_type,
                            "release": "4.5.16",
                        },
                    }
                ],
            )
        return httpx.Response(404, text="not found")

    def _rest(self, form: dict[str, str]) -> httpx.Response:
        if form.pop("wstoken", None) != self.token:
            return httpx.Response(
                200,
                json={
                    "exception": "moodle_exception",
                    "errorcode": "invalidtoken",
                    "message": "Invalid token - token not found",
                },
            )
        function = form.pop("wsfunction", "")
        form.pop("moodlewsrestformat", None)
        params = unflatten(form)
        self.calls.append((function, params))
        handler = self.handlers.get(function)
        if handler is None:
            return httpx.Response(
                200,
                json={
                    "exception": "webservice_access_exception",
                    "errorcode": "accessexception",
                    "message": "Access control exception",
                },
            )
        return httpx.Response(200, json=handler(params))
