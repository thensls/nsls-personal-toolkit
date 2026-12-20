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
frontmatter (close-week writes that). Only a "no" is remembered, and only for
the day: ``--declined`` writes today's date to ``02-weekly/.week-chain-declined``
and a matching date means SKIP asked-today. A "yes" needs no record: once the
chain finishes, last week is closed; if it was interrupted, the next run asks
again. The answer is deliberately not kept in today's daily note: a note that
exists before Open Day has written it reads as a day that was opened.

The vault comes from ``--vault``, else $OBSIDIAN_VAULT_PATH, else that key in
the toolkit's .env (a fresh shell usually has neither exported).

Usage:
    python3 week_chain.py [--today YYYY-MM-DD] [--vault PATH]
    python3 week_chain.py --declined     # the builder said no today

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


TOOLKIT_ENV = ".claude/local-plugins/nsls-personal-toolkit/.env"


def env_value(name: str, home: Optional[Path] = None) -> str:
    """One setting: the environment first, else that single key from the
    toolkit's .env. A fresh shell (how skills run commands) usually has
    neither exported. Only the named key is read; nothing is printed."""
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


DECLINED = "02-weekly/.week-chain-declined"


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
    try:
        if (vault / DECLINED).read_text(encoding="utf-8").strip() == today.isoformat():
            return "SKIP asked-today"
    except OSError:
        pass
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
    ap.add_argument("--declined", action="store_true", help="record that the builder said no today")
    args = ap.parse_args(argv)
    vault = args.vault or env_value("OBSIDIAN_VAULT_PATH")
    if not vault:
        print("SKIP no-vault")
        return 0
    today = datetime.strptime(args.today, "%Y-%m-%d").date() if args.today else date.today()
    root = Path(vault).expanduser()
    if args.declined:
        (root / "02-weekly").mkdir(parents=True, exist_ok=True)
        (root / DECLINED).write_text(today.isoformat() + "\n", encoding="utf-8")
        print("RECORDED declined " + today.isoformat())
        return 0
    print(decide(today, root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
