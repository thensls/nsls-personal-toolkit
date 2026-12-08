---
name: harvest-meeting
description: Harvest decisions, project definitions, and state changes from meetings into a knowledge base. SLT members write to the shared company KB (thensls/nsls-knowledge); everyone else builds a local, private KB (never pushed). Use when you've just finished a strategic meeting, want to backfill a specific Fathom URL, or as part of close-day Step 4c / close-week Step 2b (skipped when kb_harvest: off). Also handles "turn on KB harvest" / "turn off KB harvest".
---

# Harvest Meeting — NSLS Knowledge Base Pipeline

Pulls decisions, project definitions, and state changes from recorded meetings, sorts them with `references/sorting-guidelines.md` (careful about people, open about business), and proposes precise edits to topic files. Routing is automatic: SLT members (on `kb_authors.txt`) write to the shared company KB (`60-nsls-knowledge`) and push to `main`; everyone else writes to a local, private KB (`60-nsls-knowledge-local`) that is committed locally and never pushed.

## The on/off switch for close-day and close-week

`/close-day` and `/close-week` harvest unless you turn it off. The switch is one frontmatter line
in `$OBSIDIAN_VAULT_PATH/50-reference/builder-profile.md`: `kb_harvest: off`. Absent or anything
else means on. Invoking `/harvest-meeting` directly always works.

- **"turn off KB harvest"** → set `kb_harvest: off` in that file's frontmatter (add the field if
  missing, create the file with just that frontmatter if it doesn't exist). STOP.
- **"turn on KB harvest"** → set `kb_harvest: on`. STOP; don't start a harvest.

## First-Time Setup (read before you clone)

> ⚠️ **The GitHub repo is `thensls/nsls-knowledge` — NOT `60-nsls-knowledge`.**
> The `60-` prefix is only the *local Obsidian vault folder name* this skill clones into.
> Cloning `60-nsls-knowledge` fails with "Repository not found" — and on a private repo,
> "not found" also means *you don't have access yet*. If the clone command below 404s,
> ping Kevin to be added as a collaborator on `thensls/nsls-knowledge`.

> **This setup applies only to SLT members writing to the company KB.** Non-SLT users need
> no setup — the local KB is scaffolded automatically on first run.

**Easiest — one command** (clones the repo, sets your commit identity, checks the allowlist,
then verifies; idempotent, safe to re-run). Or just tell Claude *"set up my harvest"*:

```bash
bash references/setup.sh          # auto-detects your @nsls.org email
bash references/setup.sh you@nsls.org   # or pass it explicitly
```

<details><summary>What it does by hand (if you'd rather do it manually)</summary>

```bash
# 1. Clone the repo (nsls-knowledge) INTO the folder the skill expects (60-nsls-knowledge)
git clone https://github.com/thensls/nsls-knowledge.git "$OBSIDIAN_VAULT_PATH/60-nsls-knowledge"

# 2. Set this clone's commit identity to your @nsls.org email so harvest commits are
#    attributed to you AND the SLT writer gate matches via the kb-repo scope (Step 0).
git -C "$OBSIDIAN_VAULT_PATH/60-nsls-knowledge" config user.email <you>@nsls.org
```
</details>

Prerequisites (both are quick adds — ask Kevin):
- Your `@nsls.org` email is in `_data/kb_authors.txt` **in the KB repo** (`thensls/nsls-knowledge`). Kevin adds it with one commit there; you pick it up automatically on your next harvest — no toolkit update needed.
- Your GitHub account is a collaborator on `thensls/nsls-knowledge`.

## Verify your setup (no harvest)

Before your first real harvest — or anytime you're unsure it's landing in the shared KB —
run the setup check. It reads only, writes nothing, and does **not** run a harvest:

Easiest: just tell Claude **"verify my harvest setup"** (Step 0 runs the check and stops).
Or run it directly — the script lives next to this SKILL.md, at whichever path the toolkit is
installed:

```bash
bash ~/.claude/local-plugins/nsls-personal-toolkit/skills/harvest-meeting/references/verify-setup.sh \
  2>/dev/null || bash ~/.claude/plugins/nsls-personal-toolkit/skills/harvest-meeting/references/verify-setup.sh
```

It prints a **ROUTE** verdict: `COMPANY KB ✓` means harvest will push to `thensls/nsls-knowledge`;
`LOCAL KB ⚠` means it will silently write to your private local KB instead — and tells you exactly
what to fix. This is the only check that matters: harvest writes via `git push`, so there is **no
gateway URL or token to verify** (the kb-gateway only powers the bot + kb.nsls.org read path).

## Modes

| Mode | When | Source |
|---|---|---|
| `--date YYYY-MM-DD` | close-day Step 4c (unless `kb_harvest: off`) | Your Fathom recordings for the date, minus exclusions |
| `--fathom-url <url>` | Manual after important meeting | Single meeting |
| `--week-audit --week YYYY-Www` | close-week Step 2b (unless `kb_harvest: off`) | Git log + topic files for the week |

| Flag | Effect |
|---|---|
| `--dry-run` | List which recordings *would* be harvested and stop. No transcript fetched, nothing written, nothing committed. Supported for `--date` and `--fathom-url`; **not** for `--week-audit` (see below). |

## What this skill reads, and the two places you control it

`--date` mode lists **every recording you made that day** — 1:1s included. Fathom exposes no
"private meeting" flag, so the skill cannot infer which of your meetings are sensitive. **Nothing
is excluded by default, on purpose:** guessing that "1:1" means "don't harvest" would silently
drop real strategy conversations, and a silent drop is the failure mode this skill works hardest
to avoid. You decide what to exclude; the skill never decides for you.

Two independent controls. It matters which does what:

1. **Step 6 sort + Step 7 approval — always on, prevents *writing*.** Step 6 rejects sensitive
   candidates before you see them (`references/sorting-guidelines.md`), trims risky detail from
   the rest, and holds back at most 4 it can't call. Step 7 shows a short ✅ list you approve
   with `yes`, plus the ❓ items, which stay out unless you name them. Nothing is committed or
   pushed until you say so. If something on the ✅ list shouldn't land, `drop` it.
2. **`harvest-exclude.txt` — opt-in, prevents *reading*.** If you'd rather a whole class of
   meeting never be read at all, put it in your settings and the skill will skip it before
   fetching a transcript — content never read, never sent to Claude, never written to `/tmp`.
   Ships with **no active rules**; `references/harvest-exclude.example.txt` is a commented menu
   to copy and uncomment. Use it for meeting types you never want touched (therapy, medical,
   candidate interviews), not as a substitute for the approval gate.

The ordering matters: the approval gate covers the common case, so you don't need to configure
anything to be safe from a bad *write*. The denylist is the stronger, narrower tool for content
you don't want *read* — and it's the only one of the two that helps there, because the approval
gate fires after transcripts are already loaded.

Use `--dry-run` to see exactly which recordings would be read before any of it happens.

## Allowlist → routing (not a write gate)

The SLT allowlist lists who writes to the shared KB. It no longer gates whether you can write —
it decides **where** writes go:

- **On the allowlist** → company KB (`thensls/nsls-knowledge`), committed and pushed to `main`.
- **Not on the allowlist** → a self-contained **local KB** (`60-nsls-knowledge-local` in your
  vault), committed locally and never pushed. First run scaffolds it from an org-level seed.

**Where the allowlist lives (source of truth):** `_data/kb_authors.txt` **inside the KB repo**
(`thensls/nsls-knowledge`). Step 0 reads it live from `origin/main` (a fetch + `git show`, the
working tree untouched), so adding a member is **one commit to the KB repo** and every writer
picks it up on their next harvest — no toolkit release, no per-machine update. A copy also ships
with the toolkit as an offline / first-run fallback only, and may lag the KB-repo source.

Identity is resolved cwd-independently in Step 0. Everyone gets a working harvest; SLT membership
only changes the destination.

## Step 0: Mode dispatch + allowlist routing

**Setup / verify-only modes:** if the user asked to *set up* their harvest, run
`bash references/setup.sh` (clones, sets identity, checks allowlist, then verifies), report the
result, and STOP. If they asked to *verify / check* their setup, run
`bash references/verify-setup.sh`, report its ROUTE verdict, and STOP. In both cases do not
proceed to Step 1 or fetch any meeting. Likewise **"turn on / turn off KB harvest"** only flips
the switch (see "The on/off switch for close-day and close-week") and STOPs.

Parse arguments to determine mode (`--date`, `--fathom-url`, or `--week-audit`) and whether
`--dry-run` is present. Treat "dry run", "preview", "what would this harvest", and "show me
what it would read" as `--dry-run` too.

### `--dry-run` handling

**First, reject the unsupported combination.** `--dry-run` is supported for `--date` and
`--fathom-url` only. Step 2 is explicitly a no-op for `--week-audit` (that mode's data load lives
in Step 9), so pairing the two would print an empty keep/skip list that reads as "nothing would be
harvested" — a false all-clear. If `--week-audit` and `--dry-run` are both present, print this and
STOP before Step 1:

> `--dry-run` isn't supported for `--week-audit` yet. Run `--week-audit` on its own (its write
> actions are individually approved), or dry-run a specific date or Fathom URL.

