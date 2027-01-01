"""toolkit-companion CLI: serve, stop, status."""

import hashlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import click


_PLUGIN_DIR = Path.home() / ".claude" / "local-plugins" / "nsls-personal-toolkit"
PID_FILE = _PLUGIN_DIR / ".companion.pid"
# Test mode runs as a fully separate instance: its own pidfile and its own
# default port, so `open day -t` can never displace, stop, or be confused with
# the real companion the regular `open day` runs on 7777.
TEST_PID_FILE = _PLUGIN_DIR / ".companion-test.pid"
DEFAULT_PORT = 7777
TEST_DEFAULT_PORT = 7788
# `status` won't reap a non-responding server whose pidfile is younger than
# this — Flask needs a beat to bind, and reaping inside that window kills
# healthy servers.
STARTUP_GRACE_SECONDS = 15
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_COMPANION_DIR = Path(__file__).resolve().parent


def _code_fingerprint(root: Path = _COMPANION_DIR) -> str:
    """Short hash of the companion code a server started now would run.

    ``serve`` records it on the pidfile's 3rd line; ``status`` compares it with
    the code on disk. A companion is a long-lived process, but the page's
    scripts are read from disk on every request: after a toolkit update the
    page called a route the old process didn't have, and every click on it
    showed a 404 banner. Empty string when the code can't be read — callers
    treat that as "unknown" and leave the server alone.
    """
    h = hashlib.sha256()
    try:
        files = sorted(
            p for pattern in ("*.py", "templates/**/*", "static/**/*")
            for p in root.glob(pattern) if p.is_file()
        )
        # The page also loads these two rule scripts, and keeps them loaded.
        files += [p for p in (root.parent / "scripts" / n for n in ("last_day.py", "settled.py"))
                  if p.is_file()]
        for p in files:
            h.update(p.relative_to(root.parent).as_posix().encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
    except OSError:
        return ""
    return h.hexdigest()[:16]


_COMPANION_MARKS = ("toolkit-companion", "companion.cli", "companion/cli.py", "companion\\cli.py")


def _pid_is_companion(pid: int) -> bool:
    """True only when ``pid``'s command line shows it is a companion server.

    A pidfile can outlive its server, and the OS can hand that number to some
    other program while a different process answers on the port. Before
    stopping a pid for running old code, read what it actually is. Anything
    that can't be read counts as "not ours": the caller leaves it alone.
    """
    try:
        if sys.platform == "win32":
            cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                   f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"]
        else:
            # -ww: never cut the command line to a terminal or COLUMNS width.
            cmd = ["ps", "-ww", "-p", str(int(pid)), "-o", "command="]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    line = out.strip().lower()
    return any(mark in line for mark in _COMPANION_MARKS)


def _pid_alive(pid: int) -> bool:
    """Liveness probe that is safe on every OS.

    Never use ``os.kill(pid, 0)`` on Windows: there, any signal other than
    the CTRL events is routed to TerminateProcess — the "check" would kill
    the running server. Probe with OpenProcess instead.
    """
    if sys.platform == "win32":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists but owned by another user
    return True


def _read_pidfile_addr(pid_file: Path):
    """Return the ``host:port`` recorded on the pidfile's 2nd line, or None.

    ``serve`` writes ``<pid>\\n<host>:<port>\\n<code fingerprint>\\n``; wait-done reads line 2 to find
    the running companion so it can ping /listener-heartbeat. None whenever the
    file is missing or malformed — the caller then simply skips heartbeats.
    """
    try:
        lines = pid_file.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return None
    return lines[1] if len(lines) > 1 and lines[1].strip() else None


def _find_free_port(start: int = DEFAULT_PORT) -> int:
    for port in range(start, start + 100):
        with socket.socket() as s:
            # Match the server's own bind semantics (werkzeug binds with
            # SO_REUSEADDR): without it, TIME_WAIT sockets left by a
            # just-stopped instance make the default port look busy and a
            # stop→start restart silently drifts to the next port.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("No free port found")


def ensure_vault_structure(vault_path: Path, templates_dir: Path = TEMPLATES_DIR) -> list[str]:
    """Idempotently create the directories and seed files the companion expects.

    Returns a list of human-readable strings describing what was created (empty
    if nothing was missing). Safe to call on every startup — existing files are
    never overwritten.
    """
    created: list[str] = []
    for sub in ("01-daily", "02-weekly", "30-habits"):
        d = vault_path / sub
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(f"created {sub}/")
    for name in ("habits.md", "log.md"):
        dest = vault_path / "30-habits" / name
        if dest.exists():
            continue
        src = templates_dir / f"{name}.template"
        if not src.exists():
            continue
        shutil.copyfile(src, dest)
        created.append(f"seeded 30-habits/{name} from template")
    return created


@click.group()
def main():
    """NSLS toolkit web companion."""


@main.command()
@click.option("--vault", default=None, help="Override vault path (defaults to OBSIDIAN_VAULT_PATH env var)")
@click.option("--port", default=None, type=int, help="Port (default: 7777, or 7788 for a test vault)")
@click.option("--no-open", is_flag=True, help="Don't open the browser")
def serve(vault, port, no_open):
    """Start the local web companion."""
    vault = vault or os.environ.get("OBSIDIAN_VAULT_PATH")
    if not vault:
        click.echo("Set OBSIDIAN_VAULT_PATH or pass --vault", err=True)
        sys.exit(1)
    vault_path = Path(vault)
    if not vault_path.is_dir():
        click.echo(f"Vault path is not a directory: {vault}", err=True)
        sys.exit(1)
    for line in ensure_vault_structure(vault_path):
        click.echo(f"  {line}")
    from companion.testmode import is_test_vault
    test_mode = is_test_vault(vault_path)
    # A test server is a separate instance: its own pidfile and its own default
    # port, so it can never collide with the real companion on 7777.
    pid_file = TEST_PID_FILE if test_mode else PID_FILE
    if test_mode:
        click.echo("  TEST vault — practice data; your real day is untouched.")
    port = port or _find_free_port(TEST_DEFAULT_PORT if test_mode else DEFAULT_PORT)
    host = "127.0.0.1"

    # Hash before importing the server, so the fingerprint can only be older
    # than the code loaded — never newer — and a race reads as outdated.
    fingerprint = _code_fingerprint()
    from companion.server import create_app
    app = create_app(vault_path=str(vault_path))

    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(f"{os.getpid()}\n{host}:{port}\n{fingerprint}\n", encoding="utf-8", newline="")
    pid_file.chmod(0o600)

    url = f"http://{host}:{port}"
    click.echo(f"Serving at {url}")
    if not no_open:
        if not webbrowser.open(url):
            click.echo(f"Couldn't open a browser automatically — visit {url}")

    try:
        # threaded=True is required, not optional: the SSE /events endpoint holds
        # a connection open indefinitely, so a single-threaded server would block
        # all other requests behind it. Concurrency is therefore real, which is
        # why every vault write goes through safe_modify's exclusive lock.
        app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
    finally:
        try:
            pid_file.unlink()
        except FileNotFoundError:
            pass


@main.command("python-path")
def python_path():
    """Print the Python interpreter that runs this companion.

    Some skills need to run a MODULE rather than a command --
    `"$PY" -m companion.portfolio` in close-week Step 2a -- and for that they
    need the interpreter, not this console script.

    Deriving it as `$(dirname "$TC")/python` is wrong, and wrong in exactly
    the case it was written for. ensure-companion.sh promises one thing on
    stdout: a path to a WORKING toolkit-companion binary. Two of its three
    resolution cases are `<venv>/bin/` and `<venv>/Scripts/`, where a python
    does sit beside the binary -- but the third is `command -v
    toolkit-companion`, a binary found on PATH, whose directory can be a
    pipx bin dir, a ~/.local/bin, or a symlink farm holding no interpreter at
    all. On that supported fallback the derivation produced a $PY that does
    not exist and BOTH module runs failed.

    Asking the binary is the only derivation that is true in all three cases,
    because the answer is not inferred: this process IS that interpreter, and
    it is by construction one that can import `companion`.
    """
    click.echo(sys.executable)


@main.command("test-vault")
@click.option("--no-seed", is_flag=True, help="Create the vault structure but don't seed a sample day.")
def test_vault(no_seed):
    """Ensure the throwaway test vault exists (seeded) and print its path.

    Skills use this in `-t` mode: `export OBSIDIAN_VAULT_PATH=$(toolkit-companion
    test-vault)`. Idempotent — never overwrites an existing note.
    """
    from companion.testmode import ensure_test_vault
    vault = ensure_test_vault(seed_today=not no_seed)
    click.echo(str(vault))


@main.command("assert-test-vault")
@click.argument("path")
def assert_test_vault_cmd(path):
    """Exit 0 only if PATH is the test vault; non-zero otherwise.

    reset-day `-t` calls this before deleting, so a stray OBSIDIAN_VAULT_PATH
    pointing at real data can never be wiped under test mode.
    """
    from companion.testmode import assert_test_vault
    try:
        resolved = assert_test_vault(path)
    except ValueError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)
    click.echo(str(resolved))


