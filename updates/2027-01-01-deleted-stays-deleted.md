---
date: 2027-01-01
slug: deleted-stays-deleted
skills_changed: [open-day, close-day, midnight-sweep]
files_changed: 8
cost_to_adopt: "0 min"
breaking: false
---

# A task you delete stays deleted

## Why

Deleted suggestions came back. The planning page forgot a deletion after seven
days and only recognised the exact same title, while suggestions are rebuilt
each night in new words. "Review the roster pagination PR", deleted on a
Sunday, was back on Monday as "Review the roster fix".

## What Changed

- **Deletions last a year**, not a week. If you put the task in Top 3 or Bonus
  again later, it counts as live again.
- **New wording no longer gets through.** Open-day, close-day and the sweeps
  run a new script (`scripts/settled.py`) that compares every suggestion with
  what you deleted in the past year and finished in the past 30 days, by title,
  by pull request and by shared words.
- **Only a new request brings one back**, and it says who asked and when.

## Cost to Adopt

**0 min.** Nothing to do. Tasks you deleted in the past year count already.
