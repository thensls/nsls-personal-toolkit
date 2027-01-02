"""Hovering a task's hours says what it is and where it came from."""

from datetime import date

import pytest

from companion.server import _extract_bonus, _extract_whys, create_app

LINE = ("1. Pick a job list — someone asked the channel to compare two lists. From: Slack post, "
        "Sam, Dec 28 ([open](https://example.com/p1)) <!--e:0.5-->")


def whys(*lines, head="Top 3"):
    return _extract_whys(f"### AI Suggested: {head}\n" + "\n".join(lines) + "\n")


def text(parts):
    return "".join(p["text"] for p in parts)


def test_what_and_source_are_split_and_the_link_is_kept():
    w = whys(LINE)[0]
    assert w["title"] == "Pick a job list"
    assert text(w["what"]) == "Someone asked the channel to compare two lists."
    assert text(w["source"]) == "Slack post, Sam, Dec 28 (open)"
    assert [p["url"] for p in w["source"] if p["url"]] == ["https://example.com/p1"]


@pytest.mark.parametrize("line,what", [
    ("1. Push the pilot — three commits since Nov 18 (plan #6) <!--e:1-->", "Three commits since Nov 18 (plan #6)"),
    ('1. Ship it (quicknote Aug 15: "shipped")', 'Quicknote Aug 15: "shipped"'),
    ("1. Push the pilot - a plain hyphen", "A plain hyphen"),
])
def test_older_lines_are_shown_as_written(line, what):
    w = whys(line)[0]
    assert text(w["what"]) == what and w["source"] == []


def test_a_line_with_nothing_to_say_has_no_hover():
    assert whys("1. Push the pilot <!--e:1-->") == []


def test_only_web_links_become_links():
    w = whys("1. Odd one — see [this](javascript:alert(1)) or https://example.com/a. Then go")[0]
    assert [p["url"] for p in w["what"] if p["url"]] == ["https://example.com/a"]


def test_a_task_renamed_after_it_was_taken_keeps_its_hover():
    morning = ("### AI Suggested: Top 3\n1. Draft the sprint retro agenda — Sam asked. From: email, Dec 2\n\n"
               "### Bonus\n1. [ ] Write sprint retro agenda for Sam\n2. [ ] Call the bank\n")
    renamed, other = _extract_bonus(morning)
    assert renamed["why"]["renamed"] == "Draft the sprint retro agenda"
    assert "why" not in other


def bonus(suggestions, *tasks):
    return _extract_bonus("### AI Suggested: Top 3\n" + "\n".join(suggestions) + "\n\n### Bonus\n"
                          + "\n".join(f"{i}. [ ] {t}" for i, t in enumerate(tasks, 1)) + "\n")


def test_two_titles_that_differ_only_in_brackets_keep_their_own_hover():
    got = bonus(["1. Review budget (Q1) — first quarter", "2. Review budget (Q2) — second quarter"],
                "Review budget (Q2)", "Review budget (Q1)", "Review budget")
    assert text(got[0]["why"]["what"]) == "Second quarter"
    assert text(got[1]["why"]["what"]) == "First quarter"
    assert "why" not in got[2]


def test_a_different_bracket_is_a_different_task_but_a_missing_one_is_not():
    got = bonus(["1. Review budget (Q1) — first quarter"], "Review budget (Q2)", "Review budget")
    assert "why" not in got[0]
    assert text(got[1]["why"]["what"]) == "First quarter"


def test_an_explanation_that_starts_with_a_link_keeps_the_link():
    w = whys("1. Read it — https://example.com/a has the details")[0]
    assert w["what"][0]["url"] == "https://example.com/a"


@pytest.mark.parametrize("written", [
    "See https://example.com/Retro_(meeting).", "See [notes](https://example.com/Retro_(meeting)).",
    "See (https://example.com/Retro_(meeting))"])
def test_an_address_with_brackets_is_kept_whole(written):
    w = whys("1. Read it — " + written)[0]
    assert [p["url"] for p in w["what"] if p["url"]] == ["https://example.com/Retro_(meeting)"]


def test_a_typed_task_that_only_sounds_similar_has_no_hover():
    got = bonus(["1. Send board meeting recap — notes for the board. From: email"], "Board meeting prep")
    assert "why" not in got[0]


@pytest.fixture
def client(tmp_path):
    v = tmp_path / "vault"
    (v / "01-daily").mkdir(parents=True)
    (v / "30-habits").mkdir()
    (v / "30-habits" / "habits.md").write_text("# Daily Habits\n\n## Active\n")
    (v / "30-habits" / "log.md").write_text("# Daily habit log\n")
    (v / "01-daily" / f"{date.today().isoformat()}.md").write_text(
        "---\nstatus: active\n---\n## Morning Check-in\n\n### AI Suggested: Top 3\n" + LINE
        + "\n2. Read <b>this</b> — <script>alert(1)</script> is text\n3. No detail here\n\n"
        "### My Top 3\n1. [ ] Pick a job list <!--e:0.5-->\n2. [ ]\n3. [ ]\n\n### Bonus\n", encoding="utf-8")
    app = create_app(vault_path=str(v))
    yield app.test_client()
    app.config["WATCHER"].stop()


def test_the_page_shows_it_in_the_pool_and_in_top_3_and_stays_safe(client):
    html = client.get("/?mode=coach-morning").get_data(as_text=True)
    assert html.count("Where it came from") == 1
    assert html.count('href="https://example.com/p1"') == 1
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)" in html
    assert html.count('class="nsls-why-pop"') == 2


def test_the_command_center_shows_it_too(client):
    html = client.get("/?mode=command").get_data(as_text=True)
    assert "Where it came from" in html
