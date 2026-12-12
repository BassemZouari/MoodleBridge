"""High-level, read-only Moodle client.

The client can only invoke the web service functions listed in
:data:`FUNCTIONS`. All of them read data; MoodleBridge never changes anything
on a Moodle site. Before the first call the token's identity is verified: the
server must report the configured site URL and, once known, the same account.
"""

from __future__ import annotations

import io
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import IO, Any

import httpx

from .books import chapter_index
from .config import Site
from .errors import AuthenticationError, MoodleBridgeError, NotSupported, ProtocolError
from .models import (
    ActivityDate,
    Assignment,
    Book,
    BookChapter,
    BookChapterText,
    Course,
    CourseFile,
    CourseGrades,
    CourseSearchResult,
    CourseUpdateHints,
    Deadline,
    Discussion,
    Forum,
    Glossary,
    GlossaryEntries,
    GlossaryEntry,
    GradeItem,
    Lesson,
    LessonAccess,
    LessonRestriction,
    Module,
    Notification,
    Notifications,
    Page,
    Post,
    Quiz,
    Section,
    SiteInfo,
    SubmissionStatus,
    from_timestamp,
)
from .siteurl import BaseURL, file_download_url, same_site
from .text import html_to_text, plain
from .transport import Transport

SITE_INFO = "core_webservice_get_site_info"

#: Every web service function MoodleBridge may call. All are read-only.
FUNCTIONS: frozenset[str] = frozenset(
    {
        SITE_INFO,
        "core_enrol_get_users_courses",
        "core_course_get_contents",
        "core_course_get_updates_since",
        "core_course_search_courses",
        "core_calendar_get_action_events_by_timesort",
        "mod_assign_get_assignments",
        "mod_assign_get_submission_status",
        "mod_quiz_get_quizzes_by_courses",
        "gradereport_user_get_grade_items",
        "gradereport_overview_get_course_grades",
        "mod_forum_get_forums_by_courses",
        "mod_forum_get_forum_discussions",
        "mod_forum_get_discussion_posts",
        "mod_page_get_pages_by_courses",
        "mod_glossary_get_glossaries_by_courses",
        "mod_glossary_get_entries_by_letter",
        "mod_lesson_get_lessons_by_courses",
        "mod_lesson_get_lesson_access_information",
        "message_popup_get_popup_notifications",
    }
)

#: Features and the functions they need, used by ``moodlebridge doctor``.
FEATURES: Mapping[str, tuple[str, ...]] = {
    "courses": ("core_enrol_get_users_courses",),
    "course contents and files": ("core_course_get_contents",),
    "course update hints": ("core_course_get_updates_since",),
    "books": ("core_course_get_contents",),
    "glossary listing": ("mod_glossary_get_glossaries_by_courses",),
    "glossary entries": (
        "mod_glossary_get_glossaries_by_courses",
        "mod_glossary_get_entries_by_letter",
    ),
    "lessons": ("mod_lesson_get_lessons_by_courses",),
    "lesson access": (
        "mod_lesson_get_lessons_by_courses",
        "mod_lesson_get_lesson_access_information",
    ),
    "course search": ("core_course_search_courses",),
    "deadlines (timeline)": ("core_calendar_get_action_events_by_timesort",),
    "assignments": ("mod_assign_get_assignments", "mod_assign_get_submission_status"),
    "quizzes": ("mod_quiz_get_quizzes_by_courses",),
    "grades": ("gradereport_user_get_grade_items", "gradereport_overview_get_course_grades"),
    "forums and announcements": (
        "mod_forum_get_forums_by_courses",
        "mod_forum_get_forum_discussions",
        "mod_forum_get_discussion_posts",
    ),
    "pages": ("mod_page_get_pages_by_courses",),
    "notifications": ("message_popup_get_popup_notifications",),
}

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_DEADLINE_DAYS = 366
_GLOSSARY_PAGE_SIZE = 20
_MAX_GLOSSARY_PAGE = 500
_TIMELINE_PAGE = 50
_TIMELINE_PAGES = 8
_SORT_LAST_POST_DESC = 1  # mod_forum discussion_list::SORTORDER_LASTPOST_DESC
_SORT_CREATED_DESC = 3  # mod_forum discussion_list::SORTORDER_CREATED_DESC


# --------------------------------------------------------------------------- parsing helpers


