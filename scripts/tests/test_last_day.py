"""Tests for scripts/last_day.py. Run: python3 scripts/tests/test_last_day.py (or pytest)."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import last_day as ld  # noqa: E402

MONDAY = date(2026, 12, 21)

# What close-day Step 8 writes into *tomorrow's* note.
SEED = """# 2026-12-19 — Saturday

## Morning Check-in
- Energy:

### AI Suggested: Tomorrow's Top 3 (from last night's close)
1. **Fix the usage collector**
2. **Reply to Kevin**

### My Top 3
1.
2.
3.

### Brain Dump
-

## Work Log
-

## End of Day
- Energy:
"""

# What open-day writes in companion mode before the builder picks anything.
PLANNED_EMPTY = """---
status: planning
---
# Day

## Morning Check-in

### AI Suggested: Top 3
1. Something

### My Top 3
1. [ ]
2. [ ]
3. [ ]

## Work Log
-
"""

WORKED_OPEN = """---
status: active
---
# Day

## Morning Check-in

### My Top 3
1. [x] Ship the thing
2. [ ] Reply to Erin
3. [ ]

## Work Log
- did stuff
"""

CLOSED_PASS1 = WORKED_OPEN.replace("status: active", "status: closed")
CLOSED_LEGACY = "# Day\n\n### My Top 3\n1. Ship it\n\n## Insight Reflection\nGood day.\n"
HAND_WRITTEN = "# Day\n\n### My Top 3\n1. Call the vendor\n2.\n3.\n"


class LastDay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name)
        (self.vault / "01-daily").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def note(self, day, text):
        (self.vault / "01-daily" / f"{day}.md").write_text(text)

    def test_empty_vault(self):
        self.assertEqual(ld.look(MONDAY, self.vault), {"last": None, "closed": None, "seeded": []})

    def test_monday_finds_unclosed_friday_past_the_seeded_saturday(self):
        self.note("2026-12-18", WORKED_OPEN)
        self.note("2026-12-19", SEED)
        self.assertEqual(ld.look(MONDAY, self.vault),
                         {"last": "2026-12-18", "closed": False, "seeded": ["2026-12-19"]})

    def test_closed_friday_with_stranded_suggestions(self):
        self.note("2026-12-18", CLOSED_PASS1)
        self.note("2026-12-19", SEED)
        r = ld.look(MONDAY, self.vault)
        self.assertEqual((r["last"], r["closed"], r["seeded"]), ("2026-12-18", True, ["2026-12-19"]))

    def test_seeded_only_day_is_never_the_last_worked_day(self):
        # Opening on Sunday used to ask to close this Saturday.
        self.note("2026-12-19", SEED)
        r = ld.look(date(2026, 12, 20), self.vault)
        self.assertIsNone(r["last"])
        self.assertEqual(r["seeded"], ["2026-12-19"])

    def test_planned_but_never_started_is_not_worked(self):
        self.note("2026-12-20", PLANNED_EMPTY)
        self.note("2026-12-18", CLOSED_PASS1)
        r = ld.look(MONDAY, self.vault)
        self.assertEqual((r["last"], r["closed"], r["seeded"]), ("2026-12-18", True, ["2026-12-20"]))

    def test_status_closed_counts_before_the_reflection_is_written(self):
        self.note("2026-12-20", CLOSED_PASS1)
        self.assertEqual(ld.look(MONDAY, self.vault)["closed"], True)

    def test_legacy_reflection_counts_as_closed(self):
        self.note("2026-12-20", CLOSED_LEGACY)
        r = ld.look(MONDAY, self.vault)
        self.assertEqual((r["last"], r["closed"]), ("2026-12-20", True))

    def test_hand_written_top3_counts_as_worked(self):
        self.note("2026-12-20", HAND_WRITTEN)
        r = ld.look(MONDAY, self.vault)
        self.assertEqual((r["last"], r["closed"]), ("2026-12-20", False))

    def test_empty_checkboxes_are_not_a_plan(self):
        self.assertFalse(ld.describe(PLANNED_EMPTY)["worked"])
        self.assertFalse(ld.describe(SEED)["worked"])

    def test_obsidian_template_plan_counts_as_worked(self):
        tpl = "# Day\n\n## Morning Check-in\n- Energy:\n- Top 3 priorities today:\n  1. Call the vendor\n  2.\n  3.\n\n## Work Log\n-\n"
        self.assertTrue(ld.describe(tpl)["worked"])
        self.assertFalse(ld.describe(tpl.replace("1. Call the vendor", "1."))["worked"])

    def test_bonus_done_and_unplanned_count_as_worked(self):
        for heading in ("### Bonus", "### Done", "### Unplanned", "### Deferred"):
            with self.subTest(heading=heading):
                self.assertTrue(ld.describe(PLANNED_EMPTY + f"\n{heading}\n- Sorted the inbox\n")["worked"])
        self.assertFalse(ld.describe(PLANNED_EMPTY + "\n### Bonus\n\n### Done\n-\n")["worked"])

    def test_window_is_seven_days(self):
        self.note("2026-12-13", WORKED_OPEN)   # 8 days back
        self.assertIsNone(ld.look(MONDAY, self.vault)["last"])
        self.note("2026-12-14", WORKED_OPEN)   # 7 days back
        self.assertEqual(ld.look(MONDAY, self.vault)["last"], "2026-12-14")

    def test_crlf(self):
        self.note("2026-12-20", CLOSED_PASS1.replace("\n", "\r\n"))
        self.assertEqual(ld.look(MONDAY, self.vault)["closed"], True)

    def test_cli_lines(self):
        import io
        from contextlib import redirect_stdout
        self.note("2026-12-18", WORKED_OPEN)
        self.note("2026-12-19", SEED)
        buf = io.StringIO()
        with redirect_stdout(buf):
            ld.main(["--today", "2026-12-21", "--vault", str(self.vault)])
        self.assertEqual(buf.getvalue().splitlines(), ["LAST 2026-12-18 open", "SEEDED 2026-12-19"])


if __name__ == "__main__":
    unittest.main()
