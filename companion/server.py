"""Flask app factory for the NSLS toolkit companion."""

import hashlib
import importlib.util
import logging
import math
import os
import queue
import re
import time
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urlparse

from flask import Flask, Response, redirect, render_template, request, stream_with_context

from companion.parsers import (
    append_day_to_log,
    parse_coaching,
    parse_daily_note_sections,
    parse_frontmatter,
    parse_habits,
    parse_log,
    set_frontmatter,
)
from companion.safe_write import safe_modify
from companion.streak import DayResult, compute_concern, status_for, streak_days
from companion.testmode import is_test_vault
from companion.ui_state import CALLOUT_ID_RE, dismiss_callouts, dismissed_callouts
from companion.week_parsers import (
    parse_quick_notes,
    parse_stack_rank_table,
    parse_week_top_3,
    parse_weekly_frontmatter,
    parse_weekly_note_sections,
    reorder_stack_rank,
    set_project_status,
    set_section_content,
    set_week_top_3_item,
    set_week_top_3_status,
    set_weekly_frontmatter,
    toggle_week_top_3,
)
from companion.validation import (
    HABIT_ID_RE,
    validate_habit_fields,
    validate_save,
    validate_toggle,
)
from companion.watcher import VaultWatcher


def _serialize_habits(habits: dict) -> str:
    """Write the habits dict back to canonical markdown format.

    Active section first, then Archived. Each habit is a 5- or 6-line
    block (id, name, emoji, target, frequency, optional archived_at).
    """
    out = ["# Daily Habits", ""]
    out.append("## Active")
    out.append("")
    if not habits["active"]:
        out.append("(none)")
        out.append("")
    else:
        for h in habits["active"]:
            out.append(f"- id: {h['id']}")
            for field in ("name", "emoji", "target", "frequency"):
                if field in h:
                    out.append(f"  {field}: {h[field]}")
            out.append("")
    out.append("## Archived")
    out.append("")
    if not habits["archived"]:
        out.append("(none yet)")
        out.append("")
    else:
        for h in habits["archived"]:
            out.append(f"- id: {h['id']}")
            for field in ("name", "emoji", "target", "frequency", "archived_at"):
                if field in h:
                    out.append(f"  {field}: {h[field]}")
            out.append("")
    return "\n".join(out)


# Per-task progress is stored as a trailing HTML comment (`<!--p:50-->`) so it
# is invisible in rendered Obsidian but round-trips cleanly. 100% is also
# represented by `[x]`; partials (25/50/75) keep `[ ]` plus the marker.
_PROGRESS_RE = re.compile(r"\s*<!--\s*p:(\d{1,3})\s*-->\s*$")
_VALID_PROGRESS = (0, 25, 50, 75, 100)


# Claude's own progress estimate (`<!--c:50-->`), written by the midnight sweep
# when a day wasn't closed. It is never the builder's progress: it only colours
# the row light blue until the builder clicks a level, and any write of the
# builder's own progress drops it. Stripped wherever progress is, so it can
# never leak into a task's visible text.
_CLAUDE_EST_RE = re.compile(r"\s*<!--\s*c:(\d{1,3})\s*-->")


def _claude_estimate(text: str) -> int | None:
    """Claude's estimate on an item line (the last valid ``<!--c:NN-->``), or None.

    0 counts as no estimate: the sweep only writes 25/50/75/100 ("no evidence,
    no estimate"), and an empty light-blue disc would look like no estimate anyway.
    """
    found = [int(v) for v in _CLAUDE_EST_RE.findall(text)]
    found = [v for v in found if v in _VALID_PROGRESS and v > 0]
    return found[-1] if found else None


def _strip_progress(text: str) -> tuple[str, int]:
    """Split a trailing ``<!--p:NN-->`` marker off item text.

    Returns (clean_text, progress). progress is 0 if no marker. Claude's
    ``<!--c:NN-->`` estimates are removed too (wherever they sit), so every
    caller that rewrites an item's progress also retires Claude's guess.
    """
    cleaned = _CLAUDE_EST_RE.sub("", text)
    if cleaned != text:
        text = cleaned.rstrip()
    m = _PROGRESS_RE.search(text)
    if m:
        return text[: m.start()].rstrip(), int(m.group(1))
    return text, 0


# Per-task estimated hours (timeboxing) — trailing HTML comment `<!--e:1.5-->`,
# invisible in rendered Obsidian, same round-trip trick as progress. Decimal
# hours; stored as entered (trailing zeros trimmed). Not $-anchored so it can be
# stripped regardless of whether the progress marker sits before or after it.
_EST_RE = re.compile(r"\s*<!--\s*e:([0-9]*\.?[0-9]+)\s*-->")


def _strip_est(text: str) -> tuple[str, float | None]:
    """Remove every ``<!--e:X-->`` marker (anywhere) from item text.

    Returns (clean_text, hours) with hours=None if no marker. Hand-edited
    notes can carry duplicate markers; all are removed (so none leak into the
    visible text) and the last one wins as the value.
    """
    hours: float | None = None
    m = _EST_RE.search(text)
    while m:
        hours = float(m.group(1))
        text = text[: m.start()] + text[m.end():]
        m = _EST_RE.search(text)
    return (text.strip(), hours) if hours is not None else (text, None)


def _fmt_hours(hours: float) -> str:
    """Compact hours string: 1.5 -> '1.5', 2.0 -> '2', 0.25 -> '0.25'."""
    return f"{hours:g}"


_SERVES_SPLIT_RE = re.compile(r"\s+[—–-]\s+serves\s*(?:→|->)\s*")


