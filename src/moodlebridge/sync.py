"""Non-destructive synchronization of course files into a local folder.

Rules:

* files are laid out as ``<section>/<file>`` (or ``<section>/<activity>/...``
  for folders and multi-file activities) with names made safe for every OS;
* nothing local is ever deleted;
* a file is only replaced if MoodleBridge wrote it and it has not been changed
  locally since; local edits and pre-existing files are always kept;
* downloads go to a temporary file first and are moved into place atomically;
* a manifest (``.moodlebridge-sync.json``) records what was downloaded.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .client import MAX_FILE_BYTES, MoodleClient
from .errors import MoodleBridgeError, SyncError
from .models import CourseFile, Record, Section

MANIFEST = ".moodlebridge-sync.json"
MANIFEST_VERSION = 1
_FORBIDDEN = set('<>:"/\\|?*')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}
MAX_NAME = 120


def safe_name(name: str, fallback: str = "untitled") -> str:
    """Return a file or directory name that is valid on Windows, macOS and Linux."""
    name = unicodedata.normalize("NFC", name or "")
    name = "".join("_" if c in _FORBIDDEN or not c.isprintable() else c for c in name)
    name = " ".join(name.split()).rstrip(". ")
    if not name or set(name) == {"."}:
        name = fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    if len(name) > MAX_NAME:
        suffix = PurePosixPath(name).suffix
        suffix = suffix if len(suffix) <= 12 else ""
        name = name[: MAX_NAME - len(suffix)].rstrip(". ") + suffix
    return name


@dataclass(frozen=True)
class PlannedFile:
    path: str  # relative POSIX path inside the destination
    file: CourseFile


def plan(sections: list[Section]) -> list[PlannedFile]:
    """Map course files to unique, safe relative paths."""
    planned: list[PlannedFile] = []
    used: set[str] = set()

    def unique(path: str) -> str:
        candidate, counter = path, 2
        while candidate.casefold() in used:
            p = PurePosixPath(path)
            candidate = str(p.with_name(f"{p.stem} ({counter}){p.suffix}"))
            counter += 1
        used.add(candidate.casefold())
        return candidate

    for section in sections:
        label = section.name or ("General" if section.number == 0 else f"Section {section.number}")
        section_dir = safe_name(f"{section.number:02d} {label}")
        for module in section.modules:
            if not module.files:
                continue
            own_dir = not (module.kind == "resource" and len(module.files) == 1)
            base = PurePosixPath(section_dir)
            if own_dir:
                base /= safe_name(module.name, fallback=f"activity {module.id}")
            for f in module.files:
                folder = [safe_name(part) for part in f.folder.split("/") if part]
                target = base.joinpath(*folder, safe_name(f.name, fallback="file"))
                planned.append(PlannedFile(unique(str(target)), f))
    return planned


@dataclass(frozen=True)
class SyncItem(Record):
    path: str
    action: str
    size: int
    detail: str = ""


@dataclass
class SyncReport(Record):
    course_id: int
    destination: str
    dry_run: bool
    items: list[SyncItem] = field(default_factory=list)

    def count(self, *actions: str) -> int:
        return sum(1 for item in self.items if item.action in actions)

    @property
    def downloaded_bytes(self) -> int:
        return sum(i.size for i in self.items if i.action in ("new", "updated", "restored"))


def _file_key(f: CourseFile) -> str:
    return f.url.split("?", 1)[0]


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class _Manifest:
    def __init__(self, root: Path, site: str, course_id: int) -> None:
        self.path = root / MANIFEST
        self.site = site
        self.course_id = course_id
        self.files: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text("utf-8"))
            except (OSError, ValueError):
                raise SyncError(
                    "manifest_unreadable", f"{self.path} is damaged; move it away to start over."
                ) from None
            if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION:
                raise SyncError("manifest_version", f"{self.path} has an unsupported format.")
            if data.get("site") != site or data.get("course_id") != course_id:
                raise SyncError(
                    "destination_in_use",
                    f"{root} already holds files of another course or site. "
                    "Choose a separate folder per course.",
                )
            files = data.get("files")
            self.files = files if isinstance(files, dict) else {}

    def save(self) -> None:
        payload = {
            "version": MANIFEST_VERSION,
            "site": self.site,
            "course_id": self.course_id,
            "files": dict(sorted(self.files.items())),
        }
        fd, tmp = tempfile.mkstemp(prefix=".manifest-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def _stat_matches(path: Path, entry: dict[str, Any]) -> bool:
    stat = path.stat()
    return stat.st_size == entry.get("local_size") and stat.st_mtime_ns == entry.get(
        "local_mtime_ns"
    )


def _content_matches(path: Path, entry: dict[str, Any]) -> bool:
    return _hash(path) == entry.get("sha256")


def _contained(root: Path, relative: str) -> Path:
    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        raise SyncError("unsafe_path", f"Refusing to write outside {root}.")
    return target


def sync_course(
    client: MoodleClient,
    course_id: int,
    destination: Path,
    *,
    dry_run: bool = False,
    max_file_bytes: int = MAX_FILE_BYTES,
    progress: Callable[[SyncItem], None] | None = None,
) -> SyncReport:
    sections = client.course_contents(course_id)
    root = destination.expanduser().resolve()
    if root.exists() and not root.is_dir():
        raise SyncError("not_a_directory", f"{root} is not a directory.")
    if not dry_run:
        root.mkdir(parents=True, exist_ok=True)
    manifest = _Manifest(root, client.base.value, course_id)
    report = SyncReport(course_id=course_id, destination=str(root), dry_run=dry_run)

    def record(item: SyncItem) -> None:
        report.items.append(item)
        if progress is not None:
            progress(item)

    try:
        for planned in plan(sections):
            f = planned.file
            target = _contained(root, planned.path)
            entry = manifest.files.get(planned.path)
            if f.size > max_file_bytes:
                record(SyncItem(planned.path, "skipped", f.size, "larger than the size limit"))
                continue
            remote = {
                "url": _file_key(f),
                "size": f.size,
                "modified": f.modified.isoformat() if f.modified else None,
            }
            if target.exists():
                if entry is None:
                    record(
                        SyncItem(
                            planned.path, "kept", f.size, "file existed before; not overwritten"
                        )
                    )
                    continue
                if all(entry.get(k) == v for k, v in remote.items()):
                    # Nothing will be written, so the cheap check is enough for reporting.
                    unchanged = _stat_matches(target, entry) or _content_matches(target, entry)
                    record(
                        SyncItem(planned.path, "unchanged", f.size)
                        if unchanged
                        else SyncItem(planned.path, "kept", f.size, "changed locally")
                    )
                    continue
                # About to overwrite: require the exact content that was synced last time.
                if not _content_matches(target, entry):
                    record(
                        SyncItem(planned.path, "kept", f.size, "changed locally; not overwritten")
                    )
                    continue
                action = "updated"
            else:
                action = "restored" if entry is not None else "new"
            if dry_run:
                record(SyncItem(planned.path, action, f.size, "dry run"))
                continue
            try:
                digest, size = _download(client, f, target, max_file_bytes)
            except MoodleBridgeError as exc:
                record(SyncItem(planned.path, "failed", f.size, exc.message))
                continue
            except OSError as exc:  # e.g. the file is open in another program
                record(SyncItem(planned.path, "failed", f.size, exc.strerror or str(exc)))
                continue
            stat = target.stat()
            manifest.files[planned.path] = {
                **remote,
                "sha256": digest,
                "local_size": stat.st_size,
                "local_mtime_ns": stat.st_mtime_ns,
            }
            record(SyncItem(planned.path, action, size))
    finally:
        if not dry_run:
            manifest.save()
    return report


def _download(client: MoodleClient, f: CourseFile, target: Path, max_bytes: int) -> tuple[str, int]:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".download-", suffix=".part", dir=target.parent)
    try:
        with os.fdopen(fd, "w+b") as handle:
            size = client.download(f.url, handle, max_bytes=max_bytes)
            handle.flush()
            os.fsync(handle.fileno())
            handle.seek(0)
            digest = hashlib.sha256()
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return digest.hexdigest(), size