**Otherwise** (`--date` / `--fathom-url`), `--dry-run` is a *pre-flight* flag, not a mode: it runs
Step 0, then **skips Step 1 entirely and jumps straight to Step 2's listing + exclusion filter**,
prints the keep/skip lists, and stops before a single transcript is fetched.

**Exactly what dry-run guarantees:** it never fetches meeting content, never reads an excluded
recording, never creates or modifies a KB file, never commits, and never pushes.

**What it does still do:** Step 0's allowlist check runs `git fetch origin main` in the KB clone
(then `git show origin/main:_data/kb_authors.txt`), which updates `FETCH_HEAD` and remote-tracking
refs. That is Git metadata, not KB content — no commit, no push, working tree untouched. It is
deliberately kept: routing (company KB vs local KB) is one of the things dry-run reports, and
resolving it from the toolkit's stale fallback allowlist instead would let dry-run name the wrong
destination. An accurate preview is worth a `FETCH_HEAD` write.

> ⚠️ **Skipping Step 1 is load-bearing, not an optimization.** Step 1a clones or `git pull`s the
> company KB, and for a first-run local KB it does `mkdir -p`, copies the seed, and makes a
> `local KB: initial scaffold` commit. That is a real content mutation and a commit — categorically
> different from a fetch of refs — so running Step 1 would break the guarantee above. Dry-run needs
> only identity/routing (Step 0) and the meeting listing (Step 2); it never touches topic files or
> the rubric, so Step 1's context load is genuinely unnecessary.

Then check whether the current user is an SLT writer.

**Identity resolution must be cwd-independent.** `git config user.email` with no scope reads
the config for the *current working directory*. close-day invokes this skill from the user's
home directory, which is usually not a git repo, so a bare `git config user.email` silently
falls back to the global config — which may be a personal email that isn't in the allowlist.
That produced a silent skip of the entire harvest. To avoid it, gather candidate identities
from every stable scope (the KB repo, global, the toolkit repo, `$GIT_AUTHOR_EMAIL`, and the
personal-toolkit `.env` `BUILDER_EMAIL`/`OPERATING_USER_EMAIL`) and treat the user as an SLT
writer if **any** candidate is in the allowlist.

```bash
PYTHONPATH=/tmp/pptx_deps python3.12 -c "
import os, subprocess, sys, pathlib, re

# --- Load the SLT allowlist ---
# Source of truth is _data/kb_authors.txt IN the KB repo (thensls/nsls-knowledge): adding a
# member is ONE commit there, picked up by every writer on their next harvest (no toolkit
# release). Read live from origin/main (fetch + git show; working tree untouched) so a
# just-added member routes correctly on their very next run. The copy shipped with the toolkit
# is an offline / first-run (pre-clone) fallback only and may lag the KB-repo source.
kb_dir = pathlib.Path(os.environ.get('OBSIDIAN_VAULT_PATH', '')) / '60-nsls-knowledge'

def live_allowlist(kb_dir):
    """(text, source) on success · None = no clone · False = clone, but unreadable.

    THREE OUTCOMES, NOT TWO. The old version returned None both when the KB had
    never been cloned and when a fetch FAILED, which are not the same thing:

      - no clone      -> a first run. The shipped fallback is the right answer.
      - fetch failed  -> a network blip, an expired credential, a timeout. The
                         writer may well be ON the allowlist. Falling back to a
                         shipped copy (now deliberately empty) routed them to
                         their LOCAL KB and told them to ask to be added, while
                         they believed the harvest reached the shared KB. Silent,
                         and it loses their work.

    A clone that cannot be refreshed still holds the last allowlist it pulled.
    Stale is not blind: use it and say it is stale. Only when even that is
    unreadable is the answer genuinely unknown — and unknown is reported, never
    resolved into a clean "not SLT".
    """
    if not (kb_dir / '.git').exists():
        return None

    def read(ref):
        try:
            return subprocess.check_output(
                ['git', '-C', str(kb_dir), 'show', ref + ':_data/kb_authors.txt'],
                text=True, stderr=subprocess.DEVNULL)
        except Exception:
            return None

    try:
        subprocess.run(['git', '-C', str(kb_dir), 'fetch', '-q', 'origin', 'main'],
                       check=True, stderr=subprocess.DEVNULL, timeout=30)
        text = read('origin/main')
        if text is not None:
            return text, str(kb_dir) + '/_data/kb_authors.txt @origin/main'
    except Exception:
        pass  # fall through to the stale-but-real copy below

    for ref in ('origin/main', 'HEAD'):
        text = read(ref)
        if text is not None:
            return text, (str(kb_dir) + '/_data/kb_authors.txt @' + ref +
                          ' (STALE — could not reach the KB repo)')

    return False

shipped_paths = [
    pathlib.Path.home() / '.claude/local-plugins/nsls-personal-toolkit/skills/harvest-meeting/kb_authors.txt',
    pathlib.Path.home() / 'nsls-skills/nsls-personal-toolkit/skills/harvest-meeting/kb_authors.txt',
    pathlib.Path.home() / '.claude/plugins/nsls-personal-toolkit/skills/harvest-meeting/kb_authors.txt',
]
# HARVEST_AUTHORS_FILE lets verification runs point at a temp allowlist.
override = os.environ.get('HARVEST_AUTHORS_FILE')
if override and pathlib.Path(override).exists():
    authors_text, authors_src = pathlib.Path(override).read_text(), override
else:
    live = live_allowlist(kb_dir)
    if live is False:
        # The clone is here but its allowlist cannot be read at any ref. We do
        # not know whether this writer is on it, and guessing "no" would route
        # a company-KB harvest into a private local one without saying so.
        # Stop and say we are blind — an unknown answer is never a clean one.
        print('FATAL: the KB clone at ' + str(kb_dir) + ' exists, but its')
        print('  _data/kb_authors.txt could not be read at origin/main or HEAD.')
        print('  Routing is therefore UNKNOWN, and an unknown allowlist must not')
        print('  be resolved into "not SLT" — that would silently send a company')
        print('  harvest to your local KB. Fix the clone (git -C "' + str(kb_dir) + '" fetch origin main)')
        print('  and re-run, or set HARVEST_AUTHORS_FILE to an explicit list.')
        sys.exit(2)
    if live:
        authors_text, authors_src = live
    else:
        shipped = next((p for p in shipped_paths if p.exists()), None)
        if not shipped:
            print('FATAL: kb_authors.txt not found (no KB clone, no shipped copy)')
            sys.exit(2)
        authors_text, authors_src = shipped.read_text(), str(shipped)
authors = {line.strip() for line in authors_text.splitlines()
           if line.strip() and not line.startswith('#')}

def git_email(*scope):
    try:
        return subprocess.check_output(['git', *scope, 'config', 'user.email'],
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ''

def env_file_email(path, *keys):
    try:
        # utf-8-sig tolerates a UTF-8 BOM (a PowerShell-written .env can carry
        # one) and is harmless without it — never let a BOM zero out the email
        # match and silently route an SLT writer to the local KB.
        text = pathlib.Path(path).read_text(encoding='utf-8-sig')
    except Exception:
        return ''
    for key in keys:
        m = re.search(rf'^{re.escape(key)}=(.+)$', text, re.MULTILINE)
        if m: return m.group(1).strip()
    return ''

toolkit_dir = pathlib.Path.home() / 'nsls-skills/nsls-personal-toolkit'

# .env candidates — local-plugins symlink path first (canonical), then repo path
env_candidates = [
    pathlib.Path.home() / '.claude/local-plugins/nsls-personal-toolkit/.env',
    pathlib.Path.home() / 'nsls-skills/nsls-personal-toolkit/.env',
]
env_file = next((p for p in env_candidates if p.exists()), None)
env_email = env_file_email(env_file, 'BUILDER_EMAIL', 'OPERATING_USER_EMAIL') if env_file else ''

# cwd-independent identity scopes, in order of authority
scopes = [
    ('kb-repo',      git_email('-C', str(kb_dir))),        # identity that authors KB commits
    ('global',       git_email('--global')),
    ('toolkit-repo', git_email('-C', str(toolkit_dir))),
    ('env-var',      os.environ.get('GIT_AUTHOR_EMAIL', '')),
    ('toolkit-.env', env_email),
]
matched = [(s, e) for s, e in scopes if e and e in authors]
is_slt = bool(matched)

print('emails_checked: ' + ' | '.join(f'{s}={e or \"-\"}' for s, e in scopes))
print(f'slt_writer: {is_slt}')
if is_slt:
    print(f'matched_via: {matched[0][0]} ({matched[0][1]})')
print(f'authors_file: {authors_src}')

# Detect 'looks-like-SLT-misconfigured': any detected email is @nsls.org but none
# matched the allowlist. Usually means the allowlist is stale OR there's a typo.
# Distinct from 'genuinely non-SLT user' (no @nsls.org email anywhere) — where the
# skip is the expected behavior and no action is needed.
nsls_emails = sorted({e for _, e in scopes if e and e.endswith('@nsls.org')})
looks_misconfigured = (not is_slt) and bool(nsls_emails)
print(f'looks_misconfigured: {looks_misconfigured}')
if nsls_emails:
    print(f'nsls_emails_detected: {\", \".join(nsls_emails)}')

# --- Routing: allowlist match -> company; otherwise -> local (never skip) ---
vault = pathlib.Path(os.environ.get('OBSIDIAN_VAULT_PATH', ''))
if is_slt:
    kb_target, kb_push = 'company', True
    kb_dir = vault / '60-nsls-knowledge'
else:
    kb_target, kb_push = 'local', False
    kb_dir = vault / '60-nsls-knowledge-local'

# write_authorized is now TRUE for everyone: writes always go SOMEWHERE.
ctx_dir = pathlib.Path('/tmp/harvest-meeting-ctx')
ctx_dir.mkdir(exist_ok=True)
import json as _json
(ctx_dir / 'target.json').write_text(_json.dumps({
    'kb_target': kb_target, 'kb_dir': str(kb_dir),
    'kb_push': kb_push, 'write_authorized': True,
}, indent=2))
(ctx_dir / 'env.sh').write_text(
    f'export KB_TARGET={kb_target}\n'
    f'export KB_DIR={_json.dumps(str(kb_dir))}\n'
    f'export KB_PUSH={\"true\" if kb_push else \"false\"}\n'
)
print(f'kb_target: {kb_target}')
print(f'kb_dir: {kb_dir}')
print(f'kb_push: {kb_push}')
"
```

