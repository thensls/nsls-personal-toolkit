---
date: 2026-12-20
slug: open-day-last-worked-day
skills_changed: [open-day]
files_changed: 13
cost_to_adopt: "0 min (SLT members: 1 min to add BUILDER_NAME)"
breaking: false
---

# Open-day looks at the last day you worked, not the calendar's yesterday

## Why

Open-day asked whether "yesterday" was closed and took carry-overs from
"yesterday". On a Monday that is Sunday, which has no note. So an unclosed
Friday was never flagged and Friday's unfinished work didn't carry over.
Close-day also seeds tomorrow's note, so Friday's suggestions sat in
Saturday's note, where Monday never looked; and opening on a Sunday asked you
to close a Saturday you never worked.

## What Changed

- **The last day you worked.** A small script (`scripts/last_day.py`) finds the
  most recent day you actually worked in the past week and says whether it was
  closed. Open-day uses that day for the "wasn't closed" prompt and for
  carry-overs.
- **Suggestions stranded on a weekend note come along.** Whatever the last
  close seeded into a day you didn't work joins today's suggestions.
- **A day closed with one click counts as closed** straight away, even while
  its reflection is still being written.
- **No more "close Saturday?"** for a day that only held seeded suggestions.
- **One wording fix:** the step no longer says "auto-run close-day" a line
  before saying never to.
- **Two small fixes.** The Management (Signal) section never ran, because its
  settings were attached to the wrong half of a command. And for SLT members
  with no `BUILDER_NAME` set, every open SLT action counted as theirs; that
  section now skips with one line until the name is set.

- **The skill no longer says it schedules focus blocks** in the companion
  flow, because it doesn't; calendar blocks are a chat-mode option only.
- **One hand-off message** when the companion opens, instead of two
  different "print exactly this" wordings.

## Cost to Adopt

**0 min** for most. **SLT members:** add `BUILDER_NAME=<your name as it
appears on SLT actions>` to the toolkit's `.env` to keep the SLT section.