@main.command()
@click.option("--test", "test_mode", is_flag=True, help="Target the test companion (its own pidfile), not the real one.")
def stop(test_mode):
    """Stop a running companion server."""
    pid_file = TEST_PID_FILE if test_mode else PID_FILE
    if not pid_file.exists():
        click.echo("No running companion found.")
        return
    try:
        pid = int(pid_file.read_text(encoding="utf-8").splitlines()[0])
    except (IndexError, ValueError):
        click.echo("Malformed pidfile; cleaning up.")
        pid_file.unlink(missing_ok=True)
        return
    try:
        # On Windows SIGTERM maps to TerminateProcess — still a stop. A dead
        # pid raises OSError variants beyond ProcessLookupError there.
        os.kill(pid, signal.SIGTERM)
        click.echo(f"Sent SIGTERM to {pid}")
    except OSError:
        click.echo("Stale pidfile; cleaning up.")
    pid_file.unlink(missing_ok=True)


@main.command()
@click.option("--test", "test_mode", is_flag=True, help="Report on the test companion, not the real one.")
def status(test_mode):
    """Show companion status."""
    pid_file = TEST_PID_FILE if test_mode else PID_FILE
    default_addr = f"127.0.0.1:{TEST_DEFAULT_PORT if test_mode else DEFAULT_PORT}"
    if not pid_file.exists():
        click.echo("Not running.")
        sys.exit(1)
    lines = pid_file.read_text(encoding="utf-8").splitlines()
    try:
        pid = int(lines[0])
    except (IndexError, ValueError):
        click.echo("Not running (malformed pidfile cleaned up).")
        pid_file.unlink(missing_ok=True)
        sys.exit(1)
    addr = lines[1] if len(lines) > 1 else default_addr
    # Check if the process is actually alive (see _pid_alive — a bare
    # os.kill(pid, 0) here would TERMINATE the server on Windows).
    if not _pid_alive(pid):
        click.echo("Not running (stale pidfile cleaned up).")
        pid_file.unlink(missing_ok=True)
        sys.exit(1)
    # Verify the port actually responds — with a startup grace window. Flask
    # takes a moment to bind after the pidfile is written, and a `status`
    # probe racing that window used to conclude the server was dead and
    # SIGTERM a perfectly healthy process (bit twice in one onboarding run:
    # the server "died ~2s after start" with nothing in its own log). Retry
    # briefly; inside the grace window report "Starting" and never reap.
    host, _, port_str = addr.partition(":")
    try:
        port = int(port_str)
    except ValueError:
        port = None  # malformed address line — unprobeable, fall through to reap
    responded = False
    if port is not None:
        for attempt in range(3):
            try:
                with socket.create_connection((host, port), timeout=2):
                    responded = True
                    break
            except OSError:
                if attempt < 2:
                    time.sleep(1)
    if not responded:
        try:
            pidfile_age = time.time() - pid_file.stat().st_mtime
        except OSError:
            pidfile_age = float("inf")  # stat raced an unlink — out of grace
        # Inside the grace window an unparseable address line gets the same
        # benefit of the doubt as an unresponsive port: the pidfile write
        # isn't atomic, so a torn/partial address just means "mid-startup".
        # Past the window, unparseable falls through to the reap below.
        if pidfile_age < STARTUP_GRACE_SECONDS:
            click.echo(
                f"Starting: pid {pid}, address {addr} "
                "(port not up yet — re-run status in a few seconds)."
            )
            return
        click.echo("Not running (process alive but port not responding; cleaning up).")
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        pid_file.unlink(missing_ok=True)
        sys.exit(1)
    # A server started from older code than what's on disk serves today's
    # pages against yesterday's routes (see _code_fingerprint). Stop it and
    # report Not running, so every caller's existing branch starts a fresh one.
    # Pidfiles from before this check have no 3rd line: those servers are
    # older by definition. An unreadable fingerprint leaves the server alone.
    # So does a pid that isn't a companion (a stale pidfile whose number was reused).
    running_fp = lines[2].strip() if len(lines) > 2 else ""
    current_fp = _code_fingerprint()
    if current_fp and running_fp != current_fp and _pid_is_companion(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        # Let it release the port, or the fresh server drifts to the next one.
        for _ in range(10):
            if not _pid_alive(pid):
                break
            time.sleep(0.3)
        pid_file.unlink(missing_ok=True)
        click.echo("Not running (stopped a companion left over from before the toolkit updated).")
        sys.exit(1)
    click.echo(f"Running: pid {pid}, address {addr}")


def wait_for_status(vault_path, date_str, target, timeout, poll=1.0, heartbeat=None):
    """Block until the daily note signals ``target``.

    ``heartbeat``, if given, is called once per poll (best-effort; exceptions
    are swallowed). ``wait_done`` passes a function that pings the companion's
    /listener-heartbeat endpoint so a Done/close click can tell a live listener
    is attached — the file poll below stays the source of truth regardless.

    Targets:
      - 'active' / 'closed' — the ``status:`` frontmatter reaches that value
        (morning Lock-in click / a fully closed day).
      - 'close-ready' — the closing banner's "I'm done" button was clicked
        (``close_ready: 1`` frontmatter), OR the day is already closed.
      - 'any' — any status change from the initial value, including the note
        first appearing.

    Returns the matched signal string on success, or None on timeout. Polls
    the FILE, not the server, so it keeps working across companion restarts
    and needs no network.

    **Fires only on a TRANSITION into the target, never a pre-existing
    signal.** A stale ``close_ready: 1`` left by an earlier incomplete close
    used to make this return instantly at arm time (misread as a "clock jump
    fires it early"). One exception for 'close-ready': a click the builder
    made moments before the listener armed (its ``close_ready_at`` inside the
    server's CLOSE_READY_STALE_SECONDS window, no close already running) counts
    at once — the page shows "Claude is closing your day" for it, so nothing
    may leave it waiting. The timeout uses the monotonic clock, so a
    wall-clock jump can never trip it early.
    """
    import time as _time
    from companion.parsers import parse_frontmatter
    from companion.server import _close_ready_freshness

    note = Path(vault_path) / "01-daily" / f"{date_str}.md"

    def frontmatter() -> dict:
        try:
            return parse_frontmatter(note.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError):
            return {}

    def signals() -> tuple[str, bool]:
        fm = frontmatter()
        return fm.get("status", ""), fm.get("close_ready") in ("1", "true", "yes")

    def matched(status: str, ready: bool):
        if target == "closed":
            return status if status == "closed" else None
        if target == "active":
            return status if status == "active" else None
        if target == "close-ready":
            if ready:
                return "close-ready"
            if status == "closed":
                return "closed"
            return None
        return None  # 'any' handled separately below

    fm0 = frontmatter()
    status0 = fm0.get("status", "")
    ready0 = fm0.get("close_ready") in ("1", "true", "yes")
    if target == "close-ready" and ready0 and status0 != "closed" and not fm0.get("close_step"):
        _, stale, _ = _close_ready_freshness(fm0)
        if not stale:
            return "close-ready"  # clicked just before we armed
    # If the target is ALREADY satisfied at arm time, don't fire — wait for
    # the next transition. (A genuinely already-closed day is the one
    # exception for 'closed', where there's nothing further to wait for.)
    baseline = matched(status0, ready0)
    already_closed = target in ("closed", "close-ready") and status0 == "closed"
    deadline = _time.monotonic() + timeout if timeout > 0 else None
    while True:
        if heartbeat is not None:
            try:
                heartbeat()
            except Exception:
                pass  # best-effort: the file transition is the durable signal
        status, ready = signals()
        if target == "any":
            if status != status0:
                return status
        elif already_closed:
            return "closed"
        else:
            hit = matched(status, ready)
            if hit is not None and matched(status0, ready0) is None:
                return hit
        if deadline is not None and _time.monotonic() >= deadline:
            return None
        _time.sleep(poll)


@main.command("wait-done")
@click.option("--date", "date_str", default=None,
              help="Note date YYYY-MM-DD (default: today)")
@click.option("--until", "target",
              type=click.Choice(["active", "closed", "close-ready", "any"]),
              default="close-ready",
              help="Signal to wait for: 'active' = morning Lock-in click, "
                   "'close-ready' = the closing banner's I'm-done click, "
                   "'closed' = day fully closed, 'any' = any status change.")
@click.option("--timeout", default=86400, type=int,
              help="Give up after N seconds (0 = wait forever). Default 24h. "
                   "NOTE: a live listener only lasts as long as the Claude "
                   "session; the durable path is the close_ready flag the "
                   "click persists, which open-day/close-day honor on their "
                   "next run — see the pending-close scan in those skills.")
@click.option("--vault", default=None,
              help="Override vault path (defaults to OBSIDIAN_VAULT_PATH)")
def wait_done(date_str, target, timeout, vault):
    """Block until the builder clicks Done/Lock-in in the browser companion.

    This is the same-machine 'webhook': the click flips the daily note's
    ``status:`` frontmatter, and this command exits the moment that happens.
    Skills run it as a BACKGROUND/Monitor task (never a blocking foreground
    Bash call) so the Claude session auto-resumes on the click instead of
    waiting for the builder to type "done" in chat.

    Prints exactly one line: ``STATUS <status> <date>`` on success (exit 0)
    or ``TIMEOUT <date>`` (exit 1).
    """
    vault = vault or os.environ.get("OBSIDIAN_VAULT_PATH")
    if not vault:
        click.echo("Set OBSIDIAN_VAULT_PATH or pass --vault", err=True)
        sys.exit(1)
    if not date_str:
        from datetime import date as _date
        date_str = _date.today().isoformat()

    # While waiting, ping the companion's heartbeat endpoint so a Done/close
    # click can tell this listener is actually attached (the server otherwise
    # can't know — the wait below polls the file, not the server). Best-effort:
    # if the companion isn't running or the pidfile is unreadable we simply
    # don't ping; the file transition is still the durable signal.
    from companion.testmode import is_test_vault
    pid_file = TEST_PID_FILE if is_test_vault(Path(vault)) else PID_FILE
    addr = _read_pidfile_addr(pid_file)
    heartbeat = None
    if addr:
        import urllib.request
        hb_url = f"http://{addr}/listener-heartbeat"

        def heartbeat():
            req = urllib.request.Request(hb_url, data=b"", method="POST")
            urllib.request.urlopen(req, timeout=2).close()

    status = wait_for_status(Path(vault), date_str, target, timeout, heartbeat=heartbeat)
    if status is None:
        click.echo(f"TIMEOUT {date_str}")
        sys.exit(1)
    click.echo(f"STATUS {status} {date_str}")