**Heartbeat the result** (per the skill-heartbeats rule — always print the scopes checked and
the resolved target so a future silent misroute is debuggable):

- **If `kb_target: company`** (SLT writer confirmed) →
  "Step 0: SLT writer ({matched_email} via {scope}) → company KB, pushing to thensls/nsls-knowledge."

- **If `kb_target: local` AND `looks_misconfigured: True`** (an `@nsls.org` email was detected
  but none matched the allowlist) → route to local, AND print the allowlist-gap note so a
  genuinely-SLT-but-unlisted person is never silently demoted:

  ```
  Step 0: ⚠ NSLS email detected but NOT in KB_AUTHORS — writing to your LOCAL KB
    checked: <emails_checked>
    NSLS emails detected: <nsls_emails_detected>
    local KB: <kb_dir>

    Not on SLT? Nothing to do: this is normal, and your notes stay in your own private KB.
    If you ARE on SLT and should be writing to the company KB, ping Kevin to add you to
    _data/kb_authors.txt in the KB repo (thensls/nsls-knowledge) — one commit, no re-install;
    just re-run your next harvest.
    If you have an @nsls.org typo, fix it in the appropriate git scope or your toolkit .env.
    Otherwise this is expected — your harvest goes to your local KB.
  ```

- **If `kb_target: local` AND `looks_misconfigured: False`** (genuinely non-SLT) →
  "Step 0: not on the SLT allowlist → writing to your local KB at <kb_dir> (not pushed)."
  This is the normal, expected path for most of the org — no setup fix needed.

In every case the pipeline continues. There is no longer a skip/abort path based on membership.

> **KB commit attribution:**
> - *Company KB:* harvest commits are authored by whatever `git -C "$KB_DIR" config user.email`
>   resolves to. Set the company clone's local identity to your NSLS email so commits are
>   attributed to you AND the allowlist matches via the `kb-repo` scope regardless of cwd:
>   `git -C "$OBSIDIAN_VAULT_PATH/60-nsls-knowledge" config user.email <you>@nsls.org`.
> - *Local KB:* the local repo's identity is set automatically on first run (Step 1a). No
>   remote is ever configured, so a push is impossible — your local KB cannot reach the
>   company repo.

`Step 0` has stashed `/tmp/harvest-meeting-ctx/target.json` (`kb_target`, `kb_dir`, `kb_push`,
`write_authorized`) and `/tmp/harvest-meeting-ctx/env.sh`. Every later step reads these: python
blocks `json.load` the file; bash blocks `source` the `env.sh`. Do NOT re-derive the company
path anywhere downstream.

## Step 1: Load context

For `--date` and `--fathom-url` modes, load:
1. KB local clone (refresh first), topic file index, rubric
2. Current Fathom meeting data (Step 2 builds on this)

For `--week-audit` mode, load KB local clone + git log for the week (Task 11 fills this in).

### 1a. Ensure KB local clone is fresh

```bash
source /tmp/harvest-meeting-ctx/env.sh   # sets KB_TARGET, KB_DIR, KB_PUSH (from Step 0)

if [ "$KB_TARGET" = "company" ]; then
    if [ ! -d "$KB_DIR/.git" ]; then
        echo "Step 1a: COMPANY_KB_NOT_SET_UP — the shared company KB is not on this computer yet ($KB_DIR)."
        echo "  Offer to set it up (see 'Say where the notes go' below). Never hand the builder a git command."
        exit 1
    fi
    git -C "$KB_DIR" pull --ff-only --quiet
    echo "Step 1a: company KB synced to $(git -C "$KB_DIR" rev-parse --short HEAD)"
else
    # Local KB: scaffold on first run, never add a remote (push is impossible by design).
    # local-plugins first: it is where both installers put the toolkit today. Without it, every
    # non-SLT first harvest on a current install stopped here with "seed not found".
    SEED_CANDIDATES=(
        "$HOME/.claude/local-plugins/nsls-personal-toolkit/skills/harvest-meeting/references/local-kb-seed"
        "$HOME/nsls-skills/nsls-personal-toolkit/skills/harvest-meeting/references/local-kb-seed"
        "$HOME/.claude/plugins/nsls-personal-toolkit/skills/harvest-meeting/references/local-kb-seed"
    )
    SEED_DIR=""
    for c in "${SEED_CANDIDATES[@]}"; do [ -d "$c" ] && SEED_DIR="$c" && break; done
    if [ -z "$SEED_DIR" ]; then
        echo "Step 1a: FATAL — local-kb-seed not found in any known path."; exit 1
    fi
    if [ ! -d "$KB_DIR/.git" ]; then
        mkdir -p "$KB_DIR"
        git -C "$KB_DIR" init --quiet
        # Local-only identity; prefer a detected nsls email if present, else a generic fallback.
        WHO="$(git config --global user.email 2>/dev/null)"
        case "$WHO" in *@nsls.org) : ;; *) WHO="harvest-local@nsls.org" ;; esac
        git -C "$KB_DIR" config user.email "$WHO"
        git -C "$KB_DIR" config user.name "NSLS KB (local)"
        cp -R "$SEED_DIR"/. "$KB_DIR"/
        # Stamp the scaffold date into the seed stubs (they ship with the 1970-01-01
        # sentinel) so a brand-new KB isn't instantly flagged "stale" on the first
        # week-audit. Stubs then go stale legitimately only after 60 untouched days.
        python3.12 - "$KB_DIR" <<'PYEOF'
import sys, pathlib, datetime, re
kb = pathlib.Path(sys.argv[1]); today = datetime.date.today().isoformat()
for p in kb.glob('*.md'):
    t = p.read_text()
    t2 = re.sub(r'^last-updated: 1970-01-01$', f'last-updated: {today}', t, flags=re.MULTILINE)
    if t2 != t:
        p.write_text(t2)
PYEOF
        git -C "$KB_DIR" add -A
        git -C "$KB_DIR" commit -q -m "local KB: initial scaffold"
        echo "Step 1a: local KB created at $KB_DIR (seeded $(ls "$SEED_DIR"/*.md | wc -l | tr -d ' ') files)"
    else
        echo "Step 1a: local KB ready at $KB_DIR ($(git -C "$KB_DIR" rev-parse --short HEAD))"
    fi
    # Guard: a local KB must never have a remote.
    if git -C "$KB_DIR" remote | grep -q .; then
        echo "Step 1a: ⚠ local KB unexpectedly has a remote — refusing to proceed."; exit 1
    fi
fi
```

**Say where the notes go, once, on the first run.** The first time harvest runs on a machine,
nobody has told the builder where their notes will live. Say it in one plain sentence, then carry on:

