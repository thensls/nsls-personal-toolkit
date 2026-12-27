"""External key relationships must carry their vault-profile email into the roster.

People in KEY_RELATIONSHIPS who are absent from the org chart (board members,
coaches, family) were appended with `email: ""`. Fathom and Gmail ingest are both
gated on the email, so every one of them was skipped silently: the manifest said
`fathom.error: "no email"` and nothing reached the screen. Found 2026-11-13 when a
board member's profile could never pick up the five Fathom meetings recorded with him.

Both roster builders are covered: `list_relationships.main()` and the inline
`biweekly_sweep.build_manifest()`.

Run: python3 -m pytest skills/person-intelligence/tests/test_external_key_relationship_email.py -q
"""

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import biweekly_sweep  # noqa: E402
import list_relationships  # noqa: E402
import resolve_user  # noqa: E402

FIXTURE = [
    {"name": "Test User", "email": "test@example.com", "manager": "", "manages": []},
]

ADVISOR_FM = (
    "---\ntype: person\nemail: advisor@gmail.com\nemail_alt: \"advisor@work.org\"\n---\n\n# A\n"
)
NO_EMAIL_FM = "---\ntype: person\n---\n\n# N\n"


def _setup(tmp_path, monkeypatch, files, key_relationships):
    chart = tmp_path / "org-chart.json"
    chart.write_text(json.dumps(FIXTURE), encoding="utf-8")
    monkeypatch.setattr(resolve_user, "ORG_CHART_PATHS", [chart])
    for key in ("INCLUDE_MANAGEMENT_PEERS", "FATHOM_API_KEY", "SIGNAL_INGEST",
                "SKIP_SLACK_INGEST", "SKIP_GMAIL_INGEST"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPERATING_USER_EMAIL", "test@example.com")
    monkeypatch.setenv("KEY_RELATIONSHIPS", key_relationships)
    vault = tmp_path / "vault"
    people = vault / "30-people"
    people.mkdir(parents=True)
    for name, text in files.items():
        (people / name).write_text(text, encoding="utf-8")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault))
    return vault


def _by_name(rels):
    return {r["name"]: r for r in rels}


def test_build_profile_emails_reads_email_and_alt(tmp_path):
    people = tmp_path / "30-people"
    people.mkdir()
    (people / "Outside Advisor.md").write_text(ADVISOR_FM, encoding="utf-8")
    (people / "No Email.md").write_text(NO_EMAIL_FM, encoding="utf-8")
    got = list_relationships.build_profile_emails(tmp_path)
    assert got == {"outside advisor": ["advisor@gmail.com", "advisor@work.org"]}


def test_sweep_external_gets_vault_email(tmp_path, monkeypatch):
    vault = _setup(tmp_path, monkeypatch, {"Outside Advisor.md": ADVISOR_FM}, "Outside Advisor")
    manifest, err = biweekly_sweep.build_manifest(vault, tmp_path / "cache")
    assert err is None, err
    rel = _by_name(manifest["relationships"])["Outside Advisor"]
    assert rel["email"] == "advisor@gmail.com"
    assert rel["emails"] == ["advisor@gmail.com", "advisor@work.org"]
    assert rel["gmail_ingest_planned"] is True
    # External is never Signal-eligible, even with an email now present.
    assert rel.get("signal_eligible") in (False, None)


def test_sweep_passes_every_email_to_fathom(tmp_path, monkeypatch):
    vault = _setup(tmp_path, monkeypatch, {"Outside Advisor.md": ADVISOR_FM}, "Outside Advisor")
    monkeypatch.setenv("FATHOM_API_KEY", "x")
    seen = []
    monkeypatch.setattr(
        biweekly_sweep, "list_fathom_meetings_since",
        lambda emails, since: seen.append(emails) or {"count": 0, "meetings": [], "error": None},
    )
    manifest, err = biweekly_sweep.build_manifest(vault, tmp_path / "cache")
    assert err is None, err
    assert ["advisor@gmail.com", "advisor@work.org"] in seen


def test_sweep_external_without_email_is_announced(tmp_path, monkeypatch, capsys):
    vault = _setup(tmp_path, monkeypatch, {"No Email.md": NO_EMAIL_FM}, "No Email")
    manifest, err = biweekly_sweep.build_manifest(vault, tmp_path / "cache")
    assert err is None, err
    assert _by_name(manifest["relationships"])["No Email"]["email"] == ""
    assert "No Email" in capsys.readouterr().err


def test_list_relationships_external_gets_vault_email(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, {"Outside Advisor.md": ADVISOR_FM, "No Email.md": NO_EMAIL_FM},
           "Outside Advisor,No Email")
    list_relationships.main()
    out = json.loads(capsys.readouterr().out)
    rels = _by_name(out["relationships"])
    assert rels["Outside Advisor"]["email"] == "advisor@gmail.com"
    assert rels["Outside Advisor"]["signal_eligible"] is False
    assert any("No Email" in w for w in out.get("warnings", []))


def test_list_fathom_accepts_a_single_string(monkeypatch):
    calls = []

    class R:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(biweekly_sweep.subprocess, "run", lambda cmd, **k: calls.append(cmd) or R())
    biweekly_sweep.list_fathom_meetings_since("a@x.com", None)
    biweekly_sweep.list_fathom_meetings_since(["a@x.com", "b@y.com"], None)
    assert calls[0].count("--email") == 1
    assert calls[1].count("--email") == 2


ARCHIVED_SAME_EMAIL_FM = (
    "---\ntype: person\ntracked: false\nemail: advisor@gmail.com\n---\n\n# Former\n"
)


def _setup_archived(tmp_path, monkeypatch):
    vault = _setup(tmp_path, monkeypatch, {"Outside Advisor.md": ADVISOR_FM}, "Outside Advisor")
    archive = vault / "30-people" / "_archive"
    archive.mkdir()
    (archive / "Former Advisor.md").write_text(ARCHIVED_SAME_EMAIL_FM, encoding="utf-8")
    return vault


def test_sweep_external_skipped_when_vault_email_is_untracked(tmp_path, monkeypatch):
    # The name is tracked but the address belongs to a `tracked: false` profile.
    # Loading the vault email must not bypass the email half of the untracked gate.
    vault = _setup_archived(tmp_path, monkeypatch)
    manifest, err = biweekly_sweep.build_manifest(vault, tmp_path / "cache")
    assert err is None, err
    assert "Outside Advisor" not in _by_name(manifest["relationships"])


def test_list_relationships_external_skipped_when_vault_email_is_untracked(
    tmp_path, monkeypatch, capsys
):
    _setup_archived(tmp_path, monkeypatch)
    list_relationships.main()
    out = json.loads(capsys.readouterr().out)
    assert "Outside Advisor" not in _by_name(out["relationships"])
    assert any("Outside Advisor" in w and "tracked: false" in w for w in out.get("warnings", []))
