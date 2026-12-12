from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from moodlebridge.calendar import render_calendar
from moodlebridge.models import Deadline

STAMP = datetime(2026, 12, 12, 10, tzinfo=UTC)
SITE = "https://example.test/moodle"


def deadline(**changes):
    item = Deadline(
        event_id=1,
        name="Exercise",
        course_id=101,
        course_name="Algorithms",
        activity="assign",
        due=STAMP + timedelta(days=1),
        overdue=False,
        actionable=True,
        action="Submit",
        url=SITE + "/mod/assign/view.php?id=23",
    )
    return replace(item, **changes)


def render(*items, site=SITE, user_id=42, stamp=STAMP):
    return render_calendar(items, site=site, user_id=user_id, stamp=stamp)


def uid(data):
    return next(line for line in data.split(b"\r\n") if line.startswith(b"UID:"))


def test_calendar_structure_utc_and_no_source_url():
    data = render(deadline(due=datetime(2026, 12, 13, 12, tzinfo=timezone(timedelta(hours=2)))))
    assert data.startswith(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert data.endswith(b"END:VEVENT\r\nEND:VCALENDAR\r\n")
    assert b"DTSTART:20261213T100000Z\r\n" in data
    assert b"DTSTAMP:20261212T100000Z\r\n" in data
    assert b"SUMMARY:Exercise\r\nDESCRIPTION:Algorithms\r\n" in data
    assert b"DURATION:PT1M\r\nTRANSP:TRANSPARENT\r\n" in data
    assert SITE.encode() not in data
    assert b"\n" not in data.replace(b"\r\n", b"")


def test_escape_injection_and_unicode_folding():
    title = "\u00e4\U0001f642" * 50 + "\r\nATTACH:https://bad.test;\\,\x00"
    data = render(deadline(name=title))
    lines = data.split(b"\r\n")
    assert all(len(line) <= 75 for line in lines)
    for line in lines:
        line.decode("utf-8")
    unfolded = data.replace(b"\r\n ", b"").decode()
    assert "SUMMARY:" + "\u00e4\U0001f642" * 50 + r"\nATTACH:https://bad.test\;\\\," in unfolded
    assert "\r\nATTACH:" not in unfolded
    assert "\x00" not in unfolded


def test_uid_stability_and_account_site_scope():
    item = deadline()
    original = uid(render(item))
    assert uid(render(replace(item, due=item.due + timedelta(days=1), name="Renamed"))) == original
    assert uid(render(item, stamp=STAMP + timedelta(days=1))) == original
    assert uid(render(item, user_id=43)) != original
    assert uid(render(item, site=SITE + "/other")) != original
    assert uid(render(replace(item, event_id=2))) != original


def test_fallback_uid_distinguishes_activities():
    a = deadline(event_id=0)
    b = replace(a, url=SITE + "/mod/assign/view.php?id=24")
    assert uid(render(a)) != uid(render(b))
    assert uid(render(a)) == uid(render(replace(a, due=a.due + timedelta(days=1))))


def test_empty_and_naive_time():
    with pytest.raises(ValueError, match="at least one event"):
        render()
    with pytest.raises(ValueError, match="timezone-aware"):
        render(deadline(due=STAMP.replace(tzinfo=None)))
