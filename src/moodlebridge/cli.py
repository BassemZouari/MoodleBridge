"""Command line interface."""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__, auth
from . import config as config_module
from .app import open_client, resolve_course
from .calendar import render_calendar
from .client import FEATURES, MoodleClient
from .config import Config, Site, check_alias
from .credentials import KeyringStore, TokenStore, check_token, env_var
from .documents import extract_text
from .errors import ConfigError, MoodleBridgeError
from .index import IndexScope, index_activity, list_index, remove_index_source, search_index
from .knowledge import read_activity
from .models import Record
from .siteurl import BaseURL
from .sync import SyncItem, safe_name, sync_course

# ------------------------------------------------------------------------- output


class Output:
    def __init__(self, as_json: bool) -> None:
        self.json = as_json

    def emit(self, data: Any, human: Callable[[], None]) -> None:
        if self.json:
            print(json.dumps(_plain(data), indent=2, ensure_ascii=False))
        else:
            human()


def _plain(data: Any) -> Any:
    if isinstance(data, Record):
        return data.to_dict()
    if isinstance(data, (list, tuple)):
        return [_plain(x) for x in data]
    if isinstance(data, dict):
        return {k: _plain(v) for k, v in data.items()}
    return data


def when(value: datetime | None) -> str:
    if value is None:
        return "-"
    return value.astimezone().strftime("%a %d %b %Y %H:%M")


def table(rows: Iterable[Sequence[object]], headers: Sequence[str]) -> None:
    body = [[str(cell) for cell in row] for row in rows]
    if not body:
        print("(nothing to show)")
        return
    widths = [len(h) for h in headers]
    for row in body:
        widths = [max(w, min(len(cell), 60)) for w, cell in zip(widths, row, strict=True)]
    last = len(widths) - 1

    def fmt(cells: Sequence[str]) -> str:
        out = []
        for index, (cell, width) in enumerate(zip(cells, widths, strict=True)):
            # The last column is never cut, so URLs and long names stay usable.
            if index < last and len(cell) > 60:
                cell = cell[:59] + "…"
            out.append(cell.ljust(width))
        return "  ".join(out).rstrip()

    print(fmt(list(headers)))
    print(fmt(["-" * w for w in widths]))
    for row in body:
        print(fmt(row))