- **Step 1a printed `local KB created`** → *"Your meeting notes will be kept in a private
  knowledge base on this computer. Nothing is shared or sent anywhere."*
- **Step 1a printed `COMPANY_KB_NOT_SET_UP`** → they are on SLT and the shared Knowledge Base is
  not on this computer yet. Offer it in their language — *"You're on the SLT list, so your notes
  belong in the shared company Knowledge Base, which isn't set up on this computer yet. Want me to
  set that up now?"* — and on yes run the setup script from whichever toolkit folder this
  machine has, then re-run this harvest:
  ```bash
  for d in ~/.claude/local-plugins ~/.claude/plugins ~/nsls-skills; do
    s="$d/nsls-personal-toolkit/skills/harvest-meeting/references/setup.sh"
    [ -f "$s" ] && { bash "$s"; break; }
  done
  ```
  If setup reports they lack access, say so and suggest asking Kevin. Never show them a clone
  command or any other git command.

### 1b. Load topic index and rubric

```bash
PYTHONPATH=/tmp/pptx_deps python3.12 << 'PYEOF'
import os, pathlib, re, json

_t = json.loads(pathlib.Path('/tmp/harvest-meeting-ctx/target.json').read_text())
kb_dir = pathlib.Path(_t['kb_dir'])

# Parse frontmatter + body for every topic file
topics = {}
for md_file in kb_dir.glob('*.md'):
    if md_file.name.startswith('_'): continue  # _index.md, etc.
    text = md_file.read_text()
    fm_match = re.match(r'^---\n(.*?)\n---\n(.*)$', text, re.DOTALL)
    if not fm_match: continue
    fm_raw, body = fm_match.groups()
    fm = {}
    for line in fm_raw.split('\n'):
        if ':' in line:
            k, _, v = line.partition(':')
            fm[k.strip()] = v.strip()

    # Extract Current State, Key Decisions, Open Questions sections
    sections = {'current_state': '', 'key_decisions': [], 'open_questions': []}
    cur = None
    for line in body.split('\n'):
        if line.startswith('## Current State'): cur = 'current_state'; continue
        if line.startswith('## Key Decisions'): cur = 'key_decisions'; continue
        if line.startswith('## Open Questions'): cur = 'open_questions'; continue
        if line.startswith('## '): cur = None; continue
        if cur == 'current_state':
            sections['current_state'] += line + '\n'
        elif cur in ('key_decisions', 'open_questions') and line.strip().startswith('-'):
            sections[cur].append(line.strip())

    topics[md_file.stem] = {
        'frontmatter': fm,
        'current_state': sections['current_state'].strip(),
        'key_decisions': sections['key_decisions'],
        'open_questions': sections['open_questions'],
    }

# Parse rubric from CLAUDE.md
claude_md = (kb_dir / 'CLAUDE.md').read_text()
rubric_match = re.search(r'## Sensitive-Content Rubric.*?(?=\n## |\Z)', claude_md, re.DOTALL)
rubric_text = rubric_match.group(0) if rubric_match else ''

print(f"Step 1b: loaded {len(topics)} topic files, rubric is {len(rubric_text)} chars")

# Stash for downstream steps
ctx_dir = pathlib.Path('/tmp/harvest-meeting-ctx')
ctx_dir.mkdir(exist_ok=True)
(ctx_dir / 'topics.json').write_text(json.dumps(topics, indent=2))
(ctx_dir / 'rubric.md').write_text(rubric_text)
print(f"Step 1b: cached context at {ctx_dir}")
PYEOF
```

**Heartbeat expected:** `Step 1b: loaded N topic files, rubric is ~5000 chars`.
- *Company KB:* expect ~60. Fewer than 40 means something is wrong with the clone — stop and check.
- *Local KB:* a freshly seeded KB legitimately has ~5 files. The count grows as you harvest, so there is no low-count alarm for local.

## Step 2: Load Fathom meetings

This step is mode-specific.

### Mode: `--date YYYY-MM-DD`

Use the Fathom MCP to list the meetings the current user recorded on that date:

**The date window must be the user's *local* day, converted to UTC.** `created_after` /
`created_before` are absolute UTC instants, so hardcoding `T00:00:00Z`–`T23:59:59Z` asks for the
UTC day, not the day the user means. Nobody on this team is in UTC (Pacific through Central), so
that mistake silently drops every evening recording — a 7pm PT meeting on the 5th is
`00:00Z on the 6th` — and leaks in early-morning meetings from the previous local day. close-day
harvests *in the evening*, so this is the common case, not an edge case.

**And those two parameters filter Fathom's `created_at`, not the meeting's own time — so FETCH
WIDE, THEN FILTER.** `list_meetings` has no meeting-time parameter at all (its filters are
`created_after` / `created_before` / `recorded_by` / `teams` / `cursor` / `max_pages` /
`include_*` — there is nothing else to pass), and `created_at` is when the recording landed, not
when the meeting happened. An evening call still processing at local midnight is created
*outside* the day and is never harvested; an older call re-uploaded today is created *inside* it
and gets harvested as today's. Query a **creation window padded by 2 days on each side**, then
keep only the meetings whose own **meeting date** is the target day.

> **Filter on the meeting date, because that is the only meeting-time field this tool returns.**
> `list_meetings` answers with a rendered listing, one line per recording —
> `- <title> | YYYY-MM-DD | id: <recording_id> | url: <url> | recorded by <name> | <invitees>` —
> and that bare `YYYY-MM-DD` is its *only* temporal field. There is **no `scheduled_start_time`
> and no `created_at` on this surface**: `scheduled_start_time` is real but belongs to the Fathom
> **REST** API (`api.fathom.ai/external/v1`) that `skills/person-intelligence/scripts/` call with
> an API key — a different surface, and not precedent for this one. Post-filtering on a field the
> response does not carry does nothing at all, and the ±2d pad then goes unopposed, rendering a
> **5-day** window as the day. Date-only filtering cannot separate a meeting an hour either side
> of local midnight; that residual is hours wide, against the four days the unfiltered pad costs.

Compute both windows from the local zone first:

```bash
python3 - "$TARGET_DATE" <<'PYEOF'
import sys
from datetime import datetime, timedelta, timezone
d = sys.argv[1]                                   # YYYY-MM-DD, the user's local calendar day
# A naive datetime's .astimezone() attaches the machine's local offset *for that datetime*,
# so each boundary lands on the right side of a DST change. Do not substitute a fixed offset.
# Build EACH boundary from its own naive wall-clock time. Do not derive the end by adding
# timedelta(days=1) to start_local: an aware datetime carries a FIXED offset, so arithmetic
# reuses midnight's offset and the end boundary gets the wrong one on DST transition days
# (window 1h too long on spring-forward → leaks the next local day; 1h too short on
# fall-back → drops the last hour of recordings).
start_local = datetime.fromisoformat(f'{d}T00:00:00').astimezone()
end_local   = datetime.fromisoformat(f'{d}T23:59:59').astimezone()
fmt = lambda t: t.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
# The TRUE day — the meeting DATE each listed meeting is tested against below.
# A date, not an instant: the bare YYYY-MM-DD in the listing is the only
# meeting-time field list_meetings returns.
print(f'keep_date: {d}')
# The FETCH window — creation time, padded so a late-created recording of a meeting
# inside the day is still returned. The pad only widens what comes back; the
# post-filter is what makes the result the day.
PAD = timedelta(days=2)
print(f'created_after:  {fmt(start_local - PAD)}')
print(f'created_before: {fmt(end_local + PAD)}')
print(f'(local day {d} in {start_local.tzname()}; fetch window padded ±2d)')
PYEOF
```

Then pass the two **padded** values:

```
Call: the Fathom connector's list_meetings (resolve the live mcp__<uuid>__ name from this session's tools — connector UUIDs are per-machine)
Parameters:
  - created_after:  <padded UTC start>
  - created_before: <padded UTC end>
  - recorded_by:    ["<current user.email>"]
```

**Then post-filter the listing on the meeting date, before the exclusion filter and before any
content fetch.** Read the `YYYY-MM-DD` on each listing line and keep the meeting only when it
equals `keep_date`. Discard the rest; they are the padding doing its job, not this day's
meetings.

> **A listing line whose date you cannot read is not silently kept or silently dropped.** This
> surface has no second temporal field to fall back on, so **keep it** — dropping a real meeting
> is the worse error — and say so, naming the titles:
> `Step 2: N meeting(s) had no readable date; kept unfiltered, check them.`

> ⚠️ **Use these parameter names exactly.** There is no `start_date`, `end_date`, `owner_email`,
> or `recording_start_time` on this tool — earlier versions of this skill documented the first
> three and none of them exist. Passing them means the date and recorder filters are silently
> dropped and you get the newest page of *everything the user can see*, including other people's
> meetings. The scoping params are `created_after` / `created_before` / `recorded_by`.

