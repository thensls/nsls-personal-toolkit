---
date: 2026-12-19
slug: open-day-priority-tags
skills_changed: [open-day, close-week, open-week]
files_changed: 12
cost_to_adopt: "5 min (optional: write your my-lop-map.md)"
breaking: false
---

# Open-day shows which priority each task serves, and Mondays close last week first

## Why

NSLS's priorities (the LOPs) already reach every builder's computer in the
builder toolkit's `_shared/context/lops.md`, but Open Day never used them, so
a morning list said nothing about which goal each task moved.

## What Changed

- **Priority tags.** A task that serves a priority shows
  `serves → <priority> (<health>)`. Tags come from two places only: your
  optional `10-strategy/my-lop-map.md` ("task pattern → goal" lines, plus your
  own goals), and a task that spells out a priority's full name from lops.md.
  Nothing is guessed, so untagged is normal. The tag shows under each task
  on the companion page and in the summary when you click Done. Tagging is done by
  `scripts/lop_tags.py`, not by Claude's judgement.
- **A stale list gets fixed, not ignored.** If lops.md is more than 30 days
  old, Open Day re-syncs it from Airtable into a private cache (with your
  `AIRTABLE_API_KEY`; the builder toolkit's folder is never edited). A sync
  that comes back empty is thrown away, and a failed one isn't retried for a
  week. If it can't run, tags stay on, one line flags the age, and NSLS health reads
  "as of <date>". Only a missing lops.md switches tags off.
- **Monday chaining.** On a Monday when last week isn't closed, Open Day asks
  once: "Last week isn't closed. Close it and open this week first?" Yes runs
  close-week, then open-week, then your day. No asks again next Monday.
- **Close-week never blocks on an empty week.** With no daily notes it writes
  a short summary marked `sparse: true`.

## Cost to Adopt

**0 min** to keep going as before. **5 min** to get tags for your own work:
copy `templates/my-lop-map.md.template` to
`$OBSIDIAN_VAULT_PATH/10-strategy/my-lop-map.md` and fill in your goals and a
few words that show up in your tasks for each.
