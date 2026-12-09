import io
import logging

import httpx
import pytest

from moodlebridge.errors import (
    AccessDenied,
    AuthenticationError,
    NotSupported,
    ProtocolError,
    RemoteError,
    TransportError,
)
from moodlebridge.siteurl import BaseURL
from moodlebridge.transport import Transport, clean_server_text, flatten, moodle_error
from tests.fakemoodle import BASE, TOKEN


def make(handler, **kw) -> Transport:  # type: ignore[no-untyped-def]
    return Transport(
        BaseURL(BASE),
        TOKEN,
        http_transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
        **kw,
    )


def test_flatten_bracket_notation() -> None:
    assert flatten({"courseids": [1, 2], "options": {"a": True, "b": "x"}}) == {
        "courseids[0]": "1",
        "courseids[1]": "2",
        "options[a]": "1",
        "options[b]": "x",
    }


@pytest.mark.parametrize("bad", [{"a": 1.5}, {"a": None}, {"a": {"b c": 1}}, {"a": object()}])
def test_flatten_rejects_unexpected_values(bad: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(ProtocolError):
        flatten(bad)


def test_call_posts_token_in_body_never_in_url() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    assert make(handler).call("core_webservice_get_site_info") == {"ok": True}
    (request,) = seen
    assert TOKEN not in str(request.url)
    assert f"wstoken={TOKEN}".encode() in request.content
    assert request.url.path == "/lms/webservice/rest/server.php"
    assert request.headers["user-agent"].startswith("MoodleBridge/")


@pytest.mark.parametrize(
    ("payload", "kind", "code"),
    [
        (
            {"exception": "x", "errorcode": "invalidtoken", "message": "Invalid token"},
            AuthenticationError,
            "token_rejected",
        ),
        (
            {
                "exception": "x",
                "errorcode": "accessexception",
                "message": "Access control exception",
            },
            AccessDenied,
            "accessexception",
        ),
        ({"exception": "x", "errorcode": "invalidfunction"}, NotSupported, "invalidfunction"),
        (
            {"exception": "x", "errorcode": "invalidrecord", "message": "Can't find data record"},
            RemoteError,
            "invalidrecord",
        ),
        ({"exception": "x", "errorcode": "<script>", "message": "m"}, RemoteError, "unknown"),
    ],
)
def test_moodle_errors_are_classified(payload: dict, kind: type, code: str) -> None:  # type: ignore[type-arg]
    with pytest.raises(kind) as info:
        make(lambda r: httpx.Response(200, json=payload)).call("f")
    assert info.value.code == code  # type: ignore[attr-defined]


def test_server_messages_are_sanitized_and_redacted() -> None:
    err = moodle_error(
        {"errorcode": "x", "message": f"bad\x1b[31m token={TOKEN} {TOKEN}\n" + "y" * 500}, TOKEN
    )
    assert TOKEN not in err.message
    assert "\x1b" not in err.message
    assert len(err.message) < 400
    assert clean_server_text(None) == ""


@pytest.mark.parametrize(
    ("response", "error", "code"),
    [
        (
            httpx.Response(302, headers={"Location": "https://evil.example"}),
            ProtocolError,
            "redirect_refused",
        ),
        (httpx.Response(401), AuthenticationError, "http_unauthorized"),
        (httpx.Response(403), AccessDenied, "http_forbidden"),
        (httpx.Response(404), RemoteError, "http_not_found"),
        (httpx.Response(500), TransportError, "unexpected_http_status"),
        (
            httpx.Response(200, text="<html>login</html>", headers={"Content-Type": "text/html"}),
            ProtocolError,
            "non_json_response",
        ),
        (
            httpx.Response(200, content=b"{bad", headers={"Content-Type": "application/json"}),
            ProtocolError,
            "malformed_json",
        ),
    ],
)
def test_http_failures(response: httpx.Response, error: type, code: str) -> None:
    with pytest.raises(error) as info:
        make(lambda r: response).call("f")
    assert info.value.code == code  # type: ignore[attr-defined]


def test_retries_transient_failures_then_succeeds() -> None:
    responses = [
        httpx.Response(503, headers={"Retry-After": "1"}),
        httpx.Response(429),
        httpx.Response(200, json=[1]),
    ]
    delays: list[float] = []
    t = Transport(
        BaseURL(BASE),
        TOKEN,
        http_transport=httpx.MockTransport(lambda r: responses.pop(0)),
        sleep=delays.append,
    )
    assert t.call("f") == [1]
    assert delays == [1.0, 1.0]


def test_gives_up_after_attempts_and_on_long_retry_after() -> None:
    with pytest.raises(TransportError, match="temporarily unavailable"):
        make(lambda r: httpx.Response(503)).call("f")
    with pytest.raises(TransportError, match="rate limiting"):
        make(lambda r: httpx.Response(429, headers={"Retry-After": "3600"})).call("f")


def test_network_errors_never_expose_the_url() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed for {request.url}")

    with pytest.raises(TransportError) as info:
        make(boom).call("f")
    assert TOKEN not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_response_size_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    from moodlebridge import transport as t

    monkeypatch.setattr(t, "MAX_JSON_BYTES", 10)
    with pytest.raises(ProtocolError, match="too large"):
        make(lambda r: httpx.Response(200, json={"a": "x" * 100})).call("f")


def test_download_streams_and_bounds_size() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["token"] == TOKEN
        return httpx.Response(200, content=b"x" * 100, headers={"Content-Type": "application/pdf"})

    sink = io.BytesIO()
    assert (
        make(handler).download(f"{BASE}/webservice/pluginfile.php/1/a/b/c.pdf", sink, max_bytes=100)
        == 100
    )
    assert sink.getvalue() == b"x" * 100
    with pytest.raises(ProtocolError, match="limit"):
        make(handler).download(
            f"{BASE}/webservice/pluginfile.php/1/a/b/c.pdf", io.BytesIO(), max_bytes=99
        )


def test_download_detects_moodle_json_errors_but_keeps_json_files() -> None:
    error = httpx.Response(200, json={"error": "Invalid token", "errorcode": "invalidtoken"})
    with pytest.raises(AuthenticationError):
        make(lambda r: error).download(
            f"{BASE}/webservice/pluginfile.php/1/a.json", io.BytesIO(), max_bytes=1000
        )
    big_json = b'{"data": "' + b"y" * 100_000 + b'"}'
    sink = io.BytesIO()
    make(
        lambda r: httpx.Response(
            200, content=big_json, headers={"Content-Type": "application/json"}
        )
    ).download(f"{BASE}/webservice/pluginfile.php/1/a.json", sink, max_bytes=10**6)
    assert sink.getvalue() == big_json


def test_download_retry_restarts_the_file() -> None:
    responses = [httpx.Response(503), httpx.Response(200, content=b"complete")]
    sink = io.BytesIO()
    make(lambda r: responses.pop(0)).download(
        f"{BASE}/webservice/pluginfile.php/1/a", sink, max_bytes=100
    )
    assert sink.getvalue() == b"complete"


def test_http_library_logs_are_redacted(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("httpx")
    with caplog.at_level(logging.INFO, logger="httpx"):
        logger.warning("HTTP Request: GET https://x/pluginfile.php?token=%s", TOKEN)
    assert TOKEN not in caplog.text
    assert "token=[redacted]" in caplog.text


def test_tls_uses_the_os_trust_store_and_checks_ca_files(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import truststore

    from moodlebridge.errors import TransportError
    from moodlebridge.transport import ssl_context

    assert isinstance(ssl_context(None), truststore.SSLContext)
    bad = tmp_path / "ca.pem"
    bad.write_text("not a certificate")
    with pytest.raises(TransportError, match="could not be loaded"):
        ssl_context(bad)