**Heartbeat both windows**, so a timezone mismatch is visible instead of looking like a quiet day
and so the pad is never mistaken for the day: `Step 2: fetch <created_after> → <created_before>
(±2d pad); kept M of N by meeting date == YYYY-MM-DD, <tz>`. **M must be smaller than N on most
days** — a ±2d pad that returns nothing to discard usually means the filter did not run.

Stash the raw listing — titles, ids and invitees only, **no transcripts** — at
`/tmp/harvest-meeting-ctx/listing.json`.

**Now apply the exclusion filter — before fetching any content, and after the meeting-date
filter above.** The identifying fields `list_meetings` gives you are `recording_id`, `title`,
`url`, `recorded_by`, `calendar_invitees` and the meeting's bare `YYYY-MM-DD` date; Fathom
exposes no "private meeting" flag, so exclusion is driven by a user-owned denylist matched on the
title and invitees.

```bash
python3 <<'PYEOF'
import json, pathlib

# --- Locate the user's denylist (first hit wins; absent = nothing excluded) ---
candidates = [
    pathlib.Path.home() / '.claude/local-plugins/nsls-personal-toolkit/harvest-exclude.txt',
    pathlib.Path.home() / 'nsls-skills/nsls-personal-toolkit/harvest-exclude.txt',
    pathlib.Path.home() / '.claude/plugins/nsls-personal-toolkit/harvest-exclude.txt',
]
src = next((p for p in candidates if p.is_file()), None)

title_pats, ids, invitees = [], set(), set()
for raw in (src.read_text(encoding='utf-8-sig').splitlines() if src else []):
    line = raw.strip()
    if not line or line.startswith('#'):
        continue
    low = line.lower()
    if low.startswith('id:'):
        ids.add(low[3:].strip())
    elif low.startswith('invitee:'):
        invitees.add(low[8:].strip())
    else:
        title_pats.append(low)

ctx_dir = pathlib.Path('/tmp/harvest-meeting-ctx'); ctx_dir.mkdir(exist_ok=True)
listing = json.loads((ctx_dir / 'listing.json').read_text())

def why_excluded(m):
    if str(m.get('recording_id', '')).lower() in ids:
        return 'id'
    for e in m.get('calendar_invitees') or []:
        addr = (e if isinstance(e, str) else e.get('email', '')).lower()
        if addr and addr in invitees:
            return f'invitee {addr}'
    t = (m.get('title') or '').lower()
    for p in title_pats:
        if p in t:
            return f'title matched "{p}"'
    return None

keep, dropped = [], []
for m in listing:
    reason = why_excluded(m)
    (dropped if reason else keep).append((m, reason))

print(f"Step 2: {len(listing)} recording(s) listed; "
      f"{len(keep)} to harvest, {len(dropped)} excluded")
for m, reason in dropped:
    print(f"  ⊘ skipped \"{m.get('title')}\" ({reason})")
for m, _ in keep:
    print(f"  ✓ {m.get('title')}")

(ctx_dir / 'to_fetch.json').write_text(json.dumps([m for m, _ in keep], indent=2))
(ctx_dir / 'excluded.json').write_text(
    json.dumps([{'title': m.get('title'), 'reason': r} for m, r in dropped], indent=2))

nrules = len(title_pats) + len(ids) + len(invitees)
if nrules:
    print(f"Step 2: exclude rules active ({src.name}) → {len(title_pats)} title pattern(s), "
          f"{len(ids)} id(s), {len(invitees)} invitee(s)")
else:
    # No rules is the DEFAULT and is not an error — the skill must never guess that a 1:1
    # is off-limits. State the consequence plainly, point at the setting, and move on.
    where = str(src) if src else '<toolkit>/harvest-exclude.txt'
    print(f"Step 2: no exclude rules set — all {len(listing)} recording(s) above will be read, "
          "1:1s included. Every proposed edit still needs your item-by-item approval in Step 7 "
          "before anything is written.\n"
          f"        To never read a meeting type at all, add patterns to {where} "
          "(see references/harvest-exclude.example.txt).")
PYEOF
```

**Hard rules for this filter:**
- It runs on the *listing* only. Never call `get_meeting_transcript` or `get_meeting_summary`
  before it has run — the whole point is that excluded content is never read.
- Never silently drop. Every exclusion prints the title and the reason that matched.
- **Never infer an exclusion.** Only rules the user wrote down exclude anything. Do not skip a
  meeting because its title looks like a 1:1, because it has two attendees, or because it seems
  personal — an unconfigured run reads everything and says so. Guessing here would silently lose
  real strategy conversations, and the user cannot debug a skip they were never told about.
- No rules configured is a normal state, not a failure. Report it and continue.

**If `--dry-run` was passed: stop here.** Print the keep/skip lists, state that no transcript
was fetched and nothing was written, and exit. This answers "what would this read?" without
reading it.

For each recording in `to_fetch.json`, call `get_meeting_summary` and `get_meeting_transcript` to get the full content. Stash in `/tmp/harvest-meeting-ctx/meetings.json` as a list of:

```json
{"recording_id": "...", "title": "...", "url": "...", "summary": "...", "transcript_url": "...", "attendees": [...]}
```

Heartbeat: `Step 2: loaded N meeting(s) for YYYY-MM-DD: <comma-separated titles>`

If N == 0, heartbeat `Step 2: no meetings for YYYY-MM-DD, nothing to harvest` and exit step (the rest of the pipeline can't run with no input).

If N == 0 *because everything was excluded*, say that instead — `Step 2: all M recording(s) for
YYYY-MM-DD were excluded by harvest-exclude.txt, nothing to harvest` — so an over-broad denylist
pattern is distinguishable from a genuinely empty day.

### Mode: `--fathom-url <url>`

Call the Fathom connector's `get_recording_by_url` with the URL (live per-machine tool name, as above). **Then run the same exclusion check from the `--date` mode against that single recording's title and invitees**, before fetching its content. A direct URL is a deliberate act, so a match here is a confirmation prompt rather than a hard skip:

> ⚠ "<title>" matches your harvest-exclude rule (`title matched "1:1"`). Harvest it anyway? (y/N)

Default is **no**. Only on explicit `y` do you call `get_meeting_summary` /
`get_meeting_transcript`. Stash same as above (single-item list).

Heartbeat: `Step 2: loaded 1 meeting from URL: <title>` — or
`Step 2: URL matches an exclude rule, declined, nothing fetched`.

### Mode: `--week-audit`

Defer; this mode's data load is handled in Task 11.

## Step 2b: Load the contractor list (when Signal has it)

Contractors read the knowledge base, so their terms are treated like pay (sorting guidelines,
REJECT). Signal keeps the current list, synced from Rippling. Call the Signal connector's
`signal_contractors` tool once (live per-machine name, e.g.
`mcp__plugin_nsls-builder-toolkit_signal__signal_contractors`) and keep the names for Steps 3
and 6.

- **Never show, log or write the list.** The names go into the Step 3 and Step 6 prompts and
  nowhere else: not the screen, not `/tmp/harvest-meeting-ctx/`, not the KB.
- **No tool, an error, or a 403** (only executives can read it): carry on without it. The
  sorting test catches contractor terms without the list; the list only removes the guesswork.

Heartbeat: `Step 2b: contractor list loaded (<N> names)` — or `Step 2b: skipped (contractor list
not available here)`.

## Step 3: Extract candidates

For each meeting loaded in Step 2, ask Claude to extract candidate KB entries.

**Prompt construction:** Read `references/candidate-extraction.md` for the full prompt template and examples. Substitute:
- The `[paste the REJECT section …]` placeholder with the REJECT section of `references/sorting-guidelines.md`
- The `INPUT` block with the meeting's title, date, attendees, summary, and transcript
- The `Contractors` line with the Step 2b names, or `none loaded`

**Invocation:** Call Claude with the constructed prompt. Parse the JSON response. Expect 0–10 candidates per meeting; flag if > 15 (probably mis-parsing). Attach the meeting's id, title, URL, date and attendee list from Step 2 to **every** candidate it
produced (Step 6 needs them to apply the stricter 1:1 rules per candidate). Collect each meeting's `withheld` list into `/tmp/harvest-meeting-ctx/withheld.json` (this session's scratch only; never logged or written to the KB); Step 7's 🚫 list is withheld + Step 6 REJECTs. Stash all candidates in `/tmp/harvest-meeting-ctx/candidates.json`:

```json
[{
  "meeting_id": "<recording_id>",
  "meeting_title": "...",
  "meeting_url": "...",
  "meeting_date": "YYYY-MM-DD",
  "meeting_attendees": ["<name>", ...],
  "kind": "...", "text": "...", "fathom_timestamp_sec": ..., "speaker": "...", "confidence": ...
}, ...]
```

