"""Verify existing release distributions for a separately authorized PyPI upload."""

from __future__ import annotations

import argparse
import email
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

REPO = "BassemZouari/MoodleBridge"
TAG_PATTERN = r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
MAX_ASSET_BYTES = 16 * 1024 * 1024


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def version_of(tag: str) -> str:
    require(
        len(tag) <= 64 and re.fullmatch(TAG_PATTERN, tag) is not None, "Use a stable vX.Y.Z tag."
    )
    return tag[1:]


def names_for(version: str) -> tuple[str, str]:
    return (f"moodlebridge-{version}-py3-none-any.whl", f"moodlebridge-{version}.tar.gz")


def release_assets(release: dict[str, Any], tag: str) -> dict[str, dict[str, Any]]:
    version = version_of(tag)
    require(
        release.get("tagName") == tag
        and release.get("isDraft") is False
        and release.get("isPrerelease") is False
        and bool(release.get("publishedAt")),
        "Expected a published stable release.",
    )
    assets = release.get("assets")
    require(isinstance(assets, list) and len(assets) == 2, "Expected exactly two release assets.")
    by_name = {asset["name"]: asset for asset in assets}
    require(set(by_name) == set(names_for(version)), "Unexpected release asset names.")
    for asset in by_name.values():
        size = asset.get("size")
        digest = asset.get("digest")
        require(type(size) is int and 0 < size <= MAX_ASSET_BYTES, "Invalid release asset size.")
        require(
            isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None,
            "Missing or invalid asset digest.",
        )
    return by_name


def command(*args: str) -> bytes:
    return subprocess.check_output(args)


def check_metadata(data: bytes, version: str) -> None:
    metadata = email.message_from_bytes(data)
    require(
        metadata.get_all("Name") == ["moodlebridge"] and metadata.get_all("Version") == [version],
        "Distribution metadata does not match the selected release.",
    )


def verify_archives(
    dist: Path, version: str, assets: dict[str, dict[str, Any]], tracked: dict[str, bytes]
) -> dict[str, str]:
    wheel, sdist = names_for(version)
    require({p.name for p in dist.iterdir()} == {wheel, sdist}, "Unexpected distribution files.")
    hashes = {}
    package = {p for p in tracked if p.startswith("src/moodlebridge/")}
    require(bool(package), "Missing tracked package.")
    for name in (wheel, sdist):
        path = dist / name
        require(path.is_file() and not path.is_symlink(), "Invalid distribution path.")
        require(
            path.stat().st_size == assets[name]["size"], "Release asset integrity check failed."
        )
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        require(
            "sha256:" + digest == assets[name]["digest"], "Release asset integrity check failed."
        )
        hashes[name] = digest
    with zipfile.ZipFile(dist / wheel) as z:
        names = z.namelist()
        require(len(names) == len(set(names)), "Duplicate wheel member.")
        require(sum(i.file_size for i in z.infolist()) <= MAX_ASSET_BYTES, "Oversized wheel.")
        expected = {p.removeprefix("src/") for p in package}
        actual = {p for p in names if p.startswith("moodlebridge/") and not p.endswith("/")}
        require(actual == expected, "Wheel package completeness check failed.")
        for p in package:
            require(z.read(p.removeprefix("src/")) == tracked[p], "Wheel source parity failed.")
        prefix = f"moodlebridge-{version}.dist-info/"
        require(
            all(
                p in expected or (p.startswith(prefix) and ".." not in p.split("/")) for p in names
            ),
            "Unexpected wheel member.",
        )
        check_metadata(z.read(prefix + "METADATA"), version)
    with tarfile.open(dist / sdist) as t:
        prefix = f"moodlebridge-{version}/"
        seen: set[str] = set()
        total = 0
        for member in t:
            require(member.name.startswith(prefix), "Unexpected source archive root.")
            name = member.name[len(prefix) :]
            require(
                name not in seen and ".." not in name.split("/"), "Invalid source archive member."
            )
            if member.isdir():
                continue
            total += member.size
            require(member.isfile() and total <= MAX_ASSET_BYTES, "Invalid source archive member.")
            handle = t.extractfile(member)
            require(handle is not None, "Unreadable source archive member.")
            with handle:
                content = handle.read()
            if name == "PKG-INFO":
                check_metadata(content, version)
            else:
                require(
                    name in tracked and content == tracked[name], "Source archive parity failed."
                )
            seen.add(name)
        require(package <= seen and "PKG-INFO" in seen, "Source archive completeness check failed.")
    return hashes


