"""The I'm-done click closes the day in code when the sweep prepared the close."""
from datetime import date, timedelta

import pytest

from companion.parsers import parse_daily_note_sections, parse_frontmatter

TODAY = date.today().isoformat()
TOMORROW = (date.today() + timedelta(days=1)).isoformat()

NOTE = """---
status: active
---
# Today

## Coaching
<!-- from: this afternoon's sweep -->
- Good day.

## Morning Check-in
### My Top 3
1. [x] Ship the fix
2. [ ] Write the plan <!--e:1.5--><!--p:50-->
3. [ ] Record the video <!--c:100-->

### Bonus
1. [ ] Reply to Sam <!--c:50-->

### Deferred
- Clean the inbox <!--e:0.5-->

### Deleted
- Old idea
"""

SWEEP = """---
sweep_day: {day}
swept_through: 2026-12-10T16:02:00+11:00
run: afternoon
status: {status}
---
# Afternoon sweep

## Prepared close
### Closing Note
You shipped the fix. The plan carries to tomorrow.

### AI Suggested: Tomorrow's Top 3 (from last night's close)
1. **Finish the plan** — it unblocks the rollout <!--e:1.5-->
2. **Answer Sam** — he asked twice
3. **Book the review** — due Friday

### AI Suggested: More for tomorrow (from last night's close)
1. **Tidy the board** — five stale cards

## Sources
- Read: Slack
"""


@pytest.fixture
def setup(tmp_path):
    from companion.server import create_app
    vault = tmp_path / "vault"
    (vault / "01-daily").mkdir(parents=True)
    (vault / "30-habits").mkdir(parents=True)
    (vault / "50-reference" / "sweeps").mkdir(parents=True)
    (vault / "01-daily" / f"{TODAY}.md").write_text(NOTE)
    app = create_app(str(vault))
    app.config["TESTING"] = True
    return app.test_client(), vault


def _sweep(vault, status="complete"):
    (vault / "50-reference" / "sweeps" / f"{TODAY}.md").write_text(
        SWEEP.format(day=TODAY, status=status))


def _note(vault, day=TODAY):
    return (vault / "01-daily" / f"{day}.md").read_text()


def test_click_closes_the_day_from_the_prepared_close(setup):
    client, vault = setup
    _sweep(vault)
    client.post("/listener-heartbeat")
    resp = client.post("/close-ready")
    assert resp.headers["HX-Redirect"] == f"/?date={TODAY}"
    md = _note(vault)
    fm = parse_frontmatter(md)
    assert fm["status"] == "closed" and fm["coaching_step"] == "queued" and fm["coaching_since"]
    assert not {"close_ready", "close_ready_at", "close_step"} & fm.keys()
    sections = parse_daily_note_sections(md)
    assert sections["Closing Note"] == "You shipped the fix. The plan carries to tomorrow."
    assert sections["Carrying Over"].splitlines() == [
        "- Write the plan <!--e:1.5-->",
        "- Reply to Sam",
        "- Clean the inbox <!--e:0.5-->",
    ]
    seed = _note(vault, TOMORROW)
    assert "### AI Suggested: Tomorrow's Top 3 (from last night's close)" in seed
    assert "**Tidy the board**" in seed and "status:" not in seed
    page = client.get(f"/?date={TODAY}").get_data(as_text=True)
    assert "Open tomorrow →" in page and "Setting up tomorrow…" not in page


def test_no_listener_no_coaching_promised(setup):
    client, vault = setup
    _sweep(vault)
    client.post("/close-ready")
    fm = parse_frontmatter(_note(vault))
    assert fm["status"] == "closed" and "coaching_step" not in fm


def test_unfinished_sweep_leaves_the_click_as_it_was(setup):
    client, vault = setup
    _sweep(vault, status="running")
    client.post("/listener-heartbeat")
    html = client.post("/close-ready").get_data(as_text=True)
    fm = parse_frontmatter(_note(vault))
    assert fm["status"] == "active" and fm["close_ready"] == "1"
    assert "Claude is closing your day" in html
    assert not (vault / "01-daily" / f"{TOMORROW}.md").exists()


def test_existing_tomorrow_is_left_alone(setup):
    client, vault = setup
    _sweep(vault)
    (vault / "01-daily" / f"{TOMORROW}.md").write_text("---\nstatus: planning\n---\n# mine\n")
    client.post("/close-ready")
    assert _note(vault, TOMORROW) == "---\nstatus: planning\n---\n# mine\n"
    assert parse_frontmatter(_note(vault))["status"] == "closed"


def test_wait_done_wakes_on_the_page_close(tmp_path):
    import threading, time
    from companion.cli import wait_for_status
    note = tmp_path / "01-daily" / "2026-07-11.md"
    note.parent.mkdir(parents=True)
    note.write_text("---\nstatus: active\n---\n# n\n")

    def page_close():
        time.sleep(0.2)
        note.write_text("---\nstatus: closed\ncoaching_step: queued\n---\n# n\n")

    t = threading.Thread(target=page_close); t.start()
    got = wait_for_status(tmp_path, "2026-07-11", "close-ready", timeout=5, poll=0.05)
    t.join()
    assert got == "closed"
