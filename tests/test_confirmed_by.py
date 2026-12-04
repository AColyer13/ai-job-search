"""What proved an application went through: the site's confirmation page, or a confirmation email.

On 2026-11-30 seven Greenhouse applications had no confirmation email. Their saved after-submit screenshots all show
Greenhouse's own receipt page, so the page is proof too, and the log now says which one it was.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import applied_log  # noqa: E402
import apply_agent  # noqa: E402
from test_apply_agent import BASIC, env, make_agent  # noqa: E402,F401


def test_a_page_receipt_is_recorded():
    entry = {"status": "applied"}
    applied_log.set_confirmed_by(entry, "page")
    assert entry["confirmed_by"] == "page"


def test_an_email_outranks_the_page_and_is_never_downgraded():
    entry = {"status": "applied", "confirmed_by": "page"}
    applied_log.set_confirmed_by(entry, "email")
    assert entry["confirmed_by"] == "email"
    applied_log.set_confirmed_by(entry, "page")
    assert entry["confirmed_by"] == "email"


def test_an_unknown_proof_changes_nothing():
    entry = {"status": "applied", "confirmed_by": "page"}
    applied_log.set_confirmed_by(entry, None)
    applied_log.set_confirmed_by(entry, "a hunch")
    assert entry["confirmed_by"] == "page"


def test_the_log_command_accepts_only_known_proofs():
    assert applied_log.CONFIRMED_BY == ("page", "email")


def test_the_agent_passes_the_proof_to_the_log_command(monkeypatch):
    seen = []
    monkeypatch.setattr(applied_log, "main", lambda argv: seen.append(argv) or 0)
    job = {"url": "https://example.com/j", "title": "Engineer", "company": "Acme", "ats": "greenhouse"}
    assert apply_agent.log_result(job, "applied", resume="r.pdf", confirmed_by="page")
    assert seen[0][seen[0].index("--confirmed-by") + 1] == "page"
    apply_agent.log_result(job, "applied", resume="r.pdf")
    assert "--confirmed-by" not in seen[1]
    apply_agent.log_result(job, "attempted", reason="closed", confirmed_by="page")
    assert "--confirmed-by" not in seen[2]


def test_a_confirmation_page_is_logged_as_page_proof(env):
    agent, tg, forms, job = make_agent(env, BASIC)
    agent.advance()
    assert job["status"] == "applied"
    assert env.logged[0][0] == "applied" and env.logged[0][1]["confirmed_by"] == "page"


def test_a_confirmation_email_found_after_an_unknown_result_is_logged_as_email_proof(env, monkeypatch):
    monkeypatch.setattr(apply_agent.mail_codes, "find_confirmation", lambda *a, **k: True)
    agent, tg, forms, job = make_agent(env, BASIC, submit_result=("unknown", ""))
    agent.advance()
    assert job["status"] == "applied"
    assert env.logged[0][0] == "applied" and env.logged[0][1]["confirmed_by"] == "email"
