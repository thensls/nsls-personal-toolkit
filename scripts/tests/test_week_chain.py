"""Tests for scripts/week_chain.py. Run: python3 scripts/tests/test_week_chain.py (or pytest)."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import week_chain as wc  # noqa: E402

MONDAY = date(2026, 12, 21)  # ISO 2026-W52; last week is 2026-W51


class WeekChain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name)
        (self.vault / "01-daily").mkdir()
        (self.vault / "02-weekly").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def weekly(self, wid, status):
        (self.vault / "02-weekly" / f"{wid}.md").write_text(f"---\nstatus: {status}\n---\n# Week\n")

    def test_week_ids(self):
        self.assertEqual(wc.week_id(MONDAY), "2026-W52")
        self.assertEqual(wc.week_id(date(2027, 1, 4)), "2027-W01")
        self.assertEqual(wc.week_id(date(2026, 12, 28)), "2026-W53")

    def test_not_monday(self):
        self.assertEqual(wc.decide(date(2026, 12, 22), self.vault), "SKIP not-monday")

    def test_asks_when_last_week_missing(self):
        self.assertEqual(wc.decide(MONDAY, self.vault), "ASK 2026-W51 2026-W52 plan")

    def test_asks_when_last_week_open(self):
        self.weekly("2026-W51", "planning")
        self.assertEqual(wc.decide(MONDAY, self.vault), "ASK 2026-W51 2026-W52 plan")

    def test_skips_when_closed(self):
        self.weekly("2026-W51", "closed")
        self.assertEqual(wc.decide(MONDAY, self.vault), "SKIP last-week-closed")

    def test_no_is_remembered_for_the_day_only(self):
        self.assertEqual(wc.main(["--declined", "--today", "2026-12-21", "--vault", str(self.vault)]), 0)
        self.assertEqual(wc.decide(MONDAY, self.vault), "SKIP asked-today")
        self.assertEqual(wc.decide(date(2026, 12, 28), self.vault), "ASK 2026-W52 2026-W53 plan")

    def test_declining_never_creates_todays_daily_note(self):
        wc.main(["--declined", "--today", "2026-12-21", "--vault", str(self.vault)])
        self.assertEqual(list((self.vault / "01-daily").iterdir()), [])

    def test_vault_falls_back_to_the_toolkit_env_file(self):
        import os
        home = Path(self.tmp.name) / "home"
        envf = home / wc.TOOLKIT_ENV
        envf.parent.mkdir(parents=True)
        envf.write_text('AIRTABLE_API_KEY=secret\nOBSIDIAN_VAULT_PATH="/some/vault"\n')
        old = os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        try:
            self.assertEqual(wc.env_value("OBSIDIAN_VAULT_PATH", home), "/some/vault")
            os.environ["OBSIDIAN_VAULT_PATH"] = "/from/env"
            self.assertEqual(wc.env_value("OBSIDIAN_VAULT_PATH", home), "/from/env")
        finally:
            os.environ.pop("OBSIDIAN_VAULT_PATH", None)
            if old is not None:
                os.environ["OBSIDIAN_VAULT_PATH"] = old

    def test_year_boundary(self):
        self.assertEqual(wc.decide(date(2027, 1, 4), self.vault), "ASK 2026-W53 2027-W01 plan")

    def test_this_week_already_planned(self):
        self.weekly("2026-W52", "confirmed")
        self.assertEqual(wc.decide(MONDAY, self.vault), "ASK 2026-W51 2026-W52 planned")

    def test_this_week_draft_still_plans(self):
        self.weekly("2026-W52", "draft")
        self.assertEqual(wc.decide(MONDAY, self.vault), "ASK 2026-W51 2026-W52 plan")

    def test_crlf_frontmatter(self):
        (self.vault / "02-weekly" / "2026-W51.md").write_text("---\r\nstatus: closed\r\n---\r\n")
        self.assertEqual(wc.decide(MONDAY, self.vault), "SKIP last-week-closed")


if __name__ == "__main__":
    unittest.main()
