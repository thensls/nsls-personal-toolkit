#!/usr/bin/env python3
"""Tag today's tasks with the NSLS priority (LOP) or personal goal they serve.

Open Day pipes its task lines in (one per line) and gets back, for each task,
the priorities it serves, e.g. ``serves → Maintain the Builder Guardrails (my
goal, due 31 Dec)``.

Two sources, and nothing else. This never guesses:

1. ``my-lop-map.md`` (optional, the builder's own file). Lines like
   ``guardrail → Maintain the Builder Guardrails``: when the task text contains
   the pattern (as whole words, any case), the task serves that goal. Goals
   declared under ``## Goals`` in the same file are the builder's own; any other
   goal name must be a priority in lops.md, spelled the same.
2. ``lops.md`` (NSLS's priority list, synced into the builder toolkit). A task
   serves a priority directly only when the task text contains the priority's
   *full* name and that name is at least four words long. Short names such as
   "Team" or "Core Revenue" appear in ordinary task text all the time, so they
   are reachable only through the map.

If lops.md is missing, tags are off and one line says why. If it carries no
"Last synced" date or was synced more than 30 days ago, tags stay on, one line
flags the age, and every health taken from lops.md reads "as of <date>".
``--refresh`` fixes a stale list: it runs the builder toolkit's own sync script
(needs AIRTABLE_API_KEY, from the environment or the toolkit's .env) into a
private cache, ``~/.cache/nsls-personal-toolkit/lop-sync/context/lops.md``, so
the builder toolkit's folder is never edited. The freshest copy found always
wins. It prints nothing when it can't even try (no key, no sync script) or
when a try failed in the last 7 days, so a builder without Airtable access
isn't told so every morning. A sync that comes back with no priorities is
thrown away and the previous copy kept.

Usage:
    printf '%s\\n' "Fix the guardrail hook" | python3 lop_tags.py --json
    python3 lop_tags.py --status            # one line: on/stale/off and why
    python3 lop_tags.py --refresh           # re-sync a stale list into the cache

Standard library only; Python 3.8+.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MAX_AGE_DAYS = 30
MIN_DIRECT_WORDS = 4
REFRESH_COOLDOWN_DAYS = 7

ARROW_RE = re.compile(r"\s*(?:→|->)\s*")
HEADING_RE = re.compile(r"^(#{2,3})\s+(L\d+)\s*:\s*(.+?)\s*$")
SYNCED_RE = re.compile(r"Last synced:\s*(\d{4}-\d{2}-\d{2})", re.IGNORECASE)
FIELD_RE = re.compile(r"\*\*(\w[\w ]*)\*\*\s*:\s*([^|]+)")


def norm(text: str) -> str:
    """Lowercase, every run of non-alphanumerics becomes one space."""
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.lower()).split())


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


# ---------------------------------------------------------------- lops.md


@dataclass
class Priority:
    level: str
    name: str
    owner: str = ""
    health: str = ""
    deadline: str = ""


@dataclass
class Lops:
    path: Optional[Path]
    last_synced: Optional[date]
    priorities: List[Priority] = field(default_factory=list)


def parse_lops(text: str, path: Optional[Path] = None) -> Lops:
    synced = None
    m = SYNCED_RE.search(text)
    if m:
        try:
            synced = datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            synced = None
    out = Lops(path=path, last_synced=synced)
    current: Optional[Priority] = None
    for line in text.splitlines():
        h = HEADING_RE.match(line)
        if h:
            current = Priority(level=h.group(2), name=h.group(3).strip())
            out.priorities.append(current)
            continue
        if current is not None and "**" in line and not current.health:
            fields = {k.strip().lower(): v.strip() for k, v in FIELD_RE.findall(line)}
            current.owner = fields.get("owner", current.owner)
            current.health = fields.get("health", current.health)
            current.deadline = fields.get("deadline", current.deadline)
    return out


def cache_dir(home: Path) -> Path:
    return home / ".cache/nsls-personal-toolkit/lop-sync"


def lops_candidates(home: Path) -> List[Path]:
    """Every place a builder toolkit may keep its synced lops.md, plus our cache."""
    rel = "_shared/context/lops.md"
    paths = [
        cache_dir(home) / "context/lops.md",
        home / ".claude/local-plugins/nsls-builder-toolkit" / rel,
        home / "nsls-skills/nsls-builder-toolkit" / rel,
    ]
    for pattern in (
        ".claude/plugins/synced/*/nsls-builder-toolkit/" + rel,
        ".claude/plugins/cache/*/nsls-builder-toolkit/*/" + rel,
        ".claude/plugins/cache/*/nsls-builder-toolkit/" + rel,
    ):
        paths.extend(Path(p) for p in sorted(glob.glob(str(home / pattern))))
    return paths


def find_lops(home: Path, override: Optional[str] = None) -> Optional[Lops]:
    """The freshest lops.md found, or None. An override path is the only one tried."""
    if override:
        p = Path(override).expanduser()
        return parse_lops(p.read_text(encoding="utf-8"), p) if p.is_file() else None
    best: Optional[Lops] = None
    for p in lops_candidates(home):
        if not p.is_file():
            continue
        try:
            parsed = parse_lops(p.read_text(encoding="utf-8"), p)
        except OSError:
            continue
        if best is None or (parsed.last_synced or date.min) > (best.last_synced or date.min):
            best = parsed
    return best


def freshness(lops: Optional[Lops], today: date) -> Tuple[str, str]:
    """("on" | "stale" | "off", one-line message). The message is empty when on."""
    if lops is None:
        return "off", (
            "Priority tags off: lops.md (NSLS's priority list, from the builder "
            "toolkit) wasn't found on this computer."
        )
    if lops.last_synced is None:
        return "stale", (
            f"Priority list is stale: {lops.path} has no \"Last synced\" date, "
            "so the health shown may be out of date."
        )
    age = (today - lops.last_synced).days
    if age > MAX_AGE_DAYS:
        return "stale", (
            f"Priority list is stale: last synced {lops.last_synced.isoformat()} "
            f"({age} days ago), so health is shown as of then."
        )
    return "on", ""


def refresh(home: Path, lops: Optional[Lops], today: Optional[date] = None) -> Tuple[bool, str]:
    """Re-sync lops.md into our cache with the builder toolkit's own script.

    Never writes into the builder toolkit: the script writes next to itself
    (``<script dir>/../context``), so it runs from a copy in the cache.
    Returns (ok, message). The message is empty when nothing was attempted.
    """
    today = today or date.today()
    key = env_value("AIRTABLE_API_KEY", home)
    if not key:
        return False, ""
    work = cache_dir(home)
    stamp = work / "last-failed"
    try:
        failed_on = datetime.strptime(stamp.read_text().strip(), "%Y-%m-%d").date()
        if 0 <= (today - failed_on).days < REFRESH_COOLDOWN_DAYS:
            return False, ""
    except (OSError, ValueError):
        pass
    scripts = []
    if lops and lops.path:
        scripts.append(lops.path.parent.parent / "scripts/sync_org_context.py")
    scripts += [p.parent.parent / "scripts/sync_org_context.py" for p in lops_candidates(home)[1:]]
    src = next((s for s in scripts if s.is_file()), None)
    if src is None:
        return False, ""
    (work / "scripts").mkdir(parents=True, exist_ok=True)
    (work / "context").mkdir(parents=True, exist_ok=True)
    dest = work / "scripts/sync_org_context.py"
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)
    out = work / "context/lops.md"
    previous = out.read_text(encoding="utf-8") if out.is_file() else None

    def fail(why: str) -> Tuple[bool, str]:
        # Put back what was there, so a bad sync never replaces a good list.
        if previous is not None:
            out.write_text(previous, encoding="utf-8")
        elif out.is_file():
            out.unlink()
        stamp.write_text(today.isoformat())
        return False, f"Couldn't refresh the priority list: {why}"

    try:
        proc = subprocess.run(
            [sys.executable, str(dest), "--lops"], capture_output=True, text=True, timeout=120,
            env=dict(os.environ, AIRTABLE_API_KEY=key),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return fail(exc.__class__.__name__ + ".")
    if proc.returncode != 0 or not out.is_file():
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["no output"]
        return fail(tail[0].replace(key, "***")[:200])
    fresh = parse_lops(out.read_text(encoding="utf-8"))
    if not fresh.priorities:
        return fail("Airtable returned no priorities (this key may not have access to the goals base).")
    if stamp.is_file():
        stamp.unlink()
    return True, f"Refreshed NSLS's priority list from Airtable (synced {fresh.last_synced})."


# ---------------------------------------------------------- my-lop-map.md


@dataclass
class Goal:
    name: str
    due: str = ""
    health: str = ""


@dataclass
class Rule:
    pattern: str  # as written
    goal: str  # as written
    line: int


@dataclass
class LopMap:
    path: Optional[Path]
    goals: List[Goal] = field(default_factory=list)
    rules: List[Rule] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)


def parse_map(text: str, path: Optional[Path] = None) -> LopMap:
    out = LopMap(path=path)
    section = ""
    in_fence = False
    in_comment = False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        if line.startswith("<!--"):
            in_comment = "-->" not in line
            continue
        if in_fence or not line:
            continue
        if line.startswith("#"):
            section = norm(line.lstrip("#"))
            continue
        body = re.sub(r"^[-*+]\s+", "", line)
        if section == "goals":
            parts = [p.strip() for p in body.split("|")]
            goal = Goal(name=parts[0])
            for part in parts[1:]:
                key, _, val = part.partition(" ")
                if key.lower() == "due":
                    goal.due = val.strip()
                elif key.lower() == "health":
                    goal.health = val.strip()
            if goal.name:
                out.goals.append(goal)
            continue
        if not ARROW_RE.search(body):
            continue
        pattern, goal_name = ARROW_RE.split(body, maxsplit=1)
        pattern = pattern.strip().strip("`\"'")
        goal_name = goal_name.strip().strip("`\"'")
        if not norm(pattern.rstrip("*")) or not goal_name:
            out.problems.append(f"line {n}: needs \"task pattern → goal\"")
            continue
        out.rules.append(Rule(pattern=pattern, goal=goal_name, line=n))
    return out


def map_path(vault: Optional[str], override: Optional[str] = None) -> Optional[Path]:
    if override:
        return Path(override).expanduser()
    if vault:
        return Path(vault).expanduser() / "10-strategy" / "my-lop-map.md"
    return None


def load_map(path: Optional[Path]) -> Optional[LopMap]:
    if path is None or not path.is_file():
        return None
    return parse_map(path.read_text(encoding="utf-8"), path)


# --------------------------------------------------------------- matching


def pattern_matches(pattern: str, task: str) -> bool:
    """Whole-word, any-case phrase match. A trailing * matches any word ending."""
    t = f" {norm(task)} "
    prefix = pattern.rstrip().endswith("*")
    p = norm(pattern.rstrip("*"))
    if not p:
        return False
    if prefix:
        return re.search(r"(?<= )" + re.escape(p), t) is not None
    return f" {p} " in t


def short_date(iso: str) -> str:
    try:
        d = datetime.strptime(iso, "%Y-%m-%d").date()
    except ValueError:
        return iso
    return f"{d.day} {d.strftime('%b')}"


@dataclass
class Tag:
    goal: str
    detail: str  # what goes in the brackets
    source: str  # "map" or "lops"

    @property
    def label(self) -> str:
        return f"serves → {self.goal} ({self.detail})"


class Tagger:
    def __init__(self, lops: Lops, lop_map: Optional[LopMap], stale: bool = False):
        self.lops = lops
        self.health_suffix = ""
        if stale:
            self.health_suffix = (", as of " + short_date(lops.last_synced.isoformat())
                                  if lops.last_synced else ", date unknown")
        self.map = lop_map
        self.by_name: Dict[str, Priority] = {}
        for p in lops.priorities:
            self.by_name.setdefault(norm(p.name), p)
        self.goals: Dict[str, Goal] = {}
        if lop_map:
            for g in lop_map.goals:
                self.goals.setdefault(norm(g.name), g)
        self.warnings: List[str] = list(lop_map.problems) if lop_map else []
        if lop_map:
            for r in lop_map.rules:
                key = norm(r.goal)
                if key not in self.goals and key not in self.by_name:
                    self.warnings.append(
                        f"my-lop-map.md line {r.line}: \"{r.goal}\" is neither in "
                        "## Goals nor a priority in lops.md; that line is ignored"
                    )

    def _resolve(self, goal_name: str) -> Optional[Tag]:
        key = norm(goal_name)
        g = self.goals.get(key)
        if g is not None:
            bits = [g.health or "my goal"]
            if g.due:
                bits.append(f"due {short_date(g.due)}")
            return Tag(goal=g.name, detail=", ".join(bits), source="map")
        p = self.by_name.get(key)
        if p is not None:
            return Tag(goal=p.name, detail=(p.health or "health not set") + self.health_suffix,
                       source="map")
        return None

    def tag(self, task: str) -> List[Tag]:
        tags: List[Tag] = []
        seen = set()
        if self.map:
            for r in self.map.rules:
                if pattern_matches(r.pattern, task):
                    t = self._resolve(r.goal)
                    if t and norm(t.goal) not in seen:
                        seen.add(norm(t.goal))
                        tags.append(t)
        for key, p in self.by_name.items():
            if key in seen or len(key.split()) < MIN_DIRECT_WORDS:
                continue
            if pattern_matches(p.name, task):
                seen.add(key)
                tags.append(Tag(goal=p.name, detail=(p.health or "health not set") + self.health_suffix,
                                source="lops"))
        return tags


# -------------------------------------------------------------------- CLI


def run(tasks: List[str], today: date, home: Path, vault: Optional[str],
        lops_override: Optional[str] = None, map_override: Optional[str] = None) -> dict:
    lops = find_lops(home, lops_override)
    status, message = freshness(lops, today)
    result = {
        "status": status,
        "message": message,
        "lops_path": str(lops.path) if lops and lops.path else None,
        "last_synced": lops.last_synced.isoformat() if lops and lops.last_synced else None,
        "map_path": None,
        "warnings": [],
        "tags": [],
    }
    if status == "off":
        return result
    mp = map_path(vault, map_override)
    lop_map = load_map(mp)
    result["map_path"] = str(mp) if lop_map else None
    tagger = Tagger(lops, lop_map, stale=(status == "stale"))
    result["warnings"] = tagger.warnings
    for task in tasks:
        found = tagger.tag(task)
        result["tags"].append({
            "task": task,
            "serves": [{"goal": t.goal, "detail": t.detail, "source": t.source,
                        "label": t.label} for t in found],
        })
    return result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--today", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--lops", help="path to lops.md (default: search the builder toolkit)")
    ap.add_argument("--map", help="path to my-lop-map.md (default: <vault>/10-strategy/)")
    ap.add_argument("--vault", help="vault path (default: $OBSIDIAN_VAULT_PATH, else the toolkit's .env)")
    ap.add_argument("--json", action="store_true", help="print JSON")
    ap.add_argument("--status", action="store_true", help="print only whether tags are on")
    ap.add_argument("--refresh", action="store_true",
                    help="re-sync lops.md from Airtable into the cache (needs AIRTABLE_API_KEY)")
    args = ap.parse_args(argv)

    # Labels contain "→". On Windows a piped stdout uses the locale codepage
    # (cp1252), which can't encode it, so force UTF-8 both ways.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.refresh:
        ok, msg = refresh(Path.home(), find_lops(Path.home(), args.lops or os.environ.get("LOPS_MD")))
        if msg:
            print(msg)
        return 0 if ok else 1

    today = datetime.strptime(args.today, "%Y-%m-%d").date() if args.today else date.today()
    tasks = [] if args.status else [l.strip() for l in sys.stdin.read().splitlines() if l.strip()]
    res = run(tasks, today, Path.home(), args.vault or env_value("OBSIDIAN_VAULT_PATH") or None,
              args.lops or os.environ.get("LOPS_MD"), args.map or os.environ.get("MY_LOP_MAP"))

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if res["status"] == "off":
        print(res["message"])
        return 0
    if args.status:
        print(res["message"] if res["status"] == "stale" else
              f"Priority tags on: lops.md synced {res['last_synced']}"
              + (f", map {res['map_path']}" if res["map_path"] else ", no my-lop-map.md"))
        return 0
    if res["status"] == "stale":
        print(res["message"])
    for w in res["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    for row in res["tags"]:
        print(row["task"] + "".join(f"  — {s['label']}" for s in row["serves"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
