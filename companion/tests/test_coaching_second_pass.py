"""close-day's second pass: the coaching keeps coming after the day is closed,
with a small bar in the coaching section, on the closed day and on the next
day the builder opened meanwhile."""
from datetime import date, datetime, timedelta, timezone

import pytest

TODAY = date.today()


@pytest.fixture
def setup(tmp_path):
    from companion.server import create_app
    vault = tmp_path / "vault"
    (vault / "01-daily").mkdir(parents=True)
    (vault / "30-habits").mkdir(parents=True)
    app = create_app(str(vault))
    app.config["TESTING"] = True
    return app.test_client(), vault


def _write(vault, day, fm, body=""):
    (vault / "01-daily" / f"{day.isoformat()}.md").write_text(
        f"---\n{fm}---\n{body}## Morning Check-in\n### My Top 3\n1. [ ] Alpha\n")


def _since(minutes_ago=1):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()


def _coaching(client, day):
    return client.get(f"/coaching?date={day.isoformat()}").get_data(as_text=True)


def test_the_closed_day_shows_the_bar_while_coaching_is_written(setup):
    client, vault = setup
    _write(vault, TODAY, f'status: closed\ncoaching_step: reading\ncoaching_since: "{_since()}"\n')
    html = _coaching(client, TODAY)
    assert "nsls-coaching-bar" in html and "width: 40%" in html
    assert "Checking your email, Slack, meetings and Claude chats" in html
    assert "data-also" not in html  # its own note: no second day to watch


def test_the_next_day_shows_the_bar_from_the_day_just_closed(setup):
    client, vault = setup
    yesterday, today = TODAY - timedelta(days=1), TODAY
    _write(vault, yesterday, f'status: closed\ncoaching_step: writing\ncoaching_since: "{_since()}"\n')
    _write(vault, today, "status: planning\n")
    html = _coaching(client, today)
    assert "width: 80%" in html and "Writing your coaching" in html
    assert "Last night's close is still working on this." in html
    assert f'data-also="{yesterday.isoformat()}"' in html


def test_an_unclosed_day_in_between_does_not_hide_it(setup):
    # Closing Monday on Wednesday opens Wednesday; Tuesday was never closed.
    client, vault = setup
    mon, tue, wed = TODAY - timedelta(days=2), TODAY - timedelta(days=1), TODAY
    _write(vault, mon, f'status: closed\ncoaching_step: reading\ncoaching_since: "{_since()}"\n')
    _write(vault, tue, "status: active\n")
    html = _coaching(client, wed)
    assert f'data-also="{mon.isoformat()}"' in html and "nsls-coaching-bar" in html


def test_only_the_nearest_closed_day_counts(setup):
    client, vault = setup
    two_ago, yesterday = TODAY - timedelta(days=2), TODAY - timedelta(days=1)
    _write(vault, two_ago, f'status: closed\ncoaching_step: reading\ncoaching_since: "{_since()}"\n')
    _write(vault, yesterday, "status: closed\n")  # its coaching already landed
    assert "nsls-coaching-bar" not in _coaching(client, TODAY)


def test_a_second_pass_that_died_says_how_to_restart_it(setup):
    client, vault = setup
    _write(vault, TODAY, f'status: closed\ncoaching_step: reading\ncoaching_since: "{_since(45)}"\n')
    html = _coaching(client, TODAY)
    assert "nsls-coaching-bar" not in html
    assert "Didn't finish" in html and "finish my coaching" in html


def test_no_since_time_counts_as_died(setup):
    client, vault = setup
    _write(vault, TODAY, "status: closed\ncoaching_step: queued\n")
    assert "Didn't finish" in _coaching(client, TODAY)


def test_nothing_coming_shows_no_bar(setup):
    client, vault = setup
    _write(vault, TODAY, "status: closed\n")
    html = _coaching(client, TODAY)
    assert "nsls-coaching-bar" not in html and "<details" not in html


def test_coaching_already_there_stays_visible_under_the_bar(setup):
    client, vault = setup
    body = "## Coaching\n<!-- from: this morning -->\n- Plan the HubSpot block first.\n\n"
    _write(vault, TODAY, f'status: closed\ncoaching_step: writing\ncoaching_since: "{_since()}"\n', body)
    html = _coaching(client, TODAY)
    assert "nsls-coaching-bar" in html and "Plan the HubSpot block first." in html


def test_a_line_in_capitals_is_a_heading(setup):
    client, vault = setup
    body = ("## Coaching\n<!-- from: tonight's close -->\nEXTRA STUFF YOU GOT DONE\n\n"
            "- Answered Brandon on the logging bucket (Slack, 2:05 PM)\n\n")
    _write(vault, TODAY, "status: closed\n", body)
    html = _coaching(client, TODAY)
    assert '<p class="nsls-coaching-kicker">EXTRA STUFF YOU GOT DONE</p>' in html


def test_a_short_capital_word_is_not_a_heading(setup):
    client, vault = setup
    body = "## Coaching\n<!-- from: tonight's close -->\nOK\n\n2026\n\n"
    _write(vault, TODAY, "status: closed\n", body)
    html = _coaching(client, TODAY)
    assert "nsls-coaching-kicker" not in html and "<p>OK</p>" in html
