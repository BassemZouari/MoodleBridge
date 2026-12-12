import os
from collections.abc import Callable
from pathlib import Path

import pytest

from moodlebridge import auth
from moodlebridge import config as config_module
from moodlebridge import transport as transport_module
from moodlebridge.config import Config
from tests.conftest import MemoryStore
from tests.fakemoodle import BASE, TOKEN, USER_ID, FakeMoodle

Run = Callable[..., tuple[int, str, str]]
RunJson = Callable[..., object]


def test_version_and_help(run: Run) -> None:
    with pytest.raises(SystemExit):
        run("--version")


def test_no_site_configured(run: Run) -> None:
    code, _, err = run("courses")
    assert code == 1
    assert "moodlebridge site add" in err


def test_site_add_checks_the_site(
    run: Run, fake: FakeMoodle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", fake.transport)
    code, out, err = run("site", "add", "uni", "moodle.example.test/lms/login/index.php")
    assert code == 0, err
    assert "Example University" in out
    cfg = config_module.load()
    assert cfg.sites["uni"].url.value == BASE
    assert cfg.default_site == "uni"


def test_site_add_rejects_wrong_wwwroot(
    run: Run, fake: FakeMoodle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", fake.transport)
    fake.reported_wwwroot = "https://www.moodle.example.test/lms"
    code, _, err = run("site", "add", "uni", BASE)
    assert code == 1
    assert "https://www.moodle.example.test/lms" in err
    assert config_module.load().sites == {}
    code, _, err = run("site", "add", "uni", BASE + "/sub")
    assert code == 1
    assert "did not answer like a Moodle site" in err


def test_site_add_without_check_and_list_and_remove(
    run: Run, run_json: RunJson, store: MemoryStore
) -> None:
    assert run("site", "add", "a", "https://a.example.org", "--no-check")[0] == 0
    assert run("site", "add", "b", "https://b.example.org", "--no-check", "--default")[0] == 0
    sites = run_json("site", "list")
    assert [(s["site"], s["default"], s["logged_in"]) for s in sites] == [
        ("a", False, "no"),
        ("b", True, "no"),
    ]  # type: ignore[union-attr,index]
    assert run("site", "default", "a")[0] == 0
    assert config_module.load().default_site == "a"
    code, out, _ = run("site", "remove", "a")
    assert code == 0
    assert config_module.load().site().alias == "b"


def test_login_with_token_verifies_and_records_account(
    run: Run, store: MemoryStore, fake: FakeMoodle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", fake.transport)
    run("site", "add", "uni", BASE)
    monkeypatch.setattr(auth, "require_terminal", lambda: None)
    monkeypatch.setattr(auth, "hidden_input", lambda prompt: TOKEN)
    code, out, err = run("login", "--method", "token")
    assert code == 0, err
    assert "Sam Student" in out
    assert TOKEN not in out + err
    assert config_module.load().sites["uni"].user_id == USER_ID
    assert next(iter(store.tokens.values())) == TOKEN


def test_login_with_rejected_token_stores_nothing(
    run: Run, store: MemoryStore, fake: FakeMoodle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", fake.transport)
    run("site", "add", "uni", BASE)
    monkeypatch.setattr(auth, "require_terminal", lambda: None)
    monkeypatch.setattr(auth, "hidden_input", lambda prompt: "a" * 32)
    code, _, err = run("login", "--method", "token")
    assert code == 3
    assert "rejected" in err
    assert store.tokens == {}


def test_login_with_password(
    run: Run, store: MemoryStore, fake: FakeMoodle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport_module, "DEFAULT_TRANSPORT", fake.transport)
    run("site", "add", "uni", BASE)
    monkeypatch.setattr(auth, "require_terminal", lambda: None)
    monkeypatch.setattr(auth, "hidden_input", lambda prompt: fake.password)
    code, _, err = run("login", "--method", "password", "--username", "student1")
    assert code == 0, err
    assert store.tokens


def test_login_refuses_non_terminal(run: Run, configured: Config) -> None:
    code, _, err = run("login", "--method", "token")
    assert code == 1
    assert "interactive terminal" in err


def test_logout(run: Run, configured: Config, store: MemoryStore) -> None:
    code, out, _ = run("logout")
    assert code == 0
    assert store.tokens == {}
    assert "Security keys" in out


@pytest.mark.usefixtures("configured")
class TestReadCommands:
    def test_whoami(self, run: Run) -> None:
        code, out, _ = run("whoami")
        assert code == 0
        assert "Sam Student" in out and "4.5.16" in out

    def test_doctor(self, run_json: RunJson, fake: FakeMoodle) -> None:
        fake.functions(["core_webservice_get_site_info", "core_enrol_get_users_courses"])
        data = run_json("doctor")
        assert data["features"]["courses"] is True  # type: ignore[index]
        assert data["features"]["grades"] is False  # type: ignore[index]

    def test_courses(self, run: Run, run_json: RunJson) -> None:
        code, out, _ = run("courses")
        assert "Algorithms & Data" in out and "Archived" not in out
        assert len(run_json("courses", "--all")) == 3  # type: ignore[arg-type]

    def test_course_by_name(self, run_json: RunJson, fake: FakeMoodle) -> None:
        sections = run_json("contents", "networks")
        assert fake.calls[-1] == ("core_course_get_contents", {"courseid": "102"})
        assert isinstance(sections, list)

    def test_ambiguous_course_name(self, run: Run) -> None:
        code, _, err = run("contents", "a")
        assert code == 1
        assert "several courses" in err

    def test_files_and_read(self, run: Run, run_json: RunJson) -> None:
        files = run_json("files", "101")
        assert [f["name"] for f in files] == ["syllabus.pdf", "intro.txt", "deep.txt"]  # type: ignore[index,union-attr]
        code, out, _ = run("read", files[1]["url"])  # type: ignore[index]
        assert code == 0
        assert out.strip() == "hello sorted"

    def test_assignments_deadlines_grades(self, run: Run, run_json: RunJson) -> None:
        assert run_json("assignments", "--course", "ALG")[0]["name"] == "Exercise 1"  # type: ignore[index]
        code, out, _ = run("deadlines", "--days", "30")
        assert code == 0 and "Exercise 1" in out and "Add submission" in out
        code, out, _ = run("submission", "8")
        assert "18.00 / 20.00" in out and "Good work." in out
        code, out, _ = run("grades")
        assert "Algorithms & Data" in out
        assert run_json("grades", "-c", "101")["items"][0]["grade"] == "18.00"  # type: ignore[index]

    def test_forums(self, run: Run) -> None:
        code, out, _ = run("announcements", "101")
        assert "Room change" in out
        code, out, _ = run("forums", "101")
        assert "Q&A" in out
        code, out, _ = run("discussions", "6")
        assert "Welcome" in out
        code, out, _ = run("discussion", "8")
        assert "Thanks!" in out

    def test_pages_notifications_quizzes_search(self, run: Run) -> None:
        assert "Reading list" in run("pages", "101")[1]
        assert "Sedgewick" in run("pages", "101", "--module", "24")[1]
        assert run("pages", "101", "--module", "999")[0] == 1
        assert "1 unread" in run("notifications")[1]
        assert "Quiz 1" in run("quizzes")[1]
        assert "Machine Learning" in run("search", "machine")[1]

    def test_download_and_sync(self, run: Run, tmp_path: Path) -> None:
        url = f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt"
        code, _, err = run("download", url, "-o", str(tmp_path))
        assert code == 0, err
        assert (tmp_path / "intro.txt").read_bytes() == b"hello sorted"
        assert run("download", url, "-o", str(tmp_path))[0] == 1
        assert run("download", url, "-o", str(tmp_path), "--force")[0] == 0
        code, out, _ = run("sync", "101", str(tmp_path / "alg"))
        assert code == 0
        assert "3 downloaded" in out

    @pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
    def test_download_ignores_planted_part_symlink(self, run: Run, tmp_path: Path) -> None:
        victim = tmp_path / "victim.txt"
        victim.write_text("keep me")
        out = tmp_path / "out"
        out.mkdir()
        (out / "intro.txt.part").symlink_to(victim)
        url = f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt"
        code, _, err = run("download", url, "-o", str(out))
        assert code == 0, err
        assert victim.read_text() == "keep me"
        assert (out / "intro.txt").read_bytes() == b"hello sorted"

    def test_download_leaves_no_partial_files(self, run: Run, tmp_path: Path) -> None:
        out = tmp_path / "out"
        url = f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt"
        assert run("download", url, "-o", str(out))[0] == 0
        assert sorted(p.name for p in out.iterdir()) == ["intro.txt"]
        missing = f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/missing.txt"
        assert run("download", missing, "-o", str(out))[0] != 0
        assert sorted(p.name for p in out.iterdir()) == ["intro.txt"]

    def test_errors_are_concise_and_json_errors_on_stderr(self, run: Run, fake: FakeMoodle) -> None:
        fake.token = "x" * 32
        code, out, err = run("--json", "courses")
        assert code == 3
        assert out == ""
        assert '"error": "token_rejected"' in err
        assert "Traceback" not in err

    def test_site_option_after_command(self, run: Run) -> None:
        code, _, err = run("courses", "--site", "missing")
        assert code == 1
        assert "Unknown site" in err


def test_mcp_config_snippet(run: Run) -> None:
    code, out, _ = run("mcp-config", "--site", "uni")
    assert code == 0
    assert '"args"' in out and '"mcp"' in out


def test_table_never_cuts_the_last_column(capsys: pytest.CaptureFixture[str]) -> None:
    from moodlebridge.cli import table

    url = "https://moodle.example.test/webservice/pluginfile.php/" + "x" * 80 + "/file.pdf"
    table([("n" * 70, url)], ["NAME", "URL"])
    out = capsys.readouterr().out
    assert url in out
    assert "n" * 59 + "…" in out


def test_site_add_again_keeps_the_account_binding(run: Run, configured: Config) -> None:
    before = config_module.load().sites["uni"]
    assert before.user_id is not None
    assert run("site", "add", "uni", BASE, "--no-check")[0] == 0
    assert config_module.load().sites["uni"] == before


def test_local_io_errors_are_reported_without_traceback(
    run: Run, configured: Config, tmp_path: Path
) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    url = f"{BASE}/webservice/pluginfile.php/31/mod_folder/content/0/intro.txt"
    code, _, err = run("download", url, "-o", str(blocker))
    assert code == 1
    assert err.startswith("error: ")
    assert "Traceback" not in err


@pytest.mark.usefixtures("configured")
def test_calendar_export(run: Run, tmp_path: Path) -> None:
    destination = tmp_path / "deadlines.ics"
    code, out, err = run("calendar", str(destination), "--days", "30", "-c", "101")
    assert code == 0, err
    assert "1 event)" in out
    data = destination.read_bytes()
    assert b"SUMMARY:Exercise 1\r\n" in data
    assert TOKEN.encode() not in data
    code, _, err = run("calendar", str(destination))
    assert code == 1 and "already exists" in err
    assert destination.read_bytes() == data


@pytest.mark.usefixtures("configured")
def test_calendar_invalid_days_no_output(run: Run, tmp_path: Path) -> None:
    destination = tmp_path / "invalid.ics"
    code, _, _ = run("calendar", str(destination), "--days", "0")
    assert code != 0
    assert not destination.exists()


@pytest.mark.usefixtures("configured")
def test_calendar_empty_result(
    run_json: RunJson, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from moodlebridge.client import MoodleClient

    monkeypatch.setattr(MoodleClient, "deadlines", lambda self, **kwargs: [])
    destination = tmp_path / "empty.ics"
    assert run_json("calendar", str(destination)) == {"path": None, "events": 0}
    assert not destination.exists()


@pytest.mark.usefixtures("configured")
def test_calendar_publication_failure(
    run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args):
        raise OSError("synthetic publication failure")

    monkeypatch.setattr(os, "rename" if os.name == "nt" else "link", fail)
    destination = tmp_path / "failed.ics"
    code, _, err = run("calendar", str(destination))
    assert code == 1 and "synthetic publication failure" in err
    assert not destination.exists()
    assert list(tmp_path.glob(".moodlebridge-calendar-*.part")) == []
