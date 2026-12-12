import hashlib
import io
import json
import shutil
import tarfile
import zipfile
from pathlib import Path

import pytest

from integration import pypi_release
from integration.pypi_release import (
    names_for,
    release_assets,
    select_uploads,
    stage_upload,
    verify_archives,
    version_of,
)

VERSION = "1.4.0"
TAG = "v" + VERSION
TRACKED = {"src/moodlebridge/__init__.py": b'__version__ = "1.4.0"\n'}
META = b"Name: moodlebridge\nVersion: 1.4.0\n"
WHEEL, SDIST = names_for(VERSION)


def fixture_release(path, *, wheel_source=None, source_meta=META, extra=False, source_files=None):
    with zipfile.ZipFile(path / WHEEL, "w") as z:
        z.writestr(
            "moodlebridge/__init__.py",
            TRACKED["src/moodlebridge/__init__.py"] if wheel_source is None else wheel_source,
        )
        z.writestr("moodlebridge-1.4.0.dist-info/METADATA", META)
        if extra:
            z.writestr("evil.py", b"unexpected")
    with tarfile.open(path / SDIST, "w:gz") as t:
        for name, data in {**TRACKED, **(source_files or {}), "PKG-INFO": source_meta}.items():
            member = tarfile.TarInfo(f"moodlebridge-{VERSION}/{name}")
            member.size = len(data)
            t.addfile(member, io.BytesIO(data))
    return {
        "tagName": TAG,
        "isDraft": False,
        "isPrerelease": False,
        "publishedAt": "2026-12-12",
        "assets": [
            {
                "name": name,
                "size": (path / name).stat().st_size,
                "digest": "sha256:" + hashlib.sha256((path / name).read_bytes()).hexdigest(),
            }
            for name in (WHEEL, SDIST)
        ],
    }


@pytest.mark.parametrize(
    "tag", ["v1.4", "v01.4.0", "1.4.0", "v1.4.0rc1", "--help", "v1.4.0;echo x"]
)
def test_invalid_tag(tag):
    with pytest.raises(ValueError, match="stable"):
        version_of(tag)


def test_exact_artifacts(tmp_path):
    release = fixture_release(tmp_path)
    assets = release_assets(release, TAG)
    assert verify_archives(tmp_path, VERSION, assets, TRACKED) == {
        name: asset["digest"][7:] for name, asset in assets.items()
    }


@pytest.mark.parametrize("field", ["isDraft", "isPrerelease"])
def test_nonstable_refused(tmp_path, field):
    release = fixture_release(tmp_path)
    release[field] = True
    with pytest.raises(ValueError, match="stable release"):
        release_assets(release, TAG)


@pytest.mark.parametrize("bad", ["digest", "name", "size", "extra"])
def test_bad_assets(tmp_path, bad):
    release = fixture_release(tmp_path)
    if bad == "digest":
        release["assets"][0]["digest"] = None
    elif bad == "name":
        release["assets"][0]["name"] = "unrelated.whl"
    elif bad == "size":
        release["assets"][0]["size"] = -1
    else:
        release["assets"].append(release["assets"][0])
    with pytest.raises(ValueError, match=r"asset|release"):
        release_assets(release, TAG)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"wheel_source": b"modified"},
        {"source_meta": b"Name: other\nVersion: 1.4.0\n"},
        {"extra": True},
    ],
)
def test_valid_digest_does_not_replace_source_checks(tmp_path, kwargs):
    assets = release_assets(fixture_release(tmp_path, **kwargs), TAG)
    with pytest.raises(ValueError, match=r"parity|metadata|member"):
        verify_archives(tmp_path, VERSION, assets, TRACKED)


def test_corrupt_bytes_refused(tmp_path):
    assets = release_assets(fixture_release(tmp_path), TAG)
    (tmp_path / WHEEL).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="integrity"):
        verify_archives(tmp_path, VERSION, assets, TRACKED)


HASHES = {WHEEL: "a" * 64, SDIST: "b" * 64}


def existing(*names):
    return {
        "info": {"name": "moodlebridge", "version": VERSION},
        "urls": [
            {"filename": name, "digests": {"sha256": HASHES[name]}, "yanked": False}
            for name in names
        ],
    }


