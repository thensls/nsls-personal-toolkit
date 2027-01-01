"""A deleted task stays deleted: past seven days, and in new words."""

import importlib.util
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from companion.server import _recent_dispositions, create_app

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "settled.py"
spec = importlib.util.spec_from_file_location("settled_under_test", SCRIPT)
settled = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settled)

TODAY = date.today()


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    (v / "01-daily").mkdir(parents=True)
    (v / "30-habits").mkdir()
    (v / "30-habits" / "habits.md").write_text("# Daily Habits\n\n## Active\n")
    (v / "30-habits" / "log.md").write_text("# Daily habit log\n")
    return v


def note(vault, back, body):
    day = (TODAY - timedelta(days=back)).isoformat()
    (vault / "01-daily" / f"{day}.md").write_text(
        f"---\nstatus: active\n---\n# Day\n\n## Morning Check-in\n\n{body}\n", encoding="utf-8")


def check(vault, line):
    return settled.match(line, settled.settled(vault, TODAY))


def test_reworded_suggestion_matches_by_pull_request(vault):
    note(vault, 1, "### Deleted\n- Review Jenna's roster pagination PR (employee-profiles#174, since Sep 25)")
    how, entry = check(vault, "Look at the paging change — employee-profiles#174: still open")
    assert how == "ref" and entry["kind"] == "DELETED"


def test_reworded_suggestion_matches_by_words(vault):
    note(vault, 1, "### Deleted\n- Ask Jenna who turned lookups back on")
    assert check(vault, "Ask Jenna who turned HubSpot record lookups back on")[0] == "words"
    assert check(vault, "Ask Jenna about the year-end page") is None


def test_reference_is_found_in_the_suggestion_the_deletion_came_from(vault):
    note(vault, 1, "### AI Suggested: Waiting on others\n"
                   "1. Kevin: merge the sync fix — builder-toolkit#372\n\n"
                   "### Deleted\n- Kevin: merge the sync fix")
    url = "Nudge on https://github.com/thensls/builder-toolkit/pull/372"
    assert check(vault, url)[0] == "ref"
    assert check(vault, "Nudge on builder-toolkit#37") is None


def test_deletion_outlasts_a_week_but_done_does_not_outlast_a_month(vault):
    note(vault, 200, "### Deleted\n- Paint the shed")
    note(vault, 31, "### Done\n- Send the invoice")
    assert check(vault, "Paint the shed")[0] == "exact"
    assert check(vault, "Send the invoice") is None


def test_a_task_taken_up_again_is_live(vault):
    note(vault, 20, "### Deleted\n- Paint the shed")
    note(vault, 10, "### Bonus\n1. [ ] Paint the shed <!--e:1-->")
    assert check(vault, "Paint the shed") is None
    note(vault, 5, "### Bonus\n1. [ ] Paint the shed\n\n### Deleted\n- Paint the shed")
    assert check(vault, "Paint the shed")[0] == "exact"


def test_today_counts_for_the_skills_but_not_the_page(vault):
    """Close-day runs the same evening: this morning's deletion must count."""
    note(vault, 0, "### Deleted\n- Paint the shed")
    assert check(vault, "Paint the shed") is None
    known = settled.settled(vault, TODAY, include_today=True)
    assert settled.match("Repaint shed: paint is peeling", known)[0] == "words"
    assert "paint the shed" not in _recent_dispositions(vault, TODAY.isoformat())


def test_suffixed_top_3_heading_counts_as_taken_up(vault):
    note(vault, 20, "### Deleted\n- Paint the shed")
    note(vault, 10, "### My Top 3 (builder fills in)\n1. [ ] Paint the shed")
    assert check(vault, "Paint the shed") is None


def test_a_ticked_task_is_finished(vault):
    note(vault, 2, "### My Top 3\n1. [x] Paint the shed\n2. [ ] Call the bank\n\n"
                   "### Bonus\n1. [X] Send the invoice")
    assert check(vault, "Paint the shed")[1]["kind"] == "DONE"
    assert check(vault, "Send the invoice")[1]["kind"] == "DONE"
    assert check(vault, "Call the bank") is None


