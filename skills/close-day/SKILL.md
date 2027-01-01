---
name: close-day
description: >-
  Automated end-of-day summary — pulls Google Calendar, Familiar screen captures,
  Fathom meeting summaries, sent email, sent Slack messages, and Claude session
  context to generate a daily note and update project session logs. Trigger
  phrases: close day, end of day, daily summary, wrap up, what did I do today,
  close out the day, daily close, eod, close day -t. Add `-t` (`close day -t`) to
  run against a throwaway test vault so real daily notes are untouched; add `-b`
  to bypass the visual companion and close in chat. Also: finish my coaching
  (re-runs the second pass when the companion says the coaching didn't finish).
---

# Daily Close

Synthesize the builder's full day from seven data sources into a daily note and project session updates. Write carry-over tasks to Asana.

## Data Sources

| Source | What It Covers | Access Method |
|--------|---------------|---------------|
| **Google Calendar** | Meetings scheduled, attendees, times | `gcal_list_events` MCP tool |
| **Familiar** | Screen activity — apps used, window titles, URLs, time distribution | Bash: scan `$HOME/familiar/stills-markdown/session-YYYY-MM-DDT*/*.md` frontmatter |
| **Fathom** | Meeting summaries, topics, action items, decisions | Bash: Python script calling Fathom API (see below) |
| **Sent Email** | Approvals, decisions, outbound communications | `gmail_search_messages` MCP tool (`from:me after:YYYY/M/DD before:YYYY/M/DD+1`) |
| **Sent Slack** | Conversations, decisions, coordination, context | `slack_search_public_and_private` MCP tool (`from:<@${SLACK_USER_ID}> on:YYYY-MM-DD`) |
| **Asana** | Pending tasks, overdue items, what was due today | Asana connector tools (`get_my_tasks`, task search) — resolve live names per the note in Step 1g |
| **Apple Health** | Personal-goal execution: workouts, exercise minutes, distance, HR, sleep, VO2 max | `mcp__apple-health__apple_health_workouts` and `mcp__apple-health__apple_health_daily` MCP tools (local server — stable name) |
| **Claude session context** | What was built, decided, and discussed in this conversation | Conversation history in current session |

## Builder Context

Read these before running any subsequent step, then substitute `${VAR_NAME}` references throughout this skill with the actual values.

**Read only the keys you need — never the whole file.** `.env` also holds
`ANTHROPIC_API_KEY`, `FATHOM_API_KEY` and `AIRTABLE_API_KEY`. Opening it whole copies those
secrets into the conversation transcript, which is written to disk and, on a hosted surface,
leaves the machine. None of the six keys below is a secret, so select them explicitly:

```bash
grep -E '^(OBSIDIAN_VAULT_PATH|SLACK_USER_ID|ASANA_WORKSPACE_GID|ASANA_USER_GID|PEOPLE_OPS_BASE_ID|SLT_BASE_ID)=' \
  ~/.claude/local-plugins/nsls-personal-toolkit/.env
```

This is the same rule as `CLAUDE.md` § *Handling Secrets*, one step earlier: that rule keeps
key **values** out of commands, this one keeps them out of the transcript entirely. Steps that
genuinely need a key (1h, 7d) still `source` the file inside a single Bash call and reference
only the variable *name* — that is fine, because the value never renders.

- `${OBSIDIAN_VAULT_PATH}` — vault location (used by daily note writes + session log scans)
- `${SLACK_USER_ID}` — Slack user ID (used in `from:` / `to:` search queries)
- `${ASANA_WORKSPACE_GID}` — Asana workspace
- `${ASANA_USER_GID}` — Asana user
- `${PEOPLE_OPS_BASE_ID}` — People Ops Airtable base
- `${SLT_BASE_ID}` — SLT Meeting Intelligence Airtable base (Step 1h SLT Meeting Actions sync)

Also read `${OBSIDIAN_VAULT_PATH}/50-reference/builder-profile.md` for role/categories/timezone — the categorization logic in Step 1b depends on it. If the `timezone:` field is absent, surface the gap and prompt once to pin it (see Date Discipline #4) — don't silently assume a default.

---

## Date Discipline

Sessions span midnight. A "today" or "yesterday" computed earlier in the session rots silently — this has repeatedly pointed the builder at the wrong day's closing page. Four rules, all load-bearing:

1. **Never trust a cached date.** Re-run `date +%Y-%m-%d` at every decision point that touches a date — before printing any companion link, before arming any wait-done listener, before writing any note. Never reuse a `$TODAY`/`$YESTERDAY` computed earlier in the conversation.
2. **No relative date words in user-facing output.** Every link and chat line names the absolute date + weekday: "close **Monday, July 13** — http://localhost:7777/?date=2026-07-13&closing=1" — never bare "yesterday"/"today". A stale-date error is then instantly visible to the builder.
3. **Re-validate listeners on fire.** A wait-done listener armed on day N can fire on a later day. When one fires, re-run `date` and trust the `<date>` in the `STATUS ... <date>` payload — re-check which date the event is actually about before acting; never assume it's the day you armed it.
4. **Timezone pinning.** Day boundaries depend on timezone. Read `timezone:` from `$OBSIDIAN_VAULT_PATH/50-reference/builder-profile.md`; if the field is absent, surface the gap and prompt once to pin it (e.g. "Your profile has no `timezone:` — your calendar suggests America/New_York; want me to pin that?"). An unpinned timezone makes "today" ambiguous near midnight — don't silently rely on the default.

---

## Output Discipline

**The user must never see raw Bash command output.** The CLI renders Bash tool calls and their output directly — you cannot hide them after the fact. So the rule is: **do not run Bash commands that produce multi-line output.** Instead:

- **Read files with the Read tool**, not `cat` or `grep` in Bash. Read tool output is collapsible; Bash output is not.
- **Use MCP tools** (Google Calendar, Asana, Fathom, Slack) instead of Bash for API calls.
- **If you must use Bash** (e.g., for Familiar data, file existence checks), write a single command that computes the summary internally and `echo`s only the one-line result:
  ```bash
  echo "Familiar: $(find $DIR -name '*.md' | wc -l | tr -d ' ') captures across $(ls -d $DIR/session-* 2>/dev/null | wc -l | tr -d ' ') sessions"
  ```
  NOT a command that dumps 50+ lines of app counts, timestamps, or file contents.
- **Never `cat` a file in Bash.** Use the Read tool.
- **Never run a Bash command whose output exceeds 3 lines** without `-v` mode.

If the user invokes with `-v` (e.g., `/close-day -v`), full verbose output is fine — show everything.

## Step-by-step Execution

### Step 0: Determine the date

Default to today (`date +%Y-%m-%d` — run it fresh NOW, never reuse a date computed earlier in the session; Date Discipline #1). Override by passing the date as an argument: `/close-day 2026-03-21`. **Always echo the date you're closing** in your first line ("Closing **Monday, 2026-07-13**…") so a wrong day is obvious immediately — absolute weekday + date, never "today"/"yesterday" (Date Discipline #2).

**Pending-close scan (honors a click made days ago).** The Command Center's "I'm done — close my day" button persists `close_ready: 1` into that day's note — a durable signal, unlike the live background listener (which only survives the current session). So before closing today, scan the last ~5 daily notes for any with `close_ready: 1` **and** `status:` not `closed`: that's a day the builder clicked closed but no session ever processed. If you find one (and no explicit date arg was given), target THAT date instead — the stale flag picks the *date*, but it is NOT fresh consent to synthesize: still route through Step 0.5's companion link and wait for a fresh click or typed "done" (see the hard rule there). If several, take the oldest first and mention the others. `close-day` clears `close_ready` when it writes the note, so a day is only ever caught once.

**Test-mode flag (`-t`):** if the invocation includes `-t` (e.g. `close day -t`), run the **entire skill against a throwaway test vault** so your real daily notes are never touched. The whole system keys off one variable, `$OBSIDIAN_VAULT_PATH` — so test mode is just: **before anything else, point that variable at the test vault.** Resolve the companion binary (the `"$TC"` lookup in Step 0.5) and run:

```bash
export OBSIDIAN_VAULT_PATH="$("$TC" test-vault)" || { echo "Test-vault setup failed — aborting so test mode never touches real notes."; return 1 2>/dev/null || exit 1; }
[ -n "$OBSIDIAN_VAULT_PATH" ] || { echo "Test-vault path empty — aborting to protect real notes."; return 1 2>/dev/null || exit 1; }
```

**The guard is load-bearing:** if `"$TC"` can't be resolved or `test-vault` fails, `OBSIDIAN_VAULT_PATH` would otherwise stay pointed at the **real** vault and the run would close real notes. In test mode, a failed setup must **abort** — never fall through to Step 0.5's chat fallback against the real vault.

`test-vault` creates + seeds the vault (`~/.claude/local-plugins/nsls-personal-toolkit/companion-test-vault/`, gitignored) and prints its path; it never overwrites existing notes. Every downstream step then reads and writes the test vault, and the companion shows a gold **TEST** banner. Pair with `open day -t` (plan into the test vault first) and `reset-day -t` (clear it).

**No collision with your real companion.** The test server is a separate instance on its own port (**7788**, vs the real **7777**) with its own pidfile (`.companion-test.pid`). In Step 0.5, when in test mode use the `--test` flag (`"$TC" status --test`) and never `"$TC" stop` without it — that would hit the real companion. If the test companion isn't already running, Step 0.5's start-if-needed step brings it up (against the test vault); if it still can't start, close-day simply closes in chat against the test vault.

The close routes through the **CLI companion** by default (Step 0.5 starts it if needed and sends you there to finalize), or runs in **chat** when you pass `-b` / `visual_mode: off` / aren't on a CLI surface. The companion only works where Bash can run a local server; anywhere it can't, Step 0.5's graceful fallback closes the day in chat.

### Step 0.5: Check the visual companion

**HARD RULE — fresh confirmation, every time.** Never synthesize/close without a fresh builder confirmation *this session*: either the companion click (via the `wait-done` listener armed below) or a typed "done". A `close_ready: 1` already present in the frontmatter from a previous session is **stale** — do not treat it as consent; send the builder to the companion link and wait. (A stale flag may still pick *which date* to close — see the pending-close scan — but never *whether* to synthesize it.)

**Resolving the binary** (same helper as open-day Step 8 — it builds the venv on first use, and when the machine has no Python ≥3.10 it first downloads the toolkit's own private runtime; never send anyone to python.org). Three steps, **in this order**:

1. Ask what a real run would do:
```bash
STATE="$(bash "$HOME/.claude/local-plugins/nsls-personal-toolkit/companion/ensure-companion.sh" --check)"
```
2. Warn BEFORE any wait: `build` → *"One-time setup — building your visual companion (~30 seconds)."* `build-python` → *"One-time setup — your visual companion is fetching its own Python and building itself; a few minutes, just this once."* (`ready` → say nothing.)
3. Resolve — with a 10-minute timeout when the check said `build-python`:
```bash
TC="$(bash "$HOME/.claude/local-plugins/nsls-personal-toolkit/companion/ensure-companion.sh")"
```
If `$TC` comes back **empty**, the companion genuinely can't run here — surface the stderr reason as the FIRST sentence of your reply (one plain line, no options menu; detail lands in `companion/.install.log`) and fall back to the chat close. Never print the build output.

**The companion is ON by default, and close-day routes you to it.** Skip this step (close as a pure CLI ritual, straight to Step 0.6) ONLY when the builder passed **`-b`** (bypass the companion this run — close in chat), OR `visual_mode: off` is set in `$OBSIDIAN_VAULT_PATH/50-reference/builder-profile.md`. **Note:** in close-day `-v` means *verbose* (see Output Discipline), NOT visual-off — the flag to close without the companion is **`-b`**.

**Assume there's more to mark — do NOT guess the day is already done.** The builder may have ticked progress through the day, but the close is exactly when they finalize it (end-of-day energy, last wins, gratitude/insight). So by default **send them to the Command Center to review before you synthesize** — and **start the companion if it isn't already running** (close-day may be the first thing run today). Only if they *tell* you it's already updated, or pass `-b`, do you skip straight to the close.

**Past dates get the companion too.** When the date from Step 0 isn't today (the builder is catching up on a day they never closed — common), still drive the companion: the `?date=YYYY-MM-DD` param scopes the whole page to that day's note, and every edit made there writes ONLY that date's note — today's note is untouched. Do NOT fall back to a chat-only close just because the date is in the past.

**Always give a clickable localhost link.** Present the URL as `http://localhost:<port>` (swap `127.0.0.1` → `localhost`) as a Markdown link, every time — never a raw IP. Closing without a link to click is a bug.

**Real browser, not the app panel.** Tell the builder to open the link in an actual browser tab (Chrome/Safari), **not** the Claude Code desktop "panel"/embedded view — edits made in the panel don't reach the local server and are lost silently (the companion shows an orange warning banner when it detects this). If the page won't load, use `http://127.0.0.1:<port>` — some machines resolve `localhost` to IPv6, which the IPv4-only server refuses.

1. **Resolve `"$TC"`** (above). Silent skip is ONLY for surfaces that can't run a local server. On a CLI surface, an empty `$TC` still closes in chat — but the resolver's stderr reason becomes the FIRST sentence of your reply (one plain line), per the rule above; a resolution failure is never silent.
2. **Check status, and start it if needed.** Run `"$TC" status` (add `--test` in test mode — see the `-t` section; the test companion is on port 7788). If it reports `Starting:`, wait ~3 seconds and re-run status once. If it reports `Not running`, start it **with the harness's run-in-background facility** (Bash `run_in_background` — never a bare `&`, which dies when the tool call's shell exits and takes the server with it):
   ```bash
   # serve auto-detects the test vault from OBSIDIAN_VAULT_PATH and starts the
   # test instance (port 7788, its own pidfile) — no flag needed on serve.
   OBSIDIAN_VAULT_PATH="$OBSIDIAN_VAULT_PATH" "$TC" serve --no-open
   ```
   Then, in a separate foreground call a couple of seconds later:
   ```bash
   # Re-check at the SAME scope you started. In test mode you MUST pass --test —
   # plain `status` reads the REAL companion's pidfile and will wrongly report
   # "Not running", forcing a needless chat fallback.
   "$TC" status          # in test mode: "$TC" status --test
   ```
   If it still won't start, **skip silently** and close in chat. Parse the address from the status output.
3. **Read the target date's daily note** at `$OBSIDIAN_VAULT_PATH/01-daily/<target-date>.md` (Step 0's date, default today). If it doesn't exist, skip this step.
4. **Open the Command Center in closing mode**, scoped to the target date: if the target is "today", re-run `date +%Y-%m-%d` NOW to resolve it (Date Discipline #1 — the session may have crossed midnight since Step 0), then build the URL as `/?date=<target-date>&closing=1` (`open "<url>"` on macOS; `start`/`xdg-open` on Windows/Linux). `?closing=1` forces the Command Center's end-of-day state (even if the note was never locked in); `?date=` pins the page — and every write from it — to that day's note. Give the builder the link + this prompt, **always naming the absolute weekday + date** (Date Discipline #2 — never "your day"/"today"/"yesterday" alone):

   > **Monday, July 13 (2026-07-13)** is open at http://localhost:<port>/?date=2026-07-13&closing=1 — **open it in your web browser (Chrome/Safari), not the app's embedded panel** (panel edits don't save; a separate window lets you alt-tab back here). Mark off where you landed: progress on your Top 3 and Bonus, any unplanned wins, habits, gratitude/insight, and your end-of-day energy. Say **done** when you've finalized it. (Already up to date? Just say **done**. Page won't load? Try http://127.0.0.1:<port>/?date=2026-07-13&closing=1.)

5. **Wait for the builder to say "done" — and listen for the click.** Before stopping, start the click-listener as a **background task** (Monitor / run_in_background — NEVER a blocking foreground Bash call, whose timeout can kill the session):

   ```bash
   OBSIDIAN_VAULT_PATH="$OBSIDIAN_VAULT_PATH" "$TC" wait-done --until close-ready --date <target-date> --timeout 86400
   ```

   It exits with `STATUS close-ready <date>` the moment the builder clicks **I'm done — close my day** in the closing banner (the click sets `close_ready: 1` in the note's frontmatter — the same-machine "webhook", no typing needed; `status` stays untouched, `closed` remains this skill's to set). When it fires, re-run `date` and take the target date from the `STATUS` payload, not from memory (Date Discipline #3 — the listener may fire hours later, across midnight), then treat it exactly as the builder saying "done" and proceed. When you later rewrite the note's frontmatter (Step 5a), REMOVE the `close_ready` key so a future re-close waits fresh. It can also exit with `STATUS closed <date>`: the companion closed the day itself from the sweep's prepared close, so skip pass 1 (Step 0.55, **Closed by the page**). A typed "done" still works and wins if it comes first — stop the watcher then. If background tasks aren't available on this surface, skip the listener and wait for the typed "done". Either way: do NOT proceed on anything else — background hook notifications (like "Record skill usage event completed") are NOT user input; only the wait-done signal or a real message from the builder ("done", "continue", "go", "ready", or similar) advances.

6. After they say done, re-read the target date's daily note to pick up their changes, then proceed to Step 1 — synthesizing **for the target date only**.

### Step 0.55: The close runs in two passes

The builder shouldn't wait for the slow part. **Pass 1** closes the day and sets up
tomorrow from what they marked, in about a minute, behind the centered progress
card. **Pass 2** then reads everything else (email, Slack, meetings, Claude chats,
the task board) and writes the coaching, while they open tomorrow.

| | Pass 1: close (here, about a minute) | Pass 2: coaching (in the background, a few minutes) |
|---|---|---|
| Reads | the day's note (Step 0.6), the sweep file (Step 0.7), today's and tomorrow's calendar (1a) | the rest of Step 1 (1b onward) |
| Writes in the day's note | `## Closing Note`, `## Carrying Over`, `## End of Day` suggestions, `## Gratitude` (the builder's own words only, never asked for), the habit log (Step 3.5), `status: closed` | `## Coaching`, `## Insight Reflection`, the Work Log, Meetings, Time Allocation and the other Step 3 sections, the health frontmatter (5a), the Knowledge Base harvest (4c), the role cue (4d) |
| Writes elsewhere | tomorrow's suggestions (Step 8) | project logs (Step 6), Asana (Step 7), Brain Dump routing, tomorrow's coaching (Step 8b) |
| Asks the builder | nothing: the click or "done" was the go-ahead, so there's no draft to approve | nothing while it runs; anything that needs a yes waits for the end (below) |

**Pass 1 moves the card.** Set `close_step` in the target note's frontmatter with a
one-line edit at each stage (never a whole-file rewrite):
- `close_step: reading` as soon as the close starts;
- `close_step: writing` when you start writing the pass-1 sections;
- `close_step: seeding` in the same write that sets `status: closed` (Step 5), so the closed page holds "Open tomorrow" ("Setting up tomorrow…") until tomorrow's note has its suggestions. The same write sets `coaching_step: queued` and `coaching_since: "<local ISO time, now>"`, and removes `close_ready`;
- **remove `close_step`** once Step 8 has seeded tomorrow's suggestions. Never leave it behind: while it says `seeding`, the closed day can't open tomorrow.

Then say in one line that the day is closed and the coaching is coming, give the
Step 10 offer to open tomorrow, and start pass 2.

**Closed by the page.** When the afternoon or midnight sweep prepared the
close (`## Prepared close` in its file, midnight-sweep Step 5c), the companion
closes the day on the click by itself: Closing Note, Carrying Over, tomorrow's
suggestions and `status: closed`, in about a second. So when the listener
returns `STATUS closed <date>`, or you start on a note that is already
`status: closed` with `coaching_step: queued`, **skip pass 1 and do only
pass 2, here in this session, in the foreground**: no background agent. Add
Step 3.5 (the habit log) to it, read only from the sweep's `swept_through`
(Step 0.7), and say one line first: "Your day is closed; I'm writing the
coaching now." **The bar moves at once:** pass 2's FIRST action for a day
closed by the page (or on "finish my coaching"), before it reads this skill any
further or any source, is the one-line edit `coaching_step: queued` →
`coaching_step: reading`. Otherwise the page sits on "queued" for minutes. If
the note has no `coaching_step` (a page close with no listener), add
`coaching_step: reading` and `coaching_since: "<local ISO time, now>"` in that
same first edit. If the key already says `reading` or `writing` (an earlier
pass 2 died), set it back to `reading` and `coaching_since` to now. A page close with no listener attached sets no `coaching_step`;
"finish my coaching" then also takes the most recent day closed this way whose
`## Coaching` has no `<!-- from: tonight's close -->` block.

**Pass 2 runs in the background.** Start it as a background agent (the Agent tool,
general-purpose, `run_in_background`) so this chat stays free: if the builder says
"open day" meanwhile, run open-day here while pass 2 works. Give the agent the
target date, the vault path (`$OBSIDIAN_VAULT_PATH`, which is the test vault in test
mode) and this instruction: *"Read <this skill's own file, e.g. `~/.claude/local-plugins/nsls-personal-toolkit/skills/close-day/SKILL.md`>
and do pass 2 for <date>, as Step 0.55 describes: the rest of Step 1, Steps 2, 3,
4c, 4d, 5a, 6 and 7, Brain Dump routing and Step 8b. Do the reading and the
writing, including Step 1j (things they did that weren't on their list). Don't ask the builder anything. End with a list of what needs their yes
(Asana creates or completions, Brain Dump routing, harvest items), each with the
exact change, anything already in today's plan that looks done, and a count of the
extra things you found."* **Fallback: if the background agent can't run, is refused (for example by a
hook) or fails to start, for any reason,** run pass 2 here, in the foreground,
right after pass 1. Never leave `coaching_step: queued` with nothing working on
it: the page turns that into "Didn't finish" after 30 minutes. The companion
still works meanwhile; only this chat is busy.

Pass 2 moves the small bar in the coaching section with `coaching_step` in the
closed day's frontmatter (one-line edits):
- `coaching_step: reading` when it starts reading sources;
- `coaching_step: writing` when it starts writing: its own one-line edit, made before the first section is written, never in the same write that removes the key;
- **remove `coaching_step` and `coaching_since`** in its last write, after tomorrow's coaching is in (Step 8b). A bar left behind turns into "Didn't finish" after 30 minutes.

Pass 2 writes **one section at a time**: re-read the note right before each edit
and change only that section, never the whole file. After a normal pass-1 close,
pass 1's sections are finished, so pass 2 doesn't change the Closing Note or
tomorrow's suggestions.

**After a close by the page, pass 2 checks what the page replayed.** The
Closing Note and tomorrow's suggestions were written by the sweep, hours before
the click, so they can be out of date (a message the sweep called unsent has
since gone out). Check both against the builder's final marks and what happened
after `swept_through`:
- **Closing Note:** rewrite it if any statement in it is no longer true (same
  shape, Step 3's template).
- **Tomorrow's suggestions:** remove one that is now done, and renumber the
  list. Only while tomorrow's note is still `status: planning` or has no status;
  re-read it right before the edit.

Change nothing else in either place.

It may **add** to Carrying Over (Step 1e-pre's Slack follow-ups run in pass 2),
below pass 1's lines and never replacing them. If tomorrow's note is still
`status: planning`, add each open follow-up to tomorrow's AI suggestions too;
otherwise list it at the end as a new follow-up for today.

**With an afternoon sweep** (Step 0.7), the builder sees the list of extra
things they did and a first coaching the moment the day closes: the sweep put
them in the note at 4 PM. Pass 2 then only reads what came after the sweep, so
it's short.

**When pass 2 finishes,** tell the builder in a line or two that the coaching is
in (and how many extra things it found), then show anything that needs their yes
and carry it out once they answer. If open-day is running, wait for its natural
pause.

**"Finish my coaching"** (what the companion tells the builder to say when pass 2
died): find the most recent daily note with `status: closed` and a
`coaching_step:` key, set `coaching_since` to now, and run pass 2 for that date.

In a chat-only close (`-b`, no companion) the same two passes run; the keys are
harmless there.

### Step 0.6: Read the day's captured signal

Read the **target date's** daily note (`$OBSIDIAN_VAULT_PATH/01-daily/<target-date>.md` — Step 0's date, which is today by default but a past date when catching up) and pull in everything the builder recorded during the day — whether they used the companion or filled the note by hand. **This is a read; the skill never authors the companion-written sections.** In CLI-only use these sections are simply absent, and this step degrades with no behavior change.

**(a) Top 3 / Bonus completion** — from `## Morning Check-in` → `### My Top 3` and `### Bonus`:
- `[x]`, or a trailing `<!--p:100-->` → **done (100%)**
- a trailing `<!--p:NN-->` marker where NN is 25/50/75 → **partial, NN%** (line still shows `[ ]`; the marker is an HTML comment, invisible in rendered Obsidian)
- `[ ]` with no marker, or with `<!--p:0-->` (the builder set it to zero over Claude's estimate) → **not started**
- a `<!--c:NN-->` marker and no `<!--p:NN-->` → **NN%, Claude's estimate**: the midnight sweep guessed it from evidence (it shows light blue in the Command Center) and the builder closed without changing it, so use it as the progress, and call it "Claude's estimate" in the Step 4 summary so they can correct it
- text also listed under `## Carrying Over` → the builder chose to **carry it forward**

**(b) Unplanned wins** — from `### Unplanned` under Morning Check-in. These are things the builder did that weren't on the plan and **wants credit for**. Fold them into the synthesized `## Work Log` and consider them for Achievements — they are real outputs, not noise.

**(c) Builder's own insight** — from `## Daily Insight` (the in-the-moment note the builder jotted, distinct from the close-day-authored `## Insight Reflection`). Use it as a **primary input** when writing the Insight Reflection in Step 3 — don't ignore or overwrite the builder's own read of the day; build on it.

Use all of the above to:
1. **Report a brief "Priorities vs. Reality" read** in the Step 4 summary — each Top 3 item with its outcome (done / NN% / not started / carried), plus any Unplanned wins.
2. **Seed Carrying Over** — any Top 3 **or Bonus** item that is <100%, **plus any item the builder moved to `### Deferred`** (defer = "not today, but keep it" — explicitly *not* a delete), that isn't already under `## Carrying Over` is a carry-over candidate; add it so it resurfaces in tomorrow's `/open-day`. Skip **only** items the builder **deleted** (`### Deleted`). **Preserve the time estimate:** if the item carries an `<!--e:X-->` marker (estimated *remaining* time — the builder may have updated it during the day), append that exact marker to the carry-over line (e.g. `- Reply to vendor thread <!--e:0.5-->`). The companion reads it to pre-fill tomorrow's estimate field; dropping it loses the builder's timeboxing data. **Never copy a `<!--c:NN-->` marker** onto a carry-over or a suggestion: it belongs to today's estimate only.
3. **Feed the Work Log and Insight Reflection** (b) and (c) above.

`<!--p:NN-->` markers and the `### Unplanned` / `### Done` / `### Deleted` / `### Deferred` / `## Daily Insight` sections are companion-written — read them, never author them from the skill. In CLI-only mode they simply won't be present. **Never create a `### Unplanned` (or `### Done`/`### Deleted`/`### Deferred`) heading anywhere else in the note — especially not under `## End of Day`.** The companion reads these only from inside `## Morning Check-in`; a same-named heading elsewhere makes builder input invisible (this happened: an End-of-Day `### Unplanned` swallowed unplanned wins silently).

### Step 0.7: Start from the sweep, if one already covered this day

The afternoon sweep (4 PM on the day) or the midnight sweep (after it) has
usually already done the heavy reading. Look for
`$OBSIDIAN_VAULT_PATH/50-reference/sweeps/<target-date>.md` with
`status: complete`. If it's there:

- **Collect only what the sweep didn't see, when it recorded the day.** If the
  sweep file has a `## The day` section, it holds the day's meetings (with
  takeaways and action items), what was shipped and sent, and where each Claude
  thread got to, up to `swept_through`: build the Work Log and meeting notes
  from it, and in Step 1 read Slack, email, meetings and Claude sessions only
  from `swept_through` minus 15 minutes onward (plus any source under its
  `missed:`, from the time recorded there). If the sweep ran after the day
  ended, that's nothing for the day itself: just glance at anything since that
  changes the picture (a late reply, a merge first thing this morning). **No
  `## The day` section: read the full day's sources as usual**; the rest of the
  sweep still helps. The day's calendar is cheap; read it whole.
- **The window ends with the day.** Closing a day after it ended (the next
  morning, after only an afternoon sweep): read from `swept_through` minus 15
  minutes to the end of the target day, not to now. What came later belongs to
  the next day.
- **Start the coaching from the sweep's.** The note's `## Coaching` has the
  sweep's bullets under `<!-- from: this afternoon's sweep -->` or
  `<!-- from: last night's sweep -->`. Check only what changed since
  `swept_through`, then write tonight's coaching in their place (label
  `<!-- from: tonight's close -->`), keeping what still holds and still passes
  Step 3's coaching rule (advice, never status; at most 4 bullets). That rule
  is for the bullets under `COACHING` only, never the EXTRA STUFF list.
- **Start Lauren's list from the sweep's.** Its `## Extra stuff you got done`
  is already in the note; Step 1j adds only what happened after `swept_through`
  (see there).

No sweep file: Step 1 runs in full, as below.

### Step 1: Collect data (run in parallel where possible)

**1a. Google Calendar — today's meetings**

Use the `gcal_list_events` MCP tool:
```
gcal_list_events(
  timeMin="YYYY-MM-DDT00:00:00",
  timeMax="YYYY-MM-DDT23:59:59",
  timeZone="America/New_York"
)
```
Extract: meeting title, start/end time, attendees (if `condenseEventDetails=false`).

**Classify each calendar event as a real meeting or a solo block:**

| Classification | Detection rules | Examples |
|---|---|---|
| **Real meeting** | Has attendees other than the builder (`attendees` array with 2+ entries, or 1 entry that isn't the builder) AND has a conferenceUrl or Zoom/Meet link | NSLS Coach Feedback Discussion, Warren / Marcus — FOL, All Staff Meeting |
| **Solo block** | No attendees (the builder is sole organizer, no `attendees` array), OR description contains "from /open-day", "Priority #N from /open-day", "Vitality block", "Growth block" | Focus: William reply, Prep: Warren FOL, Walk, Learn: Agentic harnesses |

Solo blocks created by `/open-day` are work time, not meetings. They typically appear as gray or colored blocks on the calendar with titles starting with "Focus:", "Prep:", "Walk", "Learn:", or "Review:".

**Impromptu meetings from Fathom:** Some meetings appear in Fathom but NOT on the calendar (e.g., ad-hoc Zoom calls). These are detected in Step 1c. They count as real meetings and should be included in the meeting count and the `## Meetings` section. Cross-reference Fathom results against calendar events by time overlap — any Fathom meeting without a matching calendar event is an impromptu.

The **meeting count** and **meeting time** metrics should include:
- Calendar events classified as real meetings (by attendee detection)
- Impromptu meetings from Fathom (not on calendar)

And should EXCLUDE:
- Solo calendar blocks (focus/prep/walk/learn/vitality/growth)
- Calendar events where the builder is the only participant

**1b. Familiar — screen activity, time tracking, and work categorization**

This step produces three outputs: (1) app/tool time distribution, (2) total active work hours, and (3) a work-category breakdown by department/function.

**Builder profile:** Before categorizing, read the builder's profile from their Obsidian vault at `[vault_path]/50-reference/builder-profile.md`. This file defines:
- `time_categories` — the work categories to use (varies by role: executive, department lead, manager, IC)
- `time_tracking_mode` — what summary line to produce (doing-vs-orchestrating, deep-vs-meetings, etc.)
- `data_sources` — which integrations are available (familiar, fathom, slack, etc.)

If no builder profile exists, fall back to the **Executive / SLT preset** categories (Coding/Building, Management/People, Product Management, Marketing/Sales, Admin/Ops, Learning/Research) — this is the default for backwards compatibility with the original builder's setup.

**IMPORTANT — Fathom dependency:** Step 1c (Fathom) must complete before the work categorization in this step, because Fathom meeting summaries are used to categorize Zoom/Meet time into the correct work category. Run the data collection (bash commands below) in parallel with Fathom, but defer the categorization logic until Fathom results are available. If the builder profile has `fathom: false`, skip the Fathom dependency and categorize meetings by window title only.

**Phase 1: Collect raw data (run in parallel with Fathom)**

```bash
# IMPORTANT: Use bash (not zsh) for these commands, or prefix with
# setopt +o nomatch 2>/dev/null; to prevent zsh glob errors when
# no sessions exist for the target date. All globs here use 2>/dev/null
# but zsh errors BEFORE the command runs if the glob itself has no matches.
# The safest approach: run these inside bash -c '...' or use ls + xargs
# instead of shell globbing.

FDIR="$HOME/familiar/stills-markdown"
SESSIONS=$(ls -d "$FDIR"/session-YYYY-MM-DDT* 2>/dev/null)
if [ -z "$SESSIONS" ]; then
  echo "NO_FAMILIAR_DATA"
else
  # Step 1: Get top-level app counts
  find $FDIR -path "*/session-YYYY-MM-DDT*/*.md" -exec grep -h "^app:" {} + 2>/dev/null \
    | sort | uniq -c | sort -rn

  # Step 2: Break down Chrome by window title
  find $FDIR -path "*/session-YYYY-MM-DDT*/*.md" -exec awk \
    '/^app: Google Chrome/{found=1} found && /^window_title_raw:/{print; found=0}' {} + 2>/dev/null \
    | sort | uniq -c | sort -rn

  # Step 3: Break down Slack by window title
  find $FDIR -path "*/session-YYYY-MM-DDT*/*.md" -exec awk \
    '/^app: Slack/{found=1} found && /^window_title_raw:/{print; found=0}' {} + 2>/dev/null \
    | sort | uniq -c | sort -rn

  # Step 4: Break down Warp by window title
  find $FDIR -path "*/session-YYYY-MM-DDT*/*.md" -exec awk \
    '/^app: Warp/{found=1} found && /^window_title_raw:/{print; found=0}' {} + 2>/dev/null \
    | sort | uniq -c | sort -rn

  # Step 5: Session timestamps for time calculation
  for s in $FDIR/session-YYYY-MM-DDT*/; do
    [ -d "$s" ] || continue
    first=$(ls "$s"*.md 2>/dev/null | head -1 | xargs basename | sed 's/.md//')
    last=$(ls "$s"*.md 2>/dev/null | tail -1 | xargs basename | sed 's/.md//')
    count=$(ls "$s"*.md 2>/dev/null | wc -l | tr -d ' ')
    echo "$first|$last|$count"
  done
fi
```

**Phase 2: Calculate active work time**

Use this algorithm to compute total active work hours from session data:

1. **Filter cron/screensaver noise:** Remove sessions with ≤3 captures AND duration < 30 seconds. These are typically automated wake-ups (often appearing at :29 or :59 past the hour every 30 min).
2. **Merge into work blocks:** Walk through remaining sessions chronologically. If the gap between the end of one session and the start of the next is ≤ 20 minutes, merge them into one continuous work block. Gaps ≤ 20 min represent short breaks (bathroom, coffee, thinking) — not leaving the desk. Include the gap time in the block duration.
3. **Filter trivial blocks:** Remove work blocks shorter than 5 minutes total — these are brief screen glances, not real work.
4. **Sum work block durations** = total active work hours.

Present work blocks as a compact list:
```
Work blocks: 03:31–11:50 (8.3h), 12:24–17:41 (5.3h)
On-screen active: 13.6 hours
```

**🛑 Phase 2b — On-screen hours are a FLOOR, never the day. Ask before you publish a total.**

Familiar sees screens. It cannot see in-person working sessions, and for this builder the
gap is routinely **3–5 hours a day** — enough to turn a 6.3h reading into an 11h day and to
move "meetings were 70% of the day" to 40%. Publishing the on-screen figure as the day's
work time is a **reporting error**, not a conservative estimate, and it has shipped more than
once.

So before writing Time Allocation:

1. **Ask the builder for the day's total work time**, in one line, offering the on-screen
   figure as the floor: *"Familiar shows 6.3h on-screen. What was the real total? (In-person
   work doesn't get captured — recent days have run 10–11h.)"* Ask even when it looks like a
   light day; a light screen day is exactly when the gap is largest.
2. **If the builder doesn't answer**, estimate off-screen from the ~13h/wk in-person baseline
   and label it an estimate. Never silently default to the on-screen number.
3. **Compute** `off_screen = total − on_screen`, and split it **≈50% product / ≈50% team
   management** unless the builder says otherwise.
4. **Never name the person** the in-person work happens with. It is company work; frame it as
   product / team-management hours.

**Every denominator downstream uses the TOTAL, not the on-screen figure** — the meeting
percentage, the Doing-vs-Orchestrating split, and any "X% of the day" claim. The category
table stays an on-screen measure and must be labelled as one.

This is a standing instruction from the builder (7/11 close-week), not a nicety.

**Phase 3: Categorize captures into work categories (after Fathom completes)**

Every capture gets assigned to exactly one **work category** based on app + window title. The categories represent the builder's functional roles:

| Work Category | What maps here |
|---|---|
| **Coding / Building** | Warp (terminal/Claude Code), Claude (desktop app), GitHub, Railway, VS Code |
| **Management / People** | Slack DMs with direct reports, Slack `#nsls-leadership`, Gmail (people-related), Messages, 1:1 meetings (from Fathom), Google Docs that are work journals (e.g. "Journal", "Work Journal") |
| **Product Management** | Slack product/engineering channels (see list below), Figma, Airtable, Clay, product-related Google Docs, product/strategy meetings (from Fathom) |
| **Marketing / Sales** | Slack marketing channels (see list below), recruiting tools, marketing Google Docs, sales meetings (from Fathom) |
| **Admin / Ops** | Obsidian, Asana, Google Calendar, NetSuite, Ramp, billing dashboards, revenue reports, Calendly |
| **Learning / Research** | YouTube, news sites (NYT, CNN, The Athletic), Reddit, documentation sites, tech blogs |
| **Personal** | **EXCLUDE from all totals** — Charles Schwab, Chase, Mercury, Monarch, IRS, SBA, any brokerage/bank/tax/loan/personal finance site |

**Slack channel → category mapping:**

Slack window titles follow the pattern: `ChannelOrPerson (DM|Channel) - theNSLS - N new items - Slack`

| Slack pattern | Category |
|---|---|
| `(DM)` with a single person name | **Management / People** (default for 1:1 DMs) |
| `(DM)` with multiple people (group DM) | **Management / People** |
| Channel contains `marketing`, `lifecycle`, `life-cycle`, `brand`, `content`, `social` | **Marketing / Sales** |
| Channel contains `product`, `engineering`, `tech`, `dev`, `ai-workbench`, `cs-tech`, `github`, `feedback` | **Product Management** |
| Channel contains `leadership`, `slt`, `executive` | **Management / People** |
| Channel contains `general`, `random`, `announcements` | **Admin / Ops** |
| `Threads` | **Management / People** (usually follow-ups on DMs) |
| `Search` or `Ignite` (different workspace) | **Admin / Ops** |

**Meeting categorization (using Fathom results):**

Zoom window titles just say "Zoom Meeting" and Google Meet shows the meeting name. To categorize meeting time:

1. Match Zoom/Meet capture timestamps against Fathom meeting time ranges.
2. Use the Fathom meeting title + summary to assign a category:
   - Titles containing "1:1", "1-1", "check-in", person names → **Management / People**
   - Titles containing "product", "roadmap", "sprint", "design review" → **Product Management**
   - Titles containing "marketing", "campaign", "brand", "content" → **Marketing / Sales**
   - Titles containing "board", "investor", "strategy", "all-hands", "SLT" → **Management / People**
   - Titles containing "standup", "sync" → check Fathom summary for topic, default to **Product Management**
3. Zoom/Meet captures that don't match any Fathom meeting → **Meetings (unmatched)** — show separately so the builder can mentally assign them.

**Chrome window title → category mapping:**

| Pattern in window_title_raw | Category |
|---|---|
| `YouTube` | Learning / Research |
| `Gmail` or `Leadership and Success Mail` | Management / People |
| `- Airtable` | Product Management |
| `Meet -` (with 🔊 or without) | Meetings — categorize via Fathom (see above) |
| `- NetSuite` | Admin / Ops |
| `- Google Docs` | Inspect title: journals/check-ins → Management; product specs → Product; default → Admin / Ops |
| `- Google Sheets` | Admin / Ops (default) or inspect title for context |
| `Google Calendar` or `endar - Week of` | Admin / Ops |
| `New York Times`, `The Athletic`, `CNN`, news domains | Learning / Research |
| `- Google Slides` | Inspect title: board/strategy decks → Management; product decks → Product |
| `GitHub` or `github.com` | Coding / Building |
| `Railway` | Coding / Building |
| `Figma` | Product Management |
| `Calendly` | Admin / Ops |
| `Claude` (web) | Coding / Building |
| `Fathom` | Admin / Ops |
| `Ramp` | Admin / Ops |
| `Charles Schwab`, `Schwab`, `chase.com`, `Chase`, `Mercury`, `Monarch`, `IRS`, `irs.gov`, `SBA`, `sba.gov` | **Personal — EXCLUDE** |
| Any brokerage, bank, tax, loan, or personal finance site | **Personal — EXCLUDE** |
| Unknown/other | Admin / Ops (catch-all) |

**Local title overrides — apply these BEFORE the catch-all.** Some window titles
need a category the table cannot infer: internal initiatives, and tools whose
titles carry no recognisable app suffix so no keyword matches them. Keep those
in `~/.claude/close-day-title-overrides.txt` — one `pattern → Category` per
line, `#` for comments, absent file means no overrides. Read it every run.

They live outside this repo on purpose. The overrides that matter most name
internal work that may be unannounced, and this repo is public; a categorisation
rule is not worth disclosing a project through.

**⚠️ Catch-all audit — do this before publishing Time Allocation.** `Chrome
(other)` and `Google Docs` are where miscategorisation hides, because a bare app
title matches no keyword and falls through to Admin / Ops. **Any single window
title above ~5% of the day's captures must be categorised by hand, not by the
table** — check it against the overrides file first, and add it there if it is
going to recur.

Two real misses on 2026-08-14/15 motivated this: a management-initiative doc
(1,044 captures — 29% of Friday, the day's single largest object) and an
internal strategy tool (922 captures Saturday) both fell to Admin / Ops. Friday
reported 20% management time when the truth was 45%. Neither had a keyword, and
nothing flagged it — the number simply came out wrong.

When you override, footnote it in the note so the figure stays auditable.

**IMPORTANT — Personal finance exclusion:** Always exclude ALL personal finance captures from the report and from all totals before computing percentages or hours. Company finance tools (NetSuite, Ramp) ARE included.

**Phase 4: Produce the Time Distribution and Time Allocation outputs**

**Time Distribution** (same as before — flat list of tools/apps sorted by capture count):
Present as a flat list sorted by capture count. Do NOT nest Chrome sub-categories under a "Chrome" parent — instead, show each category (YouTube, Gmail, Airtable, etc.) as a peer alongside Slack, Warp, Obsidian, etc. Only show categories with ≥1% of total captures.

**Time Allocation** (NEW — work category breakdown as a table):

```markdown
## Time Allocation

| Category | Hours | % | Top tools |
|---|---|---|---|
| Management / People | 4.1h | 30% | Slack DMs, Gmail, 1:1s |
| Coding / Building | 3.1h | 23% | Warp, Claude Code, GitHub |
| Admin / Ops | 1.7h | 13% | Obsidian, Calendar, NetSuite |
| Meetings | 1.6h | 12% | Zoom, Google Meet |
| Product Management | 1.5h | 11% | Figma, Airtable, product docs |
| Learning / Research | 1.4h | 10% | YouTube, news |
| Marketing / Sales | 0.1h | 1% | Recruiting |

### Total work time: ~17 hours

| | Hours | Source |
|---|---|---|
| On-screen (Familiar) | 13.6h | measured |
| **Off-screen in-person work** | **~3.4h** | builder's estimate |
| **Total** | **~17h** | |

Off-screen splits ≈50% product / ≈50% team management. Familiar cannot see in-person
working sessions, so the on-screen figure is a floor, never the day.

**On-screen blocks** (3:31 AM – 5:41 PM): 3:31–11:50 (8.3h), 12:24–5:41 (5.3h)
**Meeting time: ~7h across 9 meetings — 41% of the ~17h day**
Doing vs. Orchestrating, against the full day: ~28% hands-on building, ~44% managing/meeting,
~28% admin/research. The category table above measures **screen attention only**.
```

**The Total work time block is mandatory.** A Time Allocation section that leads with the
on-screen figure, or computes a percentage against it, is wrong — see Step 1b Phase 2b.

The "Doing vs. Orchestrating" line is a quick summary:
- **Doing** = Coding / Building
- **Orchestrating** = Management / People + Meetings + Marketing / Sales
- **Supporting** = Admin / Ops + Learning / Research + Product Management

This gives the builder a fast read on how much time they spent building things themselves vs. directing others vs. overhead.

The **"Meeting time"** line is an orthogonal metric — it cross-cuts all categories. A 1:1 with Chris counts as both "Management / People" time AND meeting time. This tells the builder how much of their day was synchronous vs. async, regardless of topic.

**What counts as a meeting (include in count + hours):**
- Calendar events with attendees other than the builder (detected via `attendees` array)
- Impromptu meetings found in Fathom but NOT on the calendar (detected by comparing Fathom meeting times against calendar event times — no overlap = impromptu)

**What does NOT count as a meeting (exclude from count + hours):**
- Solo calendar blocks created by `/open-day`: titles starting with "Focus:", "Prep:", "Walk", "Learn:", "Review:", or descriptions containing "from /open-day", "Vitality block", "Growth block"
- Calendar events where the builder is the sole attendee/organizer (no other participants)
- These are work time — they go into the Time Allocation categories (Coding/Building, Admin/Ops, etc.) but not the meeting metric

**Label:** Use `**Meeting time: ~Xh across N meetings**` (not "Meeting time (calendar)") since the count includes both calendar and Fathom-only meetings. If impromptu meetings are included, note them: `— includes N impromptu`.

**1c. Fathom — meeting summaries and action items**

Use the Fathom MCP tools (no API key or Python script needed):

**The date window must be the user's *local* day, converted to UTC, and the fetch must be scoped to the builder's own recordings.** Both rules are documented at length in `skills/harvest-meeting/SKILL.md` Step 2, which names close-day as the common case for the first one — reuse that pattern, don't re-derive it.

`created_after` / `created_before` are absolute UTC instants, so hardcoding `T00:00:00Z`–`T23:59:59Z` asks for the UTC day, not the day the user means. Nobody on this team is in UTC (Pacific through Central), so that mistake silently drops every evening recording — a 7pm PT meeting on the 5th is `00:00Z on the 6th` — and leaks in early-morning meetings from the previous local day. **close-day runs in the evening, so this is the common case, not an edge case.** Compute the bounds from the local zone first.

**And they filter Fathom's `created_at`, not the meeting's own time — so FETCH WIDE, THEN FILTER.** `list_meetings` has no meeting-time parameter at all (its filters are `created_after` / `created_before` / `recorded_by` / `teams` / `cursor` / `max_pages` / `include_*` — there is nothing else to pass), and `created_at` is when the recording landed, not when the meeting happened. **close-day is the worst case for this**: it runs in the evening, so the last meeting of the day is often still processing, and a recording created just after local midnight is created *outside* today and vanishes from today's note — while an older call re-uploaded this afternoon shows up as today's work. Query a **creation window padded by 2 days on each side**, then keep only the meetings whose own **meeting date** is the target day.

> **Filter on the meeting date, because that is the only meeting-time field this tool returns.** `list_meetings` answers with a rendered listing, one line per recording — `- <title> | YYYY-MM-DD | id: <recording_id> | url: <url> | recorded by <name> | <invitees>` — and that bare `YYYY-MM-DD` is its *only* temporal field. There is **no `scheduled_start_time` and no `created_at` on this surface**: `scheduled_start_time` is real but belongs to the Fathom **REST** API (`api.fathom.ai/external/v1`) that `skills/person-intelligence/scripts/` call with an API key, a different surface entirely. Post-filtering on a field the response does not carry does nothing at all, and the ±2d pad then goes unopposed — a **5-day** window rendered as today. Date-only filtering cannot separate a meeting an hour either side of local midnight; that residual is hours wide, against the four days the unfiltered pad costs.

```bash
python3 - "$TARGET_DATE" <<'PYEOF'
import sys
from datetime import datetime, timedelta, timezone
d = sys.argv[1]                                   # YYYY-MM-DD, the user's local calendar day
# A naive datetime's .astimezone() attaches the machine's local offset *for that datetime*,
# so each boundary lands on the right side of a DST change. Build EACH boundary from its own
# naive wall-clock time. Do not derive the end by adding timedelta(days=1) to start_local: an
# aware datetime carries a FIXED offset, so arithmetic reuses midnight's offset and the end
# boundary gets the wrong one on DST transition days (window 1h too long on spring-forward →
# leaks the next local day; 1h too short on fall-back → drops the last hour of recordings).
start_local = datetime.fromisoformat(f'{d}T00:00:00').astimezone()
end_local   = datetime.fromisoformat(f'{d}T23:59:59').astimezone()
fmt = lambda t: t.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
# The TRUE day — the meeting DATE each listed meeting is tested against below.
# A date, not an instant: the bare YYYY-MM-DD in the listing is the only
# meeting-time field list_meetings returns.
print(f'keep_date: {d}')
# The FETCH window — creation time, padded so a still-processing evening recording
# is still returned. The pad only widens what comes back; the post-filter is what
# makes the result the day.
PAD = timedelta(days=2)
print(f'created_after:  {fmt(start_local - PAD)}')
print(f'created_before: {fmt(end_local + PAD)}')
print(f'(local day {d} in {start_local.tzname()}; fetch window padded ±2d)')
PYEOF
```

Then pass the two **padded** values, plus the recorder filter:

```
list_meetings(        ← the Fathom connector's tool; resolve the live mcp__<uuid>__ name from this session's tools
  created_after=<padded UTC start>,
  created_before=<padded UTC end>,
  recorded_by=["<the builder's own email>"],
  include_summary=true,
  include_action_items=true,
  max_pages=3
)
```

**Then post-filter the listing on the meeting date, before anything else uses it.** Read the `YYYY-MM-DD` on each listing line and keep the meeting only when it equals `keep_date`. Discard the rest; they are the padding doing its job, not today's work.

> **A listing line whose date you cannot read is not silently kept or silently dropped.** This surface has no second temporal field to fall back on, so **keep it** — dropping a real meeting is the worse error — and say so: `Step 1c: N meeting(s) had no readable date; kept unfiltered, check them.` Name their titles so the unfiltered ones are visible rather than assumed.

> ⚠️ **`recorded_by` is not optional.** Without it the call returns every recording the builder can *see*, coworkers' included — and a coworker's same-titled meeting then lands in the daily note with the wrong attendees and the wrong takeaways. Get the email from the Fathom connector's `get_identity` rather than assuming it.
>
> **Use these parameter names exactly.** There is no `start_date`, `end_date`, `owner_email`, or `recording_start_time` on this tool; passing those means the date and recorder filters are silently dropped and you get the newest page of *everything the user can see*.

**Heartbeat both windows**, so a timezone mismatch is visible instead of looking like a quiet day and so the pad is never mistaken for the day: `Step 1c: Fathom fetch <created_after> → <created_before> (±2d pad); kept M of N by meeting date == YYYY-MM-DD, <tz>`. **M must be smaller than N on most days** — a ±2d pad that returns nothing to discard usually means the filter did not run.

For each meeting **kept**, extract: title, time, attendees, summary key points, action items, and fathom URL. If nothing survives the filter, skip this section.

If you need the full transcript for a specific meeting (e.g., to extract decisions or detailed context), use `get_meeting_summary(recording_id=<id>)`. Fetch at most 3 transcripts to keep the context manageable.

**Always date-scope the call** — `created_after` / `created_before` narrow it to a five-day creation window around the target day. That is fast (< 5 seconds) instead of paginating through all meetings since 2023. The ±2d pad is a fetch bound, not the day: the meeting-date filter above is what makes the result the day.

**1d. Sent Email — outbound communications**

Use the Gmail connector's thread search with the **date form**, **fetch wide, then filter on each message's own send time** — the same pattern as Step 1c. Do not use epoch seconds, and do not search the bare local day.

```bash
python3 - "$TARGET_DATE" <<'PYEOF'
import sys
from datetime import datetime, timedelta
d = sys.argv[1]                                    # YYYY-MM-DD, the builder's local calendar day
day = datetime.fromisoformat(f'{d}T00:00:00')
print('after: ', (day - timedelta(days=1)).strftime('%Y/%m/%d'))
print('before:', (day + timedelta(days=2)).strftime('%Y/%m/%d'))
print('keep_date:', d)
PYEOF
```
```
search(query="from:me after:<after> before:<before>", view="THREAD_VIEW_METADATA_ONLY", pageSize=50)
get_thread(threadId=<id>, messageFormat="MINIMAL")   # once per thread — search results carry no date
```

Keep a message only when its labels include `SENT` **and** its `date` (UTC, ends in `Z`) converts into `keep_date` in the builder's timezone. Filter per message, not per thread: a thread that matched can hold sends from other days.

> ⚠️ **Why not the narrow forms.** Date-form `after:`/`before:` resolve to the UTC day through the API: on 2026-10-12 a bare-day query returned 1 sent email while ~200 Houston invites sent at 6:25 PM MDT (00:25Z next day) were silently excluded, and close-day reported the outreach as not sent. **Epoch seconds are not the fix** — the connector ignores them. On 2026-10-27 `from:me after:<epoch> before:<epoch>` and `in:sent` with the same bounds both returned zero threads on a day with sent mail, which close-day then reported as a list of 4 emails pulled from a looser retry, two of which were sent the next morning. A ±1-day pad on the date form plus a per-message filter is what holds.

**Heartbeat the window and the filter**, so an empty result is visible: `Step 1d: Gmail <after> → <before> (wide); N threads fetched, M sent messages kept for YYYY-MM-DD (<tz>)`. If M is 0 on a day with meetings or Slack activity, say so and say the search may be failing — never write "no email sent". If more than one page comes back, paginate and run the per-message filter over **all** candidate threads first (the padded following day can crowd out the target day's threads, so never cap before filtering), then limit only the summary to the 30 most recent kept messages and report the `resultCountEstimate`.

Extract: who the builder emailed, subject, and the snippet. Look for approvals, decisions, delegations, and follow-ups. **A reply is not an original send** — describe it by what it did ("approved", "OK'd the wording"), and read the quoted text beneath it for what it approved. Don't write "sent X" for a one-line reply.

**1e. Sent Slack — conversations and coordination**

Use the `slack_search_public_and_private` MCP tool:
```
slack_search_public_and_private(
  query="from:<@${SLACK_USER_ID}> on:YYYY-MM-DD",
  sort="timestamp",
  limit=20,
  include_context=false
)
```
Your Slack user ID is in `${SLACK_USER_ID}` from `.env`. Extract: who he messaged, what channels, key topics discussed. Group by conversation thread — don't list every individual message, summarize the thread topic. Distinguish work conversations from personal. Skip trivial messages ("ok", "thanks", reactions).

**1e-pre. Slack follow-up scan (today only)**

> Ported from `nsls-personal-toolkit` PR #12 ("Add Slack follow-up scan to /open-day and /close-day") on 2026-05-27. Catches commitments the builder made and incoming asks left pending — so they roll into Carrying Over instead of evaporating overnight. The plain Sent-Slack scan in 1e only sees outbound messages; this step adds the inbound side.

**Two parallel queries scoped to today (`on:YYYY-MM-DD`):**

1. **Today's sent messages** — find commitment language
   ```
   slack_search_public_and_private(
     query="from:<@${SLACK_USER_ID}> on:YYYY-MM-DD",
     sort="timestamp",
     limit=20,
     include_context=false
   )
   ```
   Filter for: "I'll", "I will", "I can", "let me", "going to", "I'll put on the calendar", "I'll send", "I'll draft", "by EOD", "by Friday", "happy to", "let's do it", "yes" (when in response to a proposed action).

2. **Today's incoming asks** — find threads where someone asked the builder something and they didn't reply, OR where their reply was a commitment that wasn't acted on by EOD.
   ```
   slack_search_public_and_private(
     query="to:<@${SLACK_USER_ID}> on:YYYY-MM-DD",
     sort="timestamp",
     limit=20,
     include_context=true
   )
   ```
   For each result, use the context (or `slack_read_channel` with `limit=5` on that channel/DM) to determine the conversation state: did the builder respond? Was the response substantive or a deferral?

**Cross-reference against today's data:**
- Commitments visible in **Sent Email** (1d) or **Claude session context** (1f) → mark as "kept"
- Commitments mentioned in **Familiar window titles** (1b) showing relevant work → mark as "in progress"
- Otherwise → flag as "open"

**Surface in the Carrying Over section** of today's daily note as:

```markdown
### Slack threads to follow up

- [HH:MM] in [channel/DM]: committed to "[short description]" — status: open / in progress / kept
- [HH:MM] in [channel/DM]: [Name] asked "[question snippet]" — no reply yet — [permalink]
```

Also create P2 Asana tasks for each "open" item via Step 7c (carry-over task creation) with the description noting the Slack source and permalink.

**Rules:**
- Skip the builder's own bot DMs (SLT EA Bot, Signal) unless they contain a person-facing commitment
- Skip "ok", "thanks", "got it", reactions
- Suppress items that already appear in today's Asana tasks created by other steps
- Limit to 8 entries — beyond that, surface a "and N more" line and let the builder triage

**1f. Claude session context**

Review the current conversation for:
- What was built or changed
- Key decisions made
- Projects touched (match against known project mappings from `/log` skill)
- Open items and next steps

Also check if any other Claude Code sessions ran today by scanning (the
project-dir name encodes the home path, which differs per OS — list the dirs
first and match, don't assume the macOS `-Users-<name>` form):
```bash
ls -t ~/.claude/projects/ | head -5   # find the dir(s) for this machine's home path
ls -la ~/.claude/projects/<matching-dir>/*.jsonl | grep "$(date +%b\ %d)" 2>/dev/null
```
If nothing matches (fresh install, different layout), skip this signal silently.

**1f-bis. Apple Health — personal-goal execution + sleep**

Call both tools for the target date AND the day after:
```
mcp__apple-health__apple_health_workouts(date="YYYY-MM-DD")              # target date
mcp__apple-health__apple_health_daily(date="YYYY-MM-DD")                 # target date — activity, exercise, walk evidence
mcp__apple-health__apple_health_daily(date="YYYY-MM-DD+1")               # day after — pulls the sleep that happened during the target night
```

**Sleep semantics (read carefully):** Apple Health keys sleep by the date you wake up. So sleep that happened on the night of the target date appears in the `(target + 1)` record, NOT the target record. By the builder's rule, **last night's sleep belongs on today's note** — i.e., sleep during the target night belongs on the FOLLOWING day's note next to the Energy line.

When close-day runs the day after the target (the common case), the `(target+1)` data is available and close-day writes the sleep summary into the following day's `## Morning Check-in` section, on a new line above `- Energy:`:

```
- Last night's sleep: 6h 48m total · 36m deep · 1h 53m REM · 36% restorative · HRV 60
- Energy:
```

If `(target+1)` data is not yet synced (export typically syncs by mid-morning), write:
```
- Last night's sleep: _pending — export not yet synced. /open-day will backfill once available._
- Energy:
```
If the response carries `warnings`, the export file exists but iCloud has not downloaded it to this Mac (the server skips it rather than blocking). Use the same placeholder but say *"export exists, iCloud has not downloaded it yet"* — that points at the Mac's iCloud sync, not the phone.
Then `/open-day` next morning replaces the placeholder with the real numbers.

Cross-reference against the morning note's `Top 3` and `Goal cues today` (read the morning note from `01-daily/YYYY-MM-DD.md` if it exists). Extract:
- **Formal workouts** from the target-date `workouts[]` array (logged on Watch)
- **Unlogged exercise** when `activity.exercise_min ≥ 20` AND `activity.distance_mi ≥ 1` AND `heart.hr_max ≥ 110` but `workouts[]` is empty — the activity happened, just wasn't tagged on the Watch
- **Steps + distance** as a baseline vs prior-day comparison
- **Sleep** from the `(target+1)` record — write to the following day's note per the rule above
- **VO2 max** trend when VO2 max is a goal

Distinguish "didn't do it" from "did it but didn't log it on the Watch." An unlogged walk that hit the distance/HR/time threshold is a logging gap, not a discipline gap — say so explicitly in the Insight Reflection and the Personal Goals Activity section.

**Goal-hit booleans:** As part of this step, decide for each active personal goal whether it moved today. This drives the `goal_<slug>_moved` frontmatter key written in Step 5a ("Goal tracking frontmatter") for the exact mapping. The boolean follows the same ✅/🔶/❌/⚪ classification used in the Personal Goals Activity section (Step 3).

**1g. Asana — pending tasks and what was due**

> **Connector tool names are per-machine.** claude.ai connector tools (Asana,
> Fathom, Slack, Gmail, Calendar, Airtable) are namespaced `mcp__<uuid>__<tool>`
> and the UUID differs on every install — never call a hardcoded name. Find the
> tool in THIS session's tool list by its suffix (e.g. `get_my_tasks`; suffixes
> can vary slightly by connector version — match by capability). **If no Asana
> tools exist in this session, the connector isn't connected: say so plainly —
> "No Asana connected, so no task sync today; connect it via Settings ›
> Connectors (Ctrl+,/Cmd+,) to include tasks" — and skip 1g and Step 7. Never
> skip silently.**

Run in parallel with other data collection. Two calls:

**Call 1: Get all incomplete tasks assigned to the builder**
```
get_my_tasks(
  completed_since="now",
  limit=100,
  opt_fields="name,due_on,projects.name,assignee_section.name"
)
```

**Call 2: Search for tasks that were due today or are overdue**
```
search_tasks(         ← named `asana_search_tasks` on older connector versions
  assignee_any="me",
  completed=false,
  due_on_before="YYYY-MM-DD",  // the target date
  sort_by="due_date",
  sort_ascending=true,
  opt_fields="name,due_on,projects.name",
  limit=50
)
```

From the results, extract three lists:
1. **Overdue tasks** — incomplete tasks with `due_on` before today
2. **Due today** — tasks with `due_on` = today's date
3. **Upcoming** — tasks due in the next 3 days (context, not displayed unless relevant)

Include the overdue and due-today lists in the daily note's `## Asana` section. These inform the Carrying Over section and help the builder see what slipped.

**Filtering:** Skip auto-generated noise like "It's time to update your goal(s)" — only include real tasks the builder created or was assigned.

**1h. SLT Meeting Actions — open items from the SLT knowledge base**

Pull the builder's open Meeting Actions from the SLT Meeting Intelligence base. These are action items committed to in SLT meetings, tracked separately from Asana. Many have no due date but are time-sensitive (retreat prep, offsite logistics, quarterly deliverables).

- **Base:** `${SLT_BASE_ID}`
- **Table:** `tblasgjUjadHCqzrg` (Meeting Actions)
- **Auth:** `AIRTABLE_API_KEY` env var (already exported in the builder's shell)

**CRITICAL — query pattern gotchas:**
- `{assignee_name}` in `filterByFormula` **silently fails** with `INVALID_FILTER_BY_FORMULA: Unknown field names: assignee_name`. The display name in Airtable differs from our schema doc.
- Safe default: filter on `{status}` only (which works), return fields by ID with `returnFieldsByFieldId=true`, then Python-filter by assignee name.
- This is the same pattern documented in the MEMORY.md Airtable gotchas section — field IDs in formulas don't work; schema doc names may drift from display names.

```bash
python3 -c "
import httpx, os, urllib.parse

key = os.environ['AIRTABLE_API_KEY']
BASE = '${SLT_BASE_ID}'
TABLE = 'tblasgjUjadHCqzrg'

formula = \"AND(NOT({status}='Completed'),NOT({status}='Not doing'))\"
fields = ['fldiPWq8q3NXyNXil',  # action_description
          'fldJleDMJFfcj5gPN',  # status
          'fldXZJaatwC9FNbtX',  # due_date
          'fldmpu3lN0lrgrdSa',  # assignee_name (text)
          'fldJ1EKcHoncBtkoo',  # Priority
          'fldJpobWjo3J7uWuc',  # action_type
          'fldZlxizRCZnHvWH0']  # meeting (linked)
field_params = '&'.join(f'fields[]={fid}' for fid in fields)

all_records = []
offset = None
while True:
    u = f'https://api.airtable.com/v0/{BASE}/{TABLE}?filterByFormula={urllib.parse.quote(formula)}&{field_params}&returnFieldsByFieldId=true&pageSize=100'
    if offset: u += f'&offset={offset}'
    r = httpx.get(u, headers={'Authorization': f'Bearer {key}'}, timeout=30)
    data = r.json()
    all_records.extend(data.get('records', []))
    offset = data.get('offset')
    if not offset: break

# Filter to the builder's actions by first name (see builder-profile.md), e.g. 'Alex':
mine = [r for r in all_records if BUILDER_FIRST_NAME in (r.get('fields', {}).get('fldmpu3lN0lrgrdSa') or '')]
# Classify by due_date: overdue / due today / upcoming / no date
# Emit record ID alongside each for Step 7d matching.
"
```

**Field IDs reference (Meeting Actions):**
- `fldiPWq8q3NXyNXil` — action_description (richText)
- `fldJleDMJFfcj5gPN` — status (singleSelect: Not Started / In Progress / Completed / Deferred / Not doing)
- `fldXZJaatwC9FNbtX` — due_date (date)
- `fldmpu3lN0lrgrdSa` — assignee_name (text — safe for Python filter)
- `fldJ1EKcHoncBtkoo` — Priority (1-Today / 2-This week / 3-Later / Waiting on)
- `fldJpobWjo3J7uWuc` — action_type (Task / Decision / Info / Parking-Lot)
- `fldZlxizRCZnHvWH0` — meeting (linked → Meetings table)
- `fldkqhlQRTug3A1ui` — Task Complete (checkbox)
- `fldo7xzjuXIneaw5J` — Notes (richText — context/why)

**Status option IDs for Step 7d writes:**
- Completed: `sel7EJRN91l6qVRHm`
- In Progress: `selfOZiZ8QJ9jfDnw`
- Not Started: `selSlSYN2tjGdZHZa`

**Classify into 4 buckets** for the daily note:
1. **Overdue** — `due_date < today` and status ≠ Completed
2. **Due today / this week** — dated within next 7 days
3. **Retreat blockers / time-sensitive** — no due date BUT action_description mentions retreat, offsite, Tue/Wed/Thu logistics, or known upcoming deadline (infer from Fathom meeting context in Step 1c)
4. **Strategic backlog** — no due date, not time-sensitive. Compress to a single paragraph listing names; don't bullet individually unless ≤5 items.

**Carry each record's Airtable record ID forward** so Step 7d can comment on or complete them without a second lookup.

**Sanity check:** The full open-actions query should return 50-100+ records across all assignees. If it returns 0 or errors, the formula reverted to field IDs — switch back to the working pattern above.

**1i. Task Evidence Detection — find what you finished but haven't checked off**

After Steps 1a–1g are collected, cross-reference the builder's open Asana tasks and any SLT Meeting Actions against evidence of completion or significant progress. **This step detects — it does not write.** Confirmations happen in Step 7.

**Sources to scan (use data already collected above):**

| Source | What to look for |
|---|---|
| **Obsidian session logs** | Scan `## What Was Done` sections of all `*/sessions/$DATE.md` files found under `20-projects/` |
| **Familiar window titles** | High capture count (≥30) on a window title related to the task — indicates substantial work time |
| **Slack sent messages (1e)** | The builder's outbound messages mentioning the task or deliverable with completion language ("done", "sent", "finished", "shared", "pushed", "complete") |
| **Fathom meeting notes (1c)** | Action items from meetings confirmed complete, or attendee acknowledged receiving a deliverable |
| **Claude/Warp session context (1f)** | Session title or working directory matching the task's project |
| **Sent email (1d)** | The builder sent the artifact the task was asking for (attachment, link, approval) |

**Evidence scoring:**

| Signal | Classification |
|---|---|
| Obsidian session log lists it in `## What Was Done` | ✅ Completed |
| Slack: the builder said "done", "sent", "finished", etc. about this specific task | ✅ Completed |
| Sent email delivers the artifact the task described | ✅ Completed |
| Fathom: deliverable confirmed received or action marked done | ✅ Completed |
| Familiar: 30–49 captures on task-related window title | 🔶 Significant progress |
| Familiar: 50+ captures on task-related window title | ✅ Completed (strong signal) |
| Obsidian session log mentions it without `## What Was Done` | 🔶 Worked on it |

At least one ✅ signal → **Completed candidate**. Moderate signals only → **Progress candidate** (suggest Asana comment, not mark-complete). Skip tasks with no signals — don't surface noise.

**Obsidian session log scan:**
```bash
VAULT="${OBSIDIAN_VAULT_PATH}"
find "$VAULT/20-projects" -path "*/sessions/$DATE.md" 2>/dev/null | while read f; do
  echo "=== $f ==="; cat "$f"
done
```

**Output format (show the builder before Step 2):**

```
## Task Evidence Check

✅ Likely completed (not yet checked off):
- "All Staff deck" — Familiar: 74 caps on "All Staff Meeting - April 2026 - Google Slides"; Slack: messaged a teammate about it
- "LOP Q2 Reset" — Familiar: 58 caps on "L2 Goal Modifications - Google Docs"; Obsidian session log confirms

🔶 Significant progress (not finished):
- "Finalize hiring contracts" — Familiar: 337 Warp caps on slt-ops session

Do you want me to mark the ✅ items complete in Asana (and SLT if applicable)?
I'll show you the exact changes before writing anything.
```

**Pass-through to Step 7:** The confirmed list feeds Step 7a (mark complete) and 7d (SLT sync). Step 7 still presents the full plan to the builder before any writes.

**1j. Extra stuff you got done: things that were never on the list (pass 2)**

People do more than they write down. Find it and give them the credit (Lauren
Prentis's idea). Using what Step 1 already collected (meetings 1c, sent email
1d, Slack 1e, Claude sessions 1f, the calendar 1a) plus the builder's pull
requests merged or opened that day when GitHub is available, list the meaningful
things they **did** that appear nowhere on the day's sheet: not in My Top 3,
Bonus, Unplanned, Done or Carrying Over, and not an AI suggestion.

- **Counts:** a decision made, a deliverable sent, a problem fixed, someone's question answered, a meeting led or prepared, a review given, something shipped or merged, a hard conversation had.
- **Doesn't count:** scheduling, thanks, quick acknowledgements, reading, or anything already on the sheet in other words. In doubt, it's on the sheet: leave it out.
- **Each line:** what they did, in plain past-tense words, then where it shows, e.g. "Answered Brandon on which account holds the logging bucket (Slack, 2:05 PM)". At most eight, most valuable first. Nothing private about another person, no member details.
- **Where it goes:** the top of the day's `## Coaching`, under the line `EXTRA STUFF YOU GOT DONE` (capitals, on its own line: the companion shows it as a heading), with the coaching bullets after a `COACHING` line (Step 3's template). Fold the same items into the Work Log. None found: leave the block out, never "nothing extra".
- **Already on tomorrow's list?** If an item is the same thing as one of tomorrow's seeded AI suggestions, and tomorrow's note is still `status: planning` with that suggestion line exactly as pass 1 wrote it, re-read tomorrow's note, delete that one line, and add "(taken off tomorrow's list)" to the item. Change nothing else in tomorrow's note.
- **A sweep already listed some** (Step 0.7): keep its items, add only new ones from after `swept_through`, at most eight in all, and never list one twice. Drop an item the builder has since put on the sheet. The finished list goes in tonight's block, replacing the sweep's.
- **Already in today's plan?** If open-day has already run (tomorrow's note is past `status: planning`, or the item sits in its Top 3 or Bonus), change nothing in tomorrow's note. Put the item in the end-of-pass list as "On today's plan but looks done: <item> (<where seen>)" so the builder can tick it off.

### Step 2: Identify projects touched

Match activity to projects using these signals (in priority order):

1. **Claude session context** — working directory and conversation topics
2. **Calendar meeting titles** — keyword match to project domains
3. **Familiar window titles** — pattern matching:
   - "Airtable" + people-ops keywords → `people-ops`
   - "Google Slides" + board keywords → `board-intelligence` or specific deck project
   - "GitHub" + repo name → match to project
   - "Slack" + channel name → match to project domain
4. **Familiar URLs** — match known URLs:
   - `airtable.com/${PEOPLE_OPS_BASE_ID}` → `people-ops`
   - `airtable.com/${SLT_BASE_ID}` → `meeting-automation`
   - GitHub repo URLs → match to project

Use the project mappings from `~/.claude/skills/log/SKILL.md` as the source of truth.

Read `skills/close-week/references/portfolio-attribution.md` for the quadrant
vocabulary and the mode-inference verbs. Do not invent quadrant values.

### Step 3: Draft the daily note

Generate in this format (matching the builder's existing `01-daily/` structure):

```markdown
---
# Sleep + hrv keys are owned by the morning write (open-day, or close-day-next-day
# writing the following note). PRESERVE them if already present — do not clobber.
sleep_total_hrs: [preserve if present, else from 1f-bis if available]
sleep_restorative_pct: [preserve / compute]
sleep_deep_hrs: [preserve]
sleep_rem_hrs: [preserve]
hrv_ms: [preserve, else target-date heart.hrv_ms]
# Activity + VO2 + goal keys are close-day's to own for the TARGET DATE (see Step 5a).
exercise_min: [target-date activity.exercise_min]
steps: [target-date activity.steps]
active_energy_kcal: [target-date activity.active_energy_kcal]
vo2_max: [target-date body.vo2_max, or null]
goal_<slug>_moved: [true | false]   # one line per active personal goal — see Step 5a
---
# YYYY-MM-DD — [Day of Week]

## Closing Note

[2-3 sentences MAX, written FOR the companion's day-closed card — the builder reads this on the web page instead of the chat. Plain language, no headers/bullets/markdown structure. Cover: what landed today (the one-line win), what carries to tomorrow, and one short coaching or momentum line. Do NOT summarize mechanics ("I updated your note") — speak to the builder about their day.]

## Coaching
<!-- from: tonight's close -->
EXTRA STUFF YOU GOT DONE

- [Step 1j's list, one line each: what they did, then where it shows. Leave this block and the COACHING line out when 1j found nothing.]

COACHING

- [At most 4 short bullets of coaching FOR the builder, and 3 is better. Shown in the companion's "Coaching from Claude" section — open on the closed day, collapsed tomorrow morning. Plain words, one idea per bullet, no headers or jargon. **Every bullet is advice:** a pattern in how they worked or chose, and what to do about it. Never a recap of what happened, what was sent or what is waiting: that belongs in the Closing Note and the Work Log. Test each bullet: would a good manager say this, or is it a status line? Cut the status lines, even if that leaves one bullet. Bad: "Royce now has both answers; nobody is waiting on you tonight." Good: "Everything you closed today was toolkit upkeep, none of it revenue work. Give tomorrow's best hours to the revenue piece." Draw on what you already have: a pattern worth acting on (energy, carry-overs, where the time went, what kept getting put off); the one focus for tomorrow and why; the role-coach cue from Step 4d if it ran; a coaching action for someone they'll see tomorrow (person-intelligence), if any. Never anything private about another person.]

## Insight Reflection

[Paragraph 1 — primary pattern: what the data reveals that you might not have noticed. One concrete data point must anchor it. Max 3 sentences.]

[Paragraph 2 — second dimension or implication: what this pattern might mean going forward, or a second non-obvious angle. Max 3 sentences. Omit if there's nothing genuinely interesting to add.]

## Gratitude

(Ask the builder for one thing they're grateful for from today. Optional — skip if user has nothing to write.)

[gratitude line]

## Personal Goals Activity

Read the morning note's `Goal cues today` and `Top 3` for personal-goal anchors. Compare against Apple Health data from Step 1f-bis. For each personal goal cue, report:
- ✅ **Executed and logged** — formal Watch workout present, goal met
- 🔶 **Executed but unlogged** — exercise_min / distance / hr_max indicate the activity happened without a Watch workout tag (logging gap, not discipline gap)
- ❌ **No signal** — the goal's cue fired today (an expected/scheduled day) but activity metrics don't support it — a genuine miss
- ⚪ **Not goal-relevant today** — no cue fired: a scheduled rest/off day per the goal's `weekly_schedule`/`anchor`, or no personal goal set. Not a miss — Step 5a omits the key for this day.

Include the raw numbers: steps, distance_mi, exercise_min, hr_max, sleep total, VO2 max. Compare against the morning note's "Yesterday" baseline when available. If the goal required a logging step (e.g., "Log on watch as Outdoor Walk for VO2 trigger") and the activity happened but no workout was logged, flag as a workflow fix for tomorrow.

## Time Allocation

| Category | Hours | % | Top tools |
|---|---|---|---|
| [Category] | [X.Xh] | [XX%] | [top 2-3 tools] |
| ... | | | |

### Total work time: ~[X] hours

| | Hours | Source |
|---|---|---|
| On-screen (Familiar) | [X.X]h | measured |
| **Off-screen in-person work** | **~[X.X]h** | builder's estimate, [date] |
| **Total** | **~[X]h** | |

Off-screen splits ≈50% product / ≈50% team management — **~[X.X]h product, ~[X.X]h team
management**. Familiar cannot see in-person working sessions, so the on-screen figure is a
floor, never the day.

**On-screen blocks** ([first] – [last]): [HH:MM–HH:MM (X.Xh), ...]
**Meeting time: ~[X]h across [N] meetings — [X]% of the ~[X]h day** [— includes N impromptu]
Doing vs. Orchestrating, against the full day: [X%] hands-on building, [X%] managing/meeting,
[X%] admin/research. The category table above measures **screen attention only**.

> **Mandatory, and every percentage uses the TOTAL as its denominator** — never the on-screen
> figure. See Step 1b Phase 2b. Never name the person the in-person work happens with.

**Attribute the off-screen hours in `## Projects Touched`.** They are real project hours and
`companion/portfolio.py` reads only those lines, so hours left unassigned vanish from the
weekly roll-up. Ask which projects the in-person time went to; if the builder doesn't say,
add an explicit ⚠️ line naming the unattributed total so close-week surfaces the gap.

## Time Distribution
- [Category]: [percentage] ([capture count] captures)
- [Category]: [percentage] ([capture count] captures)
- ...
- Other: [percentage] ([count] captures)

## Meetings ([count])
[For each meeting from Calendar + Fathom:]
- **HH:MM–HH:MM** — [Title] (with [attendees])
  - [Key takeaway from Fathom summary, 1-2 bullets max]
  - Action: [any action items assigned to the builder]

## Work Log
[From Claude sessions + Familiar + sent email + sent Slack:]
- [Concrete accomplishment — what was built/decided/shipped]
- [Concrete accomplishment]
- [Non-Claude work detected from Familiar — e.g., "Reviewed board deck in Google Slides (~20min)"]
- [Decisions/approvals from sent email — e.g., "Approved the Fathom/Zoom fix with vendor support"]
- [Coordination from Slack — e.g., "Sent the onboarding paperwork to HR"]

## Asana
**Overdue:**
- [ ] [Task name] (due [date]) — [project if any]

**Due today:**
- [ ] [Task name] — [project if any]

## SLT Meeting Actions ([N] open, builder-owned)
Source: `${SLT_BASE_ID}/tblasgjUjadHCqzrg` — pulled fresh this evening.

**Overdue:**
- [ ] [Action description] (due [date], [N weeks overdue])

**Due soon / time-sensitive (dated or retreat/offsite-scoped):**
- [ ] [Action]
- [ ] [Action]

**Cross-linked with Asana / already surfaced above:**
- [Action that also appears in Asana section — list by name only, no checkbox]

**Strategic backlog (no dates, compress if >5 items):**
[Single paragraph listing action names separated by • for scanability. Only bullet individually if ≤5 items.]

## Projects Touched
- [[20-projects/[slug]|[slug]]] — [1-line summary of what happened] · 2.5h · growth-driver · 80% offense
- [[20-projects/[slug]|[slug]]] — [1-line summary] · 0.5h · uncategorized · 0% offense

**The tail is machine-read; emit real values, never the placeholder brackets.**
`companion/portfolio.py` parses `· <X.X>h · <quadrant> · <NN>% offense` exactly
as written, so a line still carrying `[X.X]h` or `[quadrant]` does not parse and
that project's hours drop out of the weekly roll-up. (Close-week reports skipped
lines at its confirm gate, so this surfaces — but a week later, and only if
someone reads it.) The separators are a middle dot `·` and an em dash `—`; a
hyphen or an en dash in their place does not parse either. Only the summary text
and the slug are freeform.

Hours come from the same Familiar attribution that produced Time Allocation.
Quadrant is the project's `portfolio-category` frontmatter — **provisional**,
because close-week's confirm gate may override it when the week's activity says
otherwise. Offense/defense split is inferred from this note's own Work Log
bullets using the vocabulary in
`skills/close-week/references/portfolio-attribution.md`. A project with no
`portfolio-category` renders `· uncategorized ·` and is **not** guessed.

**The quadrant slot takes one of exactly six words** — the five vocabulary values
(`growth-driver`, `operating-efficiency`, `hygiene`, `reliability`,
`cross-cutting`) or the literal `uncategorized`. Anything else, including a
project whose frontmatter still carries a legacy value like
`founder-transition`, does not parse: close-week reports the line as skipped at
its confirm gate rather than filing those hours anywhere. Write `uncategorized`
and fix the project's frontmatter — never pass a legacy value straight through.

## Carrying Over
- [Unfinished items from Claude tasks, meeting action items, or Asana overdue]

## Brain Dump
*Capture anything on your mind throughout the day — ideas, half-formed plans, decisions to make, things to figure out, reminders. Close-day routes these at end of day.*
-

## End of Day
- Energy:

### AI Suggested: Tomorrow's Top 3 (strategic, high-leverage, builder-only)
1. **[Highest-impact item]** — [Why only the builder can do this. What it blocks or unlocks.]
2. **[Second item]** — [Strategic rationale.]
3. **[Third item]** — [Strategic rationale.]

### AI Suggested: Delegate These
1. **[Task]** → [Person] — [Why they're the right owner. What the builder's role becomes (review/approve).]
2. **[Task]** → [Person] — [Rationale.]
3. **[Task]** → [Person] — [Rationale.]

### My Top 3 (builder fills in)
1.
2.
3.
```

**Rules:**
- Keep the Work Log to concrete outputs, not activities. "Imported 40-file board knowledge base to Obsidian" not "worked on Obsidian."
- Meeting bullets come from Fathom summaries — pull only the 1-2 most important takeaways, not the full summary.
- **Time Allocation** is the new primary time view. It shows work categories (Coding/Building, Management/People, etc.) with estimated hours, percentages, and top tools. The "Doing vs. Orchestrating" summary line gives the builder a fast read on their time allocation. See Step 1b Phase 4 for the full format and category definitions.
- **Time Distribution** still appears below Time Allocation as a flat tool-level breakdown. Uses categorized captures, not raw app names. Chrome captures are broken down by window title into meaningful categories (Gmail, YouTube, Airtable, Google Docs, etc.) and presented as flat peers alongside Slack, Warp, Obsidian, etc. Never show "Google Chrome: X%" — that's useless. Round to whole numbers. Only show categories with ≥1% of total captures. Always **exclude personal finance** captures from the report and totals.
- The `## Morning Check-in` section from the builder's template is NOT auto-generated — that's for the start of day.
- **Sent Email:** Include approvals, decisions, and delegations as Work Log bullets. Skip routine replies that don't represent a decision or action.
- **Sent Slack:** Summarize by conversation thread/topic, not individual messages. Skip trivial messages ("ok", "thanks", single emoji). Focus on decisions, coordination, and substantive discussions. Group DMs with personal contacts (family) should be noted briefly or omitted — the builder can decide. Flag any coaching/leadership conversations as those are often important context.
- **Never re-suggest what the builder killed.** Before writing the AI Suggested sections, run open-day's settled check (`python3 ~/.claude/local-plugins/nsls-personal-toolkit/scripts/settled.py --check <file>`, which counts today's deletions too; Step 2c of the open-day skill, "Run the settled check") on every candidate and follow its rules: deleted stays deleted for a year whatever the new wording, finished for 30 days, and only a new request from a person brings one back. Match on *meaning*, not exact wording (the companion also drops exact/normalized matches, but a paraphrase only you can catch). A builder who deleted "Give 3 Breaths a real project home" on Tuesday must not see it re-suggested Thursday because the same underlying signal still exists.
- **AI Suggested Top 3:** Generate 3 strategic priorities for tomorrow based on carry-overs, meeting action items, deadlines, and Asana. Filter for items that are (a) high-impact/high-leverage, (b) fit the builder's unique seat — relationship decisions, strategic judgment calls, cross-team visibility, contract/legal calls. Explain *why* each is builder-only and what it blocks/unlocks — after the ` — `, never in the bold title: the companion shows only the text before the dash, and that text becomes the task's name once taken, so keep the title verb-first and about 8 words (~60 characters max). **When a suggestion derives from an incomplete item that had a time estimate, append its `<!--e:X-->` marker (remaining hours as of close) to the suggestion line** — the companion strips it from display and pre-fills the estimate field when the builder takes the item.
- **Say what each suggestion is, and where it came from.** After the ` — `, write one or two plain sentences on what it is and why now, then `From: <source, who, when> ([open](<link>))`. The builder sees it by hovering the task's hours. Open-day Step 2n, "Write every suggestion so the builder knows what it is", has the rules.
- **AI Suggested Delegate:** Generate 3 important items someone else could own. Name the person and why they're the right fit. The builder's role becomes review/approve, not execute. Look for: operational tasks with a clear domain owner, first-draft work where the builder adds value in editing not creating, technical setup that doesn't require strategic judgment.
- **My Top 3:** Always left blank for the builder to fill in manually after reviewing the AI suggestions. The builder may adopt, modify, or completely replace the AI suggestions.
- **Never pre-fill `### Bonus`.** The next-day seed writes only the `### AI Suggested: …` candidate pool + `## Carrying Over` — never a `### Bonus` pile. Everything is a *priority candidate*; the builder demotes to Bonus with one click in the companion the next morning (open-day's Seeding Principle). A carry-over dropped straight into Bonus can only be promoted by copy/paste, so don't create that trap. The `### AI Suggested: Top 3` picks are the AI's 3 strongest; genuine extra carry-overs still surface via `## Carrying Over`, which open-day folds into the same candidate pool.

**Generating the Insight Reflection:**

Apply full-shape thinking to the day itself — treat the day as the subject being analyzed. From all data collected, pick the 2 most interesting dimensions and write one paragraph per dimension. Max 2 paragraphs total.

Dimensions to check (choose the most non-obvious):

| Dimension | Question |
|---|---|
| **Plan vs. reality gap** | What was on Asana / carried over vs. what actually got done? What slipped, and is there a pattern? |
| **Doing vs. Orchestrating skew** | Does the actual time split match what the builder thinks they're doing? Is there a surprise in the ratio? |
| **Hidden theme** | Is there a thread connecting meetings, work, and decisions that doesn't appear on any single list? |
| **Unrecorded completions** | Did Task Evidence Detection surface things the builder finished but didn't track? What does that say about how they work? |
| **Negative space** | What was conspicuously absent today that usually shows up? What didn't happen that should have? |
| **Energy distribution** | Did the highest-stake work happen at peak hours, or was it squeezed into leftover time? |

**Rules for what makes a good Insight Reflection:**
- Must be non-obvious — don't restate what's already in the Work Log
- Must be anchored to a specific number, person, task name, or time (not abstract)
- Declarative framing: "The slide deck consumed 4.3x more time than contracted work" not "It's interesting that..."
- "We" or second-person framing where appropriate — the builder should feel seen, not lectured
- Omit the second paragraph if there's no second insight that clears the bar. One sharp insight beats two generic ones.
- **Never summarize the day.** That's what the rest of the note is for.

### Step 3.5: Reconcile habits to log.md

**Run this step in pass 1, after re-reading the note** (Step 0.5 point 6), so it uses the builder's final habit marks.

Append today's results to `30-habits/log.md` in the format:

`YYYY-MM-DD · habit_id:percent · habit_id:percent`

Reconciliation rules (apply in order):

1. **Read existing log.md row for today** (if any). Call this `log_ticks` (a dict `{habit_id: percent}`).
2. **Read daily-note checkboxes** under `## Morning Check-in` → `### Habits`. Use the parser semantics: `[x]` = 1.0, `[/]` or `[~]` = 0.5, `[ ]` = 0.0. Call this `note_ticks`. **If `### Habits` doesn't exist in the daily note** (e.g., user skipped `/open-day`), treat `note_ticks` as empty — do not create the section, just use `log_ticks` as-is.
3. **For each active habit, merge — taking the MAX of the two values.** This gives canonical priority to log.md (companion ticks survive even if the user didn't update the checkbox in the daily note), while still letting users tick checkboxes in Obsidian or the CLI if log.md hasn't been touched for that habit today.
4. **Write the merged row back to log.md**, idempotent on the date — if a row for today already exists, replace it. **Only ids that exist in habits.md may appear in the row** — never invent an id from a note checkbox or ritual line that isn't a declared habit; unknown ids grow phantom streaks and corrupt future reconciliation. (Preserve unknown ids already present in the existing row rather than silently deleting data — but flag them to the builder.)
5. **Update the daily-note `### Habits` checkboxes to reflect the merged result** — checked (`[x]`) for 1.0, partial (`[/]`) for 0.5, unchecked (`[ ]`) for 0.0. **Only if `### Habits` exists** — don't create it for users who didn't run `/open-day`.

This MAX-merge resolves the two-writer problem without needing mtime comparison: a tap in the companion never gets undone by close-day running afterwards, and a manual checkbox tick never gets undone by close-day if the companion was already at 1.0. Resetting a habit to 0.0 mid-day requires editing log.md directly.

### Streak rule reference

When describing habit streaks in Insight Reflection prompts, follow this rule:

Walk a habit's recent log backwards from yesterday until a 100% day is found (or the log is exhausted). Along the way, partial days (50%) add 0.5 to a "concern counter"; missed days (0%) add 1.0. A 100% day clears the counter back to 0 and stops the walk.

**Calendar days with no log row count as misses** — log.md only gets a row when something was ticked, so the walk must run over calendar days, not log rows (three ticks spread over a month is NOT a 3-day streak). Today itself is never a miss (the day isn't over). The streak-days badge counts only *active* days (full or partial ticks) inside the unbroken chain — miss days are tolerated by the concern counter but don't add to the count. Implemented in `companion/streak.py` (`_fill_gap_misses`); keep both in sync.

Status thresholds: 0–0.5 → OK. 1.0 → one miss recorded, streak still alive. 1.5 → at risk. 2.0 or more → reset.

When a habit is at risk, name it explicitly: *"Workout is at risk — one full day clears it."* When a habit just reset, acknowledge it without judgment: *"Walking streak reset; tomorrow restarts the count."*

### Step 4: No draft to approve

The builder's click or "done" is the go-ahead, so neither pass stops to show a
draft (Step 0.55). Pass 1 writes and closes; pass 2 writes as it goes, and its
closing message is where the builder sees what was written and answers anything
that needs a yes. If they want a change, make it then.

### Step 4c. NSLS Knowledge Base harvest

**On unless the builder turned it off.** Read `kb_harvest` from the top-level frontmatter of
`$OBSIDIAN_VAULT_PATH/50-reference/builder-profile.md`. Skip this step **only** when it is the
literal string `off`: print the one skip line below, write no `## Knowledge Base` section, ask
nothing, and go straight to Step 4d. Absent, missing file, or any other value means **on**.

```bash
# Frontmatter only: the first --- block at the top of the file, CRLF-tolerant.
KB_HARVEST=$(awk '{sub(/\r$/,"")} NR==1&&$0!="---"{exit} NR>1&&$0=="---"{exit}
  NR>1&&/^kb_harvest:/{v=$0; sub(/^kb_harvest:[ \t]*/,"",v); sub(/[ \t]+$/,"",v)
    if (v ~ /^".*"$/ || v ~ /^'"'"'.*'"'"'$/) v=substr(v,2,length(v)-2); print v; exit}' \
  "$OBSIDIAN_VAULT_PATH/50-reference/builder-profile.md" 2>/dev/null)
if [ "$KB_HARVEST" = "off" ]; then
  echo "Step 4c: KB harvest is off — skipping (say \"turn on KB harvest\" to enable)"
else
  # /harvest-meeting self-routes (SLT → company KB, others → local KB) and resolves
  # identity cwd-independently in its own Step 0 — no pre-gate here.
  echo "Step 4c: invoking /harvest-meeting --date $TODAY (routes to company or local KB)..."
fi
```

Otherwise invoke the harvest skill:

```
/harvest-meeting --date $TODAY
```

The skill will:
1. Route to the company KB if you're on SLT, otherwise to your local KB
2. Load KB topic index + rubric
3. Pull Fathom meetings for today
4. Extract → map → dedup → rubric
5. Sort candidates and show three short lists (adding / your call / not adding)
6. Apply edits → commit (push if company KB) → or exit cleanly if cancelled

**After the skill returns:** Append a `## Knowledge Base` section to today's daily note with one of:
- `- Harvested {N} edits to 60-nsls-knowledge ({sha}, {commit_url})`
- `- Harvested {N} edits to local KB`
- `- 0 candidates from today's meetings`
- `- Harvest cancelled (no changes)`

### Step 4d. Role lens (role-coach daily cue)

Runs when `$OBSIDIAN_VAULT_PATH/10-strategy/role-coaching/role-profile.md` exists; otherwise heartbeat the skip.

```bash
echo "Step 4d: invoking /role-coach --date $TODAY (daily role cue)..."
# or: echo "Step 4d: no role-profile.md — /role-coach not set up, skipping"
```

Invoke:

```
/role-coach --date $TODAY
```

The skill scans today's evidence against open ledger patterns and renders **at most one** `🪑 Role:` line — or a zero-dose heartbeat (no new evidence = no cue; that is the correct output, not a failure). No ledger ticks, no proposals.

**After the skill returns:** add the cue (if any) as one line in the End of Day suggestions, and append to the daily note:
- `- 🪑 Role cue: [text] [ledger: P00N]` or
- `- Role lens: no pattern instance today (zero dose)` or
- `- Role lens skipped — not set up`

### Step 5: Write daily note

Write to: `${OBSIDIAN_VAULT_PATH}/01-daily/YYYY-MM-DD.md`

**Pass 1 writes its own sections and the status; 5a and every other section are
pass 2's**, added later one section at a time (Step 0.55).

> **Ensure `01-daily/` exists before writing** — the Light tier never scaffolds a
> vault. The Write tool creates parent dirs automatically; if you write via
> shell, create it platform-safely: `mkdir -p "$OBSIDIAN_VAULT_PATH/01-daily"` on
> macOS/Linux, `New-Item -ItemType Directory -Force "$env:OBSIDIAN_VAULT_PATH\01-daily"`
> on Windows PowerShell — **never `mkdir -p` on Windows**.

**If the file already exists** (the builder started it in the morning with priorities), **merge** — keep the existing Morning Check-in section and append/update the generated sections below it.

**5a. Health + goal frontmatter (write/merge) — Goal tracking frontmatter**

This is the authoritative end-of-day write of the note's YAML frontmatter. It is what keeps the Obsidian Tracker charts (exercise minutes, VO2 trajectory, goal hit-rate) fed. Do it every run — never skip silently.

**Always ensure a frontmatter block exists.** If the note has no `---` block at the top (open-day didn't run, or ran without Apple Health), **create one**. If a block exists, **merge** — update the keys below, preserve every other key (especially `sleep_*` and `hrv_ms`).

Write these keys from the **target-date** Apple Health pulled in Step 1f-bis (`apple_health_daily(target)`):

| Key | Source | Notes |
|---|---|---|
| `exercise_min` | `activity.exercise_min` | target date — overwrite any provisional value open-day wrote |
| `steps` | `activity.steps` | target date |
| `active_energy_kcal` | `activity.active_energy_kcal` | target date |
| `vo2_max` | `body.vo2_max` | target date; write `null` if absent that day |
| `goal_<slug>_moved` | Step 1f-bis hit decision | one line per active personal goal (see below) |

**Do NOT write or overwrite `sleep_*` here** — sleep is keyed to wake-up date and is owned by the morning write (per the Sleep semantics in 1f-bis). Preserve whatever is already there.

**DO overwrite `hrv_ms` for the target date with the settled aggregate.** This is close-day's job precisely because close-day runs after the day is over. Apple samples HRV opportunistically, so the daily value is an average of whatever has landed so far: overnight samples run high, daytime samples pull it down, and the number drifts downward through the day. The morning value `/open-day` wrote is therefore systematically optimistic — on one real vault a morning reading of **66** settled at **44**, and two others read 106 → 63 and 70 → 49; every divergence ran high.

Write `hrv_ms` from the target-date `apple_health_daily(target).heart.hrv_ms`. If close-day runs the same evening the value is better but not fully settled; when it runs the next day (the common catch-up case) it is final. Leave `null` if Apple returned nothing.

This matters because `scripts/hrv_band.py` builds the baseline band by reading `hrv_ms` out of daily-note frontmatter. A single unsettled spot-reading inflates the mean and the SD, which widens the band and hides real below-band days — so an unsettled value doesn't just misreport one day, it degrades every band computed for the next two weeks.

**Goal key mapping.** For each active personal goal (the same set Step 1f-bis evaluated — `10-strategy/goals/*.md` with `status: active` AND `category: personal`):
- Key name = `goal_` + the goal file's **`slug:` frontmatter field** + `_moved`. Example: goal file with `slug: vo2_max` → `goal_vo2_max_moved`. Use the `slug` field verbatim (it may contain underscores); do not re-derive it from the filename.
- Value from the Step 1f-bis classification:
  - ✅ Executed and logged → `true`
  - 🔶 Executed but unlogged (activity happened, Watch tag missing) → `true` *(logging gap ≠ discipline gap — the behavior counts; the Watch VO2 number not moving is captured separately by `vo2_max`)*
  - ❌ No signal (activity doesn't support the goal cue — e.g. cue wanted an outdoor session and only indoor/none happened) → `false`
  - ⚪ Not goal-relevant today → omit the key for that goal

If Apple Health returned an error for the target date (no data synced yet), still ensure the frontmatter block exists, write the goal keys from whatever evidence exists (workouts, morning cue), and leave the numeric health keys you couldn't source as `null` rather than dropping the block.

**Set `status: closed` in the note's YAML frontmatter** as part of this write — and make this the LAST thing that changes: write pass 1's sections (including `## Closing Note`) in the same write or before it, because the status flip is what makes the builder's open browser tab re-render into the Results view, and the Closing Note must already be there when it does. Also set `close_step: seeding`, `coaching_step: queued` and `coaching_since` (see Step 0.55) and REMOVE any `close_ready:` key in the same write (it was the I'm-done click signal; leaving it would make the next close's listener fire instantly). `status` (`planning | active | closed`) is the single signal the web companion reads to pick a mode — closing the day means `status: closed`, which renders the read-only Results view. If the note has no frontmatter yet (e.g. it was created before this contract, or never went through open-day), add a frontmatter block with `status: closed`; if it already has frontmatter, replace the `status:` value (don't duplicate the key). Never infer the closed state from section presence — write the status explicitly.

### Step 6: Update project session logs

For each project touched, check if a session log exists for today:
- **Exists:** Append a `---` separator and add today's project-specific bullets
- **Doesn't exist:** Create a new session log following the `/log` skill format

Also update each project's home note:
- `last-touched: YYYY-MM-DD`
- `next-action:` if there's a clear next step
- Add `[[sessions/YYYY-MM-DD|YYYY-MM-DD]]` to the Sessions list

### Step 7: Sync Asana — complete, comment, and create

This step does three things: marks finished tasks done, adds progress notes to in-progress tasks, and creates new tasks from carry-overs.

**Gate — build the full preview, then ASK. Never write to Asana unprompted.**
Assemble the complete write-back plan across 7a/7b/7c BEFORE calling any Asana
write tool, and present it as a **clickable choice** (AskUserQuestion with
multi-select where available; otherwise a compact list in chat) with per-item
control and a genuine decline:

```
Sync these to Asana?
  ✅ Complete:  "[task name]" — evidence: [work-log bullet]
  💬 Comment:   "[task name]" — "Progress 3/25: [what was done]"
  ➕ Create:    "[carry-over]" (P2, due YYYY-MM-DD)
  (pick any / all / "no — I'll update Asana myself")
```

Only approved items proceed. **7a and 7b mutate tasks other people see on
shared boards** — a wrong auto-complete or stray comment is publicly visible,
so they are never run unconfirmed, however clear the evidence looks.
"Conservative matching" is a judgment guardrail, not a consent gate; the ask
is the gate. Declining everything is a fine outcome.

**7a. Complete finished tasks (approved items only)**

Cross-reference the day's Work Log against the builder's open Asana tasks (fetched in Step 1g). For each **approved** task, mark it done via the Asana connector's `update_tasks` (resolve the live tool name — see the connector-naming note in Step 1g):

```
update_tasks(
  tasks=[{"task": "[GID]", "completed": true}]
)
```

**How to match (for building the preview):** Compare Asana task names against Work Log bullets, sent emails, Fathom action items marked done, and Claude session accomplishments. Be conservative — propose completion only when there's clear evidence the task is finished, not just worked on.

**7b. Comment on in-progress tasks (approved items only)**

For **approved** in-progress tasks, add the progress comment via the connector's comment tool (`add_comment` / `create_task_story`, by connector version):

```
add_comment(
  task_id="[GID]",
  text="Progress 3/25: [what was done]. Remaining: [what's left]."
)
```

This keeps Asana as a living record of where things stand.

**7c. Create new carry-over tasks (approved items only)**

For each **approved** item in **Carrying Over** that doesn't already exist in Asana, create it with priority and due date via the connector's task-creation tool (`create_task_preview` → `create_task_confirm` where the connector offers the preview pair — keep that two-step as a second belt; plain `create_tasks` otherwise):

```
create_task_preview(
  taskName="[carry-over item]",
  assignee="me",
  dueDate="YYYY-MM-DD",
  description="Priority: [P1/P2/P3]\nSource: [meeting / email / Claude session]\nContext: [1-line why this matters]"
)
```

Then confirm with `create_task_confirm` using workspace `${ASANA_WORKSPACE_GID}`.

**Priority framework (CEO lens):**

| Priority | Due Date | Criteria |
|----------|----------|----------|
| **P1 — Do today/tomorrow** | Next business day | Revenue impact, board/investor commitment, blocking others, legal/compliance deadline, key hire decision |
| **P2 — This week** | End of current week (Friday) | Strategic initiative milestone, team unblocked by this, partner/vendor commitment, product launch dependency |
| **P3 — Next week+** | Next Monday or specific date from context | Internal process improvement, nice-to-have follow-up, research/exploration, relationship maintenance |

**Priority inference rules:**
- Commitments made to external parties (board, partners, candidates) → P1
- Meeting action items the builder owns with a stated deadline → use that deadline, infer priority from urgency
- Contract/legal/hiring items → P1-P2 (time-sensitive by nature)
- Internal tooling, automation, documentation → P2-P3
- "Would be nice to" or "explore" language → P3
- If a carry-over item was also carry-over from a previous day → bump priority up one level

**Rules for Asana write-back:**
- **Only create tasks for actionable items the builder owns.** Skip items that are someone else's action (e.g., "an external collaborator sends the proposal").
- **Don't duplicate.** Before creating, search Asana for similar task names. If a match exists, skip (or comment on it instead).
- **Include source context** in the description so the builder knows where the task came from.
- **Present the full Asana sync plan to the builder** before executing. Show three columns:

```
✅ Complete (2):
  - "Schedule 1:1 with Chris" (GID: 123) — met with Chris today
  - "Draft SNHU deck" (GID: 456) — deck sent to team

💬 Progress update (1):
  - "Automation tracker skill" (GID: 789) — "Built registration form, still need builder import"

➕ Create new (3):
  - "Draft the partner agreement redlines" — P1, due 3/27
  - "Package Obsidian template for Joe" — P2, due 3/28
  - "Create GitHub repo for the feedback bot" — P3, due 3/31
```

The builder approves, modifies, or skips before any Asana writes happen.

**7d. SLT Meeting Actions — comment, complete, and advance status**

**🛑 HARD GATE — check BEFORE doing anything in this step.** Run these checks in order:

1. Read `$OBSIDIAN_VAULT_PATH/50-reference/builder-profile.md`. If frontmatter does NOT contain `slt_member: true`, **skip 7d entirely and continue to 7e.** Do not read `AIRTABLE_API_KEY`, do not probe the base, do not run any Bash command referencing the key.
2. If `builder-profile.md` is missing, fall back to grep'ing `$OBSIDIAN_VAULT_PATH/10-strategy/operating-memo.md` for "SLT" — but the explicit profile field is the canonical signal, and a missing profile should be treated as `slt_member: false`.
3. Only if the gate above passes: verify `$AIRTABLE_API_KEY` is non-empty. If empty, skip with a one-line note ("SLT integration enabled in profile but `AIRTABLE_API_KEY` is empty — run `/personal-setup`").
4. Only then: probe the SLT base `appHDEHQA4bvlWwQq` for 200. Skip silently on any other status.
5. When making the call, use `source .env` — never inline `export KEY=value`. See `CLAUDE.md` "Handling Secrets."

New builders should be set up via `/obsidian-setup` Question 6 to populate `slt_member` correctly.

The SLT knowledge base has its own action tracking. Meeting Actions are first-class — not just reflections of Asana tasks. Step 7d closes the loop between daily-workflow completions and the SLT base when {user} marks SLT-shadowed tasks done.

**Fetch open SLT actions inline** (skip if already cached from earlier in the run):

```
Airtable REST API:
Base: appHDEHQA4bvlWwQq
Table: tblasgjUjadHCqzrg (Meeting Actions)
filterByFormula: AND(NOT({fldJleDMJFfcj5gPN}='Completed'),NOT({fldJleDMJFfcj5gPN}='Not doing'))
fields[]: fldJleDMJFfcj5gPN, fldo7xzjuXIneaw5J, fldkqhlQRTug3A1ui, fldiPWq8q3NXyNXil, fldmpu3lN0lrgrdSa
returnFieldsByFieldId: true
```

Filter to {user}'s actions Python-side — `filterByFormula` on `{assignee_name}` is unreliable (see MEMORY.md Airtable gotchas).

Step 7d writes back three kinds of updates:

**(i) Mark Meeting Actions complete** — when evidence shows the action is done

For each ✅ completion candidate from Step 1i that maps to an SLT Meeting Action (carried forward with its record ID from Step 1h):

```
PATCH https://api.airtable.com/v0/${SLT_BASE_ID}/tblasgjUjadHCqzrg/{record_id}
Body: { "fields": {
  "fldJleDMJFfcj5gPN": "Completed",
  "fldkqhlQRTug3A1ui": true
}}
```

Uses the plain option-name string for the select field (per MEMORY.md: the `{"id": "selXXX"}` format silently fails when using field-ID keys in payloads).

**(ii) Advance Meeting Actions to In Progress** — when evidence shows progress but not completion

For 🔶 progress candidates that map to SLT actions:

```
PATCH ... Body: { "fields": { "fldJleDMJFfcj5gPN": "In Progress" }}
```

Also append a progress note to the Notes field (`fldo7xzjuXIneaw5J`) using a `## Progress YYYY-MM-DD` header so updates stack chronologically without overwriting meeting context. Fetch the current Notes value first (single-record GET), then PATCH the concatenated value.

**(iii) Cross-system sync when Asana fires** — avoid double-tracking

If a completed Asana task's description contains `Source: SLT Meeting` or an explicit Airtable record ID, also run the SLT PATCH. If an Asana comment is added in 7b for an in-progress task that originated from SLT, post the same comment content as a Notes append.

**Finding the Airtable record ID (matching order):**

1. **Preferred — Asana task notes convention.** `/open-day` Step 4a writes an exact line in the form `SLT record: recXXX` into the Asana task description when shadowing an SLT action. Parse the completed Asana task's `notes` (or `html_notes`) field for the regex `SLT record:\s*(rec[A-Za-z0-9]+)`. Case-sensitive match on the prefix. This is deterministic — no text fuzzing required.
2. **Step 1h carry-forward.** Record IDs pulled alongside actions in the morning/evening fetch let you match by action description directly against the in-memory list, skipping a second API call.
3. **Fallback — text-match.** If neither above resolves, fuzzy-match the Asana task name against open Meeting Action `action_description` values from Step 1h. Surface matches for the builder's approval; never write automatically on a fuzzy hit.

**Presentation to the builder (before writing):**

```
🧠 SLT Airtable sync plan:
✅ Complete (2):
  - rec123... "Order Thu lunch via the ops sheet" — Slack: builder confirmed in Huddle thread
  - recABC... "Bring wired setup for offsite tech" — Familiar: 30+ caps on SLT prep doc

🔄 Advance to In Progress (1):
  - recXYZ... "Build offsite presentation mental-model deck" — Familiar: 157 caps on Big Idea doc; not done

No Asana-triggered SLT writes today.
```

The builder approves before any Airtable writes fire. This ensures completing a task in the daily workflow closes the loop in the SLT knowledge base — and surfaces the 40-item open backlog that Asana otherwise misses.

**7e. Brain Dump Routing**

Read the `## Brain Dump` section from today's daily note. If it's empty (just `-` with no content), skip silently.

For each item, classify and propose a route:

| Classification | Criteria | Action |
|---|---|---|
| **Task** | Actionable, owned by the builder, completable in 1-2 sessions | Create Asana task with priority/due date |
| **Project idea** | Bigger than a task, needs dedicated planning and a note | Suggest creating Obsidian project note or adding to-do to an existing project |
| **Decision** | A fork to resolve before other work can proceed | Surface in tomorrow's AI Suggested Top 3 |
| **Learning / research** | Link, article, tech to explore, skill to build | Add to `40-learning/_inbox.md` |
| **Parking lot** | Interesting but not now, no clear owner or timing | Add to `50-reference/parking-lot.md` |
| **Concern / question** | Something on the builder's mind that isn't actionable yet | Surface in tomorrow's Morning Check-in |

**Present a triage table before writing anything:**

```
## Brain Dump Routing

| # | Item | Classification | Proposed action |
|---|---|---|---|
| 1 | "enrollment funnel → SLT EA Bot?" | Decision | Add to tomorrow's Top 3: "Decide: enrollment funnel routing" |
| 2 | "LOP dashboard split" | Task | Create Asana P2: "Split LOP dashboard from SLT base" — already a carry-over, confirm close? |
| 3 | "NCO quality update" | Task | Create Asana P2: "NCO quality update — who owns this?" |

Approve to route, or tell me which to change/skip.
```

After the builder confirms, execute: create Asana tasks for Task items (using `create_task_preview` → `create_task_confirm`), append to Obsidian files for Project/Learning/Parking lot items. Decisions surface in Step 8 (tomorrow's note).

**Do not create Asana tasks for items that are already in Asana or already in today's Carrying Over section.** Deduplicate before proposing.

### Step 8: Seed tomorrow's daily note

Check if tomorrow's note exists at `${OBSIDIAN_VAULT_PATH}/01-daily/YYYY-MM-DD+1.md`. If it does NOT exist, create it with this template:

```markdown
# YYYY-MM-DD+1 — [Day of Week]

## Morning Check-in
- Energy:

### AI Suggested: Tomorrow's Top 3 (from last night's close)
1. **[Item 1 from today's AI suggestions]**
2. **[Item 2]**
3. **[Item 3]**

### AI Suggested: Delegate These
1. **[Item 1]** → [Person]
2. **[Item 2]** → [Person]
3. **[Item 3]** → [Person]

### My Top 3
1.
2.
3.

### Brain Dump
*Capture anything on your mind throughout the day — ideas, half-formed plans, decisions to make, things to figure out, reminders. Close-day routes these at end of day.*
-

## Active Projects
\```dataview
TABLE WITHOUT ID link(file.link, title) AS "Project", next-action AS "Next Action", collaborators AS "With"
FROM "20-projects"
WHERE type = "project" AND status = "active"
SORT priority ASC
\```

## Work Log
-

## End of Day
- Energy:
```

This seeds the next day with the AI-suggested priorities so the builder sees them first thing in the morning. They overwrite "My Top 3" with his actual priorities during `/open-day` or manually.

If the file already exists (user or `/open-day` already created it), do NOT overwrite. Instead, check if it has the AI suggestion sections (`### AI Suggested: …`). If not, insert them as `###` subsections **inside** `## Morning Check-in` — specifically, between the `## Morning Check-in` heading and the `### My Top 3` heading (or at the end of the section if `### My Top 3` doesn't exist yet). The companion's parser only reads AI suggestions from within `## Morning Check-in`, so placing them anywhere else makes them invisible.

Coaching isn't written here: pass 2 adds it when it's ready (Step 8b).

**Then remove `close_step` from today's note** (the target date's): tomorrow is ready, and the closed page's "Open tomorrow" button comes back. That ends pass 1.

### Step 8b: Tomorrow's coaching (pass 2, last)

Copy the EXTRA STUFF YOU GOT DONE block (headed `EXTRA STUFF YOU GOT DONE
YESTERDAY`) and the forward-looking bullets of tonight's `## Coaching` (the focus
for tomorrow, the role-coach cue, any coaching action) into tomorrow's note, as a
`<!-- from: last night's close -->` block at the top of its `## Coaching` (create
the section, as its own `##` before `## Morning Check-in`, if it isn't there).
They show, collapsed, at the top of tomorrow's Plan your day and Command Center.
Replace an earlier `last night's close` block; keep any other labelled block
(open-day's `this morning`, a sweep's). Re-read tomorrow's note right before the
edit and change only that section, because open-day may be working on it. Skip
this if tomorrow is already `status: closed`, or if tonight wrote no coaching.
The copied coaching bullets follow Step 3's coaching rule: advice only, never a
status line, and at most 4 bullets (3 is better). The EXTRA STUFF items are
copied unchanged: that rule never applies to them.
Then remove `coaching_step` and `coaching_since` from tonight's note.

### Step 9: Confirm

At the end of pass 2 (pass 1 has already said, in one line, that the day is closed). Report: "Daily note written to `01-daily/YYYY-MM-DD.md`. Seeded tomorrow's note at `01-daily/YYYY-MM-DD+1.md`. Updated session logs for: [project list]. Asana: [N] completed, [N] updated, [N] created."

### Step 10: Offer to open tomorrow

Right after pass 1, offer to roll straight into tomorrow's plan — everything is fresh in context (carry-overs, what got deleted, tomorrow's seeded AI suggestions), so opening now is cheaper and better-informed than a cold `/open-day` later:

> Want to open tomorrow now? Say **`open day`** and I'll plan it while the carry-overs are fresh — or leave it and run `/open-day` in the morning.

If the builder says `open day` (or "yes"/"open it"), run the **`/open-day`** skill for tomorrow. Preserve the current mode: if this was a test-mode close (`-t`), open tomorrow with `-t` too (same test vault); otherwise open the real day. Don't auto-run it — wait for their go.

### Step 11: Offer the afternoon sweep (once)

At the end of pass 2, check the builder profile for an `afternoon_sweep:` line.
**If there is one, skip this for good.** If there isn't, and this session has
the Claude desktop app's scheduled-tasks tools, ask once:

> Would you like me to run a sweep at 4:00 so close-day runs faster? Each
> workday at 4 PM I'd read your day, so when you close, the things you did that
> weren't on your list are already there. (yes / no)

- **Yes:** follow the midnight-sweep skill's **The afternoon sweep**, turning it on.
- **No:** add `afternoon_sweep: off` to the profile. They can say "turn on the
  afternoon sweep" any time.
- **No scheduled-tasks tools here:** don't ask and record nothing.

## Performance Notes

- **Familiar scanning is fast** — grepping frontmatter across 1000+ files takes < 2 seconds. Do NOT read OCR content unless the builder asks for specific recall.
- **Fathom API is slow** — full paginated fetch can take 30-60 seconds. If the builder ran `/close-day` already today, skip re-fetching.
- **Calendar is instant** — MCP tool returns in < 1 second.
- **Asana is fast** — MCP tools return in < 2 seconds.
- **The 7-day retention** — Familiar auto-cleans stills after 7 days (`storageAutoCleanupRetentionDays: 7`). Daily notes capture the signal before the raw data expires.

## Edge Cases

- **No meetings today:** Skip the Meetings section entirely.
- **No Familiar data:** Skip Time Distribution, note "No screen capture data available."
- **Weekend/light day:** Still generate — even a short note like "Light day. 2 hours of email and Slack." is valuable for continuity.
- **Multiple Claude sessions:** Check jsonl file dates. Summarize each session's contribution.