**Heartbeat per meeting:**
```
Step 3: meeting "<title>" → N candidates (D decisions, P projects, S state-changes, H how-we-work), W withheld
```

**Edge cases:**
- 0 candidates from a meeting: heartbeat "Step 3: meeting '<title>' → 0 candidates (likely not strategic)". Continue.
- JSON parse fail: heartbeat error, dump the raw response to `/tmp/harvest-meeting-ctx/extract-error-<meeting_id>.txt`, skip that meeting, continue with the rest.
- All meetings yield 0 candidates: heartbeat "Step 3: no candidates from any meeting today. Nothing to harvest." Exit cleanly.

## Step 4: Map candidates to topic files

For each candidate in `/tmp/harvest-meeting-ctx/candidates.json`, ask Claude to map it to topic file(s).

**Prompt construction:** Read `references/topic-mapping.md` for the full prompt and examples. Substitute the topic index summary using a compact form of `/tmp/harvest-meeting-ctx/topics.json` (slug, title from frontmatter, parent, first 200 chars of current_state).

**Invocation:** Call Claude once per candidate. Parse JSON. Annotate the candidate with the mapping result. Stash updated candidates back to `/tmp/harvest-meeting-ctx/candidates.json`.

**Heartbeat:**
```
Step 4: mapped N candidates → M topic files (K NEW topics, J low-confidence flagged for review)
```

**Edge cases:**
- Mapping returns invalid topic slug (typo, hallucination): re-prompt with explicit warning. If still invalid, mark candidate `mapping: ERROR` and surface in approval.
- All candidates map to the same topic: surface "Step 4: ⚠ all N candidates mapped to <topic>. Sanity-check this is real." Continue.

## Step 5: Dedup against existing topic content

For each candidate + its primary_topic, ask Claude:

```
Candidate: <candidate text>
Topic file: <topic slug>
Existing Key Decisions:
  - <list from topics.json>
Existing Current State: <text from topics.json>

Is this candidate already covered? Return JSON:
{"verdict": "NEW" | "REFINEMENT" | "DUPLICATE",
 "replace_entry": "<text>",  // only for REFINEMENT
 "reason": "<one-sentence>"}

- NEW: not covered. Add fresh.
- REFINEMENT: a similar entry exists but this candidate updates it (e.g.,
  new date, refined wording, expanded scope). The existing entry should be
  replaced by the new one.
- DUPLICATE: substantively the same as an existing entry. Drop.
```

Annotate each candidate with the dedup verdict. Drop DUPLICATEs. Mark REFINEMENTs with the existing entry to replace.

**Heartbeat:**
```
Step 5: dedup → N NEW, M REFINEMENT (replacing existing), K DUPLICATE (dropped)
```

## Step 6: Sort candidates — Add / Not adding / Unsure

For each surviving candidate (NEW or REFINEMENT), sort it using
`references/sorting-guidelines.md`. For harvest these guidelines replace the KB repo's
sensitive-content rubric (still loaded in Step 1b for other uses); where they differ, follow
the guidelines. Sort all of a
run's candidates in one call so the UNSURE cap of 4 is applied across the run, not per item.

```
<paste references/sorting-guidelines.md>

Today: <YYYY-MM-DD>. Each candidate carries its own meeting title, date and attendee count —
judge meeting type per candidate, not per run.
Contractors (from Signal): <Step 2b names, or "none loaded">.
Candidates: <JSON list of {id, meeting_title, meeting_date, meeting_attendees, kind, target_file, text}>

Return a JSON list, one object per candidate:
{"id": ..., "bucket": "ADD" | "TRIM" | "REJECT" | "SKIP" | "UNSURE",
 "text": "<final text — the trimmed version for TRIM/UNSURE>",
 "reason": "<≤12 plain words — why this bucket>",
 "target_file": "<the target; if the text was trimmed of a personal detail, remove it from a NEW page's slug and title too>",
 "cut": "<≤3 words, TRIM only>",
 "category": "<REJECT only — one of the withheld labels in candidate-extraction.md, or `unsure overflow`>",
 "question": "<UNSURE only — one question the builder can answer in a second>",
 "rank": <UNSURE only — 1 = most useful>}
```

Replace each candidate's `text` with the returned `text`, and its Step 4 topic slug (and a NEW
page's title) with the returned `target_file` — Steps 6b–8 read these, so a trim must land in both,
or a name cut from the text would still reach the KB as a file name. Enforce the cap after parsing: keep the 4 lowest-ranked UNSURE items and change the rest to
REJECT (category `unsure overflow`). Drop REJECT and SKIP from the proposal list; keep their
counts by category for Step 7.

**Heartbeat:**
```
Step 6: sorted → A add, T trimmed, U unsure, R rejected, S skipped
```

## Step 6a: Second pass — edit the ✅ list

Read every ADD and TRIM item together once more, using the "Second pass" section of
`references/sorting-guidelines.md`: merge items about the same thing, demote anything that fails
the three-weeks test to SKIP, turn a NEW into a REFINEMENT when Step 5 found a related entry, and
drop any follow-up owner the transcript doesn't support. Run it as one call over the whole list,
not per item.

**Heartbeat:** `Step 6a: second pass → M merged, D demoted to skip, R now updates an existing entry`

## Step 6b: Merge current_state replacements (never clobber)

A `state_change` candidate maps to `section: current_state`, which is a **whole-block replace**.
Topic files hold multi-fact narratives in Current State, so replacing the block with the
candidate's one-line summary would destroy existing context. Before approval, generate a full
merged replacement for each such candidate.

For each surviving candidate with `section == current_state`, ask Claude:

```
You are updating the Current State of an NSLS Knowledge Base topic. Produce a complete,
rewritten Current State that PRESERVES all still-true existing context and folds in the new
change. Do not drop facts that are still accurate. Do not invent detail. Apply the
REJECT list in references/sorting-guidelines.md (nothing personal, no profit).

Topic: <slug>.md
Existing Current State:
<full current_state from /tmp/harvest-meeting-ctx/topics.json>

New change (from meeting <date>): <candidate.text>
(Use the candidate's final `text` from Step 6, which is the trimmed version for TRIM.)

Return JSON: {"new_current_state": "<full rewritten block>",
              "dropped_context": "<anything you removed and why, or 'none'>"}
```

Store `new_current_state` on the candidate. If the model reports it dropped non-trivial context,
move it to UNSURE with the question "This rewrite drops <X> from Current State. OK?". If it is
already UNSURE, keep its Step 6 question and append this one, so the builder sees both conditions
in one item and `yes + uN` answers both. Then **re-apply the cap of 4 across all UNSURE items**: Step 6 items keep their rank, 6b items rank
after them, and overflow becomes REJECT (`unsure overflow`, counted, never shown).

**Heartbeat:** `Step 6b: merged N current_state replacement(s) (M flagged for dropped context)`

If Current State is empty, skip the merge — write the candidate text directly.

## Step 7: Present the three lists

One screen, short enough to read in under a minute. Every ✅ item starts ticked: `yes` keeps them
all, and the builder only acts on the ones to untick. The boxes are the cue that each line can be
changed, so draw them as the coloured emoji ✅ and ⬜, never the small text glyphs ☑ and ☐, and put
the one reply that changes them right in the section heading. Show every item in the same plain format,
never struck through. **Show what was left out**, as one line each with its category and gist, so
the builder can see the filter working. The builder was in the meeting, so this is their own
screen only: the gists are never logged (7b keeps counts), never written to the KB, never sent
anywhere.

**Render format:**

```
Harvest from YYYY-MM-DD — {M} meeting(s)

📥 Adding to the {company|local} KB ({A+T}) — all ticked. To take one out, reply `untick <number>`:
  ✅ 1. <topic>.md → Key Decisions: <text> ([▶](<fathom_url>?timestamp=<sec>))
  ✅ 2. <topic>.md → Current State (updates existing entry): <one-line gist>   · `show 2` for the full diff
  ✅ 3. 🆕 <suggested_slug>.md: <text>
  ✅ 4. <topic>.md → Key Decisions: <text>   (✂ cut: deal figure)
  ✅ 5. <topic>.md → Key Decisions: <text>   · topic unsure, or <alt>.md? (`topic 5: <slug>`)

❓ Your call ({U}, max 4) — not added. To add one, reply `yes + u<number>`:
  ⬜ u1. <text>
      → <question>

🚫 Left out — personal or unannounced ({R}):
  · people decision: <gist> ([▶](<fathom_url>?timestamp=<sec>))
  · private life: <gist>
· Skipped {S} minor item(s): <what kind, e.g. "plumbing, interim steps"> · `show skipped`

Reply: yes · untick 3 5 · yes + u1 · why 2 · edit 1: <text> · topic 5: <slug> · show 2 · cancel
```

