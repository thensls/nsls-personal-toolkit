"""Tests for scripts/lop_tags.py. Run: python3 scripts/tests/test_lop_tags.py (or pytest)."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lop_tags as lt  # noqa: E402

LOPS = (HERE / "fixture_lops.md").read_text()
MAP = (HERE / "fixture_my_lop_map.md").read_text()
SYNCED = date(2026, 11, 23)


def tagger(map_text=MAP, lops_text=LOPS):
    return lt.Tagger(lt.parse_lops(lops_text), lt.parse_map(map_text) if map_text else None)


def goals(t, task):
    return [x.goal for x in t.tag(task)]


class ParseLops(unittest.TestCase):
    def test_reads_date_names_and_health(self):
        l = lt.parse_lops(LOPS)
        self.assertEqual(l.last_synced, SYNCED)
        names = {p.name: p for p in l.priorities}
        self.assertEqual(names["Team"].health, "At Risk")
        self.assertEqual(names["Team"].level, "L1")
        self.assertEqual(names["Increase LTV to $140"].health, "At Risk")
        self.assertEqual(names["Increase LTV to $140"].deadline, "2026-12-31")
        self.assertEqual(names["Transition off of Drupal by end of Q4 of 2026"].owner, "Kevin Prentiss")

    def test_goal_line_does_not_overwrite_health(self):
        l = lt.parse_lops(LOPS)
        self.assertEqual({p.name: p for p in l.priorities}["Simplification/Efficiency"].health, "On Track")


class Freshness(unittest.TestCase):
    def test_missing(self):
        on, msg = lt.freshness(None, date(2026, 12, 19))
        self.assertFalse(on)
        self.assertIn("wasn't found", msg)
        self.assertEqual(msg.count("\n"), 0)

    def test_fresh_through_day_30(self):
        l = lt.parse_lops(LOPS)
        self.assertTrue(lt.freshness(l, date(2026, 12, 19))[0])
        self.assertTrue(lt.freshness(l, date(2026, 12, 23))[0])  # exactly 30 days

    def test_stale_after_30_days(self):
        on, msg = lt.freshness(lt.parse_lops(LOPS), date(2026, 12, 24))
        self.assertFalse(on)
        self.assertIn("2026-11-23", msg)
        self.assertIn("31 days", msg)

    def test_no_date_is_off(self):
        on, msg = lt.freshness(lt.parse_lops(LOPS.replace("_Last synced: 2026-11-23_", "")), date(2026, 12, 1))
        self.assertFalse(on)
        self.assertIn("Last synced", msg)


class NeverGuess(unittest.TestCase):
    def test_short_lop_names_never_match_directly(self):
        t = tagger(map_text=None)
        self.assertEqual(goals(t, "Team lunch with product"), [])
        self.assertEqual(goals(t, "Core revenue numbers for the board deck"), [])

    def test_partial_long_name_does_not_match(self):
        t = tagger(map_text=None)
        self.assertEqual(goals(t, "Drupal cleanup"), [])
        self.assertEqual(goals(t, "Transition off of Drupal"), [])

    def test_full_long_name_matches_with_health(self):
        t = tagger(map_text=None)
        tags = t.tag("Check blockers to transition off of Drupal by end of Q4 of 2026")
        self.assertEqual([x.label for x in tags],
                         ["serves → Transition off of Drupal by end of Q4 of 2026 (On Track)"])
        self.assertEqual(tags[0].source, "lops")

    def test_whole_words_only(self):
        t = tagger("## Map\naudit → Release 5 useful new skills\n## Goals\n- Release 5 useful new skills\n")
        self.assertEqual(goals(t, "Auditorium booking"), [])
        self.assertEqual(goals(t, "Audit the skills list"), ["Release 5 useful new skills"])

    def test_unknown_goal_is_ignored_and_warned(self):
        t = tagger("## Map\nfoo → Some goal nobody declared\n")
        self.assertEqual(goals(t, "foo bar"), [])
        self.assertTrue(any("neither in" in w for w in t.warnings))

    def test_bad_line_reported(self):
        t = tagger("## Map\n → Team\n")
        self.assertTrue(t.warnings)


class MapRules(unittest.TestCase):
    def test_personal_goal_label(self):
        t = tagger()
        self.assertEqual([x.label for x in t.tag("Fix the guardrail-gate false positive")],
                         ["serves → Maintain the Builder Guardrails (my goal, due 31 Dec)"])

    def test_prefix_star(self):
        t = tagger()
        self.assertEqual(goals(t, "Follow up on 3 toolkit installs from Tuesday"),
                         ["Add 15 more Builder Toolkit installs"])
        self.assertEqual(goals(t, "Tidy the guardrails doc"), ["Maintain the Builder Guardrails"])

    def test_hyphen_and_case_insensitive(self):
        t = tagger()
        self.assertEqual(goals(t, "Deploy the Usage-Collector cron"),
                         ["Launch and maintain the Claude usage collector"])

    def test_map_can_point_at_lop_and_carries_its_health(self):
        t = tagger("## Map\nltv → Increase LTV to $140\nteam offsite → team\n")
        self.assertEqual([x.label for x in t.tag("LTV model review")],
                         ["serves → Increase LTV to $140 (At Risk)"])
        self.assertEqual([x.label for x in t.tag("Plan team offsite")], ["serves → Team (At Risk)"])

    def test_several_goals_deduped(self):
        t = tagger()
        self.assertEqual(goals(t, "Guardrail review of the PII gate audit log design"),
                         ["Maintain the Builder Guardrails",
                          "Research and install the student-data gate and its audit log"])

    def test_health_and_due_from_goals_section(self):
        t = tagger("## Goals\n- Ship it | due 2027-03-31 | health At Risk\n## Map\nship → Ship it\n")
        self.assertEqual([x.label for x in t.tag("ship the thing")], ["serves → Ship it (At Risk, due 31 Mar)"])

    def test_comments_and_fences_ignored(self):
        t = tagger("<!--\nfoo → Team\n-->\n```\nbar → Team\n```\n## Map\n")
        self.assertEqual(t.map.rules, [])

    def test_real_map_has_no_warnings(self):
        self.assertEqual(tagger().warnings, [])


# A realistic Monday, as Open Day would see it. The PR description shows this output.
REALISTIC_DAY = [
    ("Review Tier 2 registration for the HubSpot sync build", ["Maintain the Builder Guardrails"]),
    ("Fix usage collector: Cowork sessions missing since Thursday", ["Launch and maintain the Claude usage collector"]),
    ("Pair with Jenna on two toolkit installs (marketing)", ["Add 15 more Builder Toolkit installs"]),
    ("Draft Bedrock PII gate options memo for Kevin", ["Research and install the student-data gate and its audit log"]),
    ("Run skill demo for Member Experience", ["Get 10 more people using toolkit skills"]),
    ("Prep for 1:1 with Kevin", []),
    ("Reply to Chelsea about Q1 goals base", []),
    ("Expense report", []),
]


class RealisticDay(unittest.TestCase):
    def test_realistic_day(self):
        t = tagger()
        for task, want in REALISTIC_DAY:
            with self.subTest(task=task):
                self.assertEqual(goals(t, task), want)


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "home"
        (self.home / ".claude/local-plugins/nsls-builder-toolkit/_shared/context").mkdir(parents=True)
        (self.home / ".claude/local-plugins/nsls-builder-toolkit/_shared/context/lops.md").write_text(LOPS)
        self.vault = root / "vault"
        (self.vault / "10-strategy").mkdir(parents=True)
        (self.vault / "10-strategy/my-lop-map.md").write_text(MAP)

    def tearDown(self):
        self.tmp.cleanup()

    def test_run_on(self):
        r = lt.run(["Fix the guardrail hook", "Expense report"], date(2026, 12, 19), self.home, str(self.vault))
        self.assertEqual(r["status"], "on")
        self.assertEqual(r["tags"][0]["serves"][0]["goal"], "Maintain the Builder Guardrails")
        self.assertEqual(r["tags"][1]["serves"], [])
        json.dumps(r)

    def test_run_off_when_stale_skips_every_tag(self):
        r = lt.run(["Fix the guardrail hook"], date(2026, 12, 24), self.home, str(self.vault))
        self.assertEqual(r["status"], "off")
        self.assertEqual(r["tags"], [])

    def test_freshest_copy_wins(self):
        synced = self.home / ".claude/plugins/synced/org_x/nsls-builder-toolkit/_shared/context"
        synced.mkdir(parents=True)
        (synced / "lops.md").write_text(LOPS.replace("2026-11-23", "2026-12-21"))
        r = lt.run([], date(2027, 1, 10), self.home, str(self.vault))
        self.assertEqual(r["last_synced"], "2026-12-21")
        self.assertEqual(r["status"], "on")

    def test_missing_lops_prints_one_line(self):
        buf = io.StringIO()
        old = Path.home
        Path.home = staticmethod(lambda: Path(self.tmp.name) / "nobody")
        try:
            with redirect_stdout(buf):
                lt.main(["--status", "--today", "2026-12-19"])
        finally:
            Path.home = old
        self.assertEqual(len(buf.getvalue().strip().splitlines()), 1)
        self.assertIn("off", buf.getvalue())

    def test_no_map_still_works(self):
        (self.vault / "10-strategy/my-lop-map.md").unlink()
        r = lt.run(["Fix the guardrail hook"], date(2026, 12, 19), self.home, str(self.vault))
        self.assertEqual(r["status"], "on")
        self.assertIsNone(r["map_path"])
        self.assertEqual(r["tags"][0]["serves"], [])


if __name__ == "__main__":
    unittest.main()
