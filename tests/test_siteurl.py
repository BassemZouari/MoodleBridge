import pytest

from moodlebridge.errors import UnsafeURL
from moodlebridge.siteurl import BaseURL, file_download_url, same_site


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("https://moodle.example.org", "https://moodle.example.org"),
        ("https://Moodle.Example.ORG/", "https://moodle.example.org"),
        ("https://moodle.example.org:443/lms/", "https://moodle.example.org/lms"),
        ("https://moodle.example.org:8443/a/b", "https://moodle.example.org:8443/a/b"),
        ("https://10.0.0.5", "https://10.0.0.5"),
        ("https://[::1]:8443", "https://[::1]:8443"),
        ("https://localhost:8443", "https://localhost:8443"),
    ],
)
def test_canonical_base_urls(raw: str, canonical: str) -> None:
    assert BaseURL(raw).value == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "http://moodle.example.org",
        "ftp://moodle.example.org",
        "https://user:pw@moodle.example.org",
        "https://moodle.example.org/?x=1",
        "https://moodle.example.org/#frag",
        "https://moodle.example.org/a/../b",
        "https://moodle.example.org/a%2fb",
        "https://moodle.example.org\\evil",
        "https://moodle.example.org:0",
        "https://moodle.example.org:65536",
        "https://moodle.example.org:080",
        "https://exa mple.edu",
        "https://0x7f.1",
        "https://127.1",
        "https://-bad-.example.org",
        "https://",
        "",
        "https://moodle.example.org/ünicode",
    ],
)
def test_rejects_unsafe_base_urls(raw: str) -> None:
    with pytest.raises(UnsafeURL):
        BaseURL(raw)


@pytest.mark.parametrize(
    ("text", "canonical"),
    [
        ("moodle.example.org", "https://moodle.example.org"),
        ("  https://moodle.example.org/login/index.php ", "https://moodle.example.org"),
        ("https://moodle.example.org/lms/my/", "https://moodle.example.org/lms"),
        ("https://moodle.example.org/my/courses.php", "https://moodle.example.org"),
    ],
)
def test_user_input_forms(text: str, canonical: str) -> None:
    assert BaseURL.from_user_input(text).value == canonical


def test_user_input_refuses_http_with_explanation() -> None:
    with pytest.raises(UnsafeURL, match="HTTPS"):
        BaseURL.from_user_input("http://moodle.example.org")


def test_parts() -> None:
    base = BaseURL("https://moodle.example.org:8443/lms")
    assert base.origin == "https://moodle.example.org:8443"
    assert base.path == "/lms"
    assert base.host == "moodle.example.org:8443"
    assert (
        base.endpoint("/login/token.php") == "https://moodle.example.org:8443/lms/login/token.php"
    )


def test_same_site() -> None:
    base = BaseURL("https://moodle.example.org/lms")
    assert same_site(base, "https://moodle.example.org/lms/")
    assert same_site(base, "https://MOODLE.example.org:443/lms")
    assert not same_site(base, "https://moodle.example.org")
    assert not same_site(base, "http://moodle.example.org/lms")
    assert not same_site(base, "garbage")


BASE = BaseURL("https://moodle.example.org/lms")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://moodle.example.org/lms/webservice/pluginfile.php/12/mod_resource/content/1/a.pdf?forcedownload=1",
            "https://moodle.example.org/lms/webservice/pluginfile.php/12/mod_resource/content/1/a.pdf",
        ),
        (
            "https://moodle.example.org/lms/pluginfile.php/12/mod_folder/content/0/sub/b%20c.txt",
            "https://moodle.example.org/lms/webservice/pluginfile.php/12/mod_folder/content/0/sub/b%20c.txt",
        ),
        (
            "https://MOODLE.example.org:443/lms/webservice/pluginfile.php/1/x/y/z.pdf",
            "https://moodle.example.org/lms/webservice/pluginfile.php/1/x/y/z.pdf",
        ),
    ],
)
def test_file_urls_are_normalized(url: str, expected: str) -> None:
    assert file_download_url(BASE, url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/lms/webservice/pluginfile.php/1/a/b/c.pdf",
        "https://moodle.example.org.evil.example/lms/webservice/pluginfile.php/1/a.pdf",
        "https://moodle.example.org/webservice/pluginfile.php/1/a/b/c.pdf",
        "https://moodle.example.org/other/webservice/pluginfile.php/1/a.pdf",
        "http://moodle.example.org/lms/webservice/pluginfile.php/1/a/b/c.pdf",
        "https://moodle.example.org:8443/lms/webservice/pluginfile.php/1/a.pdf",
        "https://u:p@moodle.example.org/lms/webservice/pluginfile.php/1/a.pdf",
        "https://moodle.example.org/lms/webservice/pluginfile.php/1/../../../admin",
        "https://moodle.example.org/lms/webservice/pluginfile.php/1/a%2f..%2fb.pdf",
        "https://moodle.example.org/lms/webservice/pluginfile.php/1/a%5cb.pdf",
        "https://moodle.example.org/lms/webservice/pluginfile.php/1/a%00.pdf",
        "https://moodle.example.org/lms/webservice/pluginfile.php/1/a%252e%252e",
        "https://moodle.example.org/lms/webservice/pluginfile.php/",
        "https://moodle.example.org/lms/tokenpluginfile.php/abc/1/a.pdf",
        "https://moodle.example.org/lms/webservice/rest/server.php",
        "https://moodle.example.org/lms/webservice/pluginfile.php/1//a.pdf",
        "https://moodle.example.org/lms/webservice/pluginfile.php/1/a.pdf#x",
        "javascript:alert(1)",
        "",
    ],
)
def test_foreign_or_unsafe_file_urls_are_refused(url: str) -> None:
    with pytest.raises(UnsafeURL):
        file_download_url(BASE, url)
