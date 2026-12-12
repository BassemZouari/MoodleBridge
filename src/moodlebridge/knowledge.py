"""Explicit, bounded reading of a single visible course activity source."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import unquote

from .client import MoodleClient
from .documents import extract_text, kind_of
from .errors import MoodleBridgeError, NotSupported, ProtocolError
from .models import Record
from .siteurl import file_download_url

MAX_TEXT = 50_000
MAX_DOWNLOAD = 8 * 1024 * 1024


@dataclass(frozen=True)
class KnowledgeSource(Record):
    source_id: str
    site: str
    course_id: int
    module_id: int
    kind: str
    selector: str
    title: str
    activity_url: str
    modified: datetime | None
    retrieved_at: datetime
    text: str
    text_sha256: str
    text_capped: bool


def read_activity(
    client: MoodleClient,
    course_id: int,
    module_id: int,
    *,
    chapter_id: int | None = None,
    file: str | None = None,
) -> KnowledgeSource:
    """Return one selected source; never bulk-download course files."""
    if any(type(n) is not int or n <= 0 for n in (course_id, module_id)):
        raise ProtocolError("invalid_argument", "Course and module IDs must be positive integers.")
    if chapter_id is not None and (type(chapter_id) is not int or chapter_id <= 0):
        raise ProtocolError("invalid_argument", "Chapter ID must be a positive integer.")
    if file is not None and (
        not isinstance(file, str) or not file.startswith("/") or len(file) > 1024
    ):
        raise ProtocolError("invalid_argument", "Use an exact file path starting with /.")
    if chapter_id is not None and file is not None:
        raise ProtocolError("invalid_argument", "Select a chapter or file, not both.")
    sections = client.course_contents(course_id, explicit_visibility=True)
    matches = [
        (section, module)
        for section in sections
        for module in section.modules
        if module.id == module_id
    ]
    if len(matches) != 1 or not matches[0][0].visible or not matches[0][1].visible:
        raise MoodleBridgeError("not_found", "No unique visible activity with that module ID.")
    module = matches[0][1]
    modified: datetime | None = None
    title = module.name
    if module.kind == "page":
        if chapter_id is not None or file is not None:
            raise ProtocolError(
                "invalid_argument", "Page reading takes no chapter or file selector."
            )
        pages = [p for p in client.pages(course_id) if p.module_id == module_id]
        if len(pages) != 1:
            raise MoodleBridgeError("not_found", "No unique readable page with that module ID.")
        page = pages[0]
        text, modified, title = page.text, page.modified, page.name
        kind, selector = "page", str(page.id)
    elif module.kind == "book":
        if chapter_id is None or file is not None:
            raise ProtocolError("invalid_argument", "Choose a chapter ID from the book listing.")
        chapter = client.book_chapter(course_id, module_id, chapter_id)
        text, title = chapter.text, chapter.chapter.title
        kind, selector = "book_chapter", str(chapter_id)
    elif module.kind in ("resource", "folder"):
        if file is None or chapter_id is not None:
            raise ProtocolError(
                "invalid_argument", "Choose an exact file path from course contents."
            )
        files = [f for f in module.files if f.folder.rstrip("/") + "/" + f.name == file]
        if len(files) != 1:
            raise MoodleBridgeError("not_found", "No unique file with that path in the activity.")
        selected = files[0]
        if kind_of(selected.name, selected.mime_type) == "unsupported":
            raise NotSupported("unsupported_file_type", "Only PDF, HTML and text are supported.")
        if selected.size < 0 or selected.size > MAX_DOWNLOAD:
            raise NotSupported("file_too_large", "Selected file exceeds the 8 MiB reading limit.")
        url = file_download_url(client.base, selected.url)
        path = url.removeprefix(client.base.endpoint("/webservice/pluginfile.php/")).split("/")
        if (
            len(path) < 5
            or path[1:3] != [f"mod_{module.kind}", "content"]
            or not path[0].isascii()
            or not path[0].isdigit()
            or not path[3].isascii()
            or not path[3].isdigit()
            or "/" + "/".join(unquote(part) for part in path[4:]) != file
        ):
            raise ProtocolError(
                "unexpected_response", "File route does not match the selected activity content."
            )
        data = client.read_file(url, max_bytes=MAX_DOWNLOAD)
        # Request one extra character, so the knowledge layer owns the final
        # cap even if an extractor returns exactly its requested limit.
        text = extract_text(data, selected.name, selected.mime_type, max_chars=MAX_TEXT + 1)
        title, modified = selected.name, selected.modified
        kind, selector = "file", file
    else:
        raise NotSupported(
            "unsupported_activity",
            "Only pages, selected book chapters and resource/folder files are supported.",
        )
    capped = len(text) > MAX_TEXT
    text = text[:MAX_TEXT]
    identity = json.dumps(
        [client.base.value, course_id, module_id, kind, selector], separators=(",", ":")
    )
    return KnowledgeSource(
        hashlib.sha256(identity.encode("utf-8")).hexdigest(),
        client.base.value,
        course_id,
        module_id,
        kind,
        selector,
        title,
        client.base.endpoint(f"/mod/{module.kind}/view.php?id={module_id}"),
        modified,
        datetime.now(UTC),
        text,
        hashlib.sha256(text.encode("utf-8")).hexdigest(),
        capped,
    )
