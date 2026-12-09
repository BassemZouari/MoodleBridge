"""Plain-text extraction from downloaded course files (PDF, text and HTML)."""

from __future__ import annotations

import io
import logging
from pathlib import PurePosixPath

from .errors import NotSupported, ProtocolError
from .text import html_to_text

MAX_PAGES = 500
MAX_CHARS = 400_000
_TEXT_SUFFIXES = frozenset(
    {".txt", ".md", ".csv", ".tsv", ".json", ".py", ".java", ".c", ".h", ".cpp", ".js", ".ts",
     ".tex", ".xml", ".yaml", ".yml", ".sql", ".r", ".m", ".rs", ".go", ".rb", ".sh", ".ini"}
)  # fmt: skip


def kind_of(name: str, mime_type: str = "") -> str:
    suffix = PurePosixPath(name.lower()).suffix
    mime = mime_type.lower()
    if suffix == ".pdf" or mime == "application/pdf":
        return "pdf"
    if suffix in (".html", ".htm") or mime == "text/html":
        return "html"
    if suffix in _TEXT_SUFFIXES or mime.startswith("text/"):
        return "text"
    return "unsupported"


def extract_text(data: bytes, name: str, mime_type: str = "", *, max_chars: int = MAX_CHARS) -> str:
    kind = kind_of(name, mime_type)
    if kind == "pdf":
        text = _pdf_text(data, max_chars)
    elif kind == "html":
        text = html_to_text(data.decode("utf-8", errors="replace"), limit=max_chars)
    elif kind == "text":
        text = data.decode("utf-8", errors="replace")
    else:
        raise NotSupported(
            "unsupported_file_type",
            "Text can be extracted from PDF, HTML and plain-text files only.",
        )
    text = "".join(c for c in text if c in "\n\t" or c.isprintable())
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[truncated]"
    return text


def _pdf_text(data: bytes, max_chars: int) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise NotSupported("encrypted_pdf", "The PDF is password protected.")
        parts: list[str] = []
        total = 0
        for number, page in enumerate(reader.pages, start=1):
            if number > MAX_PAGES:
                parts.append(f"[stopped after {MAX_PAGES} pages]")
                break
            text = page.extract_text() or ""
            parts.append(f"--- page {number} ---\n{text.strip()}")
            total += len(text)
            if total > max_chars:
                break
        return "\n\n".join(parts)
    except (NotSupported, MemoryError):
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, OSError):
        raise ProtocolError("unreadable_pdf", "The PDF could not be read.") from None
