import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from moodlebridge import sync as sync_module
from moodlebridge.client import MoodleClient
from moodlebridge.errors import SyncError
from moodlebridge.sync import LOCK, MANIFEST, plan, safe_name, sync_course
from tests.fakemoodle import BASE, USER_ID, FakeMoodle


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
    assert read_manifest(root)["user_id"] == USER_ID
    assert read_manifest(root)["version"] == 2
    assert not (root / LOCK).exists()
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
    publish = sync_module._publish_new

    def replace(src: Path, dst: Path) -> None:
        if dst.name == "syllabus.pdf":
            raise PermissionError(13, "The file is in use")
        publish(src, dst)

    monkeypatch.setattr(sync_module, "_publish_new", replace)
    report = sync_course(client, 101, tmp_path)
    assert [i.action for i in report.items] == ["failed", "new", "new"]
    assert report.items[0].detail == "The file is in use"
    assert not list(tmp_path.rglob("*.part"))


def test_manifest_account_binding(client, fake, tmp_path, monkeypatch):
    from dataclasses import replace

    sync_course(client, 101, tmp_path)
    before = (tmp_path / MANIFEST).read_bytes()
    identity = client.info()
    monkeypatch.setattr(client, "info", lambda: replace(identity, user_id=USER_ID + 1))
    requests = len(fake.requests)
    for dry in (False, True):
        with pytest.raises(SyncError, match="another course, site or account"):
            sync_course(client, 101, tmp_path, dry_run=dry)
    assert len(fake.requests) == requests
    assert (tmp_path / MANIFEST).read_bytes() == before
    assert not (tmp_path / LOCK).exists()


def test_legacy_manifest_refused_without_adoption(client, fake, tmp_path):
    sync_course(client, 101, tmp_path)
    old = read_manifest(tmp_path)
    old["version"] = 1
    del old["user_id"]
    manifest = tmp_path / MANIFEST
    manifest.write_text(json.dumps(old))
    before = manifest.read_bytes()
    for dry in (False, True):
        with pytest.raises(SyncError, match="Legacy sync manifest"):
            sync_course(client, 101, tmp_path, dry_run=dry)
    assert manifest.read_bytes() == before
    assert not (tmp_path / LOCK).exists()
    # Explicit archive preserves ownership evidence and leaves files unmanaged.
    manifest.rename(tmp_path / "manifest-v1-backup.json")
    result = sync_course(client, 101, tmp_path)
    assert [item.action for item in result.items] == ["kept"] * 3
    assert read_manifest(tmp_path)["files"] == {}
    assert (tmp_path / "manifest-v1-backup.json").read_bytes() == before


def test_new_file_appears_during_download(client, tmp_path, monkeypatch):
    download = client.download
    target = tmp_path / "00 General" / "syllabus.pdf"

    def concurrent_write(url, handle, **kwargs):
        if url.split("?", 1)[0].endswith("/syllabus.pdf"):
            target.write_bytes(b"new local file")
        return download(url, handle, **kwargs)

    monkeypatch.setattr(client, "download", concurrent_write)
    result = sync_course(client, 101, tmp_path)
    assert result.items[0].action == "kept"
    assert target.read_bytes() == b"new local file"
    assert "00 General/syllabus.pdf" not in read_manifest(tmp_path)["files"]
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.parametrize("change", ["edit", "same_size_edit", "delete", "restore_race"])
def test_managed_target_changes_during_download(client, fake, tmp_path, monkeypatch, change):
    sync_course(client, 101, tmp_path)
    target = tmp_path / "00 General" / "syllabus.pdf"
    entry = read_manifest(tmp_path)["files"]["00 General/syllabus.pdf"]
    contents = fake.handlers["core_course_get_contents"]({})
    contents[0]["modules"][1]["contents"][0]["timemodified"] += 60
    fake.handlers["core_course_get_contents"] = lambda p: contents
    fake.files["/30/mod_resource/content/1/syllabus.pdf"] = b"%PDF-new!!!"
    download = client.download
    if change == "restore_race":
        target.unlink()

    def concurrent_write(url, handle, **kwargs):
        if url.split("?", 1)[0].endswith("/syllabus.pdf"):
            if change == "delete":
                target.unlink()
            elif change == "same_size_edit":
                before = target.stat()
                target.write_bytes(b"%PDF-mine!!")
                os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
            else:
                target.write_bytes(b"local edit")
        return download(url, handle, **kwargs)

    monkeypatch.setattr(client, "download", concurrent_write)
    result = sync_course(client, 101, tmp_path)
    assert result.items[0].action == "kept"
    if change == "delete":
        assert not target.exists()
    else:
        expected = b"%PDF-mine!!" if change == "same_size_edit" else b"local edit"
        assert target.read_bytes() == expected
    assert read_manifest(tmp_path)["files"]["00 General/syllabus.pdf"] == entry
    assert not list(tmp_path.rglob("*.part"))


