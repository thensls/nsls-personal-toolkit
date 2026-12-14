---
date: 2026-12-14
slug: open-day-since-sweep
skills_changed: [open-day]
files_changed: 1
cost_to_adopt: "0 min"
breaking: false
---

# Open-day stops suggesting things you finished after the sweep

## Why

A morning list built from the 4 PM sweep suggested work that was finished that
evening in Claude, treated a bot's automatic follow-up as an ask, turned a
calendar reminder into a prep task, and offered "watch the recording" after
"skim the recap" had been ticked.

## What Changed

- **Claude sessions since the sweep are always checked**, so work you finished
  there after the sweep doesn't come back as a suggestion.
- **Automated messages are never asks.** A bot's reminder or auto follow-up
  stays off your list.
- **A calendar reminder isn't a to-do.** Open-day checks whether the prep is
  already finished before it suggests any.
- **No follow-ons to things you ticked.**
- **Things you're waiting on someone else for** get their own Waiting on others
  list and are never a top pick.

## Cost to Adopt

**0 min.** Nothing to do.