Always show all four sections, in this order, even when one is empty: an empty section keeps
its heading and says `(none this time)`. If ✅ and ❓ are both empty, print all four, then
`Nothing to add from today's meetings.` and exit cleanly without asking.

**Parser:**
- `yes` → approve every ✅ item; reject every ❓ item
- `yes + u1,u3` (or `add u1`) → also approve those ❓ items
- `untick <numbers>` (or `drop <numbers>`) → remove those ✅ items, then approve the rest
- `edit <N>: <text>` → replace item N's text, re-render, wait for `yes`
- `topic <N>: <slug>` → file item N under that topic instead (low-confidence or `mapping:
  ERROR` items from Step 4 show their alternatives inline; an ERROR item with no valid slug is
  left out unless the builder picks one)
- `why <N>` (or `why u1`) → print that item's reason, then wait
- `show skipped` → list the SKIP items with their reasons (they're harmless by definition; REJECT
  items are already shown as one-line gists)
- `show <N>` → print the full Current State diff (whole existing block as `-`, full
  `new_current_state` as `+`), then wait
- `cancel` → abort, no writes
- Compound replies are fine: `untick 2 edit 1: foo yes + u1`

**Heartbeat:**
```
Step 7: presenting A adding, U unsure ({R} rejected, {S} skipped)...
[after user response]
Step 7: user approved K ({J} dropped, {V} unsure added)
```

If the user types `cancel`, heartbeat `Step 7: harvest cancelled, no changes.` and exit cleanly.

### 7b. Record the counts (no content)

After the user responds (including `cancel` and the nothing-to-add exit), append one line to
`$OBSIDIAN_VAULT_PATH/.harvest-log.jsonl`. Counts only, never candidate text:

```bash
python3 - <<'EOF'
import json, os, datetime, pathlib
p = pathlib.Path(os.environ['OBSIDIAN_VAULT_PATH']) / '.harvest-log.jsonl'
# Fill every <…> from this run before executing. On `cancel`: cancelled = True and
# approved / dropped / unsure_added = 0. On the nothing-to-add exit: cancelled = False, all three 0.
row = {"ts": datetime.datetime.now().isoformat(timespec='seconds'), "mode": "<date|url>",
       "meetings": <M>, "adding": <A>, "trimmed": <T>, "unsure": <U>, "rejected": <R>,
       "skipped": <S>, "approved": <K>, "dropped": <J>, "unsure_added": <V>,
       "cancelled": <True|False>}
with p.open('a') as f: f.write(json.dumps(row) + '\n')
EOF
```

This is how we measure whether the list got shorter. It stays on the builder's machine.

## Step 8: Apply edits, commit, push

For each approved candidate, perform the edit, then commit and push as one batch.

```bash
PYTHONPATH=/tmp/pptx_deps python3.12 << 'PYEOF'
import os, pathlib, json, re, datetime, subprocess

ctx_dir = pathlib.Path('/tmp/harvest-meeting-ctx')
_t = json.loads((ctx_dir / 'target.json').read_text())
kb_dir = pathlib.Path(_t['kb_dir'])
kb_push = bool(_t.get('kb_push'))
approved = json.loads((ctx_dir / 'approved.json').read_text())
today = datetime.date.today().isoformat()

# Company KB: ensure clean tree before write (rebase on remote). Local KB: no remote, skip.
if kb_push:
    subprocess.run(['git', '-C', str(kb_dir), 'pull', '--ff-only', '--quiet'], check=True)

edited_files = set()

for cand in approved:
    target = cand.get('topic_slug')
    section = cand.get('section')
    is_new_topic = cand.get('is_new_topic', False)

    # Entries are stamped with the MEETING date (the date the decision was made),
    # not the harvest date — so backfilling an old meeting keeps the historical
    # record honest. Existing KB entries follow this convention. Fall back to
    # today only if the candidate is missing a meeting_date.
    entry_date = cand.get('meeting_date') or today

    target_path = kb_dir / f"{target}.md"

    if is_new_topic:
        # New topic. Multiple approved candidates can target the SAME new topic — scaffold
        # once, then APPEND subsequent decisions. Never write_text twice (that would drop
        # all but the last decision). If the file somehow already exists, append rather than
        # clobber.
        kd_line = f"- {entry_date}: {cand['text']} ([▶]({cand['meeting_url']}?timestamp={cand['fathom_timestamp_sec']}))"
        if target_path.exists():
            text = target_path.read_text()
            text = text.replace('## Key Decisions\n', f"## Key Decisions\n\n{kd_line}\n", 1)
            text = re.sub(r'\n{3,}', '\n\n', text)
            target_path.write_text(text)
        else:
            suggested = cand.get('suggested_new', {})
            scaffold = f"""---
type: {suggested.get('type', 'l3')}
parent: "[[{suggested.get('parent', '')}]]"
status: stub
last-updated: {today}
---

# {target.replace('-', ' ').title()}

## Current State


## Key Decisions

{kd_line}

## Open Questions

"""
            target_path.write_text(scaffold)
        edited_files.add(target_path)
        continue

    # Existing topic: edit in place
    text = target_path.read_text()

    if section == 'key_decisions' or section == 'open_questions':
        # Append a new line under the section header
        section_header = '## Key Decisions' if section == 'key_decisions' else '## Open Questions'
        prefix = f'- {entry_date}: ' if section == 'key_decisions' else '- '
        new_line = f"{prefix}{cand['text']}"
        if section == 'key_decisions':
            new_line += f" ([▶]({cand['meeting_url']}?timestamp={cand['fathom_timestamp_sec']}))"

        # Handle REFINEMENT: replace the matched existing entry
        if cand.get('dedup_verdict') == 'REFINEMENT' and cand.get('replace_entry'):
            text = text.replace(cand['replace_entry'], new_line, 1)
        else:
            # Insert under the section header
            new_text = text.replace(
                section_header + '\n',
                f"{section_header}\n\n{new_line}\n",
                1
            )
            # Avoid double blank line if existing content followed immediately
            text = re.sub(r'\n{3,}', '\n\n', new_text)

    elif section == 'current_state':
        # REPLACE the Current State block — use the FULL merged block from Step 6b,
        # never the one-line candidate summary (that would clobber existing context).
        new_text = cand.get('new_current_state')
        if not new_text:
            existing = (cand.get('existing_current_state') or '').strip()
            if existing:
                # Fail safe, not fail clobber: a non-empty Current State with no merged
                # replacement means Step 6b did not run. Skip rather than destroy content.
                print(f"Step 8: SKIP {target}.md current_state — no merged block from Step 6b; "
                      f"refusing to clobber existing content. Re-run with Step 6b.")
                continue
            # Empty Current State: safe to write the candidate directly.
            new_text = cand['text']
        text = re.sub(
            r'(## Current State\n)(.*?)(?=\n## )',
            rf'\1\n{new_text}\n',
            text,
            count=1,
            flags=re.DOTALL,
        )

    # Update last-updated frontmatter
    text = re.sub(r'^(last-updated:\s*)\S+', rf'\g<1>{today}', text, count=1, flags=re.MULTILINE)

    target_path.write_text(text)
    edited_files.add(target_path)

# Commit
if edited_files:
    rel_files = [str(p.relative_to(kb_dir)) for p in edited_files]
    subprocess.run(['git', '-C', str(kb_dir), 'add'] + rel_files, check=True)

    meeting_titles = list({c['meeting_title'] for c in approved})
    title_str = '; '.join(meeting_titles[:3])
    if len(meeting_titles) > 3:
        title_str += f' (+{len(meeting_titles) - 3} more)'

    msg = f"harvest: {today} {title_str} ({len(approved)} edits)"
    subprocess.run(['git', '-C', str(kb_dir), 'commit', '-m', msg], check=True)
    head = subprocess.check_output(['git', '-C', str(kb_dir), 'rev-parse', '--short', 'HEAD'], text=True).strip()

    if not kb_push:
        # Local KB: commit only, never push (no remote exists by design).
        print(f"Step 8: committed {head} locally — {len(edited_files)} file change(s), "
              f"{len(approved)} edit(s) in {kb_dir.name} (not pushed — local KB)")
    else:
        # Company KB: push with rebase-retry.
        try:
            subprocess.run(['git', '-C', str(kb_dir), 'push', 'origin', 'main'], check=True)
            print(f"Step 8: committed {head} — {len(approved)} edit(s) to {len(edited_files)} file(s) "
                  f"in {kb_dir.name}, pushed to origin/main")
        except subprocess.CalledProcessError:
            rebase = subprocess.run(['git', '-C', str(kb_dir), 'pull', '--rebase'], capture_output=True, text=True)
            if 'CONFLICT' in (rebase.stdout + rebase.stderr):
                print("Step 8: FATAL — rebase conflict on topic file. Aborting. Resolve manually.")
                subprocess.run(['git', '-C', str(kb_dir), 'rebase', '--abort'])
                raise SystemExit(1)
            # After rebase, HEAD sha may have changed; recompute for an accurate heartbeat.
            head = subprocess.check_output(['git', '-C', str(kb_dir), 'rev-parse', '--short', 'HEAD'], text=True).strip()
            subprocess.run(['git', '-C', str(kb_dir), 'push', 'origin', 'main'], check=True)
            print(f"Step 8: committed {head} — {len(approved)} edit(s) to {len(edited_files)} file(s) "
                  f"in {kb_dir.name}, pushed to origin/main after rebase")
else:
    print("Step 8: no approved candidates, nothing to commit.")
PYEOF
```

