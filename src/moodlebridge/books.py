"""Decode Moodle's exported book structure without following arbitrary links."""

from __future__ import annotations

import json
import re
from typing import Any

from .errors import ProtocolError
from .models import BookChapter
from .siteurl import BaseURL, file_download_url
from .text import plain

_HREF = re.compile(r"([1-9][0-9]{0,9})/index[.]html")
_MAX_CHAPTERS = 1000


def _invalid() -> ProtocolError:
    return ProtocolError("invalid_book_structure", "Unexpected Moodle book export structure.")


def chapter_index(contents: list[Any], base: BaseURL) -> list[tuple[BookChapter, str]]:
    """Return visible chapters in the exported order and validated download URLs."""
    structures = [
        item
        for item in contents
        if isinstance(item, dict)
        and item.get("type") == "content"
        and item.get("filename") == "structure"
    ]
    if not structures:
        raise ProtocolError("book_structure_unavailable", "This book has no exported structure.")
    if len(structures) != 1:
        raise _invalid()
    raw = structures[0].get("content")
    if not isinstance(raw, str) or len(raw) > 2_000_000:
        raise _invalid()
    try:
        tree = json.loads(raw)
    except (ValueError, RecursionError):
        raise _invalid() from None
    if not isinstance(tree, list):
        raise _invalid()

    files: dict[str, list[str]] = {}
    for item in contents:
        if not isinstance(item, dict):
            raise _invalid()
        folder = item.get("filepath")
        if (
            item.get("type") == "file"
            and item.get("filename") == "index.html"
            and isinstance(folder, str)
            and not item.get("isexternalfile")
            and isinstance(item.get("fileurl"), str)
        ):
            files.setdefault(folder, []).append(item["fileurl"])

    result: list[tuple[BookChapter, str]] = []
    seen: set[int] = set()
    context_id: str | None = None

    def visit(node: Any, level: int) -> None:
        nonlocal context_id
        if not isinstance(node, dict):
            raise _invalid()
        # A visible student-facing export must never include hidden chapters,
        # even if a more privileged token can see them.
        hidden = node.get("hidden")
        if type(hidden) not in (bool, int, str) or hidden not in (0, 1, "0", "1"):
            raise _invalid()
        if hidden in (1, "1"):
            return
        href = node.get("href")
        match = _HREF.fullmatch(href) if isinstance(href, str) else None
        node_level = node.get("level")
        if match is None or type(node_level) is not int or node_level != level:
            raise _invalid()
        chapter_id = int(match[1])
        if chapter_id in seen or len(seen) >= _MAX_CHAPTERS:
            raise _invalid()
        seen.add(chapter_id)
        candidates = files.get(f"/{chapter_id}/", [])
        if len(candidates) != 1:
            raise _invalid()
        url = file_download_url(base, candidates[0])
        prefix = base.endpoint("/webservice/pluginfile.php/")
        relative = url.removeprefix(prefix)
        route = re.fullmatch(r"([1-9][0-9]*)/mod_book/chapter/([1-9][0-9]*)/index[.]html", relative)
        if route is None or route[2] != str(chapter_id):
            raise _invalid()
        if context_id is not None and context_id != route[1]:
            raise _invalid()
        context_id = route[1]
        result.append((BookChapter(chapter_id, plain(node.get("title")), level), url))
        children = node.get("subitems")
        if not isinstance(children, list) or (level == 1 and children):
            raise _invalid()
        for child in children:
            visit(child, 1)

    for node in tree:
        visit(node, 0)
    return result