def test_new_release():
    assert select_uploads(VERSION, HASHES, None, recover=False) == (WHEEL, SDIST)
    with pytest.raises(ValueError, match="existing partial"):
        select_uploads(VERSION, HASHES, None, recover=True)


@pytest.mark.parametrize("name", [WHEEL, SDIST])
def test_partial_recovery_only_missing(name, tmp_path):
    metadata = existing(name)
    with pytest.raises(ValueError, match="explicit recovery"):
        select_uploads(VERSION, HASHES, metadata, recover=False)
    selected = select_uploads(VERSION, HASHES, metadata, recover=True)
    missing = next(n for n in HASHES if n != name)
    assert selected == (missing,)
    dist = tmp_path / "dist"
    dist.mkdir()
    for n in HASHES:
        (dist / n).write_bytes(n.encode())
    upload = tmp_path / "upload"
    stage_upload(dist, upload, selected)
    assert [p.name for p in upload.iterdir()] == [missing]
    assert (upload / missing).read_bytes() == missing.encode()


@pytest.mark.parametrize("recover", [True, False])
def test_complete_matching_no_op(recover):
    assert select_uploads(VERSION, HASHES, existing(WHEEL, SDIST), recover=recover) == ()


@pytest.mark.parametrize("bad", ["digest", "filename", "yanked", "duplicate", "version", "empty"])
def test_recovery_rejects_mismatches(bad):
    metadata = existing(WHEEL)
    if bad == "digest":
        metadata["urls"][0]["digests"]["sha256"] = "c" * 64
    elif bad == "filename":
        metadata["urls"][0]["filename"] = "other.whl"
    elif bad == "yanked":
        metadata["urls"][0]["yanked"] = True
    elif bad == "duplicate":
        metadata["urls"].append(metadata["urls"][0])
    elif bad == "version":
        metadata["info"]["version"] = "1.2.0"
    else:
        metadata["urls"] = []
    with pytest.raises(ValueError, match=r"PyPI"):
        select_uploads(VERSION, HASHES, metadata, recover=True)


@pytest.mark.parametrize("case", ["matching", "changed", "untracked"])
def test_verify_release_checks_full_tagged_tree(tmp_path, monkeypatch, case):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    dotfile = b"dist/\n"
    release = fixture_release(fixture, source_files={".gitignore": dotfile})
    commit = "a" * 40
    tracked = dict(TRACKED)
    if case != "untracked":
        tracked[".gitignore"] = dotfile if case == "matching" else b"different\n"
    attestations = []

    def fake_command(*args):
        if args == ("git", "rev-parse", "--verify", f"refs/tags/{TAG}^{{commit}}"):
            return commit.encode()
        if args == ("git", "merge-base", "--is-ancestor", commit, "HEAD"):
            return b""
        if args == ("git", "ls-tree", "-r", "-z", "--name-only", commit):
            return ("\0".join(tracked) + "\0").encode()
        if args[:2] == ("git", "show"):
            return tracked[args[2].removeprefix(commit + ":")]
        if args[:4] == ("gh", "release", "view", TAG):
            return json.dumps(release).encode()
        if args[:4] == ("gh", "release", "download", TAG):
            target = Path(args[args.index("--dir") + 1])
            for name in (WHEEL, SDIST):
                shutil.copyfile(fixture / name, target / name)
            return b""
        if args[:3] == ("gh", "attestation", "verify"):
            assert args[args.index("--source-digest") + 1] == commit
            assert args[args.index("--source-ref") + 1] == f"refs/tags/{TAG}"
            attestations.append(Path(args[3]).name)
            return b""
        pytest.fail(f"Unexpected command: {args}")

    monkeypatch.setattr(pypi_release, "command", fake_command)
    if case == "matching":
        result = pypi_release.verify_release(TAG, tmp_path / "dist")
        assert result["commit"] == commit
        assert result["version"] == VERSION
    else:
        with pytest.raises(ValueError, match="Source archive parity failed"):
            pypi_release.verify_release(TAG, tmp_path / "dist")
    assert attestations == [WHEEL, SDIST]
