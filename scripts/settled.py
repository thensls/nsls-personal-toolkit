#!/usr/bin/env python3
"""What the builder has already deleted or finished, so it isn't suggested again.

Suggestions are rebuilt every night from the same Slack threads, pull requests
and plans, usually in new words. "Review Jenna's roster pagination PR" was
deleted on a Sunday and came back on Monday as "Review Jenna's roster fix".
An exact-title rule can't see that, and a seven-day one forgets.

Two modes:

    settled.py                  list everything settled, newest first
    settled.py --check FILE     compare candidate lines with that list
                                (FILE may be - for standard input)

The list:

    DELETED <date> | <title> | <the detail the suggestion carried>
    DONE <date> | <title> | <detail>

Deleted items are kept for a year and finished ones for 30 days. A deleted
task the builder later put in Top 3 or Bonus, and didn't delete again, is live
once more and leaves the list.

--check prints one line per candidate that looks settled:

    MATCH <exact|ref|words> | <candidate> | DELETED <date> | <title>

exact = same title; ref = same pull request or issue (repo#123); words = most
of the same meaningful words. ref and words are for judgement, not proof. It
prints "NO MATCHES" when nothing matches. Today's note counts, so what was
deleted this morning isn't suggested again by tonight's close.

Usage: settled.py [--check FILE] [--today YYYY-MM-DD] [--vault PATH]

Standard library only. Reads notes; never writes.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))
from last_day import env_value, section, split_note  # noqa: E402

DELETED_DAYS = 365
DONE_DAYS = 30

_TICKED = re.compile(r"^\s*(?:\d+\.|[-*])\s+\[[xX]\]\s*(\S.*)$")
_ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+(?:\[[ xX]\]\s*)?(\S.*)$")
_TAG = re.compile(r"^(optional\s+nsls:|optional:|\(pers\)|pers:)\s*", re.I)
_REF = re.compile(r"\b([A-Za-z0-9][\w.-]*)#(\d+)\b")
_URL_REF = re.compile(r"github\.com/[\w.-]+/([\w.-]+)/(?:pull|issues)/(\d+)")
_STOP = set("""a an and any are as at back be by for from get give has have in into is it its
more new next of off on or out plus so some than that the their them then this to up was
what when who will with you your do did done make still not ask tell reply send write
review finish follow check read fix add""".split())


def clean(line: str) -> str:
    """One list line without its hidden markers and bold."""
    return re.sub(r"<!--.*?-->", "", line).replace("**", "").strip()


def title_of(text: str) -> str:
    """A suggestion's title alone: what stands before a spaced dash, cut the
    same way as the planning page."""
    return re.split(r"\s+[—–-]\s+", text, maxsplit=1)[0].strip()


def key_of(text: str) -> str:
    """One key per title. The caller cuts a suggestion's detail off first: a
    task the builder typed keeps its dash, or deleting "Call Jo — roster"
    would also settle "Call Jo"."""
    t = _TAG.sub("", text)
    t = re.sub(r"\s*\([^)]*\)\s*$", "", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def refs_of(text: str) -> Set[str]:
    return {f"{r.lower()}#{n}" for r, n in _REF.findall(text) + _URL_REF.findall(text)}


def words_of(text: str) -> Set[str]:
    words = re.findall(r"[a-z0-9]+", re.sub(r"['’]s\b", "", key_of(text)))
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in words if w not in _STOP and len(w) > 1}


def items(lines: List[str]) -> List[str]:
    return [clean(m.group(1)) for m in map(_ITEM.match, lines) if m and clean(m.group(1))]


def details(body: List[str]) -> Dict[str, str]:
    """title key -> the full suggestion line it came from."""
    out: Dict[str, str] = {}
    inside = False
    for line in body:
        if re.match(r"^#{1,6}\s", line):
            inside = line.startswith("### AI Suggested")
        elif inside and _ITEM.match(line):
            text = clean(_ITEM.match(line).group(1))
            out.setdefault(key_of(title_of(text)), text)
    return out


def planned(body: List[str]) -> List[str]:
    """Lines in Top 3 and Bonus. The Top 3 heading can carry a suffix, as in
    "### My Top 3 (builder fills in)"."""
    out: List[str] = []
    inside = False
    for line in body:
        if re.match(r"^#{1,3}\s", line):
            inside = bool(re.match(r"^### (My Top 3|Bonus)\b", line))
        elif inside:
            out.append(line)
    return out


def settled(vault: Path, today: date, include_today: bool = False) -> List[dict]:
    """Newest first. Each: kind, date, title, detail. The planning page leaves
    today out, because it shows today's marks as live state."""
    out: List[dict] = []
    seen: Set[str] = set()
    live: Set[str] = set()   # taken again in a later note
    oldest = (today - timedelta(days=DELETED_DAYS)).isoformat()
    done_from = (today - timedelta(days=DONE_DAYS)).isoformat()
    days = [p for p in (vault / "01-daily").glob("????-??-??.md")
            if oldest <= p.stem < today.isoformat()
            or (include_today and p.stem == today.isoformat())]
    for path in sorted(days, reverse=True):
        try:
            _, body = split_note(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        more = details(body)
        deleted = items(section(body, "### Deleted"))
        plan = planned(body)
        done = (items(section(body, "### Done")) + items(section(body, "### Dismissed"))
                + [clean(m.group(1)) for m in map(_TICKED.match, plan) if m])
        for kind, found in (("DELETED", deleted), ("DONE", done)):
            if kind == "DONE" and path.stem < done_from:
                continue
            for text in found:
                key = key_of(text)
                if not key or key in seen or (kind == "DELETED" and key in live):
                    continue
                seen.add(key)
                out.append({"kind": kind, "date": path.stem, "title": text,
                            "detail": more.get(key, text)})
        gone = {key_of(t) for t in deleted}
        # "Fix the form — for Sam" in the plan takes "Fix the form" up again.
        live |= {k for t in items(plan) if key_of(t) not in gone
                 for k in (key_of(t), key_of(title_of(t)))} - gone
    return out


def match(candidate: str, known: List[dict]) -> Optional[tuple]:
    """(how, entry) for the strongest match, or None."""
    title = title_of(candidate)
    keys = {key_of(title), key_of(candidate)} - {""}
    refs, words = refs_of(candidate), words_of(title)
    for e in known:
        if key_of(e["title"]) in keys:
            return "exact", e
    for e in known:
        if refs & refs_of(e["detail"] + " " + e["title"]):
            return "ref", e
    best = None
    for e in known:
        other = words_of(e["title"])
        small = min(len(words), len(other))
        shared = len(words & other)
        if shared >= 2 and shared / small >= 0.6 and (best is None or shared > best[0]):
            best = (shared, e)
    return ("words", best[1]) if best else None


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", metavar="FILE", help="candidate lines to compare (- for stdin)")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--vault", help="vault path (default: $OBSIDIAN_VAULT_PATH)")
    args = ap.parse_args(argv)
    vault = args.vault or env_value("OBSIDIAN_VAULT_PATH")
    if not vault or not (Path(vault).expanduser() / "01-daily").is_dir():
        print("NO VAULT: no daily notes found, so nothing could be checked")
        return 2
    today = datetime.strptime(args.today, "%Y-%m-%d").date() if args.today else date.today()
    known = settled(Path(vault).expanduser(), today, include_today=True)
    if args.check is None:
        for e in known:
            print(f"{e['kind']} {e['date']} | {e['title']} | {e['detail']}")
        if not known:
            print("NOTHING SETTLED")
        return 0
    text = sys.stdin.read() if args.check == "-" else Path(args.check).read_text(encoding="utf-8")
    hits = 0
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _ITEM.match(line)
        cand = clean(m.group(1) if m else line)
        found = match(cand, known)
        if found:
            hits += 1
            how, e = found
            print(f"MATCH {how} | {title_of(cand)} | {e['kind']} {e['date']} | {e['title']}")
    if not hits:
        print("NO MATCHES")
    return 0


if __name__ == "__main__":
    sys.exit(main())