def test_destination_lock_excludes_competing_sync(client, tmp_path, monkeypatch):
    download = client.download
    checked = False

    def concurrent_sync(url, handle, **kwargs):
        nonlocal checked
        if not checked:
            checked = True
            assert read_manifest(tmp_path)["user_id"] == USER_ID
            with pytest.raises(SyncError, match="Destination is locked"):
                sync_course(client, 101, tmp_path)
        return download(url, handle, **kwargs)

    monkeypatch.setattr(client, "download", concurrent_sync)
    result = sync_course(client, 101, tmp_path)
    assert checked and result.count("new") == 3
    assert not (tmp_path / LOCK).exists()


def test_existing_lock_is_preserved(client, fake, tmp_path):
    lock = tmp_path / LOCK
    lock.write_bytes(b"existing lock")
    with pytest.raises(SyncError, match="Destination is locked"):
        sync_course(client, 101, tmp_path)
    assert lock.read_bytes() == b"existing lock"
    assert not fake.requests
    assert not (tmp_path / MANIFEST).exists()


def test_dry_run_no_lock_or_manifest(client, tmp_path):
    report = sync_course(client, 101, tmp_path, dry_run=True)
    assert report.count("new") == 3
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_link_inside_destination_refused(client, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    target = root / "other"
    target.mkdir()
    (root / "00 General").symlink_to(target, target_is_directory=True)
    with pytest.raises(SyncError, match="linked sync paths"):
        sync_course(client, 101, root)
    assert not list(target.iterdir())
    assert not (root / LOCK).exists()


def test_destination_lock_cross_process(tmp_path):
    script = (
        "import sys; from pathlib import Path; "
        "from moodlebridge.sync import _destination_lock; "
        "from moodlebridge.errors import SyncError\n"
        "try:\n"
        "    with _destination_lock(Path(sys.argv[1])): print('acquired')\n"
        "except SyncError as exc:\n"
        "    print(exc.code); sys.exit(7)\n"
    )
    command = [sys.executable, "-c", script, str(tmp_path)]
    with sync_module._destination_lock(tmp_path):
        blocked = subprocess.run(command, capture_output=True, text=True, timeout=20)  # noqa: S603 - fixed interpreter and synthetic test script
        assert blocked.returncode == 7, blocked.stderr
        assert blocked.stdout.strip() == "sync_busy"
        assert (tmp_path / LOCK).exists()
    available = subprocess.run(command, capture_output=True, text=True, timeout=20)  # noqa: S603 - fixed interpreter and synthetic test script
    assert available.returncode == 0, available.stderr
    assert available.stdout.strip() == "acquired"
    assert not (tmp_path / LOCK).exists()


def test_publish_new_never_overwrites(tmp_path):
    source = tmp_path / "temporary"
    target = tmp_path / "existing"
    source.write_bytes(b"download")
    target.write_bytes(b"local")
    with pytest.raises(FileExistsError):
        sync_module._publish_new(source, target)
    assert source.read_bytes() == b"download"
    assert target.read_bytes() == b"local"


def test_update_write_error_is_reported(client, fake, tmp_path, monkeypatch):
    sync_course(client, 101, tmp_path)
    target = tmp_path / "00 General" / "syllabus.pdf"
    contents = fake.handlers["core_course_get_contents"]({})
    contents[0]["modules"][1]["contents"][0]["timemodified"] += 60
    fake.handlers["core_course_get_contents"] = lambda p: contents
    fake.files["/30/mod_resource/content/1/syllabus.pdf"] = b"%PDF-new!!!"
    replace = os.replace

    def fail_update(src, dst):
        if Path(dst) == target:
            raise PermissionError(13, "The file is in use")
        replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_update)
    result = sync_course(client, 101, tmp_path)
    assert [i.action for i in result.items] == ["failed", "unchanged", "unchanged"]
    assert target.read_bytes() == b"%PDF-fake!!"
    assert not list(tmp_path.rglob("*.part"))
    assert not (tmp_path / LOCK).exists()
