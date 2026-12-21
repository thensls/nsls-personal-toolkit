"""Plan-your-day: a suggestion's line can be edited, and long lines work."""
from datetime import date

import pytest


@pytest.fixture
def client_with_today(tmp_path):
    from companion.server import create_app
    vault = tmp_path / "vault"
    (vault / "01-daily").mkdir(parents=True)
    (vault / "30-habits").mkdir(parents=True)
    app = create_app(str(vault))
    app.config["TESTING"] = True
    return app.test_client(), vault


def _note(vault):
    return vault / "01-daily" / f"{date.today().isoformat()}.md"


NOTE = ("## Morning Check-in\n"
        "### AI Suggested: Top 3\n"
        "1. Write the page (plan #3) <!--e:1.5-->\n"
        "2. Call Sam\n"
        "### Done\n- Call Sam\n"
        "### My Top 3\n1. [ ]\n2. [ ]\n3. [ ]\n### Bonus\n")


def test_edit_rewrites_the_line_and_keeps_its_estimate(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    resp = client.post("/set-suggestion",
                       data={"old": "Write the page (plan #3)", "text": "Check the page numbers"})
    assert resp.status_code == 200
    assert '>Check the page numbers</textarea>' in resp.get_data(as_text=True)
    md = _note(vault).read_text()
    assert "1. Check the page numbers <!--e:1.5-->\n" in md
    assert "Write the page" not in md


def test_edit_carries_a_done_mark_to_the_new_title(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    assert client.post("/set-suggestion",
                       data={"old": "Call Sam", "text": "Call Sam about Friday"}).status_code == 200
    md = _note(vault).read_text()
    assert "2. Call Sam about Friday\n" in md and "- Call Sam about Friday" in md
    assert "- Call Sam\n" not in md


def test_spaced_dash_in_a_new_title_is_kept_as_text(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    html = client.post("/set-suggestion",
                       data={"old": "Call Sam", "text": "Call Sam — about Friday"}).get_data(as_text=True)
    assert '>Call Sam, about Friday</textarea>' in html


def test_edit_refuses_a_line_that_is_not_in_todays_suggestions(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    resp = client.post("/set-suggestion", data={"old": "Not here", "text": "Anything"})
    assert resp.status_code == 409
    assert _note(vault).read_text() == NOTE


def test_blank_edit_is_refused(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    assert client.post("/set-suggestion", data={"old": "Call Sam", "text": "  "}).status_code == 400


def test_a_long_suggestion_can_be_taken(client_with_today):
    """Open-day's cited lines run past 256 characters; the buttons must work."""
    client, vault = client_with_today
    long = "Decide where files run (" + "evidence " * 35 + "end)"
    assert 256 < len(long) <= 500
    _note(vault).write_text(NOTE.replace("2. Call Sam\n", f"2. {long}\n"))
    assert client.post("/move-item", data={"text": long, "from": "pool", "to": "top_3"}).status_code == 200
    assert f"1. [ ] {long}" in _note(vault).read_text()
    assert client.post("/plan-action", data={"text": long, "action": "defer"}).status_code == 200
    assert client.post("/plan-action", data={"text": "x" * 501, "action": "defer"}).status_code == 400


def test_edit_keeps_the_hidden_context_and_leaves_end_of_day_alone(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE.replace("2. Call Sam\n", "2. Call Sam — he asked Dec 17 <!--e:0.5-->\n")
                            + "## End of Day\n### AI Suggested: Tomorrow's Top 3\n1. Call Sam — tomorrow\n")
    assert client.post("/set-suggestion", data={"old": "Call Sam", "text": "Ring Sam"}).status_code == 200
    md = _note(vault).read_text()
    assert "2. Ring Sam — he asked Dec 17 <!--e:0.5-->\n" in md
    assert "1. Call Sam — tomorrow\n" in md


def test_edit_refuses_a_title_another_suggestion_has(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    resp = client.post("/set-suggestion", data={"old": "Call Sam", "text": "write the page"})
    assert resp.status_code == 409
    assert _note(vault).read_text() == NOTE


def test_bracketed_title_keeps_its_done_mark(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    html = client.post("/set-suggestion",
                       data={"old": "Call Sam", "text": "[[Weekly review]]"}).get_data(as_text=True)
    assert ">Weekly review</textarea>" in html
    assert "- Weekly review\n" in _note(vault).read_text()


def test_title_the_page_would_hide_is_refused(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE)
    assert client.post("/set-suggestion", data={"old": "Call Sam", "text": "Task list tidy"}).status_code == 400


def test_typed_set_aside_task_is_read_only(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE + "### Deferred\n- My own typed task\n")
    html = client.get("/").get_data(as_text=True)
    box = html[html.index("My own typed task</textarea>") - 600:html.index("My own typed task</textarea>")]
    assert "readonly" in box.split("<textarea")[-1]


def test_edit_refuses_a_title_already_in_top_3(client_with_today):
    client, vault = client_with_today
    note = NOTE.replace("### My Top 3\n1. [ ]", "### My Top 3\n1. [ ] Ship it")
    _note(vault).write_text(note)
    assert client.post("/set-suggestion", data={"old": "Call Sam", "text": "Ship it"}).status_code == 409
    assert _note(vault).read_text() == note


def test_priority_tag_follows_the_new_title(client_with_today):
    client, vault = client_with_today
    _note(vault).write_text(NOTE + "### Priorities served\n- Call Sam — serves → Grow members (on track)\n")
    html = client.post("/set-suggestion", data={"old": "Call Sam", "text": "Ring Sam"}).get_data(as_text=True)
    assert "- Ring Sam — serves → Grow members (on track)\n" in _note(vault).read_text()
    assert "Grow members" in html
