"""Conversion of Moodle-formatted HTML into plain, inert text."""

from __future__ import annotations

import re
from html.parser import HTMLParser

MAX_HTML = 2_000_000
_HIDDEN = frozenset({"script", "style", "iframe", "object", "template", "svg", "head", "noscript"})
_PARAGRAPH = frozenset(
    {"p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "table", "ul", "ol", "hr"}
)
_LINE = frozenset({"br", "div", "li", "tr", "section", "article", "dt", "dd"})
_TOKEN = re.compile(r"(?i)((?:ws)?token=)[A-Za-z0-9]+")
_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
_INVISIBLE_STYLE = re.compile(r"display:none|visibility:hidden")


def _invisible(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
    """Elements a browser would not show, so a reader would not see their text either."""
    if tag in _HIDDEN:
        return True
    values = {name: (value or "") for name, value in attrs}
    if "hidden" in values or values.get("aria-hidden", "").strip().lower() == "true":
        return True
    style = "".join(values.get("style", "").lower().split())
    return bool(_INVISIBLE_STYLE.search(style))


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        # The element whose content is currently hidden, and how deeply it is nested.
        self.hidden: str | None = None
        self.depth = 0
        self.href: str | None = None
        self.link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.hidden is not None:
            if tag == self.hidden and tag not in _VOID:
                self.depth += 1
            return
        if _invisible(tag, attrs):
            if tag not in _VOID:
                self.hidden, self.depth = tag, 1
            return
        if tag in _PARAGRAPH:
            self._break(2)
        elif tag in _LINE:
            self._break(1)
        if tag == "li":
            self.parts.append("- ")
        if tag == "a":
            href = dict(attrs).get("href")
            if href and href.lower().startswith(("http://", "https://", "mailto:")):
                self.href = href
                self.link_text = []

    def handle_endtag(self, tag: str) -> None:
        if self.hidden is not None:
            if tag == self.hidden:
                self.depth -= 1
                if self.depth == 0:
                    self.hidden = None
            return
        if tag == "a" and self.href is not None:
            text = "".join(self.link_text).strip()
            if text and text != self.href:
                self.parts.append(f" ({self.href})")
            elif not text:
                self.parts.append(self.href)
            self.href = None
        if tag in _PARAGRAPH:
            self._break(2)
        elif tag in _LINE:
            self._break(1)

    def _break(self, count: int) -> None:
        """Ensure the text so far ends with at least *count* line breaks."""
        tail = "".join(self.parts[-4:])
        existing = len(tail) - len(tail.rstrip("\n"))
        if self.parts and existing < count:
            self.parts.append("\n" * (count - existing))

    def handle_data(self, data: str) -> None:
        if self.hidden is not None:
            return
        self.parts.append(data)
        if self.href is not None:
            self.link_text.append(data)


def html_to_text(value: object, *, limit: int = 200_000) -> str:
    """Return readable text for HTML from Moodle; never raises for odd input."""
    if not isinstance(value, str) or not value:
        return ""
    parser = _Text()
    parser.feed(value[:MAX_HTML])
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    text = _TOKEN.sub(r"\1[redacted]", text)
    text = "".join(c for c in text if c in "\n\t" or c.isprintable())
    lines = [" ".join(line.split()) for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):  # at most one blank line in a row
            out.append(line)
    result = "\n".join(out).strip()
    if len(result) > limit:
        result = result[:limit].rstrip() + "\n[truncated]"
    return result


def plain(value: object, *, limit: int = 1000) -> str:
    """Sanitize a short single-line text such as a course or activity name."""
    if not isinstance(value, str):
        return ""
    text = html_to_text(value, limit=limit) if "<" in value or "&" in value else value
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:limit]
