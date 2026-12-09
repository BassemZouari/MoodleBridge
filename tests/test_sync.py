import json
import os
from pathlib import Path

import pytest

from moodlebridge.client import MoodleClient
from moodlebridge.errors import SyncError
from moodlebridge.sync import MANIFEST, plan, safe_name, sync_course
from tests.fakemoodle import BASE, FakeMoodle


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Lecture 1: Intro?.pdf", "Lecture 1_ Intro_.pdf"),
        ("a/b\\c", "a_b_c"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("trailing. ", "trailing"),
        ("..", "untitled"),
        ("", "untitled"),
        ("tab\there", "tab_here"),
        ("x" * 300 + ".pdf", "x" * 116 + ".pdf"),
    ],
)
def test_safe_name(raw: str, expected: str) -> None:
    assert safe_name(raw) == expected


def test_plan_layout_and_collisions(client: MoodleClient) -> None:
    paths = [p.path for p in plan(client.course_contents(101))]
    assert paths == [
        "00 General/syllabus.pdf",
        "01 Week 1_ Sorting/Slides/intro.txt",
        "01 Week 1_ Sorting/Slides/extra/deep.txt",
    ]


def test_plan_disambiguates_duplicates(client: MoodleClient, fake: FakeMoodle) -> None:
    contents = fake.handlers["core_course_get_contents"]({})
    first = contents[0]["modules"][1]
    contents[0]["modules"].append({**first, "id": 99})
    fake.handlers["core_course_get_contents"] = lambda p: contents
    paths = [p.path for p in plan(client.course_contents(101))]
    assert "00 General/syllabus.pdf" in paths
    assert "00 General/syllabus (2).pdf" in paths


def read_manifest(root: Path) -> dict:  # type: ignore[type-arg]
    return json.loads((root / MANIFEST).read_text())


def test_sync_lifecycle(client: MoodleClient, fake: FakeMoodle, tmp_path: Path) -> None:
    root = tmp_path / "alg"
    dry = sync_course(client, 101, root, dry_run=True)
    assert [i.action for i in dry.items] == ["new", "new", "new"]
    assert not root.exists()

    first = sync_course(client, 101, root)
    assert [i.action for i in first.items] == ["new", "new", "new"]
    assert (root / "00 General" / "syllabus.pdf").read_bytes() == b"%PDF-fake!!"
    assert (root / "01 Week 1_ Sorting" / "Slides" / "extra" / "deep.txt").read_bytes() == b"deep"
    assert read_manifest(root)["site"] == BASE
    assert not list(root.rglob("*.part"))

    again = sync_course(client, 101, root)
    assert [i.action for i in again.items] == ["unchanged"] * 3

    # The teacher replaces a file; the student edits another one locally.
    contents = fake.handlers["core_course_get_contents"]({})
    contents[0]["modules"][1]["contents"][0]["timemodified"] += 60
    fake.handlers["core_course_get_contents"] = lambda p: contents
    fake.files["/30/mod_resource/content/1/syllabus.pdf"] = b"%PDF-new!!!"
    notes = root / "01 Week 1_ Sorting" / "Slides" / "intro.txt"
    notes.write_text("my own notes")
    (root / "01 Week 1_ Sorting" / "Slides" / "extra" / "deep.txt").unlink()

    third = sync_course(client, 101, root)
    actions = {i.path: i.action for i in third.items}
    assert actions == {
        "00 General/syllabus.pdf": "updated",
        "01 Week 1_ Sorting/Slides/intro.txt": "kept",
        "01 Week 1_ Sorting/Slides/extra/deep.txt": "restored",
    }
    assert (root / "00 General" / "syllabus.pdf").read_bytes() == b"%PDF-new!!!"
    assert notes.read_text() == "my own notes"


def test_disguised_local_edit_is_not_overwritten(
    client: MoodleClient, fake: FakeMoodle, tmp_path: Path
) -> None:
    """An edit that keeps the size and timestamp must still block an update."""
    sync_course(client, 101, tmp_path)
    target = tmp_path / "00 General" / "syllabus.pdf"
    before = target.stat()
    target.write_bytes(b"%PDF-mine!!")  # same length as the synced file
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    contents = fake.handlers["core_course_get_contents"]({})
    contents[0]["modules"][1]["contents"][0]["timemodified"] += 60
    fake.handlers["core_course_get_contents"] = lambda p: contents
    fake.files["/30/mod_resource/content/1/syllabus.pdf"] = b"%PDF-new!!!"
    report = sync_course(client, 101, tmp_path)
    assert report.items[0].action == "kept"
    assert target.read_bytes() == b"%PDF-mine!!"


def test_preexisting_files_are_never_overwritten(client: MoodleClient, tmp_path: Path) -> None:
    target = tmp_path / "00 General" / "syllabus.pdf"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"mine")
    report = sync_course(client, 101, tmp_path)
    assert report.items[0].action == "kept"
    assert target.read_bytes() == b"mine"


def test_destination_belongs_to_one_course(client: MoodleClient, tmp_path: Path) -> None:
    sync_course(client, 101, tmp_path)
    with pytest.raises(SyncError, match="another course"):
        sync_course(client, 102, tmp_path)


def test_failed_download_is_reported_and_others_continue(
    client: MoodleClient, fake: FakeMoodle, tmp_path: Path
) -> None:
    del fake.files["/31/mod_folder/content/0/intro.txt"]
    report = sync_course(client, 101, tmp_path)
    assert [i.action for i in report.items] == ["new", "failed", "new"]
    assert not (tmp_path / "01 Week 1_ Sorting" / "Slides" / "intro.txt").exists()
    assert "01 Week 1_ Sorting/Slides/intro.txt" not in read_manifest(tmp_path)["files"]


def test_size_limit(client: MoodleClient, tmp_path: Path) -> None:
    report = sync_course(client, 101, tmp_path, max_file_bytes=5)
    assert [i.action for i in report.items] == ["skipped", "skipped", "new"]


def test_foreign_file_urls_are_not_downloaded(
    client: MoodleClient, fake: FakeMoodle, tmp_path: Path
) -> None:
    contents = fake.handlers["core_course_get_contents"]({})
    contents[0]["modules"][1]["contents"][0]["fileurl"] = (
        "https://evil.example/pluginfile.php/1/a/b/x.pdf"
    )
    fake.handlers["core_course_get_contents"] = lambda p: contents
    report = sync_course(client, 101, tmp_path)
    assert report.items[0].action == "failed"
    assert all(r.url.host == "moodle.example.test" for r in fake.requests)


def test_damaged_manifest(client: MoodleClient, tmp_path: Path) -> None:
    (tmp_path / MANIFEST).write_text("{not json")
    with pytest.raises(SyncError, match="damaged"):
        sync_course(client, 101, tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_symlink_escape_is_refused(client: MoodleClient, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    (root / "00 General").symlink_to(outside, target_is_directory=True)
    with pytest.raises(SyncError, match="outside"):
        sync_course(client, 101, root)
    assert not list(outside.iterdir())


def test_local_write_errors_fail_one_file_only(
    client: MoodleClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_replace = os.replace

    def replace(src: str, dst: str) -> None:
        if str(dst).endswith("syllabus.pdf"):
            raise PermissionError(13, "The file is in use")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    report = sync_course(client, 101, tmp_path)
    assert [i.action for i in report.items] == ["failed", "new", "new"]
    assert report.items[0].detail == "The file is in use"
    assert not list(tmp_path.rglob("*.part"))
