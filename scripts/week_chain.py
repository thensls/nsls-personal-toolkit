#!/usr/bin/env python3
"""Should Open Day offer to close last week and open this one first?

Prints one line and exits 0:

    ASK <last-week-id> <this-week-id> <plan|planned>
                                        it's Monday, last week isn't closed,
                                        and today's question hasn't been asked.
                                        "planned": this week's note is already
                                        status: confirmed, so skip open-week
    SKIP <reason>                       anything else

"Closed" means ``02-weekly/<last-week-id>.md`` has ``status: closed`` in its
frontmatter (close-week writes that). The question is asked once per Monday:
Open Day records the answer as ``week_chain: yes|no`` in today's daily-note
frontmatter, and a key already there means SKIP asked-today. Next Monday is a
new daily note, so a "no" is asked again then.

Usage:
    python3 week_chain.py [--today YYYY-MM-DD] [--vault PATH]

Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional


def week_id(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def frontmatter(path: Path) -> dict:
    """The first --- block's simple ``key: value`` lines. Empty if none."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    out = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*?)\s*$", line)
        if m:
            out[m.group(1)] = m.group(2).strip("'\"")
    return out


def decide(today: date, vault: Path) -> str:
    if today.weekday() != 0:
        return "SKIP not-monday"
    today_note = vault / "01-daily" / f"{today.isoformat()}.md"
    if frontmatter(today_note).get("week_chain"):
        return "SKIP asked-today"
    last = week_id(today - timedelta(days=7))
    this = week_id(today)
    if frontmatter(vault / "02-weekly" / f"{last}.md").get("status", "").lower() == "closed":
        return "SKIP last-week-closed"
    planned = frontmatter(vault / "02-weekly" / f"{this}.md").get("status", "").lower() in ("confirmed", "closed")
    return f"ASK {last} {this} {'planned' if planned else 'plan'}"


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--today", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--vault", help="vault path (default: $OBSIDIAN_VAULT_PATH)")
    args = ap.parse_args(argv)
    vault = args.vault or os.environ.get("OBSIDIAN_VAULT_PATH")
    if not vault:
        print("SKIP no-vault")
        return 0
    today = datetime.strptime(args.today, "%Y-%m-%d").date() if args.today else date.today()
    print(decide(today, Path(vault).expanduser()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
