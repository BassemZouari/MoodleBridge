"""Exercise the installed MoodleBridge wheel with an independent calendar app."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from moodlebridge.calendar import render_calendar
from moodlebridge.models import Deadline

KHAL = ["uvx", "--from", "khal==0.14.1", "--python", "3.12", "khal"]


def run_khal(config: Path, *args: str) -> str:
    result = subprocess.run(
        [*KHAL, "-c", str(config), "--no-color", *args],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    if result.returncode:
        raise RuntimeError(f"khal exit {result.returncode}:\n{result.stdout}\n{result.stderr}")
    return result.stdout


def read_events(config: Path) -> list[dict[str, Any]]:
    result = run_khal(
        config,
        "list",
        "--json",
        "uid",
        "--json",
        "title",
        "--json",
        "start-long",
        "2030-02-01",
        "2030-02-04",
    )
    return parse_events(result)


def parse_events(output: str) -> list[dict[str, Any]]:
    # khal can print a separate JSON array for each day, not one array
    # covering the entire requested date range.
    events: list[dict[str, Any]] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        group = json.loads(line)
        if not isinstance(group, list) or not all(isinstance(item, dict) for item in group):
            raise AssertionError(f"Expected a JSON event array, got {group!r}")
        events.extend(group)
    return events


def main() -> None:
    stamp = datetime(2030, 1, 31, 12, tzinfo=UTC)
    first = Deadline(
        event_id=1,
        name="Exercise; \u00e4, " + "\u03b1" * 50,
        course_id=101,
        course_name="Synthetic course",
        activity="assign",
        due=datetime(2030, 2, 1, 10, 30, tzinfo=UTC),
        overdue=False,
        actionable=True,
        action="Submit",
        url="https://example.test/mod/assign/view.php?id=23",
    )
    second = replace(
        first, event_id=2, name="Quiz", activity="quiz", due=first.due + timedelta(days=1)
    )
    with TemporaryDirectory(prefix="moodlebridge-calendar-") as directory:
        root = Path(directory)
        calendar = root / "events"
        calendar.mkdir()
        config = root / "khal.conf"
        config.write_text(
            f"[calendars]\n[[test]]\npath = {calendar}\n"
            "[locale]\nlocal_timezone = UTC\ndefault_timezone = UTC\n"
            "longdateformat = %Y-%m-%d\nlongdatetimeformat = %Y-%m-%d %H:%M\n"
            "timeformat = %H:%M\n"
            f"[sqlite]\npath = {root / 'cache.db'}\n",
            encoding="utf-8",
        )
        source = root / "deadlines.ics"
        source.write_bytes(
            render_calendar([first, second], site="https://example.test", user_id=42, stamp=stamp)
        )
        run_khal(config, "import", "-a", "test", "--batch", str(source))
        before = read_events(config)
        assert len(before) == 2, before
        by_title = {item["title"]: item for item in before}
        assert set(by_title) == {first.name, second.name}, before
        assert by_title[first.name]["start-long"] == "2030-02-01 10:30", before
        assert by_title[second.name]["start-long"] == "2030-02-02 10:30", before
        assert len({item["uid"] for item in before}) == 2
        updated = replace(first, name="Updated exercise", due=first.due + timedelta(hours=2))
        source.write_bytes(
            render_calendar(
                [updated, second],
                site="https://example.test",
                user_id=42,
                stamp=stamp + timedelta(hours=1),
            )
        )
        run_khal(config, "import", "-a", "test", "--batch", str(source))
        after = read_events(config)
        assert len(after) == 2, after
        by_uid = {item["uid"]: item for item in after}
        assert set(by_uid) == {item["uid"] for item in before}, after
        changed = by_uid[by_title[first.name]["uid"]]
        assert changed["title"] == updated.name, changed
        assert changed["start-long"] == "2030-02-01 12:30", changed
        assert by_uid[by_title[second.name]["uid"]]["title"] == second.name
        print("Calendar interoperability passed: two events, Unicode, UTC, stable UID update.")


if __name__ == "__main__":
    main()