def verify_release(tag: str, dist: Path) -> dict[str, str]:
    version = version_of(tag)
    commit = command("git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}").decode().strip()
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "Invalid tagged commit.")
    command("git", "merge-base", "--is-ancestor", commit, "HEAD")
    source = command("git", "show", f"{commit}:src/moodlebridge/__init__.py").decode()
    require(f'__version__ = "{version}"' in source.splitlines(), "Tag/package version mismatch.")
    release = json.loads(
        command(
            "gh",
            "release",
            "view",
            tag,
            "--repo",
            REPO,
            "--json",
            "tagName,isDraft,isPrerelease,publishedAt,assets",
        )
    )
    assets = release_assets(release, tag)
    dist.mkdir(exist_ok=False)
    command(
        "gh",
        "release",
        "download",
        tag,
        "--repo",
        REPO,
        "--dir",
        str(dist),
        "--pattern",
        names_for(version)[0],
        "--pattern",
        names_for(version)[1],
    )
    for name in names_for(version):
        command(
            "gh",
            "attestation",
            "verify",
            str(dist / name),
            "--repo",
            REPO,
            "--signer-workflow",
            f"{REPO}/.github/workflows/release.yml",
            "--source-ref",
            f"refs/tags/{tag}",
            "--source-digest",
            commit,
            "--deny-self-hosted-runners",
        )
    paths = command("git", "ls-tree", "-r", "--name-only", commit).decode().splitlines()
    tracked = {
        p: command("git", "show", f"{commit}:{p}")
        for p in paths
        if p.startswith(("src/", "tests/", "docs/"))
        or p
        in {
            "README.md",
            "CHANGELOG.md",
            "LICENSE",
            "SECURITY.md",
            "pyproject.toml",
            "uv.lock",
            "integration/pypi_release.py",
        }
    }
    hashes = verify_archives(dist, version, assets, tracked)
    wheel, sdist = names_for(version)
    return {
        "version": version,
        "commit": commit,
        "wheel_sha256": hashes[wheel],
        "sdist_sha256": hashes[sdist],
    }


def pypi_version(version: str) -> dict[str, Any] | None:
    version_of("v" + version)
    url = f"https://pypi.org/pypi/moodlebridge/{version}/json"
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        return None


def select_uploads(
    version: str, hashes: dict[str, str], existing: dict[str, Any] | None, *, recover: bool
) -> tuple[str, ...]:
    """Fail closed on unexpected existing bytes; return only missing expected files."""
    expected = names_for(version)
    require(set(hashes) == set(expected), "Invalid verified file set.")
    if existing is None:
        require(not recover, "Recovery requires an existing partial PyPI release.")
        return expected
    info = existing.get("info")
    urls = existing.get("urls")
    require(
        isinstance(info, dict)
        and info.get("name", "").lower() == "moodlebridge"
        and info.get("version") == version
        and isinstance(urls, list)
        and bool(urls),
        "Unexpected PyPI version metadata.",
    )
    seen: set[str] = set()
    for item in urls:
        require(isinstance(item, dict), "Unexpected PyPI file metadata.")
        name = item.get("filename")
        digest = item.get("digests")
        require(
            isinstance(name, str)
            and name in hashes
            and name not in seen
            and isinstance(digest, dict)
            and digest.get("sha256") == hashes[name]
            and item.get("yanked") is False,
            "Existing PyPI files differ from the verified release; stop.",
        )
        seen.add(name)
    missing = tuple(name for name in expected if name not in seen)
    require(not missing or recover, "Partial PyPI release; explicit recovery is required.")
    return missing


def stage_upload(dist: Path, upload: Path, selected: tuple[str, ...]) -> None:
    upload.mkdir(exist_ok=False)
    for name in selected:
        shutil.copyfile(dist / name, upload / name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("dist", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--upload-dir", type=Path, required=True)
    parser.add_argument("--prepare-upload", action="store_true")
    parser.add_argument("--recover-partial", action="store_true")
    args = parser.parse_args()
    version = version_of(args.tag)
    require(
        not args.recover_partial or args.prepare_upload, "Recovery requires explicit publishing."
    )
    result = verify_release(args.tag, args.dist)
    wheel, sdist = names_for(version)
    hashes = {wheel: result["wheel_sha256"], sdist: result["sdist_sha256"]}
    selected = (
        select_uploads(version, hashes, pypi_version(version), recover=args.recover_partial)
        if args.prepare_upload
        else (wheel, sdist)
    )
    stage_upload(args.dist, args.upload_dir, selected)
    result["upload_wheel"] = str(wheel in selected).lower()
    result["upload_sdist"] = str(sdist in selected).lower()
    result["upload_count"] = str(len(selected))
    with args.output.open("a", encoding="utf-8") as out:
        for key, value in result.items():
            out.write(f"{key}={value}\n")
    print(f"Verified existing release {args.tag}: {result['commit']}")


if __name__ == "__main__":
    main()
