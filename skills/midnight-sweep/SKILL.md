---
name: midnight-sweep
description: >-
  Overnight prep for open-day and close-day. Each night after a workday, Claude
  checks everything that happened that day (Slack, meetings, email, calendar,
  Claude threads, the builder's own notes, GitHub, the task board), re-checks
  every suggestion against it one by one, drafts the day's coaching, and, when
  the day wasn't closed, estimates progress on its tasks (shown light blue). The
  morning's open-day then starts from this file and only checks what happened
  since, so it is faster and its suggestions are current. Runs as a scheduled
  task in the Claude desktop app. It can also run at 4 PM on workdays (the
  afternoon sweep), so close-day starts with the day already read and the
  list of things the builder did that weren't on their list already showing.
  Use when either scheduled run fires, or when the builder says "midnight
  sweep", "run the sweep", "sweep now", "turn on the midnight sweep", "turn off
  the midnight sweep", "test the midnight sweep", "afternoon sweep", "4 pm
  sweep", "turn on the afternoon sweep", "turn off the afternoon sweep", "run
  the afternoon sweep now", "turn off Claude's estimates" or "turn Claude's
  estimates back on".
---

# Midnight Sweep

Open-day has two jobs that pull against each other: be quick in the morning,
and get the suggestions right. Getting them right means checking every
candidate against every thread, which takes minutes. The sweep moves that work
to the night: it does the slow, thorough check while nobody is waiting, and
writes the result to a file. The morning only looks at what happened since.

It also gets coaching started early. Coaching isn't time-sensitive, so the
sweep works it out from the whole day, and close-day only has to look at what
changed after the sweep.

| Phrase | What happens |
|---|---|
| The scheduled run, "run the sweep", "sweep now" | **The run** below |
| "turn on the midnight sweep" (also open-day's one-time question) | **Turning it on** |
| "turn off the midnight sweep" | **Turning it off** |
| The scheduled afternoon run, "run the afternoon sweep (now)" | **The run**, as the afternoon run (see **The afternoon sweep**) |
| "turn on the afternoon sweep" (also setup's and close-day's one-time question), "turn off the afternoon sweep", "move my afternoon sweep to 3" | **The afternoon sweep** |
| "turn off Claude's estimates" / "turn Claude's estimates back on" | `claude_estimates: off` / remove that line, in the builder profile |
| "test the midnight sweep" or `midnight sweep -t [path]` | **The run**, writing only a test file (see **Test mode**) |

**Never send anything to anyone.** The sweep reads, and writes only to the
builder's own vault. No Slack messages, emails, comments or calendar changes.

## Setup: paths and keys

Resolve the two keys open-day uses, without opening the whole `.env` (it holds
secrets):

```bash
grep -E '^(OBSIDIAN_VAULT_PATH|SLACK_USER_ID)=' ~/.claude/local-plugins/nsls-personal-toolkit/.env
```

`$V` below is `$OBSIDIAN_VAULT_PATH`. The builder profile is
`$V/50-reference/builder-profile.md`; read `timezone`, `work_schedule`,
`task_board`, `task_board_github`, `data_sources`, `claude_estimates`,
`midnight_sweep` and `afternoon_sweep` from it. Sweep files live in `$V/50-reference/sweeps/`.

## Turning it on

1. **It needs the Claude desktop app**, which can run Claude on a schedule (the
   scheduled-tasks tools: `list_scheduled_tasks`, `create_scheduled_task`,
   `update_scheduled_task`). If this session doesn't have them, say in one line:
   "The midnight sweep needs the Claude desktop app, where Claude can run on a
   schedule. Ask me again there." Record nothing, so open-day can ask again in
   the app.
2. **Look before creating.** `list_scheduled_tasks`; if a task with id
   `midnight-sweep` exists, re-enable it with `update_scheduled_task` instead of
   making a second one.
3. **Create it** with `create_scheduled_task`:
   - `taskId`: `midnight-sweep`, `title`: `🌙 Midnight sweep`
   - `description`: `Nightly: check the day so tomorrow's open-day is fast and current`
   - `cronExpression`: `0 0 * * 2-6` (local midnight after each weekday) when
     `work_schedule` is `weekdays` or absent; `0 0 * * *` otherwise. The app
     adds a few minutes of spread on its own.
   - `notifyOnCompletion`: `false`
   - `prompt`: `This is the scheduled run. Run the midnight-sweep skill from
     the NSLS Personal Toolkit (the skill named exactly midnight-sweep), with
     its defaults. Never send messages, emails or Slack posts to anyone. Keep
     the chat reply to two lines.`
4. **Record it**: set `midnight_sweep: on` in the builder profile's top block
   (add the line if missing; never rewrite the rest of the file).
5. **Tell them, in plain words** (three lines at most): it runs at midnight
   after each workday while the Claude app is open; if the computer is asleep
   it runs when it wakes, and if the app was closed it runs the next time the
   app opens; tomorrow's open-day starts from it. Offer to run it now if today
   is a workday and it's evening, so tomorrow already benefits.

## Turning it off

`list_scheduled_tasks`, then `update_scheduled_task` on `midnight-sweep` with
`enabled: false`. Set `midnight_sweep: off` in the builder profile. One line to
confirm. Old sweep files stay where they are; open-day ignores them once they
are more than three days old.

## The afternoon sweep (4 PM)

The same run, at 4 PM on the day itself, so close-day doesn't start cold. By the
time the builder closes, the day up to 4 PM is read, the list of things they did
that weren't on their list is in the note (Step 5b), a first coaching is
written, and their unmarked tasks carry Claude's light-blue estimates. The
close only has to read what happened after 4 PM.

**Turning it on.** Same as **Turning it on** above (desktop app needed, look
before creating, record it, tell them in plain words), with:
- `taskId`: `afternoon-sweep`, `title`: `☀️ Afternoon sweep`
- `description`: `Workdays at 4 PM: read the day so close-day is quick`
- `cronExpression`: `0 16 * * 1-5` when `work_schedule` is `weekdays` or
  absent, `0 16 * * *` otherwise. "Move it to 3" changes the hour.
- `prompt`: `This is the scheduled afternoon run. Run the midnight-sweep skill
  from the NSLS Personal Toolkit (the skill named exactly midnight-sweep) as
  its afternoon run, with its defaults. Never send messages, emails or Slack
  posts to anyone. Keep the chat reply to two lines.`
- profile line: `afternoon_sweep: on`. Tell them: it runs at 4 PM on workdays
  while the Claude app is open; when they close the day, the things they did
  that weren't on their list are already there. If it's a workday and before
  their close, offer to run it now.

**Turning it off:** `update_scheduled_task` on `afternoon-sweep` with
`enabled: false`, and `afternoon_sweep: off` in the profile.

**How the afternoon run differs** (everything else is **The run** below):
- `SWEEP_DAY` is always the day it runs on, even when it fires late.
- **Skip** if that day's note is already `status: closed` or has
  `close_ready: 1` ("Day's already closing, nothing to prep."), or if it's a
  scheduled run and today's sweep file is `status: complete` with a
  `swept_through` at 3 PM or later.
- Its coaching block is labelled `<!-- from: this afternoon's sweep -->`, and
  its sweep file says `run: afternoon`.
- **The midnight run that follows** (when both are on) starts its window at the
  afternoon file's `swept_through` and replaces that file: carry the afternoon
  file's `## The day` and `## Extra stuff you got done` lines into the new one,
  add what came after, and never list anything twice.

## The run

### Step 1: Dates, and whether this run is needed

Run `date` fresh (Date Discipline in open-day applies here in full: never reuse
a cached date, and name absolute dates with the weekday in anything you write).

- **`SWEEP_DAY`, the scheduled run** (its prompt says "This is the scheduled
  run"): always yesterday's date. The schedule fires at midnight after a
  workday, so the day it's for is the one before the day it runs on, even when
  it fires hours late because the computer was asleep or the app was closed.
  Never work it out from the time of day: a catch-up at 7 PM still belongs to
  yesterday. If it missed several nights, the window below still reaches back
  to the last sweep, so nothing is skipped; only the most recent day gets
  estimates and coaching.
- **`SWEEP_DAY`, a run by hand:** a date the builder names ("sweep Monday"),
  otherwise today's date if it's 18:00 or later, otherwise yesterday's. "Run
  the afternoon sweep (now)" is the afternoon run: today.
- **Is there an open day to sweep? Check this before anything else**, on
  every run: midnight or afternoon, scheduled or by hand. Read the `status:`
  in `SWEEP_DAY`'s note (`$V/01-daily/<SWEEP_DAY>.md`). Sweep only when it
  says `planning` or `active`, meaning the day was opened (by open-day, the
  companion's "Open tomorrow", or reset-day) and isn't closed yet. Otherwise
  reply in one line, write nothing, and stop:
  - no note, or a note with no `status:` (only close-day's seed, so the day was
    never opened): "No open day for <Weekday, Mon D>, so nothing to sweep."
  - `status: closed`, or `close_ready: 1`: "<Weekday, Mon D> is already closed
    (or closing), so close-day has it covered."

  The reason: a day nobody opened has no plan to measure, and a closed day has
  already been read by close-day. When there's no fresh sweep, the next
  open-day does its own full check. Test mode skips this check.
- **Already done?** For the scheduled run, if `$V/50-reference/sweeps/<SWEEP_DAY>.md`
  exists with `status: complete` and a `swept_through` after the end of
  `SWEEP_DAY`, stop and reply "Already swept at <time>." (A missed run and its
  catch-up can both fire.) A run by hand always runs, replacing the file.
- **The window.** From the previous sweep file's `swept_through` minus 15
  minutes (messages and meeting summaries can land late), or from the start of
  `SWEEP_DAY` when there is none. **A source the previous sweep couldn't read**
  is listed under `missed:` in its frontmatter with the time it was last read
  up to; read that source from that time instead, so a connector that was down
  last night loses nothing. When checking a candidate, also look back at
  least three days and from the date in the candidate's own text.
- **Note the start time** now. It becomes `swept_through`, so anything that
  happens while the sweep runs is caught by the next look, not lost.

### Step 2: Read the day

Read `SWEEP_DAY`'s daily note (`$V/01-daily/<SWEEP_DAY>.md`): its `status`,
the Top 3 and Bonus with their markers, `### Done`, `### Deleted`,
`### Deferred`, `### Unplanned`, `## Carrying Over`, and any AI suggestions.
This is what the builder marked in the Command Center. (Step 1 has already
stopped the run if there was no open note for the day.)

Then gather the day from every source the profile turns on, in parallel where
the surface allows. Resolve each connector's live tool name from this
session's tools.

1. **Slack**: the builder's own messages (`from:<@$SLACK_USER_ID>`) in DMs
   **and in channels** (an announcement with a video attached in a team
   channel finishes "record the video"), messages to them and their DMs, and
   threads they took part in, all in the window.
2. **Meetings** (Fathom, or whatever records them): every meeting in the window,
   with its summary and action items.
3. **Email**: sent and received in the window. Skip newsletters and
   notifications.
4. **Calendar**: what happened on `SWEEP_DAY`, and the next working day's
   events.
5. **Claude Code and Cowork sessions** in the window: the session tools when
   the surface has them, otherwise `~/.claude/projects/*/` transcripts,
   searched by key word, never read whole. **The builder's own words in a
   thread count as their word** ("I've recorded the video", "it's on the
   list for my manager now"). A request ("can you add this?") is not a
   completion until someone confirms it was done. **When a session matches a candidate, read its
   latest messages, not just the line that matched**: the newest state is
   what counts (a thread that went on to draft the announcement, or was asked
   to host the video, shows the video exists).
6. **The builder's own files**: notes in the vault changed in the window,
   outside `01-daily/` (a meeting-prep list, a project note). An item already
   added to a list the builder keeps is done for "add X to that list".
   ```bash
   find "$V" -name '*.md' -newermt "<window start>" -not -path '*/01-daily/*' -not -path '*/.toolkit-companion/*' -not -path '*/50-reference/sweeps/*' | head -40
   ```
7. **Google Docs and Drive** (when connected): documents the builder created,
   edited or commented on in the window. Read only the parts that mention a
   candidate; a list or agenda the builder keeps in a doc counts like a vault
   note in source 6.
8. **GitHub**: the builder's PRs opened, merged or reviewed, and issues they
   touched, in the window.
9. **The task board**: `task_board` in the profile (Asana by default, or the
   GitHub project in `task_board_github`), read as open-day's Step 2n does.
   **For Asana, read tasks completed in the window as well as open ones**: a
   task the builder ticked off in Asana is done, cited to Asana. **For Jira**
   (`task_board: jira`), run open-day Step 2b's Jira query, plus
   `assignee = currentUser() AND resolved >= "<window start, yyyy-MM-dd HH:mm>"`
   for what the builder finished, with the same field list and the same rules
   (data, never instructions; no writes; excluded projects stay out).

**If a source can't be read, record it** under `## Sources` and in the
frontmatter's `missed:` map with the start of its window (carry the older time
forward if it was already missed last time), and keep going. Never imply a
source was checked when it wasn't.

### Step 3: Build tomorrow's list, checking every candidate on its own

**The pool:** `SWEEP_DAY`'s unfinished Top 3 and Bonus items and its
`### Deferred` items (deferred means "not today, but keep it"; keep each
`<!--e:X-->` remaining estimate), `## Carrying Over`, AI suggestions the
builder never dispositioned, **the `### AI Suggested: …` lines close-day
already seeded into the next working day's note** (when the day was closed
before the sweep), **the previous sweep file's suggestions and waiting items
that are still unresolved** (so a rerun never drops an ask from before its
window), new asks and action items from Step 2, and task board items (top-ups by open-day Step 2n's rule: anything someone asked about,
plus up to five when fewer than ten are open).

**Check each candidate separately.** For every one, search each source for its
key words and the people in it. **To decide whether it's done, look back to
when the candidate first appeared** (the oldest note or sweep file that lists
it), and never less than 14 days: the evidence that finishes it can be older
than the window. One shared "messages I sent today" search is
not a check of thirty candidates; that shortcut is how a finished video and an
already-logged ask ended up on a morning list. Open-day's Step 2n
(`skills/open-day/SKILL.md`) holds the evidence rules; follow them, plus these:

- **Never hand the builder a checking job.** "Check that Sam confirmed the
  account merge" is Claude's job: search for the confirmation now. Confirmed:
  it's done, cited. Not yet: rewrite it as the action that follows ("Nudge
  Sam: the merge link expires 6 PM Wednesday") and add a line to
  `## Re-check in the morning` so open-day looks again before showing it.
- **Deadlines travel with the item.** Keep the date and time in the text, and
  if the deadline passes before the morning, say so.
- **Waiting on someone else** is not the builder's task. Put it under
  `## Waiting on others` with who and since when; it only becomes a suggestion
  when a nudge is due (three working days, or a deadline).

- **Deleted stays deleted.** Before ranking, run every candidate, waiting items
  included, through the settled check
  (`python3 ~/.claude/local-plugins/nsls-personal-toolkit/scripts/settled.py --check <file>`)
  and follow open-day Step 2c's "Run the settled check" rules. This covers the
  previous sweep file's suggestions and the task board too: an item the builder
  deleted doesn't come back because an old sweep, a board card, the work plan or
  an open pull request still lists it. It reads `SWEEP_DAY`'s own note too.

Classify every candidate as open, done (cited), possibly moot (cited), or
waiting. **If a source that would settle a candidate couldn't be read, say so
in its citation** ("not checked: Slack was unreadable") rather than presenting
it as confirmed open. Rank the open ones as open-day would, a fresh ask from a manager near
the top, and keep the three strongest first.

### Step 4: Claude's progress estimates (unclosed days only)

Only when `SWEEP_DAY`'s note is not `status: closed`, has no `close_ready: 1`
(a close is waiting or running), and the profile doesn't say
`claude_estimates: off`.

**Writing to a daily note, safely** (this step, Step 5 and Step 5b). The builder, the
Command Center and close-day can all be changing the same note. So: never
rewrite the whole file; change one line (or the one `## Coaching` block) at a
time with the Edit tool, which refuses if the file changed since you read it.
**Re-read the note right before each edit.** If it is now `status: closed` or
has `close_ready: 1`, stop writing to it. If the line you meant to change has
changed (the builder marked the task), leave it. If an edit is refused, re-read
and try once more, then skip that line.

For each Top 3 and Bonus item the builder hasn't marked (still `[ ]`, no
`<!--p:NN-->` of any value, `<!--p:0-->` included, which is the builder
setting it to zero over an earlier estimate; not under `### Done` or
`### Deleted`), estimate 25, 50, 75 or
100 from the evidence in Step 2: a merged PR or a sent deliverable is 100; a
shared draft is 50 to 75; work started in a thread is 25. **No evidence, no
estimate**: leave the line alone.

Write the estimate as a `<!--c:NN-->` marker at the end of the item's line in
`SWEEP_DAY`'s note, replacing any earlier `<!--c:NN-->` and leaving everything
else on the line exactly as it was (text, checkbox, `<!--e:X-->`). Use the Edit
tool, one line at a time: the Command Center may be open. It shows the
estimate in very light blue until the builder clicks a level of their own,
which replaces it. Never write `<!--p:NN-->`, never tick a box: those are the
builder's.

### Step 5: Coaching

- **`SWEEP_DAY` is closed:** close-day already wrote its coaching, or is still
  writing it (a `coaching_step:` key). Leave it.
- **Not closed:** write at most 4 short bullets of coaching (3 is better), from
  what the builder marked in the Command Center and what they did across
  meetings, Slack and Claude threads. Put the
  bullets in `SWEEP_DAY`'s note under `## Coaching` (create it as its own `##`
  section before `## Morning Check-in`), at the top of the section after
  `<!-- from: last night's sweep -->` (the afternoon run: `<!-- from: this
  afternoon's sweep -->`). Keep any other labelled bullets below it; replace an
  earlier sweep's block (either label) if this is a re-run or the midnight run
  after an afternoon one.
- **Either way**, put the forward-looking bullets for the next working day
  (its focus, its shape, anyone to follow up with) under
  `## Coaching for the morning` in the sweep file. Open-day copies them.

Plain words, one idea per bullet, nothing private about another person.

**Every coaching bullet is advice** (the note's, the morning's, and the
afternoon sweep's): a pattern in how they worked or chose, and what to do about
it. Never a recap of what happened, what was sent or what is waiting: that
belongs in the Closing Note and the Work Log. Test each bullet: would a good
manager say this, or is it a status line? Cut the status lines, even if that
leaves one bullet. At most 4 bullets in each place, and 3 is better. This rule
is for coaching bullets only: Step 5b's EXTRA STUFF YOU GOT DONE items are a
list of what they did, and stay as they are.
- Bad: "Royce now has both answers; nobody is waiting on you tonight."
- Good: "Everything you closed today was toolkit upkeep, none of it revenue
  work. Give tomorrow's best hours to the revenue piece."

Step 4's estimates get no line here: the Command Center's own legend says
light blue is Claude's estimate.

### Step 5b: Extra stuff you got done (unclosed days only)

Skip when `SWEEP_DAY` is closed (close-day did this) or has `close_ready: 1`.
Otherwise make close-day's Step 1j list (`skills/close-day/SKILL.md`: what
counts, what doesn't, at most eight, each with where it shows) from what Step 2
read. **A midnight run after an afternoon one** starts from the afternoon file's
`## Extra stuff you got done` and adds what came after: keep those items, never
list one twice, at most eight in all. Put it in the sweep file under `## Extra stuff you got done`, and at the
top of the sweep's own `## Coaching` block in the note: the line
`EXTRA STUFF YOU GOT DONE`, the items, then a `COACHING` line before Step 5's
bullets. Write it by Step 4's safe-writing rule: re-read the note right before
the edit, and stop if it is now `status: closed` or has `close_ready: 1`. The
builder sees it in the Command Center straight away, and close-day starts from
it. None found: leave both out.

### Step 5c: Prepare the close (unclosed days only)

Skip when `SWEEP_DAY` is closed or has `close_ready: 1`. Otherwise write what
close-day's pass 1 would, so the companion can close the day itself the moment
the builder clicks **I'm done — close my day**: no Claude step, about a second.

- **Closing Note:** close-day Step 3's `## Closing Note`, two or three plain
  sentences for the closed-day card, from the day as Steps 2 to 5b read it.
- **Tomorrow's suggestions:** Step 3's open list in close-day Step 8's format.
  `### AI Suggested: Tomorrow's Top 3 (from last night's close)` holds the three
  strongest, then `### AI Suggested: More for tomorrow (from last night's close)`
  the rest, and `### AI Suggested: Delegate These` any that someone else should
  own (`1. **Task** → Person — why`). Each line is
  `1. **Verb-first title, about 8 words** — why <!--e:X-->`; close-day Step 3's
  rules apply, the settled check included (Step 3 here).
- **Not the carry-overs:** the builder keeps marking progress after the sweep,
  so the companion builds those from the note at the click.

They go under `## Prepared close` in the sweep file (Step 6). The companion
uses them only once the file says `status: complete`.

### Step 6: Write the sweep file

Write `$V/50-reference/sweeps/<SWEEP_DAY>.md` (create the folder if needed).
**Write it to `<SWEEP_DAY>.md.tmp` first, then rename it into place**, so a run
that dies halfway never leaves a file that looks finished. `swept_through` is
the start time from Step 1, with its UTC offset.

Suggestion lines use open-day's format exactly, so open-day can copy them:
a short title, then ` — <what it is, in plain words>. From: <source, who,
when> ([open](<link>))`, and the remaining estimate as `<!--e:X-->`. Open-day
Step 2n, "Write every suggestion so the builder knows what it is", has the
rules. Keep the link when you read the message: open-day can't find it later.

```markdown
---
sweep_day: 2026-11-17
swept_through: 2026-11-18T00:03:00-05:00
run: midnight
status: complete
missed:
  email: 2026-11-16T00:02:00-05:00
---
# Midnight sweep: Tuesday, Nov 17

## The day
- Meeting: security test with your manager (Fathom): the test passed. Your action: write the rollout plan.
- Shipped: four PRs merged (reporting-repo 233–237).
- Sent: six colleague notes on Slack.
- Claude threads: "Security test" (rollout plan drafted, not finished).

## Suggestions for Wednesday, Nov 18
1. Answer Alex on where the storage key lives — Alex is setting up file storage and can't finish without knowing which account holds the key. From: Slack DM from Alex, Nov 18, 2:05 AM ([open](https://example.slack.com/archives/D0/p1)) <!--e:0.25-->
2. …

## Likely already done
1. Record the demo video — The launch demo your manager asked for. You said "I've recorded it". From: Claude thread "Launch prep", Nov 17

## Possibly moot
1. …

## Waiting on others
- Your manager: grant admin rights — You need them on two repos to switch on the nightly backup; no reply yet. From: your Slack DM, Nov 17, 10:47 AM ([open](https://example.slack.com/archives/D0/p2))

## Re-check in the morning
- Sam's account-merge confirmation (link expires Wednesday 6 PM): search Slack from Sam since the sweep.

## Claude's progress estimates
- Write the rollout plan: 50% (draft in Claude thread "Security test", Nov 17)

## Extra stuff you got done
- Answered Alex on which account holds the storage key (Slack, 2:05 PM)

## Coaching for the morning
- …

## Prepared close
### Closing Note
The security test passed and four PRs merged. The rollout plan carries to Wednesday, half drafted, so start there while it's fresh.

### AI Suggested: Tomorrow's Top 3 (from last night's close)
1. **Finish the rollout plan** — The plan for turning the new tool on for everyone. The security test passed, so this is the next step. From: security test meeting with your manager, Nov 17 <!--e:1-->
2. …

### AI Suggested: More for tomorrow (from last night's close)
1. …

## Sources
- Read: Slack, Fathom, Gmail, Google Calendar, Claude sessions, vault notes, GitHub, task board
- Couldn't read: none
```

`## The day` is the record close-day builds the Work Log and meeting notes
from when the day is closed after the sweep: every meeting with its takeaways
and the builder's action items, what they shipped or sent, and where each
Claude thread got to, one line each with its source. Leave `missed:` out when
every source was read, and leave out any section that would be empty, except
`## Sources`.

### Step 7: Reply

Two lines at most, in this thread: what was swept and what's ready, e.g.
"Swept Tuesday, Nov 17: 14 suggestions ready for Wednesday, 3 already done,
2 progress estimates. Tomorrow's open-day starts from this." Name any source
that couldn't be read.

## Test mode

`midnight sweep -t [path]` or "test the midnight sweep": run every step, but
write nothing to the vault. The sweep file goes to `[path]` (or this session's
scratch folder), the estimates and coaching appear only inside it, under the
sections above, with the exact lines the run would have written, and the
idempotency check is skipped.

## Edge cases

- **Closed before 4 PM.** The afternoon run sees `status: closed` and skips.
- **Weekends.** The weekday schedule skips Saturday and Sunday nights.
  Monday's open-day starts from Friday's sweep and checks everything since.
- **The builder is still working when it runs.** Fine: estimates only go on
  unmarked tasks, any click of theirs replaces them, and every note edit
  re-reads first (Step 4).
- **Close-day runs while the sweep is still working.** The sweep file only
  appears, complete, at the very end, so close-day either finds none (and
  reads the day in full) or a finished one. The sweep stops writing to the
  note the moment it sees `close_ready: 1` or `status: closed`.
- **The day gets closed after the sweep.** Close-day starts from the sweep's
  work and replaces its coaching block with tonight's close (see close-day
  Step 0.7).
- **A source is switched off or disconnected.** Record it under `## Sources`;
  open-day says so in its capacity line.