**Heartbeat at end:**
- *Company KB:* `Step 8: committed <sha> — <N> edit(s) to <M> file(s) in 60-nsls-knowledge, pushed to origin/main`.
- *Local KB:* `Step 8: committed <sha> locally — <N> edits to <M> file(s) in 60-nsls-knowledge-local (not pushed — local KB)`.

This is the last step in `--date` and `--fathom-url` modes.

## Step 9: Week-audit mode (--week-audit)

Invoked by `close-week` Step 2b. Reads git log for the week + topic file frontmatter to produce an audit report. Everyone additionally gets promotion + stale-flag write actions against their own KB — company-KB edits push, local-KB edits commit only.

### 9a. Load week context

```bash
PYTHONPATH=/tmp/pptx_deps python3.12 << 'PYEOF'
import os, pathlib, subprocess, datetime, json, re

_t = json.loads(pathlib.Path('/tmp/harvest-meeting-ctx/target.json').read_text())
kb_dir = pathlib.Path(_t['kb_dir'])
week = os.environ['HARVEST_WEEK']  # YYYY-Www format
year, w = week.split('-W')
year = int(year); w = int(w)

# Compute week boundaries (Mon-Sun)
jan4 = datetime.date(year, 1, 4)
week_start = jan4 + datetime.timedelta(weeks=w - 1, days=-jan4.isoweekday() + 1)
week_end = week_start + datetime.timedelta(days=7)

# Pull git log for the week
log = subprocess.check_output([
    'git', '-C', str(kb_dir), 'log',
    f'--since={week_start.isoformat()}',
    f'--until={week_end.isoformat()}',
    '--pretty=format:%H|%ad|%s', '--date=short'
], text=True)

harvest_commits = [
    line.split('|') for line in log.split('\n')
    if line and line.split('|')[2].startswith('harvest:')
]

# Scan topic files for stale + old open questions
today = datetime.date.today()
stale_threshold = today - datetime.timedelta(days=60)
old_q_threshold = today - datetime.timedelta(days=30)

stale_topics = []
old_open_qs = []

for md_file in kb_dir.glob('*.md'):
    if md_file.name.startswith('_'): continue
    text = md_file.read_text()
    fm_match = re.search(r'last-updated:\s*(\S+)', text)
    if fm_match:
        try:
            last = datetime.date.fromisoformat(fm_match.group(1))
            if last < stale_threshold:
                stale_topics.append({'topic': md_file.stem, 'last_updated': last.isoformat()})
        except ValueError:
            pass

    # Open Questions section
    oq_match = re.search(r'## Open Questions\n(.*?)(?=\n## |\Z)', text, re.DOTALL)
    if oq_match:
        for line in oq_match.group(1).split('\n'):
            if line.strip().startswith('-'):
                # Heuristic: extract date from question line if present
                date_match = re.search(r'(\d{4}-\d{2}-\d{2})', line)
                if date_match:
                    q_date = datetime.date.fromisoformat(date_match.group(1))
                    if q_date < old_q_threshold:
                        old_open_qs.append({'topic': md_file.stem, 'question': line.strip(), 'opened': q_date.isoformat()})

print(json.dumps({
    'week': week,
    'window': [week_start.isoformat(), week_end.isoformat()],
    'harvest_commits': harvest_commits,
    'stale_topics': stale_topics,
    'old_open_questions': old_open_qs,
}, indent=2))
PYEOF
```

### 9b. Cross-reference unharvested meetings

Pull Fathom meetings in the week window via MCP, compare against meeting titles in `harvest_commits[*].subject`. List meetings not found in any commit subject.

**Apply `harvest-exclude.txt` here too, with the same loader as Step 2.** This mode pulls the
week's meetings and prints their titles in the audit report, so without the filter it would (a)
read meetings the user asked never to be read, and (b) list an excluded meeting as "unharvested"
every week — nagging them to harvest the exact thing they excluded, and echoing its title into a
report. Both defeat the setting.

Rules for the week window:
- Build the week's boundaries from **local** midnight, same as Step 2 — construct each boundary
  from its own naive wall-clock time.
- **Fetch wide, then filter, same as Step 2.** `created_after` / `created_before` filter Fathom's
  `created_at`, not the meeting's own time, and there is no meeting-time parameter to pass
  instead. Pad the creation window by 2 days on each side, then keep only the meetings whose
  **meeting date** — the bare `YYYY-MM-DD` on each listing line, and the only meeting-time field
  `list_meetings` returns — falls inside the true local week, inclusive. Without the post-filter
  this mode reports a Friday-evening meeting created after midnight as "never harvested" every
  week, and lists an older re-uploaded call as one of the week's meetings; filtered on a field
  the tool does not return (`scheduled_start_time` is the REST API's, not this one's) it does
  both anyway, over an 11-day window.
- A listing line with no readable date is **kept** and reported by title — never silently kept
  or dropped. There is no second temporal field on this surface to fall back on.
- Filter the listing through the denylist **before** requesting summaries.
- Excluded meetings are **not** counted as unharvested and **not** listed by title. Report them
  only as an aggregate count, so the exclusion is visible without leaking what was excluded:
  `{E} excluded by your harvest-exclude rules (not listed)`.
- Omit that line entirely when `E == 0`.

### 9c. Audit report — always displayed

```
Week YYYY-Www KB audit:

Activity:
  - {N} harvest commits, {M} edits across {K} topic files
  - {J} SLT-recorded meetings; {I} harvested ({J-I} unharvested — listed below)
  - {E} excluded by your harvest-exclude rules (not listed)   ← omit this line when E == 0

Unharvested meetings:
  - YYYY-MM-DD "<title>": no harvest commits reference this meeting
  (or "All meetings harvested ✓")

Stale topics (last-updated > 60 days):
  - <slug>.md (last touched YYYY-MM-DD)
  ...
  (or "No stale topics ✓")

Open Questions older than 30 days:
  - <slug>.md: "<question text>" (opened YYYY-MM-DD)
  ...
  (or "No old open questions ✓")
```

### 9d. Promotion offers

Available whenever a KB target is set (always, post-routing). Commits respect `kb_push`:
the company KB pushes; a local KB commits only. (Step 8's logic is reused, so this is automatic.)

For each old open question, ask Claude:

```
Question: "<question text>" (from <slug>.md, opened <date>)

Week's harvest commits (with their meeting context):
<list of harvest commit subjects + brief notes>

Fathom meetings this week (titles + summaries):
<list>

Was this question answered? If yes, return JSON:
{"resolved": true, "resolution_text": "<new Key Decision summary>",
 "source_url": "<fathom url if applicable>", "source_date": "YYYY-MM-DD"}
Else: {"resolved": false}
```

For each resolved question, render in the same approval list pattern as harvest mode:

```
Promotion candidates:

[1] chapter-health.md — Open Question resolved
    - Remove from Open Questions: "How do we measure tier-4 chapters?"
    + Add to Key Decisions: "YYYY-MM-DD: <resolution_text> ([▶](<source_url>))"

Approve? all / drop 1 / edit 1: <text> / cancel
```

On approval, edit the topic file (remove from Open Questions section, append to Key Decisions), commit, push (Step 8 reused).

### 9e. Stale-flag offers

For each stale topic, prompt user:

```
Topic <slug>.md last updated YYYY-MM-DD ({N} days ago).

  [a] Mark `status: stale` in frontmatter
  [b] Leave alone (it's just not active and that's fine)
  [s] Skip all remaining stale prompts

>
```

Per-topic Y/N. Commit the frontmatter changes as a single batch at end.

### 9f. Target note

After 9c, print which KB the audit ran against so the report is unambiguous:

```
Step 9: audit ran against your <company|local> KB (<kb_dir>).
```

There is no audit-only dead-end anymore. Whether company or local, 9d/9e write actions are
available; a local KB commits without pushing.
