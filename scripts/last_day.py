#!/usr/bin/env python3
"""Which day did the builder last work, and was it closed?

Open Day used to ask this about literal yesterday. On a Monday that is Sunday,
which has no note, so an unclosed Friday was never flagged and Friday's
unfinished work never carried over. And because close-day seeds *tomorrow's*
note, Friday's suggestions sat in Saturday's note where Monday never looked,
while opening on a Sunday asked to "close" a Saturday nobody had worked.

Prints, for the 7 days before today:

    LAST <date> <closed|open>   the most recent day that was actually worked
    LAST none                   no worked day in the window
    SEEDED <date>               (zero or more) a later note that was only
                                seeded, never worked, and still holds
                                "### AI Suggested" items from the last close

Worked means any of: ``status: active`` or ``closed``; a filled-in line under
``### My Top 3``, ``### Bonus``, ``### Done``, ``### Deferred`` or
``### Unplanned``; a filled-in line under the Obsidian template's ``- Top 3
priorities today:``; a non-empty ``## Work Log`` bullet; a ``## Closing
Note`` or ``## Insight Reflection``. A note with only seeded suggestions, or
only ``status: planning`` and an empty plan, was not worked.

Closed means ``status: closed`` (close-day's first pass writes it) or a
``## Insight Reflection`` heading (its second pass, and older notes).

Usage:
    python3 last_day.py [--today YYYY-MM-DD] [--vault PATH] [--json]

The vault comes from ``--vault``, else $OBSIDIAN_VAULT_PATH, else that key in
the toolkit's .env. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

LOOKBACK_DAYS = 7
TOOLKIT_ENV = ".claude/local-plugins/nsls-personal-toolkit/.env"


def env_value(name: str, home: Optional[Path] = None) -> str:
    """One setting: the environment first, else that single key from the
    toolkit's .env. Only the named key is read; nothing is printed."""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        text = ((home or Path.home()) / TOOLKIT_ENV).read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def split_note(text: str):
    """(frontmatter dict, body lines)."""
    lines = text.replace("\r\n", "\n").split("\n")
    fm: Dict[str, str] = {}
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return fm, lines[i + 1:]
            m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*?)\s*$", line)
            if m:
                fm[m.group(1)] = m.group(2).strip("'\"")
        return {}, lines  # unterminated block: treat as body
    return fm, lines


def section(lines: List[str], heading: str) -> List[str]:
    """Lines under an exact heading, up to the next heading of the same or a
    higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    out: List[str] = []
    inside = False
    for line in lines:
        m = re.match(r"^(#{1,6})\s", line)
        if inside and m and len(m.group(1)) <= level:
            break
        if inside:
            out.append(line)
        elif line.strip() == heading:
            inside = True
    return out


def has_heading(lines: List[str], heading: str) -> bool:
    return any(l.strip() == heading for l in lines)


def describe(text: str) -> dict:
    fm, body = split_note(text)
    status = fm.get("status", "").lower()
    item = re.compile(r"^\s*(?:\d+\.|[-*])\s*(?:\[[ xX]\])?\s*(.*)$")

    def filled(lines: List[str]) -> bool:
        for line in lines:
            m = item.match(line)
            if m and m.group(1).strip():
                return True
        return False

    top3 = any(filled(section(body, h)) for h in
               ("### My Top 3", "### Bonus", "### Done", "### Deferred", "### Unplanned"))
    if not top3:
        # The Obsidian daily-note template: "- Top 3 priorities today:" with
        # indented "1." lines under it, and no "### My Top 3" heading.
        for i, line in enumerate(body):
            if line.strip().lower().startswith("- top 3 priorities today"):
                rest = []
                for nxt in body[i + 1:]:
                    if not nxt.startswith((" ", "\t")) or not nxt.strip():
                        break
                    rest.append(nxt)
                top3 = filled(rest)
                break
    worklog = any(re.match(r"^\s*[-*]\s+\S", l) for l in section(body, "## Work Log"))
    reflected = has_heading(body, "## Insight Reflection")
    worked = (status in ("active", "closed") or top3 or worklog or reflected
              or has_heading(body, "## Closing Note"))
    seeded = False
    inside = False
    for line in body:
        if re.match(r"^#{1,6}\s", line):
            inside = line.startswith("### AI Suggested")
        elif inside and re.match(r"^\s*(\d+\.|[-*])\s+\S", line):
            seeded = True
            break
    return {"worked": worked, "closed": status == "closed" or reflected, "seeded": seeded}


def look(today: date, vault: Path) -> dict:
    out = {"last": None, "closed": None, "seeded": []}
    for back in range(1, LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        path = vault / "01-daily" / f"{day.isoformat()}.md"
        try:
            info = describe(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if info["worked"]:
            out["last"] = day.isoformat()
            out["closed"] = info["closed"]
            break
        if info["seeded"]:
            out["seeded"].append(day.isoformat())
    return out


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--today", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--vault", help="vault path (default: $OBSIDIAN_VAULT_PATH)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    vault = args.vault or env_value("OBSIDIAN_VAULT_PATH")
    today = datetime.strptime(args.today, "%Y-%m-%d").date() if args.today else date.today()
    res = look(today, Path(vault).expanduser()) if vault else {"last": None, "closed": None, "seeded": []}
    if args.json:
        print(json.dumps(res))
        return 0
    if res["last"]:
        print(f"LAST {res['last']} {'closed' if res['closed'] else 'open'}")
    else:
        print("LAST none")
    for d in res["seeded"]:
        print(f"SEEDED {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