def _serves_key(text: str, strip_citation: bool = False) -> str:
    """How a task is matched to its `### Priorities served` line: the title
    before any ` — ` context, any case. With ``strip_citation`` a trailing
    parenthetical is dropped too."""
    t = re.split(r"\s+[—–-]\s+", text.strip(), maxsplit=1)[0]
    if strip_citation:
        t = re.sub(r"\s*\([^)]*\)\s*$", "", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def _extract_serves(morning_section: str) -> dict[str, str]:
    """Read `### Priorities served` (written by /open-day from lop_tags.py).

    Each line is `- <task> — serves → <goal> (<detail>)`, with one more
    ` — serves → …` per extra goal. Returns {task key: "goal (detail) · …"}.
    The companion only displays these; it never works a tag out itself.

    A task is found by its full title first. The looser key (title without a
    trailing parenthetical, for a task shown with its citation) is kept only
    when exactly one line has it: "Review budget (Q1)" and "Review budget
    (Q2)" must never show each other's goal.
    """
    exact: dict[str, str] = {}
    loose: dict[str, list[str]] = {}
    inside = False
    for line in morning_section.splitlines():
        stripped = line.strip()
        if stripped.startswith("###"):
            inside = stripped.rstrip() == "### Priorities served"
            continue
        if not inside or not stripped.startswith(("- ", "* ")):
            continue
        parts = _SERVES_SPLIT_RE.split(stripped[2:].strip())
        labels = [p.strip() for p in parts[1:] if p.strip()]
        key = _serves_key(parts[0])
        if key and labels:
            exact[key] = " · ".join(labels)
            loose.setdefault(_serves_key(parts[0], strip_citation=True), []).append(key)
    out = dict(exact)
    for loose_key, keys in loose.items():
        if len(keys) == 1:
            out["~" + loose_key] = exact[keys[0]]
    return out


def _split_goals(label: str) -> list[dict]:
    """"Goal A (my goal, due 31 Mar) · Team (At Risk)" -> one {"name", "detail"}
    per goal. Splits only after a closing bracket, so a goal whose own name has
    a " · " in it stays whole."""
    goals = []
    for part in re.split(r"(?<=\)) · ", label):
        m = re.match(r"(.+?)\s*\(([^()]*)\)$", part)
        goals.append({"name": m[1], "detail": m[2]} if m else {"name": part, "detail": ""})
    return goals


def _with_serves(items: list[dict], serves: dict[str, str]) -> list[dict]:
    """Add a `serves` label, and the same thing split into `goals` for the goal
    icon, to each item that has one. Items without a tag are left exactly as
    they were."""
    if serves:
        for item in items:
            text = item.get("text") or ""
            label = (serves.get(_serves_key(text))
                     or serves.get("~" + _serves_key(text, strip_citation=True)))
            if label:
                item["serves"] = label
                item["goals"] = _split_goals(label)
    return items


def _extract_numbered_checkbox_list(section: str, heading: str) -> list[dict]:
    """Extract `1. [x] Foo` / `1. [ ] Foo` / `1. Foo` items under a `### heading`.

    Returns dicts shaped like ``{"text": str, "checked": bool, "progress": int,
    "est": float | None, "raw_index": int}``.
    `progress` is 0/25/50/75/100 (100 implied by `[x]`). Tolerates `[X]`.
    Items without a checkbox are treated as unchecked.

    ``raw_index`` is the item's position counting EVERY list row under the
    heading (blank slots and dash rows included) — the same counting the
    Nth-item mutators use. Empty rows are filtered from the returned list, so
    positions in this list must never be used as write indexes: a blank
    ``1. [ ]`` slot would shift every write onto the wrong row.
    """
    items: list[dict] = []
    in_section = False
    raw = -1
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith(heading):
            in_section = True
            continue
        if in_section and stripped.startswith("###"):
            break
        if not in_section:
            continue
        m = _LIST_ITEM_RE.match(line)
        if not m:
            continue
        raw += 1
        if not stripped[0].isdigit():
            continue  # dash rows aren't shown, but still occupy a raw slot
        after_num = m.group(2)
        checked = False
        if after_num.startswith("[ ]"):
            text = after_num[3:].strip()
        elif after_num[:3].lower() == "[x]":
            checked = True
            text = after_num[3:].strip()
        else:
            text = after_num
        claude = _claude_estimate(text)
        text, est = _strip_est(text)
        text, prog = _strip_progress(text)
        if text:
            items.append({
                "text": text,
                "checked": checked,
                "progress": 100 if checked else prog,
                # Claude's estimate shows only while the builder hasn't marked
                # the task themselves.
                "claude": claude if not checked and prog == 0 else None,
                "est": est,
                "raw_index": raw,
            })
    return items


def _extract_numbered_checkbox_list_raw(section: str, heading: str) -> list[dict]:
    """Like _extract_numbered_checkbox_list but includes empty items.

    Used by plan-action to find cleared slots in the raw markdown.
    """
    items: list[dict] = []
    in_section = False
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith(heading):
            in_section = True
            continue
        if in_section and stripped.startswith("###"):
            break
        if in_section and stripped and stripped[0].isdigit():
            after_num = stripped.split(".", 1)[-1].strip()
            checked = False
            if after_num.startswith("[ ]"):
                text = after_num[3:].strip()
            elif after_num[:3].lower() == "[x]":
                checked = True
                text = after_num[3:].strip()
            else:
                text = after_num
            text, est = _strip_est(text)
            text, _ = _strip_progress(text)
            items.append({"text": text, "checked": checked, "est": est})
    return items


# A web address, with any brackets it opens also closed: …/Retro_(meeting)
_URL = r"https?://(?:[^\s<>()\[\]]|\([^\s<>()]*\))+"
_LINK_RE = re.compile(rf"\[([^\]]+)\]\(({_URL})\)|({_URL})")
_FROM_RE = re.compile(r"(?:^|\s)From:\s+")


def _linked(text: str) -> list[dict]:
    """Text cut into {"text", "url"} pieces. Only http(s) links become links."""
    out, at = [], 0
    for m in _LINK_RE.finditer(text):
        url = m[2] or m[3].rstrip(".,;:")
        end = m.end() if m[2] else m.start() + len(url)
        if m.start() > at:
            out.append({"text": text[at:m.start()], "url": ""})
        out.append({"text": m[1] or "open", "url": url})
        at = end
    if text[at:]:
        out.append({"text": text[at:], "url": ""})
    return out


def _extract_whys(morning_section: str) -> list[dict]:
    """What each suggestion is and where it came from, for the hover on its
    hours. Each: title, detail (as written), what, source.

    Open-day writes `<title> — <what it is>. From: <where, who, when>`. Older
    lines have no "From:", and some keep their citation in a closing
    parenthetical; both are shown as written."""
    out: list[dict] = []
    inside = False
    for line in morning_section.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            inside = bool(_AI_SUGGEST_HEADING_RE.match(stripped))
            continue
        m = _AI_ITEM_LEAD_RE.match(line) if inside else None
        if not m:
            continue
        raw = re.sub(r"<!--.*?-->", "", m.group(1)).replace("**", "").strip()
        title = _clean_ai_item(raw)
        parts = re.split(r"\s+[—–-]\s+", raw, maxsplit=1)
        detail = parts[1].strip() if len(parts) > 1 else ""
        if not detail:
            cited = re.search(r"\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*$", title)
            detail = cited[1].strip() if cited else ""
        if not title or not detail:
            continue
        cut = list(_FROM_RE.finditer(detail))
        what, source = ((detail[:cut[-1].start()], detail[cut[-1].end():]) if cut else (detail, ""))
        what = what.strip()
        out.append({"title": title, "detail": detail, "renamed": "",
                    "what": _linked(what if _LINK_RE.match(what) else what[:1].upper() + what[1:]), "source": _linked(source.strip())})
    return out


def _why_of_renamed(text: str, whys: list[dict]) -> dict | None:
    """The suggestion a task was renamed from, when one shares at least three
    quarters of its words. The note doesn't record renames, so a task the
    builder typed can land here too: the bar is high, a tie shows nothing, and
    the pop-up names the suggestion it used."""
    try:
        words_of = _settled_rules().words_of
        mine = words_of(text)
        scored = []
        for w in whys:
            other = words_of(w["title"])
            shared = len(mine & other)
            if shared >= 2 and shared / max(len(mine), len(other)) >= 0.75:
                scored.append((shared, w))
    except Exception:  # noqa: BLE001 - the page must still open without it
        return None
    top = max((s for s, _ in scored), default=0)
    best = [w for s, w in scored if s == top]
    return dict(best[0], renamed=best[0]["title"]) if len(best) == 1 else None


def _with_whys(items: list[dict], whys: list[dict]) -> list[dict]:
    """Add `why` to each item whose suggestion said what it is. The full title
    comes first: "Review budget (Q1)" and "(Q2)" must never show each other's."""
    by_title = {w["title"]: w for w in reversed(whys)}
    by_key: dict[str, list[dict]] = {}
    for w in whys:
        by_key.setdefault(_norm_suggestion(w["title"]), []).append(w)
    for item in items:
        text = item.get("text") or ""
        if not text or not whys:
            continue
        same = by_key.get(_norm_suggestion(text), [])
        why = by_title.get(text)
        # Without the full title, a bracket may be missing but never different.
        if why is None and len(same) == 1 and not (
                text.rstrip().endswith(")") and same[0]["title"].endswith(")")):
            why = same[0]
        if why is None and not same and not item.get("typed"):
            why = _why_of_renamed(text, whys)
        if why:
            item["why"] = why
    return items


def _extract_top_3(morning_section: str) -> list[dict]:
    return _with_whys(_with_serves(
        _extract_numbered_checkbox_list(morning_section, "### My Top 3"),
        _extract_serves(morning_section)), _extract_whys(morning_section))


def _extract_bonus(morning_section: str) -> list[dict]:
    return _with_whys(_with_serves(
        _extract_numbered_checkbox_list(morning_section, "### Bonus"),
        _extract_serves(morning_section)), _extract_whys(morning_section))


def _extract_unplanned(morning_section: str) -> list[dict]:
    return _extract_numbered_checkbox_list(morning_section, "### Unplanned")


_ENERGY_RE = re.compile(r"^-\s*Energy:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
# Matches an Energy bullet whether or not it has a value (so we can replace
# the empty `- Energy:` the daily-note template seeds, instead of duplicating).
_ENERGY_LINE_RE = re.compile(r"^\s*-\s*Energy:", re.IGNORECASE)

# The toolkit captures energy twice: morning in Morning Check-in (open-day),
# evening in End of Day (close-day). Keep them distinct — never conflate.
_ENERGY_SECTIONS = {"morning": "Morning Check-in", "evening": "End of Day"}


def _extract_energy_for(daily_md: str, section_name: str) -> str:
    """Read the ``- Energy: <value>`` value from a specific section.

    Returns 'low' / 'medium' / 'high', or '' if absent or empty.
    """
    body = parse_daily_note_sections(daily_md).get(section_name, "")
    m = _ENERGY_RE.search(body)
    if m:
        val = m.group(1).strip().lower()
        if val in ("low", "medium", "high"):
            return val
    return ""


def _set_energy_in_section(md: str, section_name: str, level: str) -> str:
    """Set ``- Energy: <level>`` inside ``## <section_name>``.

    Replaces an existing Energy bullet (empty or filled) within the section;
    inserts one right after the heading if none exists; appends the section
    if it's missing. Never creates a duplicate Energy line.
    """
    heading = f"## {section_name}"
    lines = md.splitlines()
    energy_line = f"- Energy: {level}"
    start = None
    end = len(lines)
    for i, line in enumerate(lines):
        if line.strip() == heading:
            start = i
            continue
        if start is not None and line.startswith("## ") and not line.startswith("### "):
            end = i
            break
    if start is None:
        return md.rstrip("\n") + f"\n\n{heading}\n{energy_line}\n"
    for i in range(start + 1, end):
        if _ENERGY_LINE_RE.match(lines[i]):
            lines[i] = energy_line
            return "\n".join(lines) + ("\n" if md.endswith("\n") else "")
    lines.insert(start + 1, energy_line)
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


_AI_SUGGEST_HEADING_RE = re.compile(
    r"^###\s*AI Suggested:\s*(.*?)\s*$", re.IGNORECASE
)
# Strip `**bold**` wrappers and `— rationale` / `- rationale` tails so the
# visible suggestion is just the title. Rationale lives in the daily note for
# reference; the Plan-Your-Day row stays tidy.
_AI_ITEM_LEAD_RE = re.compile(r"^\s*\d+\.\s+(.*)$")


# Longest task or suggestion line the companion accepts. Open-day writes each
# suggestion with its evidence in a trailing parenthetical, and those run well
# past 256 characters; a shorter cap made such a row refuse every button.
_MAX_TASK_TEXT = 500


def _retitle_serves_line(md: str, old: str, new: str) -> str:
    """Point a `### Priorities served` line at a task's new title."""
    out: list[str] = []
    inside = False
    for line in md.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("#"):
            inside = stripped == "### Priorities served"
        elif inside and stripped.startswith(("- ", "* ")):
            parts = _SERVES_SPLIT_RE.split(stripped[2:].strip(), maxsplit=1)
            if parts[0].strip() == old:
                start = line.index(stripped) + 2
                rest = line[start:].lstrip()
                line = line[:start] + new + rest[len(parts[0].rstrip()):]
        out.append(line)
    return "".join(out)


def _rename_ai_suggestion(md: str, old: str, new: str) -> tuple[str, bool]:
    """Retitle the Morning Check-in `### AI Suggested: …` line(s) shown as `old`.

    Only the visible title changes: the list number, the context after a
    spaced dash and any `<!--…-->` markers (the carried estimate) are kept.
    A near-duplicate line the pool had folded into this card (same
    `_norm_suggestion` key) is retitled with it, so it doesn't reappear as a
    second card. Lines outside Morning Check-in (tomorrow's suggestions under
    End of Day) are never touched. Returns the markdown and whether a line
    was found.
    """
    old_key = _norm_suggestion(old)
    out: list[str] = []
    in_morning = False
    in_ai = False
    found = False
    for line in md.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("## "):
            in_morning = stripped == "## Morning Check-in"
            in_ai = False
        elif in_morning and _AI_SUGGEST_HEADING_RE.match(stripped):
            in_ai = True
        elif stripped.startswith("### "):
            in_ai = False
        elif in_ai:
            m = _AI_ITEM_LEAD_RE.match(line.rstrip("\r\n"))
            if m:
                body = m.group(1)
                raw_text, _ = _strip_est(body)
                raw_text = _CLAUDE_EST_RE.sub("", raw_text)
                shown = _clean_ai_item(raw_text)
                if shown and (shown == old or _norm_suggestion(shown) == old_key):
                    parts = re.split(r"(\s+[—–-]\s+)", raw_text.strip(), maxsplit=1)
                    tail = "".join(parts[1:])
                    markers = "".join(re.findall(r"\s*<!--.*?-->", body))
                    eol = line[len(line.rstrip("\r\n")):]
                    line = line[:m.start(1)] + new + tail + markers + eol
                    found = True
        out.append(line)
    return "".join(out), found


def _clean_ai_item(raw: str) -> str:
    text = raw.strip()
    # Strip a leading checkbox — an AI-suggested line is NOT a task, but
    # open-day sometimes writes it as `1. [ ] text`; without this the "[ ]"
    # leaks into the displayed suggestion title (and rides along if taken).
    if text[:3] in ("[ ]", "[x]", "[X]"):
        text = text[3:].strip()
    # Strip leading bold wrappers: **text** … → text …
    m = re.match(r"^\*\*(.+?)\*\*(.*)$", text)
    if m:
        text = (m.group(1) + m.group(2)).strip()
    # Drop em-dash / hyphen-led rationale tail
    text = re.split(r"\s+[—–-]\s+", text, maxsplit=1)[0].strip()
    # Drop any trailing markdown bold markers
    text = text.strip("*").strip()
    # Strip surrounding brackets (close-day template uses `[Item]` placeholders)
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    return text


def _extract_ai_suggestions(morning_section: str) -> list[dict]:
    """Pull items from any `### AI Suggested: …` subsection of Morning Check-in.

    Returns: list of {"text": str, "source": str} preserving discovery order.
    Empty/template placeholders (`[Item 1]`, etc.) are filtered out so the
    suggestions table doesn't surface scaffold text.
    """
    items: list[dict] = []
    current_label: str | None = None
    for raw_line in morning_section.splitlines():
        stripped = raw_line.strip()
        m = _AI_SUGGEST_HEADING_RE.match(stripped)
        if m:
            label = m.group(1)
            # Compress verbose suffixes like " (strategic, …)" or " (from … close)"
            label = re.split(r"\s*\(", label, maxsplit=1)[0].strip()
            current_label = label or "Top 3"
            continue
        if stripped.startswith("### ") or stripped.startswith("## "):
            current_label = None
            continue
        if current_label is None:
            continue
        list_m = _AI_ITEM_LEAD_RE.match(raw_line)
        if not list_m:
            continue
        # Pull the carried time estimate (close-day appends <!--e:X--> with the
        # remaining estimate) BEFORE cleaning — the marker must never surface
        # as visible text, and it pre-fills the estimate when the item is taken.
        raw_text, est = _strip_est(list_m.group(1))
        raw_text = _CLAUDE_EST_RE.sub("", raw_text)
        cleaned = _clean_ai_item(raw_text)
        if not cleaned:
            continue
        # Filter pure scaffold placeholders the close-day template leaves
        # behind if /close-day didn't fill them.
        if cleaned.lower().startswith(("item ", "highest-impact item", "task")):
            continue
        items.append({"text": cleaned, "source": f"AI: {current_label}", "est": est})
    return items


_SUGGESTION_TAG_RE = re.compile(r"^(optional\s+nsls:|optional:|\(pers\)|pers:)\s*", re.IGNORECASE)


def _norm_suggestion(text: str) -> str:
    """Normalize a suggestion for dedup: drop leading tags ("Optional NSLS:",
    "(pers)"), a trailing parenthetical ("(~50% done)", "(from …)"), case, and
    extra whitespace — so the same task surfaced from two sources collapses to
    one key instead of showing twice."""
    t = _SUGGESTION_TAG_RE.sub("", text.strip())
    t = re.sub(r"\s*\([^)]*\)\s*$", "", t)          # trailing (...)
    return re.sub(r"\s+", " ", t).strip().lower()


def _extract_carryovers(vault_path: Path, today: str, lookback_days: int = 7) -> list[dict]:
    """Find the most recent prior daily note (up to ``lookback_days`` back)
    and return its unchecked Top 3 + Bonus items as carry-over suggestions.

    Reads the SINGLE most-recent note rather than concatenating multiple days
    — once a builder has closed Monday's note, Tuesday's open items should
    drive the suggestions for Wednesday, not Monday's. If no note exists in
    the lookback window, returns [].
    """
    try:
        base = datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        return []
    for offset in range(1, lookback_days + 1):
        candidate = (base - timedelta(days=offset)).date().isoformat()
        note_path = vault_path / "01-daily" / f"{candidate}.md"
        if not note_path.exists():
            continue
        sections = parse_daily_note_sections(note_path.read_text(encoding="utf-8"))
        morning = sections.get("Morning Check-in", "")
        # Don't resurrect items the builder already deleted or completed in the
        # prior note — they live in that note's `### Deleted` / `### Done`
        # (companion-written) sections and must not carry over.
        excluded = {
            _norm_suggestion(x)
            for x in (_extract_subsection_items(morning, "Deleted")
                      | _extract_subsection_items(morning, "Done")
                      | _extract_subsection_items(morning, "Dismissed"))
        }
        items = []
        for it in _extract_top_3(morning) + _extract_bonus(morning):
            if it["text"] and not it["checked"] and _norm_suggestion(it["text"]) not in excluded:
                # Carry the remaining time estimate so taking the suggestion
                # pre-fills tomorrow's estimate field.
                items.append({"text": it["text"], "source": f"from {candidate}",
                              "est": it.get("est")})
        if items:
            return items
    return []


def _extract_subsection_items(morning_section: str, heading: str) -> set[str]:
    """Pull item texts from a `### <heading>` subsection in Morning Check-in.

    `heading` is the bare title (e.g. "Done", "Deleted", "Deferred").
    """
    full = f"### {heading}"
    items: set[str] = set()
    in_section = False
    for line in morning_section.splitlines():
        stripped = line.strip()
        if stripped == full:
            in_section = True
            continue
        if in_section and stripped.startswith("###"):
            break
        if in_section and stripped.startswith("- "):
            text = stripped[2:].strip()
            if text:
                items.add(text)
    return items


def _recent_dispositions(vault_path: Path, today: str, lookback_days: int = 7) -> set[str]:
    """Normalized texts the builder marked Done/Dismissed in the last
    ``lookback_days`` of daily notes, and Deleted in the past year (today excluded — today's sets render as
    live toggle state instead).

    These are tombstones: a suggestion the builder killed on Tuesday must stay
    dead on Thursday, even when close-day independently regenerates the same
    idea from the same underlying signal. Deletion knowledge otherwise lives
    only in one day's note, so it expired after a single day.
    """
    out: set[str] = set()
    try:
        base = datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        return out
    for offset in range(1, lookback_days + 1):
        candidate = (base - timedelta(days=offset)).date().isoformat()
        note_path = vault_path / "01-daily" / f"{candidate}.md"
        if not note_path.exists():
            continue
        morning = parse_daily_note_sections(
            note_path.read_text(encoding="utf-8")
        ).get("Morning Check-in", "")
        for heading in ("Deleted", "Done", "Dismissed"):
            out |= {_norm_suggestion(x)
                    for x in _extract_subsection_items(morning, heading)}
    return out | _deleted_for_good(vault_path, base.date())


@lru_cache(maxsize=1)
def _settled_rules():
    """scripts/settled.py, loaded by path: one rule for what was deleted,
    shared with the skills that write the suggestions."""
    path = Path(__file__).resolve().parent.parent / "scripts" / "settled.py"
    spec = importlib.util.spec_from_file_location("toolkit_settled", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=4)
def _deleted_titles(vault_path: Path, today: date, _stamp: tuple) -> frozenset[str]:
    return frozenset(_norm_suggestion(e["title"])
                     for e in _settled_rules().settled(vault_path, today)
                     if e["kind"] == "DELETED")


def _deleted_for_good(vault_path: Path, today: date) -> set[str]:
    """Titles deleted in the past year and not taken up again since. A deleted
    task used to come back after seven days.

    Every click on the page asks, so a year of notes is read again only when
    an earlier note changed. Today's note changes on every click and is not
    part of the answer, so it is left out of the stamp."""
    try:
        with os.scandir(vault_path / "01-daily") as found:
            stamp = tuple(sorted(
                (f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in found
                if f.name.endswith(".md") and f.name[:-3] < today.isoformat()))
        return set(_deleted_titles(vault_path, today, stamp))
    except Exception:  # noqa: BLE001 - the page must still open without it
        logging.getLogger(__name__).exception("Couldn't read the list of deleted tasks")
        return set()


def _build_plan_context(daily_md: str, vault_path: Path, today: str,
                       priorities: list, bonus: list) -> dict:
    """Build the Plan Your Day screen context: suggestions + carry-overs + taken state.

    Suggestion source: when /close-day seeded `### AI Suggested: …` items, those
    ARE the curated version of the carry-overs, so we show them *instead of* the
    raw carry-overs — surfacing both showed every task twice (once reworded by
    the AI, once raw), which is the duplication builders hit. Carry-overs are the
    fallback only when there are no AI suggestions. Either way the list is
    normalize-deduped so near-identical wording collapses to one row.
    """
    morning = parse_daily_note_sections(daily_md).get("Morning Check-in", "")
    ai_items = _extract_ai_suggestions(morning)
    carryovers = _extract_carryovers(vault_path, today)
    done = _extract_subsection_items(morning, "Done")
    deleted = _extract_subsection_items(morning, "Deleted")
    deferred = _extract_subsection_items(morning, "Deferred")
    # Legacy notes used a single `### Dismissed` section for done+delete;
    # treat those as Done so old items still render.
    done |= _extract_subsection_items(morning, "Dismissed")

    # Cross-day tombstones: anything done in the last week, or deleted in the
    # last year, stays buried, even if close-day re-suggested it in today's AI sections.
    tombstones = _recent_dispositions(vault_path, today)

    seen: set[str] = set()
    suggestions: list[dict] = []
    for item in (ai_items if ai_items else carryovers):
        key = _norm_suggestion(item["text"])
        if key in seen or key in tombstones:
            continue
        seen.add(key)
        suggestions.append(item)

    # A typed task set aside today (Defer / Done / Delete) is in no suggestion
    # list, so it would vanish with no way back. Show it in the pool, faded,
    # with its active button, like a set-aside suggestion.
    for text in sorted(done | deleted | deferred):
        key = _norm_suggestion(text)
        if key not in seen:
            seen.add(key)
            suggestions.append({"text": text, "source": "", "est": None, "typed": True})

    serves = _extract_serves(morning)
    _with_serves(suggestions, serves)
    # Callers build `priorities` / `bonus` in different ways; tag them here so
    # every Plan-your-day render shows the same labels.
    _with_serves(priorities, serves)
    _with_serves(bonus, serves)
    whys = _extract_whys(morning)
    for group in (suggestions, priorities, bonus):
        _with_whys(group, whys)

    priority_texts = {p["text"] for p in priorities if p.get("text")}
    bonus_texts = {b["text"] for b in bonus if b.get("text")}

    for s in suggestions:
        if s["text"] in done:
            s["taken"] = "done"
        elif s["text"] in deleted:
            s["taken"] = "deleted"
        elif s["text"] in deferred:
            s["taken"] = "deferred"
        elif s["text"] in priority_texts:
            s["taken"] = "pri"
        elif s["text"] in bonus_texts:
            s["taken"] = "bonus"
        else:
            s["taken"] = None

    priorities_with_text = [p for p in priorities if p.get("text")]
    bonus_with_text = [b for b in bonus if b.get("text")]
    # Positional Top 3 slots (length 3, empties preserved) so the form renders
    # slot i ↔ index i. Compacting (priorities_with_text) is what made a value
    # typed in slot 3 reappear in slot 1 after a re-render.
    raw_top3 = _extract_numbered_checkbox_list_raw(morning, "### My Top 3")
    top3_slots = [(raw_top3[i]["text"] if i < len(raw_top3) else "") for i in range(3)]
    top3_est = [(raw_top3[i].get("est") if i < len(raw_top3) else None) for i in range(3)]
    return {
        "suggestions": suggestions,
        "priorities": priorities_with_text,
        "top3_slots": top3_slots,
        "top3_est": top3_est,
        "bonus": bonus_with_text,
    }


def _add_to_subsection(md: str, heading: str, text: str) -> str:
    """Append `text` as a `- ` item to `### <heading>` under `## Morning Check-in`.

    Creates the subsection if it doesn't exist, placing it at the end of
    Morning Check-in. `heading` is the bare title (e.g. "Done", "Deferred").
    """
    full = f"### {heading}"
    lines = md.splitlines()
    section_idx = None
    morning_end = len(lines)
    in_morning = False
    for i, line in enumerate(lines):
        if line.strip() == "## Morning Check-in":
            in_morning = True
            continue
        if in_morning and line.startswith("## ") and not line.startswith("### "):
            morning_end = i
            break
        if in_morning and line.strip() == full:
            section_idx = i

    if section_idx is not None:
        insert_at = section_idx + 1
        for j in range(section_idx + 1, morning_end):
            if lines[j].startswith("### ") or lines[j].startswith("## "):
                break
            insert_at = j + 1
        lines.insert(insert_at, f"- {text}")
    else:
        insert_at = morning_end
        lines.insert(insert_at, "")
        lines.insert(insert_at + 1, full)
        lines.insert(insert_at + 2, f"- {text}")
        lines.insert(insert_at + 3, "")

    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _remove_from_subsection(md: str, heading: str, text: str) -> str:
    """Remove `text` from the `### <heading>` subsection; drop the heading if empty."""
    full = f"### {heading}"
    lines = md.splitlines()
    target = f"- {text}"
    section_start = None
    section_end = None
    for i, line in enumerate(lines):
        if line.strip() == full:
            section_start = i
        elif section_start is not None and (line.startswith("### ") or line.startswith("## ")):
            section_end = i
            break
    if section_start is None:
        return "\n".join(lines) + ("\n" if md.endswith("\n") else "")
    if section_end is None:
        section_end = len(lines)

    target_idx = None
    for i in range(section_start + 1, section_end):
        if lines[i].strip() == target:
            target_idx = i
            break
    if target_idx is None:
        return "\n".join(lines) + ("\n" if md.endswith("\n") else "")

    del lines[target_idx]
    section_end -= 1

    remaining = any(
        lines[j].strip().startswith("- ")
        for j in range(section_start + 1, section_end)
    )
    if not remaining:
        del lines[section_start]
        if section_start < len(lines) and lines[section_start].strip() == "":
            del lines[section_start]
        if section_start > 0 and lines[section_start - 1].strip() == "":
            del lines[section_start - 1]

    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


_LIST_ITEM_RE = re.compile(r"^(\s*(?:\d+\.|-)\s+)(.*)$")


def _toggle_nth_checkbox(md: str, heading: str, index: int) -> str:
    """Toggle the `[ ]` / `[x]` on the Nth (0-indexed) list item under `heading`.

    Items under a level-3 heading like `### My Top 3` are list rows starting
    with a number-and-period (`1. `) or a dash (`- `). The checkbox marker
    `[ ]` / `[x]` may be present or absent — older /open-day templates seeded
    Top 3 and Bonus as plain numbered lists. If the marker is absent we treat
    the line as unchecked and inject `[x]` (the user just clicked to mark
    done). Markerless lines still count toward the Nth-item index.
    """
    lines = md.splitlines()
    in_section = False
    seen = 0
    for i, line in enumerate(lines):
        if line.strip() == heading:
            in_section = True
            continue
        if in_section and line.startswith("### "):
            break  # next subsection
        if in_section and line.startswith("## "):
            break  # next major section
        if not in_section:
            continue
        m = _LIST_ITEM_RE.match(line)
        if not m:
            continue
        prefix, rest = m.group(1), m.group(2)
        if seen == index:
            if rest.startswith("[ ]"):
                lines[i] = prefix + "[x]" + rest[3:]
            elif rest.startswith("[x]") or rest.startswith("[X]"):
                lines[i] = prefix + "[ ]" + rest[3:]
            else:
                # No marker — inject as checked (user clicked to mark done).
                lines[i] = prefix + "[x] " + rest
            break
        seen += 1
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _set_nth_progress(md: str, heading: str, index: int, level: int) -> str:
    """Set progress (0/25/50/75/100) on the Nth list item under `heading`.

    100 → `[x]` and no marker; 25/50/75 → `[ ]` + `<!--p:NN-->`; 0 → `[ ]`,
    marker removed. Preserves the item's text.
    """
    lines = md.splitlines()
    in_section = False
    seen = 0
    for i, line in enumerate(lines):
        if line.strip() == heading:
            in_section = True
            continue
        if in_section and (line.startswith("### ") or line.startswith("## ")):
            break
        if not in_section:
            continue
        m = _LIST_ITEM_RE.match(line)
        if not m:
            continue
        if seen == index:
            prefix, rest = m.group(1), m.group(2)
            if rest.startswith("[ ]") or rest[:3].lower() == "[x]":
                rest = rest[3:].lstrip()
            rest, est = _strip_est(rest)          # preserve the time estimate
            had_guess = _claude_estimate(rest) is not None
            rest, _ = _strip_progress(rest)
            box = "[x]" if level == 100 else "[ ]"
            marker = f" <!--p:{level}-->" if 0 < level < 100 else ""
            # Setting 0 over Claude's estimate is the builder saying "no":
            # record it, or a later sweep would see an untouched task and
            # estimate it again.
            if level == 0 and had_guess:
                marker = " <!--p:0-->"
            est_marker = f" <!--e:{_fmt_hours(est)}-->" if est else ""
            lines[i] = f"{prefix}{box} {rest}{marker}{est_marker}".rstrip()
            break
        seen += 1
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _set_nth_est(md: str, heading: str, index: int, hours: float | None) -> str:
    """Set/clear the ``<!--e:X-->`` estimate on the Nth item under `heading`.

    Preserves the item's text, checkbox, and progress marker exactly — only the
    estimate marker is swapped. ``hours`` None/0 removes the marker.
    """
    lines = md.splitlines()
    in_section = False
    seen = 0
    for i, line in enumerate(lines):
        if line.strip() == heading:
            in_section = True
            continue
        if in_section and (line.startswith("### ") or line.startswith("## ")):
            break
        if not in_section:
            continue
        m = _LIST_ITEM_RE.match(line)
        if not m:
            continue
        if seen == index:
            prefix, rest = m.group(1), m.group(2)
            rest, _ = _strip_est(rest)            # drop any existing estimate, keep the rest
            est_marker = f" <!--e:{_fmt_hours(hours)}-->" if hours else ""
            lines[i] = f"{prefix}{rest}{est_marker}".rstrip()
            break
        seen += 1
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _remove_nth_item(md: str, heading: str, index: int) -> str:
    """Remove the Nth list item under `heading`, renumbering numbered rows."""
    lines = md.splitlines()
    in_section = False
    seen = 0
    for i, line in enumerate(lines):
        if line.strip() == heading:
            in_section = True
            continue
        if in_section and (line.startswith("### ") or line.startswith("## ")):
            break
        if not in_section:
            continue
        if _LIST_ITEM_RE.match(line):
            if seen == index:
                del lines[i]
                ren = 0
                for j in range(i, len(lines)):
                    if lines[j].startswith("### ") or lines[j].startswith("## "):
                        break
                    pm = re.match(r"^(\s*)(\d+\.|-)\s+", lines[j])
                    if pm:
                        if pm.group(2) != "-":
                            lines[j] = f"{ren + 1}. {lines[j][pm.end():]}"
                        ren += 1
                break
            seen += 1
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _extract_carryover_texts(daily_md: str) -> set[str]:
    """Texts of `- ` items in the top-level `## Carrying Over` section."""
    out: set[str] = set()
    in_section = False
    for line in daily_md.splitlines():
        if line.strip() == "## Carrying Over":
            in_section = True
            continue
        if in_section and line.startswith("## ") and not line.startswith("### "):
            break
        if in_section and line.strip().startswith("- "):
            t = _CLAUDE_EST_RE.sub("", line.strip()[2:]).strip()
            if t:
                out.add(t)
    return out


def _add_carryover(md: str, text: str) -> str:
    """Add `- text` to `## Carrying Over` (create the section if missing; no dup)."""
    heading = "## Carrying Over"
    item = f"- {text}"
    lines = md.splitlines()
    start = None
    end = len(lines)
    for i, line in enumerate(lines):
        if line.strip() == heading:
            start = i
            continue
        if start is not None and line.startswith("## ") and not line.startswith("### "):
            end = i
            break
    if start is None:
        return md.rstrip("\n") + f"\n\n{heading}\n{item}\n"
    for i in range(start + 1, end):
        if lines[i].strip() == item:
            return md  # already present
    last = start
    for i in range(start + 1, end):
        if lines[i].strip():
            last = i
    lines.insert(last + 1, item)
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _remove_carryover(md: str, text: str) -> str:
    """Remove `- text` from `## Carrying Over`."""
    item = f"- {text}"
    lines = md.splitlines()
    in_section = False
    for i, line in enumerate(lines):
        if line.strip() == "## Carrying Over":
            in_section = True
            continue
        if in_section and line.startswith("## ") and not line.startswith("### "):
            break
        if in_section and line.strip() == item:
            del lines[i]
            break
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


_DAILY_NOTE_SCAFFOLD = """---
status: planning
---
# Daily Note

## Morning Check-in

### My Top 3
1. [ ]
2. [ ]
3. [ ]

### Bonus

### Habits
"""


def _ensure_daily_note_scaffold(path: Path) -> None:
    """Create today's daily note with empty Top 3 / Bonus slots if missing.

    Idempotent — does nothing if the file already exists. Lets the companion
    serve as the morning planning surface for users who haven't run /open-day
    yet (or who prefer to plan visually).
    """
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_DAILY_NOTE_SCAFFOLD, encoding="utf-8", newline="")


def _count_section_list_rows(md: str, heading: str) -> int:
    """Raw slot count under `heading`: every list row (numbered or dash,
    blank or filled) — the same counting the Nth-item mutators use."""
    in_section = False
    count = 0
    for line in md.splitlines():
        if line.strip() == heading:
            in_section = True
            continue
        if in_section and (line.startswith("### ") or line.startswith("## ")):
            break
        if in_section and _LIST_ITEM_RE.match(line):
            count += 1
    return count


def _set_nth_item_text(md: str, heading: str, index: int, text: str) -> str:
    """Replace the text of the Nth (0-indexed) item under `heading`, preserving
    its `[ ]` / `[x]` checkbox marker. If fewer than N+1 items exist, append
    blank items until index N is present, then set its text.

    Items are numbered list rows (`1. `) or dash rows (`- `). Lines without a
    marker get one injected (`[ ]`) so subsequent toggle clicks work.

    The heading is resolved INSIDE ``## Morning Check-in`` when that section
    exists — the readers (_extract_top_3/_extract_bonus/_extract_unplanned)
    only look there, so writing to a same-named heading elsewhere in the note
    (e.g. an `### Unplanned` a close pass left under `## End of Day`) makes
    the write invisible: the UI re-renders empty and every retry overwrites
    the same unseen row. If the heading is missing within Morning Check-in,
    it is created at the END of Morning Check-in, not at the end of the note.
    """
    lines = md.splitlines()

    # Bound the search to ## Morning Check-in when present.
    bound_start, bound_end = 0, len(lines)
    for i, line in enumerate(lines):
        if line.strip() == "## Morning Check-in":
            bound_start = i + 1
            for j in range(bound_start, len(lines)):
                if lines[j].startswith("## ") and not lines[j].startswith("### "):
                    bound_end = j
                    break
            break

    section_start = None
    section_end = bound_end
    for i in range(bound_start, bound_end):
        line = lines[i]
        if section_start is None:
            if line.strip() == heading:
                section_start = i
            continue
        if line.startswith("### ") or line.startswith("## "):
            section_end = i
            break

    if section_start is None:
        # Heading missing — create it at the end of Morning Check-in (or the
        # end of the note when there's no Morning Check-in to anchor to).
        # Honor `index`: emit blank rows for slots 0..index-1 so `text` lands
        # at the requested position (matches the append branch's contract).
        block = [heading]
        block += [f"{n}. [ ] " for n in range(1, index + 1)]
        block += [f"{index + 1}. [ ] {text}", ""]
        if bound_end < len(lines):
            insert_at = bound_end
            # keep one blank line before the next `## ` section
            new_lines = lines[:insert_at] + [""] + block if (insert_at and lines[insert_at - 1].strip()) else lines[:insert_at] + block
            return "\n".join(new_lines + lines[insert_at:]) + ("\n" if md.endswith("\n") else "")
        return md.rstrip("\n") + "\n\n" + "\n".join(block) + "\n"

    # Walk items within the section
    item_indices: list[int] = []
    for i in range(section_start + 1, section_end):
        if _LIST_ITEM_RE.match(lines[i]):
            item_indices.append(i)

    def _format_item(n: int, body_text: str) -> str:
        return f"{n}. [ ] {body_text}"

    if index < len(item_indices):
        # Replace existing Nth item; preserve marker (or inject `[ ]` if missing)
        target_line = lines[item_indices[index]]
        m = _LIST_ITEM_RE.match(target_line)
        prefix, rest = m.group(1), m.group(2)
        has_box = rest[:3] in ("[ ]", "[x]", "[X]")
        marker = rest[:3] if has_box else "[ ]"
        body = rest[3:] if has_box else rest
        existing_text = re.sub(r"<!--[pec]:.*?-->", "", body).strip()
        # Preserve trailing progress/estimate markers ONLY when the title is
        # unchanged (e.g. a checkbox toggle re-writing the same text). A genuine
        # rename — or a cleared slot reused by a new task — must NOT inherit the
        # previous task's progress/estimate, which would misstate its state.
        if existing_text == text.strip():
            markers = re.findall(r"<!--[pec]:.*?-->", body)
            suffix = (" " + " ".join(markers)) if markers else ""
        else:
            suffix = ""
        lines[item_indices[index]] = f"{prefix}{marker} {text}".rstrip() + suffix
    else:
        # Append blank items up to and including the target index
        insertion_point = item_indices[-1] + 1 if item_indices else section_start + 1
        new_lines = []
        for n in range(len(item_indices), index + 1):
            body = text if n == index else ""
            new_lines.append(_format_item(n + 1, body).rstrip())
        # Insert without trailing blank shift
        lines[insertion_point:insertion_point] = new_lines

    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


_NUMBERED_ROW_RE = re.compile(r"^\s*\d+\.\s+(.*)$")


def _morning_bounds(lines: list[str]) -> tuple[int, int]:
    """Line range of ``## Morning Check-in``'s body (whole note if absent)."""
    for i, line in enumerate(lines):
        if line.strip() == "## Morning Check-in":
            for j in range(i + 1, len(lines)):
                if lines[j].startswith("## "):
                    return i + 1, j
            return i + 1, len(lines)
    return 0, len(lines)


def _numbered_rows(lines: list[str], heading: str) -> tuple[int | None, list[int]]:
    """(heading line, numbered-row line indexes) for `heading` in Morning Check-in."""
    start, end = _morning_bounds(lines)
    head = next((i for i in range(start, end) if lines[i].strip() == heading), None)
    if head is None:
        return None, []
    rows = []
    for i in range(head + 1, end):
        if lines[i].startswith("### ") or lines[i].startswith("## "):
            break
        if _NUMBERED_ROW_RE.match(lines[i]):
            rows.append(i)
    return head, rows


def _row_title(body: str) -> str:
    """Visible title of a numbered row body (checkbox and markers stripped)."""
    if body.startswith("[ ]") or body[:3].lower() == "[x]":
        body = body[3:]
    body, _ = _strip_est(body.strip())
    body, _ = _strip_progress(body)
    return body.strip()


def _move_task(md: str, text: str, to: str, position: int | None = None,
               est: float | None = None, from_lane: str | None = None) -> str:
    """Drag-and-drop move: place task `text` at `position` in Top 3 or Bonus.

    ``to`` is ``"top_3"`` or ``"bonus"``; ``position`` counts filled items in
    the destination after the task leaves its old place (None = the end).
    A task already in Top 3 / Bonus keeps its whole row — checkbox, progress
    and estimate travel with it. Anything else (a suggestion or carry-over, or
    a typed new task) becomes a fresh row carrying ``est``, and any Done /
    Deleted / Deferred mark it had is cleared — dragging it in means "I want
    it today". Top 3 holds three: a fourth pushes the last one to the top of
    Bonus. Both lists are rewritten compact and renumbered (Top 3 padded back
    to its three slots); every caller re-renders from the note afterwards, so
    the row indexes the page posts next are recomputed.

    Only ONE row moves: the first row titled `text` in ``from_lane`` (the lane
    the card was dragged from), else in Top 3, else in Bonus. A same-titled
    row elsewhere keeps its own state. Dash rows are left where they are.
    """
    text = text.strip()
    for heading in ("### My Top 3", "### Bonus"):
        if _numbered_rows(md.splitlines(), heading)[0] is None:
            md = _set_nth_item_text(md, heading, 0, "")

    lines = md.splitlines()
    _, top_idx = _numbered_rows(lines, "### My Top 3")
    _, bonus_idx = _numbered_rows(lines, "### Bonus")

    def bodies(idx: list[int]) -> list[str]:
        out = []
        for i in idx:
            body = _NUMBERED_ROW_RE.match(lines[i]).group(1).strip()
            if not _row_title(body):
                continue  # blank slot
            if not (body.startswith("[ ]") or body[:3].lower() == "[x]"):
                body = f"[ ] {body}"
            out.append(body)
        return out

    top, bonus = bodies(top_idx), bodies(bonus_idx)
    search = [bonus, top] if from_lane == "bonus" else [top, bonus]
    moving = None
    for lane in search:
        k = next((k for k, b in enumerate(lane) if _row_title(b) == text), None)
        if k is not None:
            moving = lane.pop(k)
            break
    from_lanes = moving is not None
    if not from_lanes:
        moving = f"[ ] {text}" + (f" <!--e:{_fmt_hours(est)}-->" if est else "")

    dest = top if to == "top_3" else bonus
    pos = len(dest) if position is None else max(0, min(position, len(dest)))
    dest.insert(pos, moving)
    if len(top) > 3:
        bonus[0:0] = top[3:]
        del top[3:]

    for heading, items, pad in (("### Bonus", bonus, 0), ("### My Top 3", top, 3)):
        head, idx = _numbered_rows(lines, heading)
        rows = [f"{n + 1}. {b}" for n, b in enumerate(items)]
        rows += [f"{n + 1}. [ ]" for n in range(len(items), pad)]
        insert_at = idx[0] if idx else head + 1
        for i in reversed(idx):
            del lines[i]
        lines[insert_at:insert_at] = rows

    if not from_lanes:
        # Clear the old disposition inside Morning Check-in only — a same-named
        # `### Done` under End of Day is a different record.
        start, end = _morning_bounds(lines)
        morning = "\n".join(lines[start:end])
        for heading in ("Done", "Deleted", "Deferred", "Dismissed"):
            morning = _remove_from_subsection(morning, heading, text)
        lines[start:end] = morning.split("\n") if morning else []
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _replace_section_body(md: str, section_name: str, new_body: str) -> str:
    """Replace the body of `## <section_name>` with new_body, preserving
    surrounding sections. If section doesn't exist, append it at the end.
    """
    heading = f"## {section_name}"
    lines = md.splitlines()
    start = None
    end = len(lines)
    for i, line in enumerate(lines):
        if line.strip() == heading:
            start = i
            continue
        if start is not None and line.startswith("## ") and not line.startswith("### "):
            end = i
            break
    new_block = [heading, "", new_body.rstrip(), ""]
    if start is None:
        return md.rstrip("\n") + "\n\n" + "\n".join(new_block) + "\n"
    return "\n".join(lines[:start] + new_block + lines[end:]) + ("\n" if md.endswith("\n") else "")


def _habit_state_for(app, habit_id: str, today: str, percent: float) -> dict:
    """Build the dict expected by _components/habit_row.html for a single habit."""
    habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
    log_path = app.config["VAULT_PATH"] / "30-habits" / "log.md"
    habits = (
        parse_habits(habits_path.read_text(encoding="utf-8"))
        if habits_path.exists()
        else {"active": [], "archived": []}
    )
    log = parse_log(log_path.read_text(encoding="utf-8")) if log_path.exists() else []

    habit = next((h for h in habits["active"] if h["id"] == habit_id), None)
    if habit is None:
        return {
            "id": habit_id, "name": "", "emoji": "", "percent": percent,
            "streak_days": 0, "status": "ok",
        }
    habit_log = [
        DayResult(d["date"], d["ticks"].get(habit_id, 0.0))
        for d in log
        if habit_id in d["ticks"]
    ]
    return {
        "id": habit["id"],
        "name": habit["name"],
        "emoji": habit.get("emoji", ""),
        "percent": percent,
        "streak_days": streak_days(habit_log, today),
        "status": status_for(compute_concern(habit_log, today)),
    }


def _detect_day_state(daily_md: str, top_3: list) -> str:
    """Return one of 'coach-morning', 'command', 'coach-evening', 'results'.

    Prefers the explicit ``status:`` frontmatter (planning|active|closed) when
    present — that contract kills the section-presence fragility that flipped
    Command Center → results mid-day. Falls back to the legacy inference when
    ``status`` is absent or unrecognised, so notes written before this change
    still open correctly.

    Status mapping:
      - closed   → 'results'
      - active   → 'command', unless close-day has begun (an `## Insight
                   Reflection` heading is present) → 'coach-evening'
      - planning → 'coach-morning'

    Legacy inference (no/unknown status):
      - `## Insight Reflection` body has content → 'results' (day is closed).
      - `## Insight Reflection` heading exists but body is empty → 'coach-evening'.
      - Every RAW Top 3 slot is filled → 'command' (Command Center). Raw slots,
        not the compacted list: extraction drops blank rows, so "all items have
        text" was vacuously true once ONE slot was filled and the view jumped to
        Command Center mid-planning. Planning must never leave Plan-your-day
        until the explicit Done/lock-in click (or the plan is genuinely full).
      - Else → 'coach-morning' (no note yet, or Top 3 missing/partially filled).
    """
    sections = parse_daily_note_sections(daily_md)
    status = parse_frontmatter(daily_md).get("status", "")

    if status == "closed":
        return "results"
    if status == "active":
        # Command Center — unless the close pass has started (close-day injects
        # an `## Insight Reflection` heading before the day is committed closed).
        if "Insight Reflection" in sections:
            return "coach-evening"
        return "command"
    if status == "planning":
        return "coach-morning"

    # No (or unrecognised) status → legacy section/Top-3 inference.
    insight = sections.get("Insight Reflection", "").strip()
    if insight:
        return "results"
    if "Insight Reflection" in sections:
        return "coach-evening"
    raw_top3 = _extract_numbered_checkbox_list_raw(
        sections.get("Morning Check-in", ""), "### My Top 3"
    )
    if raw_top3 and all(it["text"] for it in raw_top3):
        return "command"
    return "coach-morning"


# How long the "Claude is closing your day…" spinner is allowed to promise an
# in-flight close before the UI stops asserting it. The click sets close_ready:1
# but nothing proves a Claude wait-done listener is actually attached — if none
# is (e.g. the earlier one timed out), the flag would otherwise spin forever.
# A real close-day synthesis clears close_ready and flips status:closed well
# within this window; past it, the honest state is "marked done — nudge Claude".
CLOSE_READY_STALE_SECONDS = 300  # 5 min — matches the banner's "more than a few minutes" copy

# How recently a `toolkit-companion wait-done` listener must have pinged
# /listener-heartbeat for a Done/close click to trust that a Claude session is
# actually attached. The listener pings on every poll (~1s) while it runs, so a
# window a few multiples of that absorbs poll jitter without trusting a listener
# that already exited. Past it, the click can't honestly promise a close — the
# UI must send the builder to the chat instead of spinning behind nothing.
LISTENER_HEARTBEAT_FRESH_SECONDS = 10


def _close_ready_freshness(fm: dict) -> tuple[bool, bool, int]:
    """Interpret the close_ready flag honestly.

    Returns ``(close_ready, stale, recheck_ms)``:
      - ``close_ready``  — the I'm-done click flag is set.
      - ``stale``        — the flag is set but no close completed within
        CLOSE_READY_STALE_SECONDS of the click (or the click carried no
        timestamp at all — e.g. a flag left by a previous session). When
        stale, the UI must stop claiming Claude is actively closing.
      - ``recheck_ms``   — ms until the flag goes stale, so a continuously-open
        tab can self-heal to the calm state without a manual reload (0 when
        not applicable).
    """
    close_ready = fm.get("close_ready") in ("1", "true", "yes")
    if not close_ready:
        return False, False, 0
    raw = fm.get("close_ready_at", "").strip()
    if not raw:
        # Flag with no timestamp: can't prove it's a fresh, attended click
        # (predates this field, or a prior session left it) — treat as stale.
        return True, True, 0
    try:
        started = datetime.fromisoformat(raw)
    except ValueError:
        return True, True, 0
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    if elapsed >= CLOSE_READY_STALE_SECONDS:
        return True, True, 0
    return True, False, int((CLOSE_READY_STALE_SECONDS - elapsed) * 1000) + 1000


# close-day's first pass reports its stage as `close_step:` in the note
# (SKILL.md Step 0.55). One map for both closing bars, the banner's and the
# centered card's; no stage yet reads as "Starting…".
CLOSE_STEPS = {
    "reading": (25, "Reading what you marked today"),
    "writing": (60, "Writing your close and what carries over"),
    "seeding": (90, "Setting up tomorrow's suggestions"),
}

# close-day runs in two passes. The first closes the day and sets up tomorrow
# (the centered card above). The second runs after it, so the builder can open
# the next day meanwhile: it reads email, Slack, meetings and Claude chats for
# what they did that wasn't on their list, then writes the coaching. Its stage
# is `coaching_step:` in the closed day's frontmatter, with `coaching_since:`
# for when the first pass handed over; it is removed when the coaching lands.
COACHING_STEPS = {
    "queued": (10, "Coaching is next"),
    "reading": (40, "Checking your email, Slack, meetings and Claude chats"),
    "writing": (80, "Writing your coaching"),
}
# Past this, the second pass has died (its session closed): say so, and how to
# restart it, instead of showing a bar that never moves.
COACHING_STALE_SECONDS = 30 * 60
# How far back the next day looks for a closed day still writing its coaching
# (closing Monday on Wednesday opens Wednesday).
COACHING_LOOKBACK_DAYS = 7


def _coaching_progress(vault: Path, fm: dict, today: str) -> dict | None:
    """The second pass of close-day, if it is still writing coaching for this
    day, or for the closed day just before it (the builder opened the next day
    while it ran). None when nothing is coming.

    Returns {"pct", "label", "stale", "from_date"}; from_date is the earlier
    day's date when the coaching on this page is coming from it."""
    source, from_date = (fm, None) if fm.get("coaching_step") else (None, None)
    if source is None:
        day = datetime.strptime(today, "%Y-%m-%d").date()
        for back in range(1, COACHING_LOOKBACK_DAYS + 1):
            d = (day - timedelta(days=back)).isoformat()
            p = vault / "01-daily" / f"{d}.md"
            if not p.exists():
                continue
            try:
                prev = parse_frontmatter(p.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                return None
            if prev.get("status") != "closed":
                continue  # an unclosed day in between doesn't hide the closed one
            if prev.get("coaching_step"):
                source, from_date = prev, d
            break  # only the nearest closed day counts
    if source is None:
        return None
    pct, label = COACHING_STEPS.get(source.get("coaching_step", "").strip(),
                                    COACHING_STEPS["queued"])
    stale = True
    raw = source.get("coaching_since", "").strip()
    try:
        started = datetime.fromisoformat(raw) if raw else None
    except ValueError:
        started = None
    if started is not None:
        if started.tzinfo is None:
            started = started.astimezone()  # a local time, as close-day writes it
        stale = (datetime.now(timezone.utc) - started).total_seconds() >= COACHING_STALE_SECONDS
    return {"pct": pct, "label": label, "stale": stale, "from_date": from_date}


def _last_day_rules():
    """``scripts/last_day.py``, which decides whether a note was worked and
    closed. Loaded by path so open-day and this page share one rule."""
    path = Path(__file__).resolve().parent.parent / "scripts" / "last_day.py"
    spec = importlib.util.spec_from_file_location("nsls_last_day", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _still_open_day(vault: Path, today: str, lookback_days: int = 30) -> str | None:
    """The earlier day the builder is still working in, or None.

    A day stays open until it's closed, not until midnight. When ``today`` has
    no note yet, walk back past days that were only seeded or planned to the
    newest one that was worked, and return it if it's still ``status: active``.
    Once today has a note, today wins. The look-back is limited on purpose, so
    a forgotten note from months ago never takes over the page.
    """
    daily = vault / "01-daily"
    if (daily / f"{today}.md").exists():
        return None
    rules = _last_day_rules()
    start = date.fromisoformat(today)
    for back in range(1, lookback_days + 1):
        day = (start - timedelta(days=back)).isoformat()
        try:
            text = (daily / f"{day}.md").read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            return None
        note = rules.describe(text)
        if note["closed"]:
            return None
        status = rules.split_note(text)[0].get("status", "").lower()
        if status == "active":
            return day
        if note["worked"] and status != "planning":
            return None
    return None


def _next_day(today: str) -> date:
    """The day "Open tomorrow" opens after closing ``today``: tomorrow, or
    today's real date when closing a day that has already passed."""
    the_day = datetime.strptime(today, "%Y-%m-%d").date()
    real_today = date.today()
    return real_today if the_day < real_today else the_day + timedelta(days=1)


# A close the sweep prepared (midnight-sweep Step 6, `## Prepared close` in
# `50-reference/sweeps/<day>.md`): the Closing Note and tomorrow's suggestions,
# in close-day pass 1's formats. The I'm-done click applies it in code, so the
# day closes in a second instead of waiting on a Claude pass 1. Carry-overs are
# not prepared: the builder keeps marking progress after the sweep, so they are
# built from the note as it is at the click, by close-day's Step 0.6 rule.
def _prepared_close(vault: Path, day: str) -> dict | None:
    path = vault / "50-reference" / "sweeps" / f"{day}.md"
    try:
        md = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if parse_frontmatter(md).get("status") != "complete":
        return None
    note, suggestions, current = [], [], None
    for line in parse_daily_note_sections(md).get("Prepared close", "").splitlines():
        if line.startswith("### "):
            title = line[4:].strip().lower()
            current = ("note" if title == "closing note"
                       else "suggestions" if title.startswith("ai suggested:") else None)
            if current == "suggestions":
                suggestions.append(line)
            continue
        if current == "note":
            note.append(line)
        elif current == "suggestions":
            suggestions.append(line)
    closing_note = "\n".join(note).strip()
    if not closing_note:
        return None
    return {"closing_note": closing_note, "suggestions": "\n".join(suggestions).strip()}


def _carry_over_body(md: str) -> str:
    """`## Carrying Over` by close-day's Step 0.6 rule: what's already there,
    plus Top 3 and Bonus items under 100% and `### Deferred` items. Skips
    Deleted (and Done); keeps `<!--e:X-->`; never copies `<!--c:NN-->`."""
    sections = parse_daily_note_sections(md)
    morning = sections.get("Morning Check-in", "")
    gone = {_norm_suggestion(t) for h in ("Deleted", "Done", "Dismissed")
            for t in _extract_subsection_items(morning, h)}
    lines = [ln for ln in sections.get("Carrying Over", "").splitlines()
             if ln.strip() not in ("", "-")]
    have = {_norm_suggestion(_strip_est(t)[0]) for t in _extract_carryover_texts(md)}

    def add(text: str, est: float | None) -> None:
        text, marked = _strip_est(_CLAUDE_EST_RE.sub("", text).strip())
        est = est if est is not None else marked
        key = _norm_suggestion(text)
        if not text or key in gone or key in have:
            return
        have.add(key)
        lines.append(f"- {text}" + (f" <!--e:{_fmt_hours(est)}-->" if est else ""))

    for it in _extract_top_3(morning) + _extract_bonus(morning):
        if not it["checked"] and max(it["progress"], it["claude"] or 0) < 100:
            add(it["text"], it["est"])
    in_deferred = False
    for line in morning.splitlines():
        s = line.strip()
        if s.startswith("###"):
            in_deferred = s == "### Deferred"
        elif in_deferred and s.startswith("- "):
            add(s[2:], None)
    return "\n".join(lines)


def _drop_frontmatter_key(md: str, key: str) -> str:
    if not md.startswith("---"):
        return md
    end = md.find("\n---", 3)
    if end == -1:
        return md
    block = re.sub(rf"\n{re.escape(key)}[ \t]*:[^\n]*", "", md[3:end])
    return "---" + block + md[end:]


# close-day Step 8's seed for tomorrow's note.
_TOMORROW_SEED = """# {date} — {weekday}

## Morning Check-in
- Energy:

{suggestions}

### My Top 3
1.
2.
3.

### Brain Dump
*Capture anything on your mind throughout the day — ideas, half-formed plans, decisions to make, things to figure out, reminders. Close-day routes these at end of day.*
-

## Active Projects
```dataview
TABLE WITHOUT ID link(file.link, title) AS "Project", next-action AS "Next Action", collaborators AS "With"
FROM "20-projects"
WHERE type = "project" AND status = "active"
SORT priority ASC
```

## Work Log
-

## End of Day
- Energy:
"""


def _apply_prepared_close(vault: Path, note_path: Path, day: str, prepared: dict,
                          coaching: bool) -> None:
    """Close ``day`` from the sweep's prepared close, as close-day pass 1
    would. Tomorrow's note first (only if it doesn't exist), then one write of
    the day's note with `status: closed` in it. ``coaching`` (a Claude
    listener is attached to write pass 2) queues the coaching bar; without
    one, the page doesn't claim coaching is on its way."""
    nxt = _next_day(day)
    tomorrow = vault / "01-daily" / f"{nxt.isoformat()}.md"
    if prepared["suggestions"]:
        try:
            with open(tomorrow, "x", encoding="utf-8", newline="") as fh:
                fh.write(_TOMORROW_SEED.format(date=nxt.isoformat(), weekday=nxt.strftime("%A"),
                                               suggestions=prepared["suggestions"]))
        except FileExistsError:
            pass  # open-day or the builder made it already: leave it alone
    since = datetime.now().astimezone().isoformat(timespec="seconds")

    def close(md: str) -> str:
        md = _replace_section_body(md, "Closing Note", prepared["closing_note"])
        carry = _carry_over_body(md)
        if carry:
            md = _replace_section_body(md, "Carrying Over", carry)
        for key in ("close_ready", "close_ready_at", "close_step"):
            md = _drop_frontmatter_key(md, key)
        if coaching:
            md = set_frontmatter(md, "coaching_step", "queued")
            md = set_frontmatter(md, "coaching_since", f'"{since}"')
        return set_frontmatter(md, "status", "closed")

    safe_modify(note_path, close)


def _build_day_context(app, daily_md: str, top_3: list, bonus: list, today: str) -> dict:
    """Assemble template context shared by all four day-tab modes.

    ``today`` is the note date being served — via ``?date=`` it can be a past
    day (close-day catching up on a day that wasn't closed same-day).
    ``is_today`` lets templates drop the "Today —" framing for past dates.
    """
    is_today = today == date.today().isoformat()
    try:
        today_pretty = datetime.strptime(today, "%Y-%m-%d").strftime("%A, %B %-d, %Y")
    except ValueError:
        today_pretty = datetime.strptime(today, "%Y-%m-%d").strftime("%A, %B %d, %Y")

    habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
    log_path = app.config["VAULT_PATH"] / "30-habits" / "log.md"
    habits = (
        parse_habits(habits_path.read_text(encoding="utf-8"))
        if habits_path.exists()
        else {"active": [], "archived": []}
    )
    log = parse_log(log_path.read_text(encoding="utf-8")) if log_path.exists() else []
    today_log = next((r["ticks"] for r in log if r["date"] == today), {})

    habits_today = []
    for h in habits["active"]:
        habit_log = [
            DayResult(d["date"], d["ticks"].get(h["id"], 0.0))
            for d in log
            if h["id"] in d["ticks"]
        ]
        habits_today.append({
            "id": h["id"],
            "name": h["name"],
            "emoji": h.get("emoji", ""),
            "percent": today_log.get(h["id"], 0.0),
            "streak_days": streak_days(habit_log, today),
            "status": status_for(compute_concern(habit_log, today)),
        })

    # Stats for evening modes / results
    top_3_done = sum(1 for t in top_3 if t.get("checked"))
    habits_done = sum(1 for h in habits_today if h["percent"] >= 1.0)
    stats = {
        "top_3_done": top_3_done,
        "top_3_total": len(top_3),
        "habits_done": habits_done,
        "habits_total": len(habits["active"]),
        "focus_hours": 0,  # Phase 2 — focus blocks not yet tracked
        "streak_days": max((h["streak_days"] for h in habits_today), default=0),
    }

    try:
        step = int(request.args.get("step", 1))
    except (TypeError, ValueError):
        step = 1

    # Coach Cards always renders 3 Top 3 + 3 Bonus input rows so the user
    # can start typing even on a fresh vault (auto-save creates the note).
    top_3_slots = list(top_3) + [{"text": "", "checked": False}] * max(0, 3 - len(top_3))
    bonus_slots = list(bonus) + [{"text": "", "checked": False}] * max(0, 3 - len(bonus))

    plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today, top_3, bonus)

    # Unplanned items live under ### Unplanned in Morning Check-in
    sections = parse_daily_note_sections(daily_md)
    morning = sections.get("Morning Check-in", "")
    unplanned = _extract_unplanned(morning)

    # Annotate Top 3 / Bonus items with their raw row index (what the Nth-item
    # mutators count — blank slots included) + marked-for-deletion state so the
    # task_list partial can render progress + delete controls.
    deleted_texts = _extract_subsection_items(morning, "Deleted")
    for it in top_3 + bonus:
        it["index"] = it["raw_index"]
        it["deleted"] = it["text"] in deleted_texts

    # Energy is captured twice: morning (Morning Check-in) and evening (End of Day).
    morning_energy = _extract_energy_for(daily_md, "Morning Check-in")
    evening_energy = _extract_energy_for(daily_md, "End of Day")

    # Banner state, computed here so EVERY day.html render carries it — the
    # /lock-in response used to omit day_status, so the banner fell into its
    # "not locked in" branch right after the builder locked in.
    fm = parse_frontmatter(daily_md)
    close_ready, close_ready_stale, close_ready_recheck_ms = _close_ready_freshness(fm)

    # Claude's coaching (## Coaching). While a close is running and nothing has
    # been written yet, say Claude is writing rather than show nothing.
    # close_ready is only the click, so it takes a Claude listener actually
    # attached for "writing" to be true; otherwise nothing is coming.
    listener_live = app.config.get("LISTENER_LIVE", lambda: False)()
    # The centered closing card promises a close is running, so it needs proof:
    # a live wait-done listener, or close-day itself having set close_step.
    close_running = bool(close_ready and not close_ready_stale
                         and (listener_live or fm.get("close_step")))
    coaching = parse_coaching(sections.get("Coaching"))
    if coaching["state"] == "none" and close_ready and not close_ready_stale and listener_live:
        coaching = {"state": "writing", "label": "", "blocks": []}
    coaching_progress = _coaching_progress(app.config["VAULT_PATH"], fm, today)
    # After closing: closing today offers tomorrow; closing a day you're
    # catching up on offers TODAY (closing Tuesday on Friday means you want
    # Friday, not Wednesday).
    the_day = datetime.strptime(today, "%Y-%m-%d").date()
    real_today = date.today()
    next_day = _next_day(today)
    if the_day < real_today:
        open_next_label = "Open today"
    else:
        open_next_label = "Open tomorrow" if the_day == real_today else "Open the next day"
    return {
        "today": today,
        "today_pretty": today_pretty,
        "is_today": is_today,
        "day_status": fm.get("status", ""),
        "close_ready": close_ready,
        # close-day's stage while it runs (reading / writing / seeding), for
        # the centered progress card; "seeding" also holds "Open tomorrow"
        # until tomorrow's suggestions are written.
        "close_step": fm.get("close_step", ""),
        "close_running": close_running,
        # close_ready alone means "builder clicked done" — NOT "a close is
        # running". When stale, the banner drops the spinner for a calm nudge.
        "close_ready_stale": close_ready_stale,
        "close_ready_recheck_ms": close_ready_recheck_ms,
        "closing": False,  # index() overrides from ?closing=1
        "note_md": daily_md,
        "top_3": top_3,
        "top_3_slots": top_3_slots[:3],
        "bonus": bonus,
        "bonus_slots": bonus_slots[:3],
        "bonus_text": "\n".join(b["text"] for b in bonus),
        "unplanned": unplanned,
        "morning_energy": morning_energy,
        "evening_energy": evening_energy,
        "habits_today": habits_today,
        "active_habits": habits["active"],
        "focus_blocks": [],  # Phase 2
        "stats": stats,
        "step": step,
        "plan": plan,
        "coaching": coaching,
        "coaching_progress": coaching_progress,
        "next_day": next_day.isoformat(),
        "open_next_label": open_next_label,
    }


def _detect_week_state(weekly_md: str) -> str:
    """Unified mode detection for weekly companion views.

    Uses frontmatter ``status:`` field:
      - closed    -> week-results (close-week completed)
      - confirmed -> week-command (open-week completed, locked in)
      - anything else (draft, editing, or missing) -> plan-week
    """
    fm = parse_weekly_frontmatter(weekly_md)
    status = fm.get("status", "")
    if status == "closed":
        return "week-results"
    if status == "confirmed":
        return "week-command"
    return "plan-week"


def create_app(vault_path: str) -> Flask:
    app = Flask(__name__)
    app.config["VAULT_PATH"] = Path(vault_path)
    # TEST mode is derived from the vault being served (a directory named
    # `companion-test-vault`), never passed in separately — so the TEST marker
    # is impossible to spoof off and can never lie about which data is real.
    app.config["TEST_MODE"] = is_test_vault(vault_path)

    @app.context_processor
    def _inject_test_mode():
        # Makes `test_mode` available to every template (base.html's TEST bar,
        # day.html's TEST flag) without threading it through each render call.
        return {"test_mode": app.config["TEST_MODE"]}

    @app.context_processor
    def _inject_callouts():
        # First-run tips the builder has dismissed, read fresh per render so a
        # dismissal from another tab or browser holds everywhere.
        return {"callouts_dismissed": dismissed_callouts(app.config["VAULT_PATH"])}

    app.jinja_env.globals["CLOSE_STEPS"] = CLOSE_STEPS
    # Pick up template edits on the next request without a server restart. The
    # server runs with debug=off (no auto-reloader), so without this a template
    # change is invisible until the process is restarted — the recurring "stale
    # server" gotcha. The per-request stat cost is negligible for a localhost,
    # single-user tool. Static files (CSS/JS) are always re-read from disk;
    # hard-refresh (Cmd+Shift+R) if the browser cached an old stylesheet.
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.jinja_env.auto_reload = True

    @app.before_request
    def _reject_cross_origin_posts():
        """CSRF guard. The companion binds localhost, but any web page the
        user visits can still form-POST to http://localhost:<port>/ and
        mutate the vault. Browsers attach an Origin header to cross-site
        POSTs — reject when it names a different host than the one we're
        being addressed as. Same-origin browser posts match; non-browser
        clients (curl, skills, tests) send no Origin and pass."""
        if request.method != "POST":
            return None
        origin = request.headers.get("Origin")
        if not origin:
            return None
        if urlparse(origin).netloc != request.host:
            return ("cross-origin request rejected", 403)
        return None

    subscribers: list[queue.Queue] = []
    # How often an idle /events stream writes a heartbeat. A dropped client
    # is only noticed when a write to its socket fails (the second write
    # after it left), so a gone tab frees its slot within ~2 intervals.
    app.config["SSE_HEARTBEAT_SECONDS"] = 5
    last_hashes: dict[str, str] = {}  # relpath -> sha256[:16] of last broadcast
    # Monotonic seconds of the last `wait-done` listener heartbeat (None until
    # one is seen this server lifetime). A Done/close click reads this to decide
    # whether a Claude listener is actually attached — see /listener-heartbeat.
    listener_state: dict[str, float | None] = {"last_heartbeat": None}

    def _listener_live() -> bool:
        last = listener_state["last_heartbeat"]
        return last is not None and (time.monotonic() - last) <= LISTENER_HEARTBEAT_FRESH_SECONDS

    app.config["LISTENER_LIVE"] = _listener_live   # read by _build_day_context

    def _target_date() -> str:
        """Return the target date from ?date= query param or form field, default today.

        Accepts YYYY-MM-DD format. Invalid values fall back to today.
        """
        raw = request.values.get("date", "").strip()
        if raw:
            try:
                date.fromisoformat(raw)
                return raw
            except ValueError:
                pass
        return date.today().isoformat()

    @app.route("/")
    def index():
        if not request.args.get("date", "").strip():
            # The bare address follows the day still being worked in, not the
            # calendar. Redirect, so every click on the page carries that date.
            open_day = _still_open_day(app.config["VAULT_PATH"], date.today().isoformat())
            if open_day:
                return redirect("/?" + urlencode({**request.args.to_dict(), "date": open_day}))
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        daily_md = note_path.read_text(encoding="utf-8") if note_path.exists() else ""

        # Extract sections from the Morning Check-in block
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus = _extract_bonus(morning)
        insight_reflection_text = sections.get("Insight Reflection", "").strip()
        gratitude_text = sections.get("Gratitude", "").strip()
        daily_insight_text = sections.get("Daily Insight", "").strip()
        # 2-3 sentences close-day writes FOR the companion's day-closed card,
        # so the builder gets Claude's summary without returning to the chat.
        closing_note_text = sections.get("Closing Note", "").strip()

        # User override → respected; otherwise auto-detect
        mode_override = request.args.get("mode")
        closing = request.args.get("closing") == "1"
        mode = mode_override or _detect_day_state(daily_md, top_3)
        if closing and not mode_override:
            # /close-day handshake: hard-force the closing Command Center
            # view. Without this, a note still at `status: planning` (the
            # builder never locked in) bounces to Plan-your-day mid-close.
            # An already-closed day stays read-only on Results.
            mode = "results" if mode == "results" else "command"

        ctx = _build_day_context(app, daily_md, top_3, bonus, today)
        ctx["insight_reflection_text"] = insight_reflection_text
        ctx["gratitude_text"] = gratitude_text
        ctx["daily_insight_text"] = daily_insight_text
        ctx["closing_note_text"] = closing_note_text
        ctx["mode"] = mode
        # `?closing=1` (set by /close-day when it sends the user here to mark
        # progress) swaps the Command Center's top "come back any time" banner
        # for a bottom "type done to close your day" line.
        ctx["closing"] = closing
        # day_status / close_ready come from _build_day_context.

        return render_template("day.html", **ctx)

    @app.route("/close-ready", methods=["POST"])
    def close_ready():
        """The closing banner's 'I'm done — close my day' button.

        Records that the builder finished marking their day WITHOUT claiming
        the day closed — ``status`` stays as-is ('closed' is the close pass's
        to set once it has synthesized). The `toolkit-companion wait-done
        --until close-ready` listener watches this key, so the chat session
        auto-resumes on the click instead of waiting for a typed "done".
        """
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)
        # The sweep already prepared this close: apply it here and show the
        # closed day at once. A Claude listener, if attached, wakes on
        # `status: closed` and writes only the coaching (close-day pass 2).
        fm = parse_frontmatter(note_path.read_text(encoding="utf-8"))
        prepared = (None if fm.get("status") == "closed" or fm.get("close_step")
                    else _prepared_close(app.config["VAULT_PATH"], today))
        if prepared is not None:
            _apply_prepared_close(app.config["VAULT_PATH"], note_path, today, prepared,
                                  coaching=_listener_live())
            broadcast(f"01-daily/{today}.md")
            resp = Response("")
            resp.headers["HX-Redirect"] = f"/?date={today}"
            return resp
        # Stamp WHEN the click happened so the spinner can't over-promise
        # forever: if no close completes within CLOSE_READY_STALE_SECONDS, the
        # next render falls back to the calm "nudge Claude" state.
        now_iso = datetime.now(timezone.utc).isoformat()

        def _mark(md: str) -> str:
            md = set_frontmatter(md, "close_ready", "1")
            return set_frontmatter(md, "close_ready_at", f'"{now_iso}"')

        safe_modify(note_path, _mark)
        broadcast(f"01-daily/{today}.md")
        # The click always persists close_ready (the durable path open-day /
        # close-day honor on their next run). But the spinner may only PROMISE a
        # close when a `wait-done` listener is actually attached — otherwise the
        # builder stares at "Claude is closing…" behind nothing until the 5-min
        # self-heal. If no listener heartbeat landed recently, say so now and
        # point them at the chat instead of spinning. (Enforces the click-only
        # loop server-side, so an agent that forgot to arm wait-done can't leave
        # the product looking broken.)
        if not _listener_live():
            return (
                '<div class="nsls-banner">'
                '<span class="font-medium">Claude isn\'t listening.</span> '
                "Say <code>done</code> in the Claude chat to close your day. "
                '<span class="nsls-subtle">(Your click was saved — but nothing\'s '
                "attached to pick it up right now.)</span></div>"
            )
        # Replaces the whole clicked banner (hx-target="closest .nsls-banner");
        # the twin banner instance catches up on the next SSE re-render. The
        # same template command_banner.html uses, so the two can't drift. Its
        # timer self-heals a tab left open on the bar: if no close lands within
        # the window, it re-renders into the calm state.
        banner = render_template(
            "_components/closing_status.html", close_ready_stale=False,
            close_running=True, close_step="",
            close_ready_recheck_ms=CLOSE_READY_STALE_SECONDS * 1000 + 1000)
        # The centered progress card, swapped in by id (out of band) so the
        # click shows it at once; later renders carry it from day.html.
        overlay = render_template("_components/closing_overlay.html",
                                  close_step="", oob=True)
        return banner + overlay

    @app.route("/listener-heartbeat", methods=["POST"])
    def listener_heartbeat():
        """Heartbeat pinged by ``toolkit-companion wait-done`` while it runs.

        The wait-done listener polls the daily note file (not the server), so
        the server otherwise has no way to know a Claude close-listener is
        attached. This lets it: the listener POSTs here on every poll, and a
        Done/close click checks the freshness (see /close-ready). Cheap and
        best-effort — the listener swallows failures, since the durable close
        path is the close_ready flag, not this signal."""
        listener_state["last_heartbeat"] = time.monotonic()
        return ("", 204)

    @app.route("/coaching")
    def coaching_partial():
        """Just the coaching section for ?date=, so the page can fill it in when
        Claude finishes writing without reloading the screen the builder is
        working in. `open=1` keeps it expanded if they had it open."""
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        daily_md = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        ctx = _build_day_context(app, daily_md, _extract_top_3(morning), _extract_bonus(morning), today)
        return render_template("_components/coaching.html",
                               coaching_open=request.args.get("open") == "1", **ctx)

    @app.route("/callouts/dismiss", methods=["POST"])
    def callouts_dismiss():
        """A first-run tip's "Got it" (one id) or "Hide these tips" (several).

        Stored in the companion's own state file, not browser storage, so a
        dismissed tip stays gone across restarts and browsers. Nothing in the
        daily note changes, so nothing is broadcast."""
        ids = request.form.getlist("id")
        if not ids or len(ids) > 20 or not all(CALLOUT_ID_RE.match(i) for i in ids):
            return ("bad tip id", 400)
        dismiss_callouts(app.config["VAULT_PATH"], ids)
        return ("", 204)

    def _week_of() -> str:
        """Return the week identifier from ?week= query param or derive from target date."""
        week_param = request.values.get("week", "").strip()
        if week_param:
            return week_param
        y, w, _ = date.fromisoformat(_target_date()).isocalendar()
        return f"{y}-W{w:02d}"

    @app.route("/week")
    def week():
        week_of = _week_of()
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        week_md = path.read_text(encoding="utf-8") if path.exists() else ""

        mode_override = request.args.get("mode")
        auto_mode = _detect_week_state(week_md)
        # week-review override is respected UNLESS status: closed (auto-detect wins)
        if mode_override == "week-review" and auto_mode != "week-results":
            mode = "week-review"
        else:
            mode = mode_override or auto_mode

        # Parse weekly note content
        fm = parse_weekly_frontmatter(week_md)
        sections = parse_weekly_note_sections(week_md)
        stack_rank = parse_stack_rank_table(week_md)
        top_3 = parse_week_top_3(week_md)

        # Pad top_3 to 3 slots for the template
        top_3_slots = list(top_3) + [{"text": "", "checked": False}] * max(0, 3 - len(top_3))

        # Previous week data for plan-week step 1
        prev_week_md = ""
        prev_sections: dict = {}
        prev_top_3: list = []
        if mode == "plan-week":
            # Try to find the previous week's note
            try:
                y = int(week_of[:4])
                w = int(week_of.split("W")[1])
                if w > 1:
                    prev_key = f"{y}-W{w - 1:02d}"
                else:
                    prev_key = f"{y - 1}-W52"
                prev_path = app.config["VAULT_PATH"] / "02-weekly" / f"{prev_key}.md"
                if prev_path.exists():
                    prev_week_md = prev_path.read_text(encoding="utf-8")
                    prev_sections = parse_weekly_note_sections(prev_week_md)
                    prev_top_3 = parse_week_top_3(prev_week_md)
            except (ValueError, IndexError):
                pass

        # Mode badge text
        week_mode = fm.get("mode", "")
        mode_labels = {
            "push-to-build": "Push-to-build",
            "push-to-close": "Push-to-close",
            "protect": "Protect",
        }
        mode_badge = mode_labels.get(week_mode, week_mode.replace("-", " ").title() if week_mode else "")

        ctx = {
            "week_md": week_md,
            "week_of": week_of,
            "mode": mode,
            "fm": fm,
            "sections": sections,
            "stack_rank": stack_rank,
            "top_3": top_3,
            "top_3_slots": top_3_slots[:3],
            "week_mode": week_mode,
            "mode_badge": mode_badge,
            "prev_week_md": prev_week_md,
            "prev_sections": prev_sections,
            "prev_top_3": prev_top_3,
        }
        return render_template("week.html", **ctx)

    @app.route("/streaks")
    def streaks():
        habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
        log_path = app.config["VAULT_PATH"] / "30-habits" / "log.md"
        habits = (
            parse_habits(habits_path.read_text(encoding="utf-8"))
            if habits_path.exists()
            else {"active": [], "archived": []}
        )
        log = parse_log(log_path.read_text(encoding="utf-8")) if log_path.exists() else []

        today = date.fromisoformat(_target_date())
        rows = []
        for h in habits["active"]:
            habit_log = [
                DayResult(d["date"], d["ticks"].get(h["id"], 0.0))
                for d in log
                if h["id"] in d["ticks"]
            ]
            cells = []
            for i in range(29, -1, -1):
                day = (today - timedelta(days=i)).isoformat()
                pct = next(
                    (d["ticks"].get(h["id"]) for d in log if d["date"] == day),
                    None,
                )
                cells.append({"date": day, "percent": pct})
            concern = compute_concern(habit_log, today.isoformat())
            rows.append({
                "habit": h,
                "streak_days": streak_days(habit_log, today.isoformat()),
                "concern": concern,
                "status": status_for(concern),
                "cells": cells,
            })
        return render_template("streaks.html", today=today.isoformat(), rows=rows)

    @app.route("/lock-in", methods=["POST"])
    def lock_in():
        """Transition the view from Coach Cards to the next state.

        This is the explicit save moment for the day's lifecycle status:
        the morning "Lock in →" commits ``status: active`` and the evening
        "Done" commits ``status: closed``. The status is the contract both the
        web companion and the cowork artifact read to pick a mode, so we write
        it once here rather than inferring it from section presence.
        """
        phase = request.form.get("phase", "morning")
        target_mode = "command" if phase == "morning" else "results"
        target_status = "active" if phase == "morning" else "closed"

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if note_path.exists():
            safe_modify(note_path, lambda md: set_frontmatter(md, "status", target_status))
            broadcast(f"01-daily/{today}.md")
        daily_md = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus = _extract_bonus(morning)

        ctx = _build_day_context(app, daily_md, top_3, bonus, today)
        ctx["insight_reflection_text"] = sections.get("Insight Reflection", "").strip()
        ctx["gratitude_text"] = sections.get("Gratitude", "").strip()
        ctx["daily_insight_text"] = sections.get("Daily Insight", "").strip()
        ctx["closing_note_text"] = sections.get("Closing Note", "").strip()
        ctx["mode"] = target_mode
        return render_template("day.html", **ctx)

    @app.route("/events")
    def events():
        if len(subscribers) >= 10:
            return ("too many subscribers", 429)
        q: queue.Queue = queue.Queue()
        subscribers.append(q)
        heartbeat = app.config["SSE_HEARTBEAT_SECONDS"]

        def stream():
            try:
                # Flush a greeting immediately. Without any bytes, werkzeug
                # never sends the response headers while the generator blocks
                # on q.get(), so the browser's EventSource never fires `open`
                # — and the client's reconnected-after-restart reload (which
                # rescues stale tabs) never triggers. An SSE comment line is
                # invisible to onmessage.
                yield ": connected\n\n"
                while True:
                    try:
                        msg = q.get(timeout=heartbeat)
                    except queue.Empty:
                        # A reload drops this stream without telling us, and
                        # werkzeug only closes the generator (running the
                        # finally below) when a write fails. Waiting for the
                        # next broadcast to make that write meant reloads
                        # with no edits leaked slots until the cap above
                        # answered 429. The comment is ignored by onmessage.
                        yield ": ping\n\n"
                        continue
                    yield f"data: {msg}\n\n"
            finally:
                try:
                    subscribers.remove(q)
                except ValueError:
                    pass

        return Response(stream_with_context(stream()), mimetype="text/event-stream")

    def broadcast(relpath: str) -> None:
        # Content-hash dedup: skip if the file's content hasn't changed since
        # the last broadcast. Prevents iCloud-echo reload storms when the
        # same write propagates back through sync.
        full_path = app.config["VAULT_PATH"] / relpath
        try:
            data = full_path.read_bytes()
        except FileNotFoundError:
            return
        digest = hashlib.sha256(data).hexdigest()[:16]
        if last_hashes.get(relpath) == digest:
            return
        last_hashes[relpath] = digest
        dead: list[queue.Queue] = []
        for q in list(subscribers):
            try:
                q.put_nowait(relpath)
            except queue.Full:
                dead.append(q)
        for q in dead:
            try:
                subscribers.remove(q)
            except ValueError:
                pass

    app.config["BROADCAST"] = broadcast

    @app.route("/tick", methods=["POST"])
    def tick():
        habit_id = request.form.get("habit_id", "").strip()
        if not HABIT_ID_RE.fullmatch(habit_id):
            return ("invalid habit_id", 400)
        try:
            percent = float(request.form.get("percent", ""))
        except ValueError:
            return ("invalid percent", 400)
        if percent not in (0.0, 0.5, 1.0):
            return ("percent must be 0.0 / 0.5 / 1.0", 400)

        # Only ids declared in habits.md's Active list may enter log.md — a
        # stray programmatic POST must not mint phantom habits (they'd grow
        # streaks and corrupt close-day's Step 3.5 reconciliation).
        habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
        habits = (
            parse_habits(habits_path.read_text(encoding="utf-8"))
            if habits_path.exists()
            else {"active": [], "archived": []}
        )
        if not any(h["id"] == habit_id for h in habits["active"]):
            return ("unknown habit_id — not an active habit in habits.md", 400)

        today = _target_date()
        log_path = app.config["VAULT_PATH"] / "30-habits" / "log.md"

        def merge(existing: str) -> str:
            rows = parse_log(existing)
            today_ticks = next(
                (r["ticks"] for r in rows if r["date"] == today), {}
            )
            today_ticks[habit_id] = percent
            return append_day_to_log(existing, today, today_ticks)

        safe_modify(log_path, merge)
        broadcast("30-habits/log.md")
        return render_template(
            "_components/habit_row.html",
            h=_habit_state_for(app, habit_id, today, percent),
        )

    @app.route("/toggle", methods=["POST"])
    def toggle():
        try:
            section, index = validate_toggle(request.form)
        except ValueError as e:
            return (str(e), 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)

        heading = "### My Top 3" if section == "top_3" else "### Bonus"

        def toggle_in_section(existing: str) -> str:
            return _toggle_nth_checkbox(existing, heading, index)

        safe_modify(note_path, toggle_in_section)
        broadcast(f"01-daily/{today}.md")
        return ("", 204)

    @app.route("/save", methods=["POST"])
    def save():
        try:
            section, content = validate_save(request.form)
        except ValueError as e:
            return (str(e), 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)

        def replace_section(existing: str) -> str:
            return _replace_section_body(existing, section, content)

        safe_modify(note_path, replace_section)
        broadcast(f"01-daily/{today}.md")
        return ("", 204)

    def _render_bonus_list(today: str, focus_add: bool = False):
        """Re-render just the bonus list partial (id=bonus-list) for the
        add/delete flows, leaving the Top 3 inputs untouched. When focus_add
        is set, the partial includes a one-shot script that focuses the empty
        'add' input after the swap, so the user can keep typing items without
        Tab/Enter dumping focus onto the Reset button."""
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        daily_md = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus_items = _extract_bonus(morning)
        plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today, top_3, bonus_items)
        return render_template("_components/bonus_list.html", plan=plan, focus_add=focus_add)

    @app.route("/set-top-3", methods=["POST"])
    def set_top_3():
        # Save silently (204, no DOM swap) — re-rendering the form mid-typing
        # destroyed focus and wiped the field the user had tabbed into.
        return _set_morning_item("### My Top 3", "top_3", rerender_partial=False)

    @app.route("/set-bonus", methods=["POST"])
    def set_bonus():
        # Existing bonus inputs save with hx-swap="none" and ignore this body;
        # the trailing "add" input targets #bonus-list to surface a fresh slot.
        # Bonus takes the /set-unplanned bound: the drag UI adds Bonus tasks
        # freely, so an eleventh one must stay renamable.
        resp = _set_morning_item("### Bonus", "bonus", rerender_partial=False, max_index=99)
        if isinstance(resp, tuple) and resp[1] != 204:
            return resp  # validation error — pass through
        # Refocus the fresh add slot whenever this render REPLACES the list —
        # i.e. the request came from the trailing "add" input (add=1), the only
        # source that swaps #bonus-list (existing rows save with hx-swap="none"
        # and discard this body, so a stray focus script on them is harmless).
        # Keying off an explicit flag, not the old `idx + 1 == count` arithmetic,
        # refocuses reliably: the count match dropped focus onto Done under
        # Chrome's change + keyup[Enter] double-fire and when appending past the
        # end — the exact "Enter jumps to Done" bug.
        focus_add = request.form.get("add") == "1"
        return _render_bonus_list(_target_date(), focus_add=focus_add)

    @app.route("/add-bonus", methods=["POST"])
    def add_bonus():
        """Append a new Bonus item from the Command Center and re-render the
        Command Center's bonus task list (id=tasklist-bonus). Distinct from
        /set-bonus, which re-renders the coach-morning plan partial."""
        text = request.form.get("text", "").rstrip()
        if not text:
            return ("", 204)  # empty add — nothing to do
        if "\n" in text or "\r" in text or len(text) > _MAX_TASK_TEXT:
            return (f"text must be a single line ≤{_MAX_TASK_TEXT} chars", 400)
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        _ensure_daily_note_scaffold(note_path)

        def update(existing: str) -> str:
            # Append after the last RAW list row (blank slots included) —
            # counting only non-empty items would overwrite the row after a
            # blank slot instead of appending.
            count = _count_section_list_rows(existing, "### Bonus")
            return _set_nth_item_text(existing, "### Bonus", count, text)

        safe_modify(note_path, update)
        broadcast(f"01-daily/{today}.md")
        return _render_task_table(today)

    @app.route("/delete-bonus", methods=["POST"])
    def delete_bonus():
        """Remove a bonus item by index and re-render the plan partial."""
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)

        def remove(existing: str) -> str:
            lines = existing.splitlines()
            # Locate the bonus section's list-item line numbers in order.
            in_section = False
            item_lines: list[int] = []
            for i, line in enumerate(lines):
                if line.strip() == "### Bonus":
                    in_section = True
                    continue
                if in_section and (line.startswith("### ") or line.startswith("## ")):
                    break
                if in_section and _LIST_ITEM_RE.match(line):
                    item_lines.append(i)
            if index < 0 or index >= len(item_lines):
                return existing  # nothing to delete
            del lines[item_lines[index]]
            # Renumber ALL surviving numbered items in the section from 1 (the
            # old loop started at the deletion point, leaving duplicate ordinals
            # like "1. A / 1. C" when deleting anything but the first item).
            in_section = False
            n = 0
            for j, line in enumerate(lines):
                if line.strip() == "### Bonus":
                    in_section = True
                    continue
                if in_section and (line.startswith("### ") or line.startswith("## ")):
                    break
                if in_section and _LIST_ITEM_RE.match(line):
                    prefix_m = re.match(r"^(\s*)(\d+\.|-)\s+", line)
                    if prefix_m and prefix_m.group(2) != "-":
                        rest = line[prefix_m.end():]
                        lines[j] = f"{n + 1}. {rest}"
                    n += 1
            return "\n".join(lines) + ("\n" if existing.endswith("\n") else "")

        safe_modify(note_path, remove)
        broadcast(f"01-daily/{today}.md")
        return _render_bonus_list(today)

    def _render_unplanned(today: str):
        """Render the unplanned-section partial with fresh indices."""
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        daily_md = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        morning = parse_daily_note_sections(daily_md).get("Morning Check-in", "")
        unplanned = _extract_unplanned(morning)
        return render_template("_components/unplanned_section.html", unplanned=unplanned)

    @app.route("/set-unplanned", methods=["POST"])
    def set_unplanned():
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)
        if index < 0 or index > 99:
            return ("index out of bounds", 400)
        text = request.form.get("text", "").rstrip()
        if "\n" in text or "\r" in text or len(text) > _MAX_TASK_TEXT:
            return (f"text must be a single line ≤{_MAX_TASK_TEXT} chars", 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        _ensure_daily_note_scaffold(note_path)
        safe_modify(note_path, lambda md: _set_nth_item_text(md, "### Unplanned", index, text))
        broadcast(f"01-daily/{today}.md")
        # Return the refreshed partial so the blank input's index advances and
        # a new empty slot appears — prevents the stale-index overwrite bug.
        return _render_unplanned(today)

    @app.route("/delete-unplanned", methods=["POST"])
    def delete_unplanned():
        """Remove an unplanned item by index."""
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)

        def remove(existing: str) -> str:
            lines = existing.splitlines()
            in_section = False
            seen = 0
            for i, line in enumerate(lines):
                if line.strip() == "### Unplanned":
                    in_section = True
                    continue
                if in_section and (line.startswith("### ") or line.startswith("## ")):
                    break
                if in_section and _LIST_ITEM_RE.match(line):
                    if seen == index:
                        del lines[i]
                        # Renumber remaining items
                        remaining_idx = 0
                        for j in range(i, len(lines)):
                            if lines[j].startswith("### ") or lines[j].startswith("## "):
                                break
                            m = _LIST_ITEM_RE.match(lines[j])
                            if m:
                                prefix_m = re.match(r"^(\s*)(\d+\.|-)\s+", lines[j])
                                if prefix_m and prefix_m.group(2) != "-":
                                    rest = lines[j][prefix_m.end():]
                                    lines[j] = f"{remaining_idx + 1}. {rest}"
                                remaining_idx += 1
                        break
                    seen += 1
            return "\n".join(lines) + ("\n" if existing.endswith("\n") else "")

        safe_modify(note_path, remove)
        broadcast(f"01-daily/{today}.md")
        return _render_unplanned(today)

    @app.route("/set-energy", methods=["POST"])
    def set_energy():
        """Set the energy level. ``when`` picks the section:
        morning -> Morning Check-in, evening -> End of Day. Default morning
        (the Command Center captures the day's energy)."""
        level = request.form.get("level", "").strip().lower()
        if level not in ("low", "medium", "high"):
            return ("level must be low/medium/high", 400)
        when = request.form.get("when", "morning").strip().lower()
        section_name = _ENERGY_SECTIONS.get(when)
        if section_name is None:
            return ("when must be morning/evening", 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        _ensure_daily_note_scaffold(note_path)

        safe_modify(note_path, lambda md: _set_energy_in_section(md, section_name, level))
        broadcast(f"01-daily/{today}.md")
        # Re-render just this energy row so the selected level highlights instantly.
        label = ("Energy — beginning of day" if when == "morning"
                 else "Energy — end of day")
        return render_template(
            "_components/energy_row.html", when=when, label=label, value=level
        )

    _TASK_HEADINGS = {"top_3": "### My Top 3", "bonus": "### Bonus"}

    def _render_task_table(today: str):
        """Re-render the whole Command Center task table (Top 3 + Bonus).

        Controls swap the entire <table id="task-table">. Returning a bare
        <tbody> fragment made HTMX/the browser mangle the rows (table elements
        parsed outside a <table> context get stripped), collapsing the layout
        after the first click.
        """
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        daily_md = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        morning = parse_daily_note_sections(daily_md).get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus = _extract_bonus(morning)
        deleted = _extract_subsection_items(morning, "Deleted")
        for it in top_3 + bonus:
            it["index"] = it["raw_index"]
            it["deleted"] = it["text"] in deleted
        return render_template(
            "_components/task_table.html", top_3=top_3, bonus=bonus,
            swap_oob=True,  # also refresh the "≈ Xh planned today" header total
        )

    @app.route("/set-progress", methods=["POST"])
    def set_progress():
        section = request.form.get("section", "").strip()
        heading = _TASK_HEADINGS.get(section)
        if heading is None:
            return ("invalid section", 400)
        try:
            index = int(request.form.get("index", ""))
            level = int(request.form.get("level", ""))
        except (TypeError, ValueError):
            return ("invalid index/level", 400)
        if index < 0:
            return ("invalid index", 400)
        if level not in _VALID_PROGRESS:
            return (f"level must be one of {_VALID_PROGRESS}", 400)
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)

        def update(md: str) -> str:
            morning = parse_daily_note_sections(md).get("Morning Check-in", "")
            items = (_extract_top_3(morning) if section == "top_3"
                     else _extract_bonus(morning))
            # `index` is a raw row index; look the item up by raw_index (the
            # extracted list is compacted — blank rows are filtered out).
            current = next((i for i in items if i["raw_index"] == index), None)
            # Clicking the already-active level toggles it back to 0 (so 100% is
            # un-clickable-off — fixes "I can't unclick 100").
            target = 0 if (current is not None and current["progress"] == level) else level
            return _set_nth_progress(md, heading, index, target)

        safe_modify(note_path, update)
        broadcast(f"01-daily/{today}.md")
        return _render_task_table(today)

    @app.route("/set-estimate", methods=["POST"])
    def set_estimate():
        """Set/clear a task's estimated hours (timeboxing). Blank/0 clears it."""
        section = request.form.get("section", "").strip()
        heading = _TASK_HEADINGS.get(section)
        if heading is None:
            return ("invalid section", 400)
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)
        if index < 0:
            return ("invalid index", 400)
        raw = (request.form.get("hours", "") or "").strip()
        if raw in ("", "-"):
            hours: float | None = None
        else:
            try:
                hours = float(raw)
            except ValueError:
                return ("hours must be a number", 400)
            # float() accepts "nan"/"inf"; NaN passes every comparison below
            # and would write an unparseable <!--e:nan--> marker.
            if not math.isfinite(hours) or hours < 0 or hours > 24:
                return ("hours must be between 0 and 24", 400)
            if hours == 0:
                hours = None
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)
        safe_modify(note_path, lambda md: _set_nth_est(md, heading, index, hours))
        broadcast(f"01-daily/{today}.md")
        return _render_task_table(today)

    @app.route("/delete-task", methods=["POST"])
    def delete_task():
        """Toggle a reversible 'marked for deletion' flag on the Nth task.

        Does NOT remove the row — clicking ✕ turns it red (marked); clicking
        again un-marks it. The item stays visible so a mis-click is recoverable.
        close-day skips items left in `### Deleted`. Progress and deletion are
        independent — an item can carry a % AND be marked for deletion.
        """
        section = request.form.get("section", "").strip()
        heading = _TASK_HEADINGS.get(section)
        if heading is None:
            return ("invalid section", 400)
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)
        if index < 0:
            return ("invalid index", 400)
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("today's note not found", 404)

        def update(md: str) -> str:
            morning = parse_daily_note_sections(md).get("Morning Check-in", "")
            items = (_extract_top_3(morning) if section == "top_3"
                     else _extract_bonus(morning))
            item = next((i for i in items if i["raw_index"] == index), None)
            if item is None:
                return md
            text = item["text"]
            if text in _extract_subsection_items(morning, "Deleted"):
                return _remove_from_subsection(md, "Deleted", text)
            return _add_to_subsection(md, "Deleted", text)

        safe_modify(note_path, update)
        broadcast(f"01-daily/{today}.md")
        return _render_task_table(today)

    @app.route("/move-item", methods=["POST"])
    def move_item():
        """Drag-and-drop: move a task into Top 3 or Bonus at a position.

        Used by both Plan-your-day (view=plan, also for typing a new priority
        into an empty Top 3 slot) and the Command Center (view=command); each
        gets its own partial back. See _move_task for the rules.
        """
        text = (request.form.get("text") or "").strip()
        to = (request.form.get("to") or "").strip()
        view = (request.form.get("view") or "plan").strip()
        if to not in _TASK_HEADINGS:
            return ("invalid destination", 400)
        if view not in ("plan", "command"):
            return ("invalid view", 400)
        if not text or "\n" in text or "\r" in text or len(text) > _MAX_TASK_TEXT:
            return (f"That line is empty or longer than {_MAX_TASK_TEXT} characters", 400)
        position: int | None = None
        pos_raw = (request.form.get("position") or "").strip()
        if pos_raw:
            try:
                position = int(pos_raw)
            except ValueError:
                return ("invalid position", 400)
            if position < 0 or position > 99:
                return ("invalid position", 400)
        est: float | None = None
        est_raw = (request.form.get("est") or "").strip()
        if est_raw:
            try:
                est = float(est_raw)
            except ValueError:
                return ("est must be a number", 400)
            if not math.isfinite(est) or est <= 0 or est > 24:
                est = None  # bad carried value — move the task, drop the estimate

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        _ensure_daily_note_scaffold(note_path)
        from_lane = (request.form.get("from") or "").strip() or None

        def lane_titles() -> tuple[list[str], list[str]]:
            md = note_path.read_text(encoding="utf-8")
            morning = parse_daily_note_sections(md).get("Morning Check-in", "")
            return ([t["text"] for t in _extract_top_3(morning)],
                    [b["text"] for b in _extract_bonus(morning)])

        top3_before, bonus_before = lane_titles()
        if to == "top_3" and position is None and request.form.get("add") == "1":
            # A typed task added to Top 3 must land IN Top 3: take the last
            # slot when it's full, so the old #3 is the one pushed to Bonus.
            position = min(len(top3_before), 2)
        safe_modify(note_path, lambda md: _move_task(md, text, to, position, est, from_lane))
        broadcast(f"01-daily/{today}.md")
        if view == "command":
            table = _render_task_table(today)
            if request.form.get("add") != "1":
                return table
            # The Add an item panel: confirm where it landed, and name the
            # task a full Top 3 pushed down to Bonus to make room.
            top3_after = lane_titles()[0]
            bumped = [t for t in top3_before if t != text and t not in top3_after]
            # A title already on today's list is moved, not duplicated — say so.
            moved = text in top3_before or text in bonus_before
            return table + render_template(
                "_components/add_item_status.html", text=text, to=to, bumped=bumped, moved=moved)
        daily_md = note_path.read_text(encoding="utf-8")
        morning = parse_daily_note_sections(daily_md).get("Morning Check-in", "")
        plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today,
                                   _extract_top_3(morning), _extract_bonus(morning))
        # add=1: the Bonus add box sent it — refocus the fresh box after the swap.
        return render_template("_components/plan_your_day.html", plan=plan,
                               focus_add=request.form.get("add") == "1")

    @app.route("/add-bonus-slot", methods=["POST"])
    def add_bonus_slot():
        """Re-render the plan partial — the template always shows one empty
        slot at the end, so this is effectively a no-op that just re-renders."""
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        daily_md = note_path.read_text(encoding="utf-8") if note_path.exists() else ""
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus_items = _extract_bonus(morning)
        plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today, top_3, bonus_items)
        return render_template("_components/plan_your_day.html", plan=plan)

    @app.route("/reset-plan", methods=["POST"])
    def reset_plan():
        """Reset Top 3, Bonus, Dismissed, and Deferred back to empty scaffold."""
        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        if not note_path.exists():
            return ("no note to reset", 404)

        def reset(existing: str) -> str:
            # Clear Top 3 items
            for heading in ("### My Top 3", "### Bonus", "### Done", "### Deleted",
                            "### Deferred", "### Dismissed", "### Unplanned"):
                lines = existing.splitlines()
                section_start = None
                section_end = len(lines)
                for i, line in enumerate(lines):
                    if line.strip() == heading:
                        section_start = i
                        continue
                    if section_start is not None and (line.startswith("### ") or line.startswith("## ")):
                        section_end = i
                        break
                if section_start is not None:
                    if heading == "### My Top 3":
                        replacement = [heading, "1. [ ]", "2. [ ]", "3. [ ]", ""]
                    elif heading == "### Bonus":
                        replacement = [heading, ""]
                    else:  # Dismissed / Deferred — remove entirely
                        replacement = []
                    existing = "\n".join(lines[:section_start] + replacement + lines[section_end:])
                    if not existing.endswith("\n"):
                        existing += "\n"
            # Resetting the plan returns the day to the morning planning state.
            existing = set_frontmatter(existing, "status", "planning")
            return existing

        safe_modify(note_path, reset)
        broadcast(f"01-daily/{today}.md")

        daily_md = note_path.read_text(encoding="utf-8")
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus_items = _extract_bonus(morning)
        plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today, top_3, bonus_items)
        return render_template("_components/plan_your_day.html", plan=plan)

    @app.route("/empty")
    def empty():
        """Return an empty body. Used as the target of Cancel buttons that
        want to clear a slot without server-side state changes."""
        return ""

    @app.route("/plan-action", methods=["POST"])
    def plan_action():
        """Handle a Plan-Your-Day suggestion-row action: pri / bonus / done.

        Returns the freshly-rendered plan_your_day.html partial for HTMX swap.
        """
        action = (request.form.get("action") or "").strip().lower()
        text = (request.form.get("text") or "").strip()
        if action not in {"pri", "bonus", "done", "delete", "defer"}:
            return ("invalid action", 400)
        if not text or "\n" in text or "\r" in text or len(text) > _MAX_TASK_TEXT:
            return (f"That line is empty or longer than {_MAX_TASK_TEXT} characters", 400)
        # Carried time estimate (suggestion rows pass the prior day's remaining
        # estimate) — pre-fills the taken item's estimate field.
        est_raw = (request.form.get("est") or "").strip()
        est: float | None = None
        if est_raw:
            try:
                est = float(est_raw)
            except ValueError:
                return ("est must be a number", 400)
            if not math.isfinite(est) or est <= 0 or est > 24:
                est = None  # bad carried value — take the item, drop the estimate

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        _ensure_daily_note_scaffold(note_path)

        def update(existing: str) -> str:
            sections = parse_daily_note_sections(existing)
            morning = sections.get("Morning Check-in", "")
            top_3 = _extract_top_3(morning)
            bonus_items = _extract_bonus(morning)

            # Done / Delete / Defer are mutually-exclusive dispositions, each in
            # its own subsection. Clicking the active one untoggles it; clicking
            # a different one moves the item (clears the others first).
            DISPOSITIONS = {"done": "Done", "delete": "Deleted", "defer": "Deferred"}
            if action in DISPOSITIONS:
                m = parse_daily_note_sections(existing).get("Morning Check-in", "")
                current = {
                    act: text in _extract_subsection_items(m, head)
                    for act, head in DISPOSITIONS.items()
                }
                # Legacy: items in `### Dismissed` count as Done.
                if text in _extract_subsection_items(m, "Dismissed"):
                    existing = _remove_from_subsection(existing, "Dismissed", text)
                    current["done"] = True
                if current[action]:
                    # Untoggle: remove from its section.
                    return _remove_from_subsection(existing, DISPOSITIONS[action], text)
                # Clear any other disposition, then set this one.
                for act, head in DISPOSITIONS.items():
                    if current[act]:
                        existing = _remove_from_subsection(existing, head, text)
                # A dispositioned item is no longer a live priority — vacate any
                # Top 3 / Bonus slot it occupies so it doesn't show in both.
                # raw_index, not the compacted position: a blank slot above the
                # item would otherwise shift the write onto the wrong row.
                for t in top_3:
                    if t.get("text") == text:
                        existing = _set_nth_item_text(existing, "### My Top 3", t["raw_index"], "")
                for b in bonus_items:
                    if b.get("text") == text:
                        existing = _set_nth_item_text(existing, "### Bonus", b["raw_index"], "")
                return _add_to_subsection(existing, DISPOSITIONS[action], text)

            # If the suggestion already sits in Top 3 / Bonus and the user
            # clicked the same column again, treat it as "untake" — clear it.
            for t in top_3:
                if t.get("text") == text:
                    i = t["raw_index"]
                    if action == "pri":
                        return _set_nth_item_text(existing, "### My Top 3", i, "")
                    existing = _set_nth_item_text(existing, "### My Top 3", i, "")
                    break
            for b in bonus_items:
                if b.get("text") == text:
                    i = b["raw_index"]
                    if action == "bonus":
                        return _set_nth_item_text(existing, "### Bonus", i, "")
                    existing = _set_nth_item_text(existing, "### Bonus", i, "")
                    break

            # Re-read state after any clears so we pick the right empty slot.
            sections = parse_daily_note_sections(existing)
            morning = sections.get("Morning Check-in", "")
            top_3 = _extract_top_3(morning)
            bonus_items = _extract_bonus(morning)

            def _place(md: str, heading: str, i: int) -> str:
                """Write the item text and its carried estimate at slot i."""
                md = _set_nth_item_text(md, heading, i, text)
                return _set_nth_est(md, heading, i, est) if est else md

            if action == "pri":
                # Use _extract_numbered_checkbox_list with empty items to find
                # the first empty slot in the raw markdown (not the filtered
                # list which skips blanks and would miss cleared slots).
                raw_items = _extract_numbered_checkbox_list_raw(morning, "### My Top 3")
                for i in range(min(3, len(raw_items))):
                    if not raw_items[i].get("text"):
                        return _place(existing, "### My Top 3", i)
                # All 3 slots occupied — try appending if < 3 raw items
                if len(raw_items) < 3:
                    return _place(existing, "### My Top 3", len(raw_items))
                return existing  # Top 3 full; client respects the disabled attr.
            if action == "bonus":
                for i, b in enumerate(bonus_items):
                    if not b.get("text"):
                        return _place(existing, "### Bonus", i)
                return _place(existing, "### Bonus", len(bonus_items))
            return existing

        safe_modify(note_path, update)
        broadcast(f"01-daily/{today}.md")

        # Re-render the partial with fresh state for HTMX swap.
        daily_md = note_path.read_text(encoding="utf-8")
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus_items = _extract_bonus(morning)
        plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today, top_3, bonus_items)
        return render_template("_components/plan_your_day.html", plan=plan)

    @app.route("/set-suggestion", methods=["POST"])
    def set_suggestion():
        """Retitle a suggestion on Plan-your-day, in today's note.

        Only lines under today's `### AI Suggested: …` headings can be edited
        here; a carry-over read from an earlier day's note has no line to
        change. Returns the plan partial, so every card posts its new title.
        """
        old = (request.form.get("old") or "").strip()
        new = (request.form.get("text") or "").strip()
        if "\n" in new or "\r" in new:
            return ("text must be a single line", 400)
        # A spaced dash starts the hidden context on a suggestion line, so a
        # title typed with one would lose its tail on the next read.
        new = re.sub(r"\s+[—–-]\s+", ", ", new)
        # Clean until it stops changing, so the title reads back from the note
        # exactly as stored (a `[[link]]` loses one bracket pair per read) and
        # a done / deferred mark still matches it.
        for _ in range(5):
            cleaned = _clean_ai_item(new)
            if cleaned == new:
                break
            new = cleaned
        if not old or not new or len(new) > _MAX_TASK_TEXT:
            return (f"That line is empty or longer than {_MAX_TASK_TEXT} characters", 400)
        if new.lower().startswith(("item ", "highest-impact item", "task")):
            return ("A suggestion can't start with \"task\" or \"item\": the page hides those lines.", 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        _ensure_daily_note_scaffold(note_path)
        found = {"ok": old == new, "clash": False}

        def update(existing: str) -> str:
            if old == new:
                return existing
            morning = parse_daily_note_sections(existing).get("Morning Check-in", "")
            # A title the page would fold into another row, or bury as already
            # dealt with this week, would save and then vanish: refuse it.
            new_key, old_key = _norm_suggestion(new), _norm_suggestion(old)
            others = {_norm_suggestion(i["text"]) for i in _extract_ai_suggestions(morning)} - {old_key}
            # A task already in Top 3 or Bonus under that title would swallow
            # the suggestion: the page would show it as taken.
            others |= {_norm_suggestion(t["text"]) for t in
                       _extract_top_3(morning) + _extract_bonus(morning) if t.get("text")}
            marked = set()
            for head in ("Done", "Deleted", "Deferred", "Dismissed"):
                marked |= {_norm_suggestion(t) for t in _extract_subsection_items(morning, head)}
            if new_key != old_key and (
                    new_key in others or new_key in marked - {old_key}
                    or new_key in _recent_dispositions(app.config["VAULT_PATH"], today)):
                found["clash"] = True
                return existing
            md, ok = _rename_ai_suggestion(existing, old, new)
            if not ok:
                return existing
            found["ok"] = True
            # A row marked done / deferred / deleted is matched by its exact
            # text, so the mark follows the new title.
            for head in ("Done", "Deleted", "Deferred", "Dismissed"):
                if old in _extract_subsection_items(morning, head):
                    md = _remove_from_subsection(md, head, old)
                    md = _add_to_subsection(md, head, new)
            # Its priority tag is found by title too, so the tag follows.
            return _retitle_serves_line(md, old, new)

        safe_modify(note_path, update)
        if found["clash"]:
            return ("Another task already has that title, or one like it was "
                    "finished this week or deleted before.", 409)
        if not found["ok"]:
            return ("This one can't be edited here. Put it in Top 3 or Bonus, "
                    "then rename it.", 409)
        broadcast(f"01-daily/{today}.md")
        daily_md = note_path.read_text(encoding="utf-8")
        morning = parse_daily_note_sections(daily_md).get("Morning Check-in", "")
        plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today,
                                   _extract_top_3(morning), _extract_bonus(morning))
        return render_template("_components/plan_your_day.html", plan=plan)

    def _set_morning_item(heading: str, broadcast_label: str, rerender_partial: bool = False,
                          max_index: int = 9):
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)
        if index < 0 or index > max_index:
            return ("index out of bounds", 400)
        text = request.form.get("text", "").rstrip()
        if "\n" in text or "\r" in text or len(text) > _MAX_TASK_TEXT:
            return (f"text must be a single line ≤{_MAX_TASK_TEXT} chars", 400)

        today = _target_date()
        note_path = app.config["VAULT_PATH"] / "01-daily" / f"{today}.md"
        _ensure_daily_note_scaffold(note_path)

        def update(existing: str) -> str:
            return _set_nth_item_text(existing, heading, index, text)

        safe_modify(note_path, update)
        broadcast(f"01-daily/{today}.md")
        if not rerender_partial:
            return ("", 204)

        # Return the freshly-rendered plan_your_day partial so the input
        # indices advance and a new empty Bonus slot appears as items pile up.
        daily_md = note_path.read_text(encoding="utf-8")
        sections = parse_daily_note_sections(daily_md)
        morning = sections.get("Morning Check-in", "")
        top_3 = _extract_top_3(morning)
        bonus_items = _extract_bonus(morning)
        plan = _build_plan_context(daily_md, app.config["VAULT_PATH"], today, top_3, bonus_items)
        return render_template("_components/plan_your_day.html", plan=plan)

    def _get_active_habits():
        habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
        if habits_path.exists():
            return parse_habits(habits_path.read_text(encoding="utf-8"))["active"]
        return []

    @app.route("/add-habit-form")
    def add_habit_form():
        return render_template("_components/add_habit_form.html",
                               habits=_get_active_habits())

    @app.route("/manage-habits")
    def manage_habits():
        return render_template("_components/add_habit_form.html",
                               habits=_get_active_habits())

    @app.route("/habit", methods=["POST"])
    def add_habit():
        habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
        existing_md = habits_path.read_text(encoding="utf-8") if habits_path.exists() else ""
        existing_ids: set[str] = set()
        if existing_md:
            parsed = parse_habits(existing_md)
            existing_ids = {h["id"] for h in parsed["active"]} | {h["id"] for h in parsed["archived"]}

        try:
            fields = validate_habit_fields(request.form, existing_ids=existing_ids)
        except ValueError as e:
            return (str(e), 400)

        new_entry = (
            f"\n- id: {fields['id']}\n"
            f"  name: {fields['name']}\n"
        )
        if fields.get("emoji"):
            new_entry += f"  emoji: {fields['emoji']}\n"
        new_entry += f"  target: {fields['target']}\n"
        new_entry += f"  frequency: {fields['frequency']}\n\n"  # trailing blank separates habits and pushes ## Archived off the last field

        def insert(existing: str) -> str:
            md = existing or "# Daily Habits\n\n## Active\n\n## Archived\n"
            # Replace the "(none yet — add habits …)" placeholder if present so
            # the first habit doesn't sit awkwardly underneath it.
            md = re.sub(
                r"## Active\n+\(none yet[^\n]*\)\n+",
                "## Active\n",
                md,
                count=1,
            )
            if "## Active\n" not in md:
                # Defensive: badly-shaped habits.md — append a heading.
                md = md.rstrip("\n") + "\n\n## Active\n"
            return md.replace("## Active\n", "## Active\n" + new_entry, 1)

        try:
            safe_modify(habits_path, insert)
        except ValueError as e:
            return (str(e), 400)
        broadcast("30-habits/habits.md")
        # Return the manage view with success message + updated habit list.
        return render_template(
            "_components/add_habit_form.html",
            habits=_get_active_habits(),
            success_message=f'Added "{fields["name"]}" to your habits.',
        )

    @app.route("/habit/archive", methods=["POST"])
    def archive_habit():
        habit_id = request.form.get("habit_id", "").strip()
        if not HABIT_ID_RE.fullmatch(habit_id):
            return ("invalid habit_id", 400)
        habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
        if not habits_path.exists():
            return ("", 404)
        found = [False]

        def archive(existing: str) -> str:
            habits = parse_habits(existing)
            active = habits["active"]
            target = next((h for h in active if h["id"] == habit_id), None)
            if target is None:
                return existing  # signal not-found via found[0]
            found[0] = True
            target["archived_at"] = date.today().isoformat()
            habits["active"] = [h for h in active if h["id"] != habit_id]
            habits["archived"].append(target)
            return _serialize_habits(habits)

        safe_modify(habits_path, archive)
        if not found[0]:
            return ("habit not found", 404)
        broadcast("30-habits/habits.md")
        return render_template(
            "_components/add_habit_form.html",
            habits=_get_active_habits(),
        )

    @app.route("/habit/rename", methods=["POST"])
    def habit_rename():
        """Rename a habit, preserving its ID, streak, and log history."""
        habit_id = request.form.get("habit_id", "").strip()
        new_name = request.form.get("new_name", "").strip()
        if not HABIT_ID_RE.fullmatch(habit_id):
            return ("invalid habit_id", 400)
        if not new_name or "\n" in new_name or "\r" in new_name:
            return ("invalid new_name", 400)

        habits_path = app.config["VAULT_PATH"] / "30-habits" / "habits.md"
        if not habits_path.exists():
            return ("", 404)
        found = [False]

        def rename(existing: str) -> str:
            habits = parse_habits(existing)
            target = next((h for h in habits["active"] if h["id"] == habit_id), None)
            if target is None:
                return existing
            found[0] = True
            target["name"] = new_name
            return _serialize_habits(habits)

        safe_modify(habits_path, rename)
        if not found[0]:
            return ("habit not found", 404)
        broadcast("30-habits/habits.md")
        return render_template(
            "_components/add_habit_form.html",
            habits=_get_active_habits(),
        )

    # ------------------------------------------------------------------
    # Week POST routes
    # ------------------------------------------------------------------

    @app.route("/week/set-rank", methods=["POST"])
    def week_set_rank():
        """Reorder the stack rank table. Accepts JSON {"order": [...]} or
        form field ``order`` as comma-separated project names."""
        week_of = _week_of()
        data = request.get_json(silent=True) or {}
        order = data.get("order") or [
            s.strip() for s in request.form.get("order", "").split(",") if s.strip()
        ]
        if not order:
            return ("missing order", 400)
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return reorder_stack_rank(existing, order)

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")

        # Re-read and return the updated stack rank partial
        week_md = path.read_text(encoding="utf-8")
        stack_rank = parse_stack_rank_table(week_md)
        return render_template("_components/week_stack_rank_partial.html",
                               stack_rank=stack_rank, week_of=week_of)

    @app.route("/week/set-mode", methods=["POST"])
    def week_set_mode():
        """Set the week mode (push-to-build / push-to-close / protect)."""
        week_of = _week_of()
        mode_val = request.form.get("mode", "").strip()
        if mode_val not in ("push-to-build", "push-to-close", "protect"):
            return ("invalid mode", 400)
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return set_weekly_frontmatter(existing, "mode", mode_val)

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")
        return ("", 204)

    @app.route("/week/set-top-3", methods=["POST"])
    def week_set_top_3():
        """Set a weekly Top 3 item by index."""
        week_of = _week_of()
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)
        if index < 0 or index > 9:
            return ("index out of bounds", 400)
        text = request.form.get("text", "").rstrip()
        if "\n" in text or "\r" in text or len(text) > _MAX_TASK_TEXT:
            return (f"text must be a single line <= {_MAX_TASK_TEXT} chars", 400)
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return set_week_top_3_item(existing, index, text)

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")
        return ("", 204)

    @app.route("/week/toggle", methods=["POST"])
    def week_toggle():
        """Toggle a weekly Top 3 checkbox."""
        week_of = _week_of()
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return toggle_week_top_3(existing, index)

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")
        return ("", 204)

    @app.route("/week/lock-in", methods=["POST"])
    def week_lock_in():
        """Set status: confirmed and transition to week-command mode."""
        week_of = _week_of()
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return set_weekly_frontmatter(existing, "status", "confirmed")

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")

        # Re-render the full week view in command mode
        week_md = path.read_text(encoding="utf-8")
        fm = parse_weekly_frontmatter(week_md)
        sections = parse_weekly_note_sections(week_md)
        stack_rank = parse_stack_rank_table(week_md)
        top_3 = parse_week_top_3(week_md)
        top_3_slots = list(top_3) + [{"text": "", "checked": False}] * max(0, 3 - len(top_3))
        week_mode = fm.get("mode", "")
        mode_labels = {
            "push-to-build": "Push-to-build",
            "push-to-close": "Push-to-close",
            "protect": "Protect",
        }
        mode_badge = mode_labels.get(week_mode, "")
        return render_template("week.html",
                               week_md=week_md, week_of=week_of,
                               mode="week-command", fm=fm, sections=sections,
                               stack_rank=stack_rank, top_3=top_3,
                               top_3_slots=top_3_slots[:3],
                               week_mode=week_mode, mode_badge=mode_badge,
                               prev_week_md="", prev_sections={}, prev_top_3=[])

    @app.route("/week/set-priority-status", methods=["POST"])
    def week_set_priority_status():
        """Set a weekly Top 3 item to done/partial/missed (tri-state)."""
        week_of = _week_of()
        try:
            index = int(request.form.get("index", ""))
        except (TypeError, ValueError):
            return ("invalid index", 400)
        status_val = request.form.get("status", "").strip()
        if status_val not in ("done", "partial", "missed"):
            return ("status must be done/partial/missed", 400)
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return set_week_top_3_status(existing, index, status_val)

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")
        return ("", 204)

    @app.route("/week/set-project-status", methods=["POST"])
    def week_set_project_status():
        """Set a stack rank project status (on-track/needs-attention/stalled)."""
        week_of = _week_of()
        project = request.form.get("project", "").strip()
        status_val = request.form.get("status", "").strip()
        if not project:
            return ("missing project", 400)
        if status_val not in ("on-track", "needs-attention", "stalled"):
            return ("status must be on-track/needs-attention/stalled", 400)
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return set_project_status(existing, project, status_val)

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")
        return ("", 204)

    @app.route("/week/save-section", methods=["POST"])
    def week_save_section():
        """Save content to a ### section in the weekly note (e.g. Brain Dump)."""
        week_of = _week_of()
        section = request.form.get("section", "").strip()
        content = request.form.get("content", "")
        if not section or len(section) > 64:
            return ("invalid section name", 400)
        path = app.config["VAULT_PATH"] / "02-weekly" / f"{week_of}.md"
        if not path.exists():
            return ("weekly note not found", 404)

        def update(existing: str) -> str:
            return set_section_content(existing, section, content)

        safe_modify(path, update)
        broadcast(f"02-weekly/{week_of}.md")
        return ("", 204)

    watcher = VaultWatcher(vault_path, on_change=broadcast)
    watcher.start()
    app.config["WATCHER"] = watcher

    return app