def size(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024 or unit == "GB":
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return str(value)  # pragma: no cover


def block(title: str, text: str) -> None:
    print(title)
    print("=" * min(len(title), 78))
    print(text or "(empty)")
    print()


# ----------------------------------------------------------------------- context


class Context:
    def __init__(self, args: argparse.Namespace, store: TokenStore | None = None) -> None:
        self.args = args
        self.out = Output(args.json)
        self.config_path: Path | None = Path(args.config) if args.config else None
        self.store = store or KeyringStore()
        self._client: MoodleClient | None = None

    def config(self) -> Config:
        return config_module.load(self.config_path)

    def client(self) -> MoodleClient:
        if self._client is None:
            self._client = open_client(self.args.site, config=self.config(), store=self.store)
        return self._client

    def course(self) -> int:
        return resolve_course(self.client(), self.args.course)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()


# ---------------------------------------------------------------------- commands


def cmd_site_add(ctx: Context) -> None:
    a = ctx.args
    alias = check_alias(a.name)
    url = BaseURL.from_user_input(a.url)
    ca_file = Path(a.ca_file).expanduser().resolve() if a.ca_file else None
    cfg = ctx.config()
    if alias in cfg.sites and cfg.sites[alias].url != url:
        raise ConfigError(
            "site_exists", f"'{alias}' already points to {cfg.sites[alias].url}. Remove it first."
        )
    note = ""
    if not a.no_check:
        public = auth.probe(url, ca_file=ca_file)
        auth.check_wwwroot(url, public)
        note = f"{public.site_name or url.host} (recommended login: {public.recommended_method})"
    previous = cfg.sites.get(alias)
    if previous is not None:
        # Re-adding the same site keeps the account binding and the CA file.
        site = replace(previous, ca_file=ca_file or previous.ca_file)
    else:
        site = Site(alias=alias, url=url, ca_file=ca_file)
    cfg = cfg.with_site(site)
    if a.default:
        cfg = replace(cfg, default_site=alias)
    path = config_module.save(cfg)
    result = {"site": alias, "url": url.value, "config": str(path), "checked": not a.no_check}
    ctx.out.emit(
        result,
        lambda: print(
            f"Added '{alias}' -> {url}"
            + (f"\n  {note}" if note else "")
            + f"\nNext: moodlebridge login --site {alias}"
        ),
    )


def cmd_site_list(ctx: Context) -> None:
    cfg = ctx.config()
    rows = []
    for alias, site in sorted(cfg.sites.items()):
        try:
            has_token = bool(os.environ.get(env_var(alias))) or ctx.store.get(site) is not None
            state = "yes" if has_token else "no"
        except MoodleBridgeError:
            state = "unknown"
        rows.append(
            {
                "site": alias,
                "url": site.url.value,
                "default": alias == cfg.default_site,
                "logged_in": state,
                "user_id": site.user_id,
            }
        )

    def human() -> None:
        table(
            [
                (("* " if r["default"] else "  ") + str(r["site"]), r["url"], r["logged_in"])
                for r in rows
            ],
            ["  SITE", "URL", "LOGGED IN"],
        )
        if not rows:
            print("Add a site with: moodlebridge site add <name> <url>")

    ctx.out.emit(rows, human)


def cmd_site_remove(ctx: Context) -> None:
    cfg = ctx.config()
    site = cfg.site(ctx.args.name)
    try:
        removed_token = ctx.store.delete(site)
    except MoodleBridgeError:
        removed_token = False
    config_module.save(cfg.without_site(site.alias))
    ctx.out.emit(
        {"removed": site.alias, "token_deleted": removed_token},
        lambda: print(
            f"Removed '{site.alias}'" + (" and its stored token." if removed_token else ".")
        ),
    )


def cmd_site_default(ctx: Context) -> None:
    cfg = ctx.config()
    site = cfg.site(ctx.args.name)
    config_module.save(replace(cfg, default_site=site.alias))
    ctx.out.emit({"default_site": site.alias}, lambda: print(f"Default site: {site.alias}"))


def cmd_login(ctx: Context) -> None:
    cfg = ctx.config()
    site = cfg.site(ctx.args.site)
    method = ctx.args.method
    if method is None:
        try:
            method = auth.probe(site.url, ca_file=site.ca_file).recommended_method
        except MoodleBridgeError:
            method = "browser"
    auth.require_terminal()
    if method == "browser":
        launch = auth.BrowserLaunch.create(site.url)
        print(f"1. Open this address and sign in to {site.url.host}:\n\n   {launch.url}\n")
        print(
            "2. After signing in, Moodle shows a page with a link to launch the app. Cancel\n"
            "   any 'open app' prompt, right-click the 'Click here to launch the app' link,\n"
            "   choose 'Copy link address' and paste it below (hidden while you type).\n"
            "   The link starts with moodlemobile://token=. Never share it or paste it into\n"
            "   a chat: it grants access to your account.\n"
        )
        if not ctx.args.no_browser:
            import webbrowser

            webbrowser.open(launch.url)
        token = launch.parse(auth.hidden_input("moodlemobile:// link: "))
    elif method == "password":
        username = ctx.args.username or input("Username: ").strip()
        password = auth.hidden_input("Password (hidden): ")
        token = auth.token_from_password(site, username, password)
    else:
        token = check_token(auth.hidden_input("Token (hidden): "))
    # Verify the token against the site before storing anything.
    with MoodleClient(replace(site, user_id=None), token) as client:
        info = client.info()
    ctx.store.set(site, token)
    config_module.save(cfg.with_site(replace(site, user_id=info.user_id)))
    ctx.out.emit(
        {"site": site.alias, "user_id": info.user_id, "username": info.username},
        lambda: print(
            f"Logged in to {info.site_name or site.url.host} as {info.full_name} ({info.username})."
        ),
    )


def cmd_logout(ctx: Context) -> None:
    cfg = ctx.config()
    site = cfg.site(ctx.args.site)
    deleted = ctx.store.delete(site)
    config_module.save(cfg.with_site(replace(site, user_id=None)))
    print_msg = (
        "Token removed from the credential store." if deleted else "No stored token was found."
    )
    ctx.out.emit(
        {"site": site.alias, "token_deleted": deleted},
        lambda: print(
            print_msg + " To revoke it on the server, delete it under "
            "Preferences > Security keys in Moodle."
        ),
    )


def cmd_whoami(ctx: Context) -> None:
    info = ctx.client().info()
    data = {k: v for k, v in info.to_dict().items() if k != "functions"}
    ctx.out.emit(
        data,
        lambda: print(
            f"{info.full_name} ({info.username}, user id {info.user_id})\n"
            f"{info.site_name} - {info.url} - Moodle {info.moodle_release}"
        ),
    )


def cmd_doctor(ctx: Context) -> None:
    client = ctx.client()
    info = client.info()
    features = {
        name: all(f in info.functions for f in functions) for name, functions in FEATURES.items()
    }
    data = {
        "site": info.url,
        "moodle": info.moodle_release,
        "user": info.username,
        "features": features,
    }

    def human() -> None:
        print(f"Connected to {info.url} (Moodle {info.moodle_release}) as {info.username}.\n")
        for name, ok in features.items():
            print(f"  [{'ok' if ok else '--'}] {name}")
        if not all(features.values()):
            print(
                "\nFeatures marked -- are not offered to your token by this site; "
                "only a site administrator can enable them."
            )

    ctx.out.emit(data, human)


def cmd_courses(ctx: Context) -> None:
    courses = ctx.client().courses()
    if not ctx.args.all:
        courses = [c for c in courses if not c.hidden]
    ctx.out.emit(
        courses,
        lambda: table(
            [
                (
                    c.id,
                    c.short_name,
                    c.full_name,
                    "" if c.progress is None else f"{c.progress:.0f}%",
                )
                for c in courses
            ],
            ["ID", "SHORT NAME", "NAME", "PROGRESS"],
        ),
    )


def cmd_search(ctx: Context) -> None:
    results = ctx.client().search_courses(ctx.args.query, page=ctx.args.page)
    ctx.out.emit(
        results,
        lambda: table(
            [
                (r.id, r.short_name, r.full_name, r.category, "yes" if r.self_enrolment else "")
                for r in results
            ],
            ["ID", "SHORT NAME", "NAME", "CATEGORY", "SELF-ENROL"],
        ),
    )


def cmd_contents(ctx: Context) -> None:
    sections = ctx.client().course_contents(ctx.course())

    def human() -> None:
        for s in sections:
            if not s.modules:
                continue
            title = s.name or ("General" if s.number == 0 else f"Section {s.number}")
            print(f"\n## {title}" + ("" if s.visible else "  [not available]"))
            for m in s.modules:
                extra = (
                    f"  ({len(m.files)} file{'s' if len(m.files) != 1 else ''})" if m.files else ""
                )
                dates = "; ".join(f"{d.label} {when(d.date)}" for d in m.dates)
                print(
                    f"  - [{m.kind}] {m.name} (id {m.id}){extra}"
                    + (f"\n      {dates}" if dates else "")
                )

    ctx.out.emit(sections, human)


def cmd_updates(ctx: Context) -> None:
    result = ctx.client().course_update_hints(ctx.course(), ctx.args.since)

    def human() -> None:
        print("Advisory module update hints (not a complete change feed):")
        for module_id in result.module_ids:
            print(f"  Module {module_id}")
        if not result.module_ids:
            print("  No updates reported.")
        if result.warning_count:
            print(f"  Server warnings: {result.warning_count}")
        print("Always refresh course contents before synchronization.")

    ctx.out.emit(result, human)


def cmd_files(ctx: Context) -> None:
    sections = ctx.client().course_contents(ctx.course())
    rows = [
        {"section": s.name, "activity": m.name, **f.to_dict()}
        for s in sections
        for m in s.modules
        for f in m.files
    ]
    ctx.out.emit(
        rows,
        lambda: table(
            [(r["activity"], r["name"], size(r["size"]), r["url"]) for r in rows],
            ["ACTIVITY", "FILE", "SIZE", "URL"],
        ),
    )


def cmd_assignments(ctx: Context) -> None:
    client = ctx.client()
    ids = [ctx.course()] if ctx.args.course else None
    items = client.assignments(ids)
    items.sort(key=lambda a: (a.due is None, a.due.timestamp() if a.due else 0.0, a.name))
    ctx.out.emit(
        items,
        lambda: table(
            [(a.id, a.course_id, a.name, when(a.due)) for a in items],
            ["ID", "COURSE", "ASSIGNMENT", "DUE"],
        ),
    )


def cmd_submission(ctx: Context) -> None:
    s = ctx.client().submission_status(ctx.args.assignment)

    def human() -> None:
        print(f"Submission: {s.status}\nGrading:    {s.grading_status}")
        print(f"Modified:   {when(s.last_modified)}")
        if s.due_extension:
            print(f"Extension:  {when(s.due_extension)}")
        if s.grade:
            print(f"Grade:      {s.grade}")
        if s.feedback:
            print("\nFeedback:\n" + s.feedback)

    ctx.out.emit(s, human)


def cmd_deadlines(ctx: Context) -> None:
    client = ctx.client()
    course = ctx.course() if ctx.args.course else None
    items = client.deadlines(days=ctx.args.days, course_id=course)
    ctx.out.emit(
        items,
        lambda: table(
            [
                (when(d.due) + (" (overdue)" if d.overdue else ""), d.course_name, d.name, d.action)
                for d in items
            ],
            ["DUE", "COURSE", "ITEM", "ACTION"],
        ),
    )


def cmd_calendar(ctx: Context) -> None:
    client = ctx.client()
    course = ctx.course() if ctx.args.course else None
    items = client.deadlines(days=ctx.args.days, overdue_days=0, course_id=course)
    if not items:
        ctx.out.emit(
            {"path": None, "events": 0}, lambda: print("No upcoming deadlines; no file created.")
        )
        return
    data = render_calendar(
        items, site=client.base.value, user_id=client.info().user_id, stamp=datetime.now(UTC)
    )
    target = Path(ctx.args.destination).expanduser()
    # Stage beside the target, so publication never crosses filesystems.
    # Windows rename and POSIX hard-link creation both refuse existing targets.
    fd, partial = tempfile.mkstemp(
        prefix=".moodlebridge-calendar-", suffix=".part", dir=target.parent
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            if os.name == "nt":
                os.rename(partial, target)
            else:
                os.link(partial, target)
        except FileExistsError:
            raise MoodleBridgeError("file_exists", f"{target} already exists.") from None
    finally:
        Path(partial).unlink(missing_ok=True)
    ctx.out.emit(
        {"path": str(target), "events": len(items)},
        lambda: print(f"Saved {target} ({len(items)} event{'s' if len(items) != 1 else ''})"),
    )


def cmd_grades(ctx: Context) -> None:
    client = ctx.client()
    if not ctx.args.course:
        overview = client.grade_overview()
        names = {c.id: c.full_name for c in client.courses()}
        rows = [{**g, "course": names.get(g["course_id"], "")} for g in overview]
        ctx.out.emit(
            rows,
            lambda: table(
                [(r["course_id"], r["course"], r["grade"]) for r in rows], ["ID", "COURSE", "GRADE"]
            ),
        )
        return
    grades = client.grades(ctx.course())
    ctx.out.emit(
        grades,
        lambda: table(
            [(g.name, g.grade, g.range, g.percentage) for g in grades.items],
            ["ITEM", "GRADE", "RANGE", "PERCENT"],
        ),
    )


def cmd_quizzes(ctx: Context) -> None:
    client = ctx.client()
    ids = [ctx.course()] if ctx.args.course else None
    items = client.quizzes(ids)
    ctx.out.emit(
        items,
        lambda: table(
            [(q.id, q.course_id, q.name, when(q.opens), when(q.closes)) for q in items],
            ["ID", "COURSE", "QUIZ", "OPENS", "CLOSES"],
        ),
    )


def cmd_announcements(ctx: Context) -> None:
    items = ctx.client().announcements(ctx.course(), limit=ctx.args.limit)

    def human() -> None:
        for d in items:
            block(f"{d.subject}  ({d.author}, {when(d.created)})", d.message)
        if not items:
            print("(no announcements)")

    ctx.out.emit(items, human)


def cmd_forums(ctx: Context) -> None:
    items = ctx.client().forums(ctx.course())
    ctx.out.emit(
        items,
        lambda: table(
            [
                (f.id, f.kind, f.name, f.discussions if f.discussions is not None else "")
                for f in items
            ],
            ["ID", "TYPE", "FORUM", "DISCUSSIONS"],
        ),
    )


def cmd_discussions(ctx: Context) -> None:
    items = ctx.client().discussions(ctx.args.forum, page=ctx.args.page)
    ctx.out.emit(
        items,
        lambda: table(
            [(d.id, d.subject, d.author, d.replies, when(d.modified)) for d in items],
            ["ID", "SUBJECT", "AUTHOR", "REPLIES", "LAST ACTIVITY"],
        ),
    )


def cmd_discussion(ctx: Context) -> None:
    posts = ctx.client().discussion_posts(ctx.args.discussion)

    def human() -> None:
        for p in posts:
            prefix = "Re: " if p.parent_id else ""
            block(f"{prefix}{p.subject}  ({p.author}, {when(p.created)})", p.message)

    ctx.out.emit(posts, human)


def cmd_pages(ctx: Context) -> None:
    pages = ctx.client().pages(ctx.course())
    if ctx.args.module:
        pages = [p for p in pages if p.module_id == ctx.args.module]
        if not pages:
            raise MoodleBridgeError("not_found", "No page with that module ID in this course.")

    def human() -> None:
        if ctx.args.module:
            block(pages[0].name, pages[0].text)
        else:
            table(
                [(p.module_id, p.name, when(p.modified)) for p in pages],
                ["MODULE ID", "PAGE", "MODIFIED"],
            )

    ctx.out.emit(pages, human)


def cmd_books(ctx: Context) -> None:
    course_id = ctx.course()
    module_id = ctx.args.module
    chapter_id = ctx.args.chapter
    client = ctx.client()
    if chapter_id is not None:
        if module_id is None:
            raise MoodleBridgeError("invalid_argument", "--chapter requires --module.")
        result = client.book_chapter(course_id, module_id, chapter_id)
        ctx.out.emit(result, lambda: block(result.chapter.title, result.text))
        return
    books = client.books(course_id, module_id)

    def human() -> None:
        table(
            [
                (b.module_id, b.name, c.id, "  " * c.level + c.title)
                for b in books
                for c in b.chapters
            ]
            + [
                (b.module_id, b.name, "-", "(no visible chapters)") for b in books if not b.chapters
            ],
            ["BOOK MODULE", "BOOK", "CHAPTER ID", "CHAPTER"],
        )

    ctx.out.emit(books, human)


def cmd_glossaries(ctx: Context) -> None:
    course_id = ctx.course()
    client = ctx.client()
    if ctx.args.glossary is None:
        if ctx.args.page != 0 or ctx.args.letter != "ALL":
            raise MoodleBridgeError("invalid_argument", "--page and --letter require --glossary.")
        items = client.glossaries(course_id)
        ctx.out.emit(
            items,
            lambda: table(
                [(g.id, g.module_id, g.name) for g in items], ["GLOSSARY ID", "MODULE ID", "NAME"]
            ),
        )
        return
    result = client.glossary_entries(
        course_id, ctx.args.glossary, letter=ctx.args.letter, page=ctx.args.page
    )

    def human() -> None:
        print(f"Page {result.page} (zero-based), {result.total} matching entries")
        for entry in result.entries:
            block(
                entry.concept + ("" if entry.approved else " (own, awaiting approval)"),
                entry.definition,
            )
        if result.next_page is not None:
            print(f"Next page: {result.next_page}")
        if result.truncated:
            print("Incomplete results: page limit or count changed; refine the letter filter.")

    ctx.out.emit(result, human)


def cmd_lessons(ctx: Context) -> None:
    course_id = ctx.course()
    client = ctx.client()
    if ctx.args.lesson is None:
        items = client.lessons(course_id)
        ctx.out.emit(
            items,
            lambda: table(
                [(item.id, item.module_id, item.name) for item in items],
                ["LESSON ID", "MODULE ID", "NAME"],
            ),
        )
        return
    result = client.lesson_access(course_id, ctx.args.lesson)

    def human() -> None:
        block(result.lesson.name, result.lesson.description or "")
        print(f"Recorded attempts: {result.attempts}")
        if result.restrictions:
            for restriction in result.restrictions:
                print(f"{restriction.reason}: {restriction.message}")
        else:
            print("No restrictions reported for the current account.")

    ctx.out.emit(result, human)


def cmd_notifications(ctx: Context) -> None:
    result = ctx.client().notifications(limit=ctx.args.limit)

    def human() -> None:
        print(f"{result.unread} unread\n")
        table(
            [(when(n.created), "" if n.read else "new", n.subject) for n in result.items],
            ["TIME", "", "SUBJECT"],
        )

    ctx.out.emit(result, human)


def cmd_knowledge(ctx: Context) -> None:
    result = read_activity(
        ctx.client(),
        ctx.course(),
        ctx.args.module,
        chapter_id=ctx.args.chapter,
        file=ctx.args.file,
    )

    def human() -> None:
        print(result.title)
        print(f"Source: {result.activity_url} ({result.kind}: {result.selector})")
        print(result.text)
        if result.text_capped:
            print("[output capped]")

    ctx.out.emit(result, human)


def cmd_index_add(ctx: Context) -> None:
    result = index_activity(
        ctx.client(),
        ctx.course(),
        Path(ctx.args.database),
        ctx.args.module,
        chapter_id=ctx.args.chapter,
        file=ctx.args.file,
    )
    ctx.out.emit(
        result,
        lambda: print(
            f"Indexed {result.title} (course {result.scope.course_id}; "
            f"{result.source_count} sources). Historical snapshot."
        ),
    )


def _index_scope(ctx: Context) -> IndexScope:
    site = ctx.config().site(ctx.args.site)
    if site.user_id is None:
        raise ConfigError("index_identity_required", "A configured account ID is required.")
    return IndexScope(site.url.value, site.user_id, ctx.args.course_id)


def cmd_index_search(ctx: Context) -> None:
    result = search_index(
        Path(ctx.args.database), _index_scope(ctx), ctx.args.query, limit=ctx.args.limit
    )

    def human() -> None:
        print("Local historical snapshots; current Moodle access is not verified.")
        for hit in result.hits:
            print(f"{hit.title} ({hit.retrieved_at})")
            print(f"Source: {hit.activity_url} [{hit.kind}: {hit.selector}]")
            print(hit.snippet)
        if not result.hits:
            print("(no matches)")

    ctx.out.emit(result, human)


def cmd_index_list(ctx: Context) -> None:
    result = list_index(
        Path(ctx.args.database), _index_scope(ctx), offset=ctx.args.offset, limit=ctx.args.limit
    )

    def human() -> None:
        print("Latest stored snapshots; current Moodle access is not verified.")
        for entry in result.entries:
            print(f"{entry.title} ({entry.kind}: {entry.selector})")
            print(f"  Source ID: {entry.source_id}")
            print(f"  Retrieved: {entry.retrieved_at}")
            print(f"  Snapshot token: {entry.snapshot_token}")
            print(f"  Source: {entry.activity_url}")
        print(f"Stored sources: {result.source_count}")
        if result.next_offset is not None:
            print(f"Next offset: {result.next_offset}")

    ctx.out.emit(result, human)


def cmd_index_remove(ctx: Context) -> None:
    if not ctx.args.confirm:
        raise ConfigError(
            "index_remove_confirmation", "Use --confirm to remove the selected snapshot."
        )
    result = remove_index_source(
        Path(ctx.args.database),
        _index_scope(ctx),
        ctx.args.source_id,
        snapshot_token=ctx.args.snapshot_token,
    )
    ctx.out.emit(
        result,
        lambda: print(
            f"Removed stored snapshot {result.source_id}. "
            f"{result.source_count} sources remain. Not secure erasure."
        ),
    )


def cmd_read(ctx: Context) -> None:
    client = ctx.client()
    data = client.read_file(ctx.args.url)
    name = ctx.args.url.split("?", 1)[0].rsplit("/", 1)[-1]
    text = extract_text(data, name)
    ctx.out.emit({"url": ctx.args.url, "text": text}, lambda: print(text))


def cmd_download(ctx: Context) -> None:
    client = ctx.client()
    from urllib.parse import unquote

    name = safe_name(unquote(ctx.args.url.split("?", 1)[0].rsplit("/", 1)[-1]), fallback="download")
    out_dir = Path(ctx.args.output).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / name
    if target.exists() and not ctx.args.force:
        raise MoodleBridgeError("file_exists", f"{target} exists; use --force to replace it.")
    # A fresh, exclusively created temporary file: never follows a planted symlink.
    fd, partial = tempfile.mkstemp(prefix=".moodlebridge-", suffix=".part", dir=out_dir)
    try:
        with os.fdopen(fd, "wb") as handle:
            written = client.download(ctx.args.url, handle)
        os.replace(partial, target)
    except BaseException:
        Path(partial).unlink(missing_ok=True)
        raise
    ctx.out.emit(
        {"path": str(target), "size": written}, lambda: print(f"Saved {target} ({size(written)})")
    )


def cmd_sync(ctx: Context) -> None:
    client = ctx.client()
    course = ctx.course()

    def progress(item: SyncItem) -> None:
        if not ctx.out.json and item.action not in ("unchanged",):
            print(f"  {item.action:<9} {item.path}" + (f"  ({item.detail})" if item.detail else ""))

    report = sync_course(
        client, course, Path(ctx.args.destination), dry_run=ctx.args.dry_run, progress=progress
    )

    def human() -> None:
        print(
            f"\n{report.count('new', 'updated', 'restored')} downloaded "
            f"({size(report.downloaded_bytes)}), "
            f"{report.count('unchanged')} unchanged, {report.count('kept')} kept, "
            f"{report.count('skipped', 'failed')} skipped or failed"
            + ("  [dry run: nothing written]" if report.dry_run else "")
        )

    ctx.out.emit(report, human)
    if report.count("failed"):
        raise MoodleBridgeError("sync_incomplete", "Some files could not be downloaded.")


def cmd_mcp(ctx: Context) -> None:
    from .mcp_server import serve

    serve(
        site=ctx.args.site,
        config_path=ctx.config_path,
        store=ctx.store,
        index_path=Path(ctx.args.index) if ctx.args.index is not None else None,
        index_course_id=ctx.args.index_course,
    )


def cmd_mcp_config(ctx: Context) -> None:
    exe = shutil.which("moodlebridge") or "moodlebridge"
    args = ["mcp"]
    if ctx.args.site:
        args = ["--site", ctx.args.site, *args]
    snippet = {"mcpServers": {"moodle": {"command": exe, "args": args}}}
    print(json.dumps(snippet, indent=2))


# ------------------------------------------------------------------------ parser


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-s", "--site", default=argparse.SUPPRESS, help="configured site name")
    common.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output"
    )
    common.add_argument("--config", default=argparse.SUPPRESS, help="configuration file path")

    parser = argparse.ArgumentParser(
        prog="moodlebridge",
        description="Read-only access to your Moodle courses, deadlines, grades and files.",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    def add(
        name: str, func: Callable[[Context], None], help: str, **kw: Any
    ) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help, description=help, parents=[common], **kw)
        p.set_defaults(func=func)
        return p

    site = sub.add_parser("site", help="manage configured Moodle sites", parents=[common])
    site_sub = site.add_subparsers(dest="site_command", metavar="ACTION", required=True)
    p = site_sub.add_parser("add", help="register a Moodle site", parents=[common])
    p.add_argument("name", help="short local name, e.g. 'uni'")
    p.add_argument("url", help="the site address, e.g. https://moodle.example.org")
    p.add_argument("--ca-file", help="PEM file with a private certificate authority for this site")
    p.add_argument("--default", action="store_true", help="make this the default site")
    p.add_argument("--no-check", action="store_true", help="do not contact the site now")
    p.set_defaults(func=cmd_site_add)
    p = site_sub.add_parser("list", help="list configured sites", parents=[common])
    p.set_defaults(func=cmd_site_list)
    p = site_sub.add_parser("remove", help="remove a site and its stored token", parents=[common])
    p.add_argument("name")
    p.set_defaults(func=cmd_site_remove)
    p = site_sub.add_parser("default", help="set the default site", parents=[common])
    p.add_argument("name")
    p.set_defaults(func=cmd_site_default)

    p = add("login", cmd_login, "sign in and store a token in the system credential store")
    p.add_argument(
        "--method",
        choices=["browser", "password", "token"],
        help="login method (default: what the site recommends)",
    )
    p.add_argument("--username", help="username for --method password")
    p.add_argument(
        "--no-browser",
        action="store_true",
        help="print the sign-in address instead of opening a browser",
    )
    add("logout", cmd_logout, "delete the stored token")
    add("whoami", cmd_whoami, "show the account and site behind the token")
    add("doctor", cmd_doctor, "check the connection and which features the site offers")

    p = add("courses", cmd_courses, "list enrolled courses")
    p.add_argument("--all", action="store_true", help="include hidden courses")
    p = add("search", cmd_search, "search the course catalogue")
    p.add_argument("query")
    p.add_argument("--page", type=int, default=0)

    def course_arg(p: argparse.ArgumentParser, optional: bool = False) -> None:
        help_text = "course ID or (part of) its name"
        if optional:
            p.add_argument("--course", "-c", help=help_text)
        else:
            p.add_argument("course", help=help_text)

    course_arg(add("contents", cmd_contents, "show a course's sections and activities"))
    p = add("updates", cmd_updates, "advisory module changes since a Unix timestamp")
    course_arg(p)
    p.add_argument("--since", type=int, required=True, help="Unix timestamp in seconds")
    course_arg(add("files", cmd_files, "list a course's downloadable files"))
    course_arg(add("assignments", cmd_assignments, "list assignments and due dates"), optional=True)
    p = add(
        "submission", cmd_submission, "show your submission status and feedback for an assignment"
    )
    p.add_argument("assignment", type=int, help="assignment ID (from 'assignments')")
    p = add("deadlines", cmd_deadlines, "upcoming and overdue items from your timeline")
    p.add_argument("--days", type=int, default=14, help="look ahead this many days (default 14)")
    course_arg(p, optional=True)
    p = add("calendar", cmd_calendar, "export upcoming deadlines to a new iCalendar file")
    p.add_argument("destination", help="new .ics file in an existing directory")
    p.add_argument("--days", type=int, default=14, help="look ahead this many days (default 14)")
    course_arg(p, optional=True)
    course_arg(
        add("grades", cmd_grades, "grade overview, or the grade report of one course"),
        optional=True,
    )
    course_arg(
        add("quizzes", cmd_quizzes, "list quizzes and their open/close dates"), optional=True
    )
    p = add("announcements", cmd_announcements, "recent course announcements")
    course_arg(p)
    p.add_argument("--limit", type=int, default=10)
    course_arg(add("forums", cmd_forums, "list a course's forums"))
    p = add("discussions", cmd_discussions, "list discussions in a forum")
    p.add_argument("forum", type=int, help="forum ID (from 'forums')")
    p.add_argument("--page", type=int, default=0)
    p = add("discussion", cmd_discussion, "read all posts of a discussion")
    p.add_argument("discussion", type=int, help="discussion ID (from 'discussions')")
    p = add("pages", cmd_pages, "list a course's pages, or read one with --module")
    course_arg(p)
    p.add_argument("--module", type=int, help="module ID of the page to read")
    p = add("books", cmd_books, "list book chapters or read one chapter")
    course_arg(p)
    p.add_argument("--module", type=int, help="book module ID")
    p.add_argument("--chapter", type=int, help="chapter ID; requires --module")
    p = add("glossaries", cmd_glossaries, "list course glossaries or browse their entries")
    course_arg(p)
    p.add_argument("--glossary", type=int, help="glossary ID from the listing")
    p.add_argument("--letter", default="ALL", help="ALL, SPECIAL or A-Z (if enabled)")
    p.add_argument("--page", type=int, default=0, help="zero-based entry page")
    p = add("lessons", cmd_lessons, "list lessons or inspect access status")
    course_arg(p)
    p.add_argument("--lesson", type=int, help="lesson ID from the listing")
    p = add("notifications", cmd_notifications, "recent notifications")
    p.add_argument("--limit", type=int, default=20)
    p = add("knowledge", cmd_knowledge, "read one course source with provenance")
    course_arg(p)
    p.add_argument("--module", type=int, required=True, help="course module ID")
    selection = p.add_mutually_exclusive_group()
    selection.add_argument("--chapter", type=int, help="book chapter ID")
    selection.add_argument("--file", help="exact file path from course contents, starting with /")
    p = add("index-add", cmd_index_add, "index one selected source in a local SQLite database")
    course_arg(p)
    p.add_argument("database", help="explicit local index file")
    p.add_argument("--module", type=int, required=True, help="course module ID")
    selection = p.add_mutually_exclusive_group()
    selection.add_argument("--chapter", type=int, help="book chapter ID")
    selection.add_argument("--file", help="exact file path from course contents, starting with /")
    p = add(
        "index-search", cmd_index_search, "search local historical snapshots (no Moodle request)"
    )
    p.add_argument("course_id", type=int, help="numeric course ID from index-add")
    p.add_argument("database", help="explicit local index file")
    p.add_argument("query", help="1-16 literal words, combined with AND")
    p.add_argument("--limit", type=int, default=10, help="result count, 1-20")
    p = add("index-list", cmd_index_list, "list local stored source metadata")
    p.add_argument("course_id", type=int, help="numeric course ID")
    p.add_argument("database", help="explicit local index file")
    p.add_argument("--offset", type=int, default=0, help="offset, 0-1000")
    p.add_argument("--limit", type=int, default=20, help="result count, 1-20")
    p = add("index-remove", cmd_index_remove, "remove one exact local snapshot")
    p.add_argument("course_id", type=int, help="numeric course ID")
    p.add_argument("database", help="explicit local index file")
    p.add_argument("source_id", help="exact source ID from index-list")
    p.add_argument("--snapshot-token", required=True, help="exact snapshot token from index-list")
    p.add_argument(
        "--confirm", action="store_true", help="confirm logical removal, not secure erasure"
    )
    p = add("read", cmd_read, "print the text of a course file (PDF, HTML or text)")
    p.add_argument("url", help="file URL as shown by 'files'")
    p = add("download", cmd_download, "download one course file")
    p.add_argument("url", help="file URL as shown by 'files'")
    p.add_argument("-o", "--output", default=".", help="target directory (default: current)")
    p.add_argument("--force", action="store_true", help="replace an existing file")
    p = add("sync", cmd_sync, "download a course's files into a folder without deleting anything")
    course_arg(p)
    p.add_argument("destination", help="folder for this course's files")
    p.add_argument("--dry-run", action="store_true", help="show what would happen")
    p = add("mcp", cmd_mcp, "run the MCP server on stdio (for AI assistants)")
    p.add_argument("--index", help="opt in to live retrieval from one local knowledge index")
    p.add_argument("--index-course", type=int, help="numeric course ID for the opted-in index")
    add("mcp-config", cmd_mcp_config, "print an MCP client configuration snippet")
    return parser


def _utf8_output() -> None:
    """Write UTF-8 when output is redirected (Windows would otherwise use a legacy code page)."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: Sequence[str] | None = None, *, store: TokenStore | None = None) -> int:
    _utf8_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    for name, default in (("site", None), ("json", False), ("config", None)):
        if not hasattr(args, name):
            setattr(args, name, default)
    ctx = Context(args, store)
    try:
        args.func(ctx)
        return 0
    except MoodleBridgeError as exc:
        if args.json:
            print(json.dumps(exc.to_dict()), file=sys.stderr)
        else:
            print(f"error: {exc.message}", file=sys.stderr)
        return exc.exit_code
    except OSError as exc:
        # Local file-system problems (permissions, full disk, file in use).
        where = f" ({exc.filename})" if exc.filename else ""
        message = f"{exc.strerror or exc}{where}"
        if args.json:
            print(json.dumps({"error": "local_io_error", "message": message}), file=sys.stderr)
        else:
            print(f"error: {message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    finally:
        ctx.close()
