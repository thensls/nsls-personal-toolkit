---
date: 2026-12-10
slug: coaching-fallback
skills_changed: [close-day]
files_changed: 1
cost_to_adopt: "0 min"
breaking: false
---

# Coaching still arrives when Claude can't start a helper

## Why

Close-day writes your coaching with a background helper. When that helper
couldn't start (for example, a long chat that a safety check won't let start
one), nothing wrote the coaching, and after 30 minutes the page said
"Didn't finish".

## What Changed

- If the helper can't start, for any reason, close-day writes the coaching
  itself in the same chat, right after closing your day.

## Cost to Adopt

**0 min.** Nothing to do.
