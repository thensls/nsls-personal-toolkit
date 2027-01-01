"""The citation contract behind open-day step 2n (completed-work sweep).

2n tells the skill to pre-check already-shipped work AND to cite the evidence
so the builder can audit the call. The evidence goes after a spaced dash: it
is cut from the title (and so from the key the `### Done` line must equal) and
shown when the builder hovers the task's hours.

These tests pin the behaviour the doc documents, so the doc cannot rot against
the code silently.
"""

import pathlib

from companion.server import _build_plan_context, _extract_ai_suggestions

CITED = 'Ship the reporting skill (quicknote 2026-08-15: "shipped")'
DASHED = 'Ship the reporting skill — quicknote 2026-08-15: "shipped"'


def _note(candidate: str, done_line: str) -> str:
    return (
        "## Morning Check-in\n\n"
        "### AI Suggested: Likely already done\n"
        f"1. {candidate}\n\n"
        "### Done\n"
        f"- {done_line}\n"
    )


def _vault(tmp_path: pathlib.Path) -> pathlib.Path:
    (tmp_path / "01-daily").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_dash_led_citation_is_stripped_from_the_rendered_row():
    """The title stays short; the evidence moves to the hover."""
    got = _extract_ai_suggestions(_note(DASHED, "irrelevant"))
    assert got[0]["text"] == "Ship the reporting skill"
    assert "quicknote" not in got[0]["text"]


def test_dash_led_citation_reaches_the_hover(tmp_path):
    ctx = _build_plan_context(_note(DASHED, "Ship the reporting skill"), _vault(tmp_path),
                              "2026-09-05", [], [])
    row = ctx["suggestions"][0]
    assert row["taken"] == "done" and "quicknote" in row["why"]["detail"]


def test_parenthetical_citation_survives_into_the_rendered_row():
    got = _extract_ai_suggestions(_note(CITED, "irrelevant"))
    assert got[0]["text"] == CITED


def test_cited_candidate_pre_checks_when_done_line_matches_in_full(tmp_path):
    ctx = _build_plan_context(_note(CITED, CITED), _vault(tmp_path),
                              "2026-09-05", [], [])
    assert ctx["suggestions"][0]["taken"] == "done"


def test_done_line_trimmed_to_bare_text_does_not_match(tmp_path):
    """The comparison is exact — no normalisation on this path."""
    ctx = _build_plan_context(_note(CITED, "Ship the reporting skill"),
                              _vault(tmp_path), "2026-09-05", [], [])
    assert ctx["suggestions"][0]["taken"] is None