def _obj(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProtocolError("unexpected_response", f"Unexpected response shape for {what}.")
    return value


def _arr(value: Any, what: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ProtocolError("unexpected_response", f"Unexpected response shape for {what}.")
    return value


def _id(value: Any, what: str) -> int:
    if type(value) is not int or value < 1:
        raise ProtocolError("unexpected_response", f"Missing or invalid identifier in {what}.")
    return value


def _sub(value: Any) -> dict[str, Any]:
    """An optional nested object, or an empty one."""
    return value if isinstance(value, dict) else {}


def _opt_int(value: Any) -> int | None:
    return value if type(value) is int else None


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _positive_id(value: int, what: str) -> int:
    if type(value) is not int or not 0 < value < 2**53:
        raise ProtocolError("invalid_argument", f"{what} must be a positive integer.")
    return value


class MoodleClient:
    """Read-only access to one configured Moodle site for one account."""

    def __init__(
        self,
        site: Site,
        token: str,
        *,
        http_transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.site = site
        self._transport = Transport(
            site.url, token, ca_file=site.ca_file, http_transport=http_transport, sleep=sleep
        )
        self._clock = clock
        self._info: SiteInfo | None = None

    def close(self) -> None:
        self._transport.close()

    def __enter__(self) -> MoodleClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def base(self) -> BaseURL:
        return self.site.url

    # ------------------------------------------------------------------- identity

    def info(self) -> SiteInfo:
        """Fetch and verify the token's identity (cached for the client's lifetime)."""
        if self._info is None:
            data = _obj(self._transport.call(SITE_INFO), "site information")
            reported = _str(data.get("siteurl"))
            if not same_site(self.base, reported):
                raise AuthenticationError(
                    "site_mismatch",
                    f"The server identifies itself as '{plain(reported, limit=200)}', not "
                    f"{self.base}. Configure the exact site address (wwwroot).",
                )
            user_id = _id(data.get("userid"), "site information")
            if self.site.user_id is not None and user_id != self.site.user_id:
                raise AuthenticationError(
                    "account_changed",
                    "The stored token belongs to a different account than the one recorded "
                    f"for '{self.site.alias}'. Run: moodlebridge login --site {self.site.alias}",
                )
            functions = frozenset(
                _str(_obj(f, "function list").get("name"))
                for f in _arr(data.get("functions"), "function list")
            )
            self._info = SiteInfo(
                site_name=plain(data.get("sitename")),
                url=self.base.value,
                user_id=user_id,
                username=plain(data.get("username")),
                full_name=plain(data.get("fullname")),
                moodle_release=plain(data.get("release")),
                functions=functions,
            )
        return self._info

    def supports(self, function: str) -> bool:
        return function in self.info().functions

    def _call(self, function: str, params: Mapping[str, Any] | None = None) -> Any:
        if function not in FUNCTIONS:
            raise ProtocolError("function_not_allowed", f"{function} is not allowed.")
        if not self.supports(function):
            raise NotSupported(
                "function_unavailable",
                f"This site does not allow '{function}' for your token. The site "
                "administrator controls which functions the mobile web service offers.",
            )
        return self._transport.call(function, params or {})

    # -------------------------------------------------------------------- courses

    def _course_url(self, course_id: int) -> str:
        return self.base.endpoint(f"/course/view.php?id={course_id}")

    def courses(self) -> list[Course]:
        data = self._call("core_enrol_get_users_courses", {"userid": self.info().user_id})
        courses = []
        for raw in _arr(data, "courses"):
            c = _obj(raw, "course")
            cid = _id(c.get("id"), "course")
            progress = c.get("progress")
            courses.append(
                Course(
                    id=cid,
                    short_name=plain(c.get("shortname")),
                    full_name=plain(c.get("fullname") or c.get("displayname")),
                    url=self._course_url(cid),
                    start=from_timestamp(c.get("startdate")),
                    end=from_timestamp(c.get("enddate")),
                    progress=float(progress) if isinstance(progress, (int, float)) else None,
                    last_access=from_timestamp(c.get("lastaccess")),
                    hidden=bool(c.get("hidden")) or c.get("visible") == 0,
                )
            )
        return courses

    def search_courses(
        self, query: str, *, page: int = 0, per_page: int = 20
    ) -> list[CourseSearchResult]:
        query = query.strip() if isinstance(query, str) else ""
        if not 2 <= len(query) <= 200:
            raise ProtocolError("invalid_argument", "Search text must be 2-200 characters long.")
        if not (0 <= page <= 1000 and 1 <= per_page <= 50):
            raise ProtocolError("invalid_argument", "Invalid page or page size.")
        data = _obj(
            self._call(
                "core_course_search_courses",
                {
                    "criterianame": "search",
                    "criteriavalue": query,
                    "page": page,
                    "perpage": per_page,
                },
            ),
            "course search",
        )
        results = []
        for raw in _arr(data.get("courses"), "course search"):
            c = _obj(raw, "course")
            cid = _id(c.get("id"), "course")
            methods = [_str(m) for m in _arr(c.get("enrollmentmethods"), "enrolment methods")]
            results.append(
                CourseSearchResult(
                    id=cid,
                    short_name=plain(c.get("shortname")),
                    full_name=plain(c.get("fullname") or c.get("displayname")),
                    category=plain(c.get("categoryname")),
                    url=self._course_url(cid),
                    summary=html_to_text(c.get("summary"), limit=2000),
                    self_enrolment="self" in methods,
                )
            )
        return results

    def _file(self, raw: Mapping[str, Any]) -> CourseFile | None:
        url = _str(raw.get("fileurl") or raw.get("url"))
        name = plain(raw.get("filename"), limit=255)
        if not url or not name or raw.get("isexternalfile"):
            return None
        return CourseFile(
            name=name,
            folder=_str(raw.get("filepath")) or "/",
            size=raw["filesize"] if type(raw.get("filesize")) is int else 0,
            mime_type=_str(raw.get("mimetype")),
            modified=from_timestamp(raw.get("timemodified")),
            url=url,
        )

    def course_contents(
        self, course_id: int, *, explicit_visibility: bool = False
    ) -> list[Section]:
        _positive_id(course_id, "course_id")
        data = self._call("core_course_get_contents", {"courseid": course_id})
        sections: list[Section] = []
        for raw in _arr(data, "course contents"):
            s = _obj(raw, "section")
            modules = []
            for raw_module in _arr(s.get("modules"), "section modules"):
                m = _obj(raw_module, "module")
                files: list[CourseFile] = []
                links: list[str] = []
                for content in _arr(m.get("contents"), "module contents"):
                    item = _obj(content, "module content")
                    if item.get("type") == "file":
                        f = self._file(item)
                        if f is not None:
                            files.append(f)
                    elif item.get("type") == "url" and _str(item.get("fileurl")):
                        links.append(_str(item.get("fileurl")))
                dates = []
                for d in _arr(m.get("dates"), "activity dates"):
                    d = _obj(d, "activity date")
                    when = from_timestamp(d.get("timestamp"))
                    if when is not None:
                        dates.append(ActivityDate(plain(d.get("label")), when))
                modules.append(
                    Module(
                        id=_id(m.get("id"), "module"),
                        kind=plain(m.get("modname")),
                        name=plain(m.get("name")),
                        url=_str(m.get("url")),
                        visible=(
                            m.get("uservisible") is True
                            if explicit_visibility
                            else m.get("uservisible", True) is not False
                        ),
                        description=html_to_text(m.get("description"), limit=20000),
                        dates=tuple(dates),
                        files=tuple(files),
                        links=tuple(links),
                    )
                )
            sections.append(
                Section(
                    id=_id(s.get("id"), "section"),
                    number=_opt_int(s.get("section")) or len(sections),
                    name=plain(s.get("name")),
                    summary=html_to_text(s.get("summary"), limit=20000),
                    visible=(
                        s.get("uservisible") is True
                        if explicit_visibility
                        else s.get("uservisible", True) is not False
                    ),
                    modules=tuple(modules),
                )
            )
        return sections

    def course_update_hints(self, course_id: int, since: int) -> CourseUpdateHints:
        """Return advisory server-reported module changes, not a complete change feed."""
        _positive_id(course_id, "course_id")
        if type(since) is not int or not 0 <= since <= int(time.time()):
            raise ProtocolError(
                "invalid_argument", "since must be a nonnegative Unix timestamp not in the future."
            )
        raw = _obj(
            self._call(
                "core_course_get_updates_since",
                {
                    "courseid": course_id,
                    "since": since,
                    "filter": ["configuration", "fileareas"],
                },
            ),
            "course update hints",
        )
        instances = raw.get("instances")
        warnings = raw.get("warnings")
        if not isinstance(instances, list) or not isinstance(warnings, list):
            raise ProtocolError("unexpected_response", "Missing or invalid course update hints.")
        ids: set[int] = set()
        for value in instances:
            item = _obj(value, "updated module")
            updates = item.get("updates")
            if item.get("contextlevel") != "module" or not isinstance(updates, list) or not updates:
                raise ProtocolError("unexpected_response", "Invalid course update instance.")
            module_id = _id(item.get("id"), "updated module")
            if module_id in ids:
                raise ProtocolError("unexpected_response", "Duplicate course update module.")
            for update in updates:
                area = _obj(update, "updated area").get("name")
                if not isinstance(area, str) or not area or len(area) > 256:
                    raise ProtocolError("unexpected_response", "Invalid course update area.")
            # Deliberately omit raw area names, item IDs, timestamps, warning
            # messages and plugin-specific payloads.
            ids.add(module_id)
        return CourseUpdateHints(course_id, since, tuple(sorted(ids)), len(warnings))

    # ------------------------------------------------------------- assignments

    def assignments(self, course_ids: Iterable[int] | None = None) -> list[Assignment]:
        params: dict[str, Any] = {}
        if course_ids is not None:
            params["courseids"] = [_positive_id(c, "course_id") for c in course_ids]
        data = _obj(self._call("mod_assign_get_assignments", params), "assignments")
        result = []
        for raw_course in _arr(data.get("courses"), "assignment courses"):
            course = _obj(raw_course, "assignment course")
            course_id = _id(course.get("id"), "assignment course")
            for raw in _arr(course.get("assignments"), "assignments"):
                a = _obj(raw, "assignment")
                cmid = _id(a.get("cmid"), "assignment")
                attachments = [
                    f
                    for f in (
                        self._file(_obj(x, "attachment"))
                        for x in _arr(a.get("introattachments"), "attachments")
                    )
                    if f is not None
                ]
                result.append(
                    Assignment(
                        id=_id(a.get("id"), "assignment"),
                        module_id=cmid,
                        course_id=course_id,
                        name=plain(a.get("name")),
                        description=html_to_text(a.get("intro"), limit=50000),
                        url=self.base.endpoint(f"/mod/assign/view.php?id={cmid}"),
                        opens=from_timestamp(a.get("allowsubmissionsfromdate")),
                        due=from_timestamp(a.get("duedate")),
                        cutoff=from_timestamp(a.get("cutoffdate")),
                        attachments=tuple(attachments),
                    )
                )
        return result

    def submission_status(self, assignment_id: int) -> SubmissionStatus:
        _positive_id(assignment_id, "assignment_id")
        data = _obj(
            self._call("mod_assign_get_submission_status", {"assignid": assignment_id}),
            "submission status",
        )
        attempt = _sub(data.get("lastattempt"))
        submission = _sub(attempt.get("submission") or attempt.get("teamsubmission"))
        feedback = _sub(data.get("feedback"))
        comments = []
        for plugin in _arr(feedback.get("plugins"), "feedback plugins"):
            for field in _arr(_obj(plugin, "feedback plugin").get("editorfields"), "feedback"):
                text = html_to_text(_obj(field, "feedback field").get("text"), limit=20000)
                if text:
                    comments.append(text)
        grade = html_to_text(feedback.get("gradefordisplay"), limit=200) if feedback else ""
        return SubmissionStatus(
            assignment_id=assignment_id,
            status=plain(submission.get("status")) or "new",
            grading_status=plain(attempt.get("gradingstatus")) or "unknown",
            last_modified=from_timestamp(submission.get("timemodified")),
            due_extension=from_timestamp(attempt.get("extensionduedate")),
            grade=grade or None,
            feedback="\n\n".join(comments) or None,
            graded_at=from_timestamp(feedback.get("gradeddate")) if feedback else None,
        )

    def quizzes(self, course_ids: Iterable[int] | None = None) -> list[Quiz]:
        params: dict[str, Any] = {}
        if course_ids is not None:
            params["courseids"] = [_positive_id(c, "course_id") for c in course_ids]
        data = _obj(self._call("mod_quiz_get_quizzes_by_courses", params), "quizzes")
        result = []
        for raw in _arr(data.get("quizzes"), "quizzes"):
            q = _obj(raw, "quiz")
            limit = _opt_int(q.get("timelimit"))
            attempts = _opt_int(q.get("attempts"))
            result.append(
                Quiz(
                    id=_id(q.get("id"), "quiz"),
                    module_id=_id(q.get("coursemodule"), "quiz"),
                    course_id=_id(q.get("course"), "quiz"),
                    name=plain(q.get("name")),
                    opens=from_timestamp(q.get("timeopen")),
                    closes=from_timestamp(q.get("timeclose")),
                    time_limit_minutes=limit // 60 if limit else None,
                    attempts_allowed=attempts if attempts else None,
                )
            )
        return result

    # ---------------------------------------------------------------- deadlines

    def deadlines(
        self, *, days: int = 14, overdue_days: int = 7, course_id: int | None = None
    ) -> list[Deadline]:
        """Upcoming (and recently overdue) items, as on the Moodle dashboard timeline."""
        if not (1 <= days <= MAX_DEADLINE_DAYS and 0 <= overdue_days <= 90):
            raise ProtocolError("invalid_argument", "days must be 1-366 and overdue_days 0-90.")
        if course_id is not None:
            _positive_id(course_id, "course_id")
        now = self._clock()
        start = int((now - timedelta(days=overdue_days)).timestamp())
        end = int((now + timedelta(days=days)).timestamp())
        if self.supports("core_calendar_get_action_events_by_timesort"):
            items = self._timeline(start, end, now)
        else:
            items = self._deadlines_from_activities(start, end, now)
        if course_id is not None:
            items = [d for d in items if d.course_id == course_id]
        return sorted(items, key=lambda d: (d.due, d.name))

    def _timeline(self, start: int, end: int, now: datetime) -> list[Deadline]:
        items: dict[int, Deadline] = {}
        after: int | None = None
        for _ in range(_TIMELINE_PAGES):
            params: dict[str, Any] = {
                "timesortfrom": start,
                "timesortto": end,
                "limitnum": _TIMELINE_PAGE,
            }
            if after is not None:
                params["aftereventid"] = after
            data = _obj(
                self._call("core_calendar_get_action_events_by_timesort", params), "timeline"
            )
            events = _arr(data.get("events"), "timeline events")
            for raw in events:
                e = _obj(raw, "timeline event")
                eid = _id(e.get("id"), "timeline event")
                due = from_timestamp(e.get("timesort")) or from_timestamp(e.get("timestart"))
                if due is None:
                    continue
                course = _sub(e.get("course"))
                action = _sub(e.get("action"))
                items[eid] = Deadline(
                    event_id=eid,
                    name=plain(e.get("activityname") or e.get("name")),
                    course_id=_opt_int(course.get("id")),
                    course_name=plain(course.get("fullname")),
                    activity=plain(e.get("modulename")),
                    due=due,
                    overdue=bool(e.get("overdue")) or due < now,
                    actionable=bool(action.get("actionable", True)),
                    action=plain(action.get("name")),
                    url=_str(e.get("url")),
                )
            last = _opt_int(data.get("lastid"))
            if len(events) < _TIMELINE_PAGE or last is None or last == after:
                break
            after = last
        return list(items.values())

    def _deadlines_from_activities(self, start: int, end: int, now: datetime) -> list[Deadline]:
        """Fallback for sites that do not offer the timeline function."""
        courses = {c.id: c.full_name for c in self.courses()}
        items: list[Deadline] = []
        lo = datetime.fromtimestamp(start, UTC)
        hi = datetime.fromtimestamp(end, UTC)
        if self.supports("mod_assign_get_assignments"):
            for a in self.assignments(courses):
                if a.due is not None and lo <= a.due <= hi:
                    items.append(
                        Deadline(
                            event_id=0,
                            name=a.name,
                            course_id=a.course_id,
                            course_name=courses.get(a.course_id, ""),
                            activity="assign",
                            due=a.due,
                            overdue=a.due < now,
                            actionable=True,
                            action="",
                            url=a.url,
                        )
                    )
        if self.supports("mod_quiz_get_quizzes_by_courses"):
            for q in self.quizzes(courses):
                if q.closes is not None and lo <= q.closes <= hi:
                    items.append(
                        Deadline(
                            event_id=0,
                            name=q.name,
                            course_id=q.course_id,
                            course_name=courses.get(q.course_id, ""),
                            activity="quiz",
                            due=q.closes,
                            overdue=q.closes < now,
                            actionable=True,
                            action="",
                            url=self.base.endpoint(f"/mod/quiz/view.php?id={q.module_id}"),
                        )
                    )
        return items

    # ------------------------------------------------------------------- grades

    def grades(self, course_id: int) -> CourseGrades:
        _positive_id(course_id, "course_id")
        data = _obj(
            self._call(
                "gradereport_user_get_grade_items",
                {"courseid": course_id, "userid": self.info().user_id},
            ),
            "grades",
        )
        items = []
        for raw_user in _arr(data.get("usergrades"), "grades"):
            user = _obj(raw_user, "user grades")
            if user.get("userid") != self.info().user_id:
                continue
            for raw in _arr(user.get("gradeitems"), "grade items"):
                g = _obj(raw, "grade item")
                if g.get("gradeishidden"):
                    continue
                kind = plain(g.get("itemtype"))
                name = plain(g.get("itemname")) or ("Course total" if kind == "course" else "")
                items.append(
                    GradeItem(
                        name=name,
                        kind=kind,
                        activity=plain(g.get("itemmodule")),
                        grade=plain(g.get("gradeformatted")),
                        range=plain(g.get("rangeformatted")),
                        percentage=plain(g.get("percentageformatted")),
                        feedback=html_to_text(g.get("feedback"), limit=20000),
                        graded_at=from_timestamp(g.get("gradedategraded")),
                    )
                )
        return CourseGrades(course_id=course_id, items=tuple(items))

    def grade_overview(self) -> list[dict[str, Any]]:
        data = _obj(
            self._call("gradereport_overview_get_course_grades", {"userid": self.info().user_id}),
            "grade overview",
        )
        result = []
        for raw in _arr(data.get("grades"), "grade overview"):
            g = _obj(raw, "course grade")
            result.append(
                {"course_id": _id(g.get("courseid"), "grade"), "grade": plain(g.get("grade"))}
            )
        return result

    # ------------------------------------------------------------------- forums

    def forums(self, course_id: int) -> list[Forum]:
        _positive_id(course_id, "course_id")
        data = self._call("mod_forum_get_forums_by_courses", {"courseids": [course_id]})
        result = []
        for raw in _arr(data, "forums"):
            f = _obj(raw, "forum")
            if f.get("course") != course_id:
                continue
            result.append(
                Forum(
                    id=_id(f.get("id"), "forum"),
                    module_id=_id(f.get("cmid"), "forum"),
                    course_id=course_id,
                    name=plain(f.get("name")),
                    kind=plain(f.get("type")),
                    description=html_to_text(f.get("intro"), limit=20000),
                    discussions=_opt_int(f.get("numdiscussions")),
                )
            )
        return result

    def discussions(
        self, forum_id: int, *, page: int = 0, per_page: int = 20, newest_first: bool = False
    ) -> list[Discussion]:
        _positive_id(forum_id, "forum_id")
        if not (0 <= page <= 1000 and 1 <= per_page <= 50):
            raise ProtocolError("invalid_argument", "Invalid page or page size.")
        data = _obj(
            self._call(
                "mod_forum_get_forum_discussions",
                {
                    "forumid": forum_id,
                    "page": page,
                    "perpage": per_page,
                    # Moodle lists pinned discussions first in every sort order.
                    "sortorder": _SORT_CREATED_DESC if newest_first else _SORT_LAST_POST_DESC,
                },
            ),
            "discussions",
        )
        result = []
        for raw in _arr(data.get("discussions"), "discussions"):
            d = _obj(raw, "discussion")
            result.append(
                Discussion(
                    id=_id(d.get("discussion"), "discussion"),
                    forum_id=forum_id,
                    subject=plain(d.get("subject") or d.get("name")),
                    author=plain(d.get("userfullname")),
                    created=from_timestamp(d.get("created")),
                    modified=from_timestamp(d.get("timemodified") or d.get("modified")),
                    replies=_opt_int(d.get("numreplies")) or 0,
                    unread=_opt_int(d.get("numunread")) or 0,
                    pinned=bool(d.get("pinned")),
                    message=html_to_text(d.get("message"), limit=50000),
                )
            )
        return result

    def announcements(self, course_id: int, *, limit: int = 10) -> list[Discussion]:
        if not 1 <= limit <= 50:
            raise ProtocolError("invalid_argument", "limit must be 1-50.")
        result: list[Discussion] = []
        for forum in self.forums(course_id):
            if forum.kind == "news":
                # Fetch a full page so that old pinned posts cannot hide newer ones.
                result.extend(self.discussions(forum.id, per_page=50, newest_first=True))
        return sorted(
            result, key=lambda d: d.created or datetime.min.replace(tzinfo=UTC), reverse=True
        )[:limit]

    def discussion_posts(self, discussion_id: int) -> list[Post]:
        _positive_id(discussion_id, "discussion_id")
        data = _obj(
            self._call(
                "mod_forum_get_discussion_posts",
                {"discussionid": discussion_id, "sortby": "created", "sortdirection": "ASC"},
            ),
            "discussion posts",
        )
        result = []
        for raw in _arr(data.get("posts"), "posts"):
            p = _obj(raw, "post")
            if p.get("isdeleted"):
                continue
            author = _sub(p.get("author"))
            attachments = [
                CourseFile(
                    name=plain(a.get("filename"), limit=255),
                    folder=_str(a.get("filepath")) or "/",
                    size=a["filesize"] if type(a.get("filesize")) is int else 0,
                    mime_type=_str(a.get("mimetype")),
                    modified=from_timestamp(a.get("timemodified")),
                    url=_str(a.get("url") or a.get("fileurl")),
                )
                for a in (_obj(x, "attachment") for x in _arr(p.get("attachments"), "attachments"))
            ]
            parent = _opt_int(p.get("parentid"))
            result.append(
                Post(
                    id=_id(p.get("id"), "post"),
                    parent_id=parent if parent else None,
                    subject=plain(p.get("subject")),
                    author=plain(author.get("fullname")),
                    created=from_timestamp(p.get("timecreated")),
                    message=html_to_text(p.get("message"), limit=50000),
                    attachments=tuple(attachments),
                )
            )
        return result

    # -------------------------------------------------------------------- pages

    def pages(self, course_id: int) -> list[Page]:
        _positive_id(course_id, "course_id")
        data = _obj(
            self._call("mod_page_get_pages_by_courses", {"courseids": [course_id]}), "pages"
        )
        result = []
        for raw in _arr(data.get("pages"), "pages"):
            p = _obj(raw, "page")
            if p.get("course") != course_id:
                continue
            result.append(
                Page(
                    id=_id(p.get("id"), "page"),
                    module_id=_id(p.get("coursemodule"), "page"),
                    course_id=course_id,
                    name=plain(p.get("name")),
                    text=html_to_text(p.get("content"), limit=200_000),
                    modified=from_timestamp(p.get("timemodified")),
                )
            )
        return result

    # ------------------------------------------------------------ books

    def _book_exports(
        self, course_id: int, module_id: int | None = None
    ) -> list[tuple[Book, list[tuple[BookChapter, str]]]]:
        _positive_id(course_id, "course_id")
        if module_id is not None:
            _positive_id(module_id, "module_id")
        raw = self._call("core_course_get_contents", {"courseid": course_id})
        result = []
        for section in _arr(raw, "course contents"):
            s = _obj(section, "section")
            if s.get("uservisible", True) is not True:
                continue
            for module in _arr(s.get("modules"), "section modules"):
                m = _obj(module, "module")
                if m.get("modname") != "book" or m.get("uservisible", True) is not True:
                    continue
                mid = _id(m.get("id"), "book module")
                if module_id is not None and mid != module_id:
                    continue
                index = chapter_index(_arr(m.get("contents"), "book contents"), self.base)
                book = Book(mid, course_id, plain(m.get("name")), tuple(c for c, _ in index))
                result.append((book, index))
        return result

    def books(self, course_id: int, module_id: int | None = None) -> list[Book]:
        """List visible books and chapter headings without downloading chapter bodies."""
        result = [book for book, _ in self._book_exports(course_id, module_id)]
        if module_id is not None and not result:
            raise MoodleBridgeError(
                "not_found", "No visible book with that module ID in this course."
            )
        return result

    def book_chapter(self, course_id: int, module_id: int, chapter_id: int) -> BookChapterText:
        """Read one explicitly selected visible chapter, with bounded HTML extraction."""
        _positive_id(chapter_id, "chapter_id")
        matches = self._book_exports(course_id, module_id)
        if len(matches) != 1:
            raise MoodleBridgeError("not_found", "No unique visible book with that module ID.")
        book, index = matches[0]
        for chapter, url in index:
            if chapter.id == chapter_id:
                data = self.read_file(url, max_bytes=2_000_000)
                return BookChapterText(
                    book.module_id,
                    course_id,
                    chapter,
                    html_to_text(data.decode("utf-8", errors="replace"), limit=100_000),
                )
        raise MoodleBridgeError("not_found", "No visible chapter with that ID in this book.")

    # ------------------------------------------------------------ glossaries

    def glossaries(self, course_id: int) -> list[Glossary]:
        _positive_id(course_id, "course_id")
        data = _obj(
            self._call("mod_glossary_get_glossaries_by_courses", {"courseids": [course_id]}),
            "glossaries",
        )
        result = []
        for raw in _arr(data.get("glossaries"), "glossaries"):
            g = _obj(raw, "glossary")
            if g.get("course") != course_id:
                continue
            flags = [g.get(k) for k in ("showall", "showalphabet", "showspecial")]
            if any(type(f) not in (int, bool) or f not in (0, 1) for f in flags):
                raise ProtocolError("unexpected_response", "Invalid glossary browsing flags.")
            result.append(
                Glossary(
                    id=_id(g.get("id"), "glossary"),
                    module_id=_id(g.get("coursemodule"), "glossary"),
                    course_id=course_id,
                    name=plain(g.get("name")),
                    description=html_to_text(g.get("intro"), limit=20000),
                    show_all=bool(flags[0]),
                    show_alphabet=bool(flags[1]),
                    show_special=bool(flags[2]),
                )
            )
        return result

    def glossary_entries(
        self, course_id: int, glossary_id: int, *, letter: str = "ALL", page: int = 0
    ) -> GlossaryEntries:
        """Read one bounded page of entries using Moodle's permission-checked API."""
        _positive_id(course_id, "course_id")
        _positive_id(glossary_id, "glossary_id")
        if not isinstance(letter, str):
            raise ProtocolError("invalid_argument", "letter must be ALL, SPECIAL or A-Z.")
        letter = letter.upper()
        if letter not in ("ALL", "SPECIAL") and not (len(letter) == 1 and "A" <= letter <= "Z"):
            raise ProtocolError("invalid_argument", "letter must be ALL, SPECIAL or A-Z.")
        if type(page) is not int or not 0 <= page <= _MAX_GLOSSARY_PAGE:
            raise ProtocolError("invalid_argument", "page must be 0-500.")
        matches = [g for g in self.glossaries(course_id) if g.id == glossary_id]
        if len(matches) != 1:
            raise MoodleBridgeError("not_found", "No unique glossary with that ID in this course.")
        glossary = matches[0]
        if not (
            glossary.show_all
            if letter == "ALL"
            else glossary.show_special
            if letter == "SPECIAL"
            else glossary.show_alphabet
        ):
            raise NotSupported("browse_mode_disabled", "This glossary disables that browsing mode.")
        data = _obj(
            self._call(
                "mod_glossary_get_entries_by_letter",
                {
                    "id": glossary_id,
                    "letter": letter,
                    "from": page * _GLOSSARY_PAGE_SIZE,
                    "limit": _GLOSSARY_PAGE_SIZE,
                    "options": {"includenotapproved": False},
                },
            ),
            "glossary entries",
        )
        raw_entries = data.get("entries")
        if not isinstance(raw_entries, list):
            raise ProtocolError("unexpected_response", "Missing or invalid glossary entries.")
        count = data.get("count")
        if (
            type(count) is not int
            or count < len(raw_entries)
            or len(raw_entries) > _GLOSSARY_PAGE_SIZE
        ):
            raise ProtocolError("unexpected_response", "Invalid glossary entry count.")
        result = []
        seen: set[int] = set()
        for raw in raw_entries:
            e = _obj(raw, "glossary entry")
            entry_id = _id(e.get("id"), "glossary entry")
            approved = e.get("approved")
            if (
                entry_id in seen
                or glossary_id not in (e.get("glossaryid"), e.get("sourceglossaryid"))
                or type(approved) not in (bool, int)
                or approved not in (0, 1)
                or (not approved and e.get("userid") != self.info().user_id)
            ):
                raise ProtocolError(
                    "unexpected_response", "Invalid glossary entry scope or approval."
                )
            seen.add(entry_id)
            result.append(
                GlossaryEntry(
                    id=entry_id,
                    concept=plain(e.get("concept")),
                    definition=html_to_text(e.get("definition"), limit=20000),
                    approved=bool(approved),
                    modified=from_timestamp(e.get("timemodified")),
                )
            )
        more = page * _GLOSSARY_PAGE_SIZE + len(result) < count
        next_page = (
            page + 1
            if more and page < _MAX_GLOSSARY_PAGE and len(result) == _GLOSSARY_PAGE_SIZE
            else None
        )
        return GlossaryEntries(
            glossary_id,
            course_id,
            letter,
            page,
            count,
            next_page,
            more and next_page is None,
            tuple(result),
        )

    # ------------------------------------------------------------ lessons

    def lessons(self, course_id: int) -> list[Lesson]:
        """Project only student-facing lesson metadata; never expose raw records."""
        _positive_id(course_id, "course_id")
        data = _obj(
            self._call("mod_lesson_get_lessons_by_courses", {"courseids": [course_id]}), "lessons"
        )
        raw_lessons = data.get("lessons")
        if not isinstance(raw_lessons, list):
            raise ProtocolError("unexpected_response", "Missing or invalid lessons.")
        result = []
        seen: set[int] = set()
        for raw in raw_lessons:
            item = _obj(raw, "lesson")
            if item.get("course") != course_id:
                continue
            lesson_id = _id(item.get("id"), "lesson")
            if lesson_id in seen:
                raise ProtocolError("unexpected_response", "Duplicate lesson identifier.")
            seen.add(lesson_id)
            practice = item.get("practice")
            limit = item.get("timelimit")
            if practice is not None and (
                type(practice) not in (int, bool) or practice not in (0, 1)
            ):
                raise ProtocolError("unexpected_response", "Invalid lesson practice flag.")
            if limit is not None and (type(limit) is not int or limit < 0):
                raise ProtocolError("unexpected_response", "Invalid lesson time limit.")
            result.append(
                Lesson(
                    id=lesson_id,
                    module_id=_id(item.get("coursemodule"), "lesson"),
                    course_id=course_id,
                    name=plain(item.get("name")),
                    description=html_to_text(item["intro"], limit=20000)
                    if "intro" in item
                    else None,
                    time_limit_seconds=limit,
                    practice=bool(practice) if practice is not None else None,
                )
            )
        return result

    def lesson_access(self, course_id: int, lesson_id: int) -> LessonAccess:
        """Read the current account's access information without opening an attempt."""
        _positive_id(course_id, "course_id")
        _positive_id(lesson_id, "lesson_id")
        matches = [item for item in self.lessons(course_id) if item.id == lesson_id]
        if len(matches) != 1:
            raise MoodleBridgeError("not_found", "No unique lesson with that ID in this course.")
        data = _obj(
            self._call("mod_lesson_get_lesson_access_information", {"lessonid": lesson_id}),
            "lesson access",
        )
        attempts = data.get("attemptscount")
        review = data.get("reviewmode")
        left = data.get("leftduringtimedsession")
        restrictions = data.get("preventaccessreasons")
        if (
            type(attempts) is not int
            or attempts < 0
            or type(review) not in (bool, int)
            or review not in (0, 1)
            or type(left) not in (bool, int)
            or left not in (0, 1)
            or not isinstance(restrictions, list)
            or len(restrictions) > 100
        ):
            raise ProtocolError("unexpected_response", "Invalid lesson access information.")
        reasons = []
        for raw in restrictions:
            item = _obj(raw, "lesson restriction")
            reason = item.get("reason")
            if (
                not isinstance(reason, str)
                or not reason
                or len(reason) > 128
                or not all(c.isascii() and (c.isalnum() or c in "_-") for c in reason)
            ):
                raise ProtocolError("unexpected_response", "Invalid lesson restriction reason.")
            reasons.append(LessonRestriction(reason, html_to_text(item.get("message"), limit=2000)))
        return LessonAccess(matches[0], attempts, bool(review), bool(left), tuple(reasons))

    # ------------------------------------------------------------ notifications

    def notifications(self, *, limit: int = 20) -> Notifications:
        if not 1 <= limit <= 50:
            raise ProtocolError("invalid_argument", "limit must be 1-50.")
        data = _obj(
            self._call(
                "message_popup_get_popup_notifications",
                {"useridto": self.info().user_id, "newestfirst": 1, "limit": limit, "offset": 0},
            ),
            "notifications",
        )
        items = []
        for raw in _arr(data.get("notifications"), "notifications"):
            n = _obj(raw, "notification")
            items.append(
                Notification(
                    id=_id(n.get("id"), "notification"),
                    subject=plain(n.get("subject")),
                    text=html_to_text(
                        n.get("fullmessagehtml") or n.get("smallmessage") or n.get("fullmessage"),
                        limit=20000,
                    ),
                    created=from_timestamp(n.get("timecreated")),
                    read=bool(n.get("read")),
                    component=plain(n.get("component")),
                    url=_str(n.get("contexturl")),
                )
            )
        return Notifications(unread=_opt_int(data.get("unreadcount")) or 0, items=tuple(items))

    # -------------------------------------------------------------------- files

    def download(self, url: str, sink: IO[bytes], *, max_bytes: int = MAX_FILE_BYTES) -> int:
        """Download a file that belongs to this site into *sink*."""
        safe = file_download_url(self.base, url)
        self.info()  # verify identity before sending the token anywhere else
        return self._transport.download(safe, sink, max_bytes=max_bytes)

    def read_file(self, url: str, *, max_bytes: int = 25 * 1024 * 1024) -> bytes:
        buffer = io.BytesIO()
        self.download(url, buffer, max_bytes=max_bytes)
        return buffer.getvalue()
