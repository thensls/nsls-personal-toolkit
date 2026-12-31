"""The bare address stays on a day until it's closed, not until midnight."""
from datetime import date, timedelta

import pytest

from companion.server import create_app


def _day(back):
    return (date.today() - timedelta(days=back)).isoformat()


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "01-daily").mkdir()
    (tmp_path / "30-habits").mkdir()
    (tmp_path / "30-habits" / "habits.md").write_text("# Daily Habits\n\n## Active\n")
    return tmp_path


def _note(vault, back, status):
    (vault / "01-daily" / f"{_day(back)}.md").write_text(
        f"---\nstatus: {status}\n---\n# Note\n\n## Morning Check-in\n\n### My Top 3\n1. [ ] Ship it\n"
    )


def _get(vault, url="/"):
    return create_app(vault_path=vault).test_client().get(url)


def test_stays_on_a_day_that_was_never_closed(vault):
    _note(vault, 1, "active")
    r = _get(vault)
    assert r.status_code == 302
    assert f"date={_day(1)}" in r.headers["Location"]


def test_keeps_the_other_parts_of_the_address(vault):
    _note(vault, 1, "active")
    loc = _get(vault, "/?mode=coach-morning").headers["Location"]
    assert "mode=coach-morning" in loc and f"date={_day(1)}" in loc


def test_looks_past_a_day_that_was_only_planned(vault):
    _note(vault, 3, "active")
    _note(vault, 1, "planning")
    assert f"date={_day(3)}" in _get(vault).headers["Location"]


@pytest.mark.parametrize("notes", [
    [],
    [(1, "closed")],
    [(1, "closed"), (2, "active")],
    [(1, "planning")],
    [(0, "planning"), (1, "active")],
    [(0, "active"), (1, "active")],
])
def test_otherwise_shows_today(vault, notes):
    for back, status in notes:
        _note(vault, back, status)
    assert _get(vault).status_code == 200


def test_an_address_with_a_date_is_left_alone(vault):
    _note(vault, 1, "active")
    assert _get(vault, f"/?date={_day(0)}").status_code == 200


@pytest.mark.parametrize("later", [
    "# Note\n\n### My Top 3\n1. [ ] Later work\n",
    "# Note\n\n## Insight Reflection\nDone.\n",
    "---\nstatus: active\n---\n\n## Insight Reflection\nDone.\n",
])
def test_a_later_worked_day_stops_the_search(vault, later):
    _note(vault, 5, "active")
    (vault / "01-daily" / f"{_day(1)}.md").write_text(later)
    assert _get(vault).status_code == 200


def test_looks_past_a_day_that_was_only_seeded(vault):
    _note(vault, 2, "active")
    (vault / "01-daily" / f"{_day(1)}.md").write_text("### AI Suggested: Top 3\n1. Idea\n")
    assert f"date={_day(2)}" in _get(vault).headers["Location"]


def test_an_odd_address_does_not_break_the_page(vault):
    _note(vault, 1, "active")
    r = _get(vault, "/?endpoint=x&date=")
    assert r.status_code == 302 and f"date={_day(1)}" in r.headers["Location"]


def test_an_unreadable_older_note_shows_today(vault):
    _note(vault, 20, "active")
    (vault / "01-daily" / f"{_day(15)}.md").write_bytes(b"\xff\xfe\x00bad")
    assert _get(vault).status_code == 200