def test_detail_after_a_plain_hyphen_is_kept_for_the_reference(vault):
    note(vault, 1, "### AI Suggested: Top 3\n1. Ask Jenna - employee-profiles#174: review\n\n"
                   "### Deleted\n- Ask Jenna")
    assert check(vault, "Paging change, employee-profiles#174")[0] == "ref"


def test_deleting_a_typed_task_with_a_dash_settles_only_that_task(vault):
    note(vault, 20, "### Deleted\n- Call Jo — about the roster")
    gone = _recent_dispositions(vault, TODAY.isoformat())
    assert "call jo" not in gone and "call jo — about the roster" in gone
    how, _ = check(vault, "Call Jo — about the roster")
    assert how == "exact"
    assert (check(vault, "Call Jo — budget") or ("",))[0] != "exact"


def test_a_task_taken_up_again_with_a_note_after_a_dash_is_live(vault):
    note(vault, 20, "### Deleted\n- Fix the form")
    note(vault, 10, "### My Top 3\n1. [ ] Fix the form — for Sam")
    assert check(vault, "Fix the form — for Sam — still open") is None
    assert "fix the form" not in _recent_dispositions(vault, TODAY.isoformat())
    # Deleting that longer task again doesn't bring the short one back to life.
    note(vault, 5, "### My Top 3\n1. [ ] Fix the form — for Sam\n\n### Deleted\n- Fix the form — for Sam")
    assert check(vault, "Fix the form — for Sam")[0] == "exact"


def test_page_rereads_only_when_an_earlier_note_changes(vault, monkeypatch):
    from companion import server
    rules = server._settled_rules()
    reads = []
    real = rules.settled
    monkeypatch.setattr(rules, "settled", lambda *a, **k: reads.append(1) or real(*a, **k))
    note(vault, 20, "### Deleted\n- Paint the shed")
    for body in ("one", "two", "three"):
        note(vault, 0, body)
        assert "paint the shed" in _recent_dispositions(vault, TODAY.isoformat())
    assert len(reads) == 1
    note(vault, 15, "### Deleted\n- Call the bank")
    assert "call the bank" in _recent_dispositions(vault, TODAY.isoformat())
    assert len(reads) == 2


def test_a_changed_rule_script_restarts_the_page(tmp_path):
    from companion.cli import _code_fingerprint
    (tmp_path / "companion").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "settled.py").write_text("A = 1\n")
    before = _code_fingerprint(tmp_path / "companion")
    (tmp_path / "scripts" / "settled.py").write_text("A = 2\n")
    assert before and _code_fingerprint(tmp_path / "companion") != before


def test_page_hides_a_month_old_deletion(vault):
    note(vault, 30, "### Deleted\n- Paint the shed")
    note(vault, 30 - 1, "### Done\n- Send the invoice")
    note(vault, 0, "### AI Suggested: Top 3\n1. Paint the shed — it is peeling\n"
                   "2. Send the invoice — due\n\n### My Top 3\n1. [ ]")
    gone = _recent_dispositions(vault, TODAY.isoformat())
    assert "paint the shed" in gone and "send the invoice" not in gone
    app = create_app(vault_path=str(vault))
    try:
        html = app.test_client().get("/?mode=coach-morning").get_data(as_text=True)
    finally:
        app.config["WATCHER"].stop()
    assert "Paint the shed" not in html and "Send the invoice" in html


def test_page_survives_an_unreadable_note(vault):
    note(vault, 3, "### Deleted\n- Paint the shed")
    bad = (TODAY - timedelta(days=20)).isoformat()
    (vault / "01-daily" / f"{bad}.md").write_bytes(b"\xff\xfe\x00bad")
    assert "paint the shed" in _recent_dispositions(vault, TODAY.isoformat())


def test_command_line(vault, tmp_path):
    note(vault, 1, "### Deleted\n- Paint the shed")
    f = tmp_path / "c.md"
    f.write_text("### AI Suggested: Top 3\n1. **Paint the shed** — peeling\n2. Call the bank\n")
    run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *a], capture_output=True, text=True)
    out = run("--vault", str(vault), "--check", str(f)).stdout
    assert out.count("MATCH") == 1 and "exact | Paint the shed" in out
    assert run("--vault", str(tmp_path / "nope")).returncode == 2
