"""The companion shows the priority tags /open-day wrote under
`### Priorities served`. It only displays them; it never works one out."""
from pathlib import Path

import pytest

from companion.server import (_build_plan_context, _extract_bonus,
                              _extract_serves, _extract_top_3, create_app)

TODAY = "2026-12-21"

NOTE = """---
status: {status}
---
# 2026-12-21 — Monday

## Morning Check-in

### AI Suggested: Top 3 (from Friday's close)
1. Fix usage collector — Cowork sessions missing since Thursday <!--e:1-->
2. Reply to Kevin on repo access (Slack DM, Dec 18: "what would it take?")
3. Expense report

### My Top 3
1. [ ] Review Tier 2 registration for the HubSpot sync build
2. [ ] Prep for 1:1 with Kevin
3. [ ]

### Priorities served
- Review Tier 2 registration for the HubSpot sync build — serves → Maintain the Builder Guardrails (my goal, due 31 Dec)
- Fix usage collector — serves → Launch and maintain the Claude usage collector (my goal, due 31 Dec)
- Pair with Jenna on two toolkit installs — serves → Add 15 more Builder Toolkit installs (my goal, due 31 Dec) — serves → Team (At Risk)
- Reply to Kevin on repo access -> not a tag line

### Bonus
1. [ ] Pair with Jenna on two toolkit installs

## Work Log
-
"""


def morning(status="planning"):
    from companion.parsers import parse_daily_note_sections
    return parse_daily_note_sections(NOTE.format(status=status))["Morning Check-in"]


def test_reads_one_label_per_task():
    serves = _extract_serves(morning())
    assert serves["review tier 2 registration for the hubspot sync build"] == \
        "Maintain the Builder Guardrails (my goal, due 31 Dec)"
    assert "expense report" not in serves
    assert "reply to kevin on repo access" not in serves  # no "serves →", so no tag


def test_two_goals_on_one_task():
    assert _extract_serves(morning())["pair with jenna on two toolkit installs"] == \
        "Add 15 more Builder Toolkit installs (my goal, due 31 Dec) · Team (At Risk)"


def test_top3_and_bonus_items_carry_the_label_and_untagged_ones_are_untouched():
    top3 = _extract_top_3(morning())
    assert top3[0]["serves"].startswith("Maintain the Builder Guardrails")
    assert "serves" not in top3[1]
    assert _extract_bonus(morning())[0]["serves"].endswith("Team (At Risk)")


def test_suggestion_matches_on_its_title_ignoring_context_and_citation(tmp_path):
    md = NOTE.format(status="planning")
    plan = _build_plan_context(md, tmp_path, TODAY, _extract_top_3(morning()), _extract_bonus(morning()))
    by_text = {s["text"]: s for s in plan["suggestions"]}
    assert by_text["Fix usage collector"]["serves"].startswith("Launch and maintain")
    assert "serves" not in by_text["Expense report"]


def test_priorities_served_lines_never_become_tasks_or_suggestions(tmp_path):
    md = NOTE.format(status="planning")
    plan = _build_plan_context(md, tmp_path, TODAY, _extract_top_3(morning()), _extract_bonus(morning()))
    texts = [s["text"] for s in plan["suggestions"]] + [p["text"] for p in plan["priorities"]]
    assert not any("serves" in t for t in texts)
    assert len(_extract_top_3(morning())) == 2


def test_no_section_means_no_labels():
    bare = morning().split("### Priorities served")[0] + "### Bonus\n"
    assert _extract_serves(bare) == {}
    assert all("serves" not in i for i in _extract_top_3(bare))


@pytest.fixture
def client_for(tmp_path):
    def make(status):
        (tmp_path / "01-daily").mkdir(exist_ok=True)
        (tmp_path / "01-daily" / f"{TODAY}.md").write_text(NOTE.format(status=status), encoding="utf-8")
        app = create_app(vault_path=tmp_path)
        app.config["TESTING"] = True
        return app.test_client()
    return make


def test_plan_your_day_page_shows_the_tags(client_for):
    html = client_for("planning").get(f"/?date={TODAY}").get_data(as_text=True)
    assert "<b>Maintain the Builder Guardrails</b><span>my goal, due 31 Dec</span>" in html
    assert "<b>Launch and maintain the Claude usage collector</b>" in html
    assert html.count("nsls-goal is-matched") == 3
    assert 'title="No goal matched"' in html  # the expense report
    assert "serves →" not in html


def test_command_center_shows_the_tags(client_for):
    html = client_for("active").get(f"/?date={TODAY}").get_data(as_text=True)
    assert "<b>Maintain the Builder Guardrails</b><span>my goal, due 31 Dec</span>" in html
    assert "<b>Add 15 more Builder Toolkit installs</b>" in html
    assert "<b>Team</b><span>At Risk</span>" in html  # a second goal, its own line
    assert "serves →" not in html


def test_waiting_for_others_is_its_own_section_at_the_end(tmp_path):
    (tmp_path / "01-daily").mkdir()
    (tmp_path / "01-daily" / f"{TODAY}.md").write_text(NOTE.format(status="planning").replace(
        "### My Top 3", "### AI Suggested: Waiting on others\n1. Royce: fix the school data\n\n"
        "### AI Suggested: Possibly moot\n1. Chase the old invoice\n\n### My Top 3"), encoding="utf-8")
    html = create_app(vault_path=tmp_path).test_client().get(f"/?date={TODAY}").get_data(as_text=True)
    assert html.count("Waiting for others") == 1
    order = [html.index(t) for t in ('data-text="Expense report"', 'data-text="Chase the old invoice"',
                                     "Waiting for others", 'data-text="Royce: fix the school data"')]
    assert order == sorted(order)
    assert 'title="May no longer be needed"' in html


def test_no_waiting_heading_when_nobody_is_holding_anything_up(client_for):
    html = client_for("planning").get(f"/?date={TODAY}").get_data(as_text=True)
    assert "Waiting for others" not in html


def test_tasks_that_differ_only_by_a_bracket_keep_their_own_goal():
    md = ("### My Top 3\n1. [ ] Review budget (Q1)\n2. [ ] Review budget (Q2)\n3. [ ] Review budget (Q3)\n\n"
          "### Priorities served\n- Review budget (Q1) — serves → Goal A (my goal)\n"
          "- Review budget (Q2) — serves → Goal B (my goal)\n")
    top3 = _extract_top_3(md)
    assert top3[0]["serves"] == "Goal A (my goal)"
    assert top3[1]["serves"] == "Goal B (my goal)"
    assert "serves" not in top3[2]


def test_a_cited_task_still_finds_its_tag():
    md = ("### My Top 3\n1. [ ] Reply to Kevin on repo access (Slack DM, Dec 18)\n\n"
          "### Priorities served\n- Reply to Kevin on repo access — serves → Goal A (my goal)\n")
    assert _extract_top_3(md)[0]["serves"] == "Goal A (my goal)"
