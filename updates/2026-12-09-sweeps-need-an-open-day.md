---
date: 2026-12-09
slug: sweeps-need-an-open-day
skills_changed: [midnight-sweep]
files_changed: 4
cost_to_adopt: "0 min"
breaking: false
---

# Sweeps only run when there's an open day

## Why

A sweep on a day you never opened has no plan to check progress against, and
on a day you've already closed, close-day has read everything already. Either
way the sweep was spending time for nothing, for example a 4 PM sweep on a
weekend.

## What Changed

- **Every sweep checks first** (midnight or 4 PM, scheduled or by hand) that
  the day it's for was opened and isn't closed yet. If not, it says so in one
  line and stops, writing nothing.
- That makes it safe to run the 4 PM sweep every day, weekends included: on a
  day you didn't open, it does nothing.

## Cost to Adopt

**0 min.** Nothing to do.
