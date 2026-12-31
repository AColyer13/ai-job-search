"""Shared test setup.

No test may read or clear the real notice outbox (daily/telegram_outbox.jsonl). On 2026-11-30 a full test run took
58 queued notices out of it: `notify_new_jobs` read the real file, handed the notices to the test's fake sender and
deleted them, so they never reached Telegram.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))


@pytest.fixture(autouse=True)
def own_notice_outbox(tmp_path, monkeypatch):
    import telegram_notify
    monkeypatch.setattr(telegram_notify, "OUTBOX_PATH", tmp_path / "telegram_outbox.jsonl")


@pytest.fixture(autouse=True)
def no_resume_tailoring(monkeypatch):
    """Tests never start Word or a model to tailor a resume: the agent uploads the base PDF.
    tests/test_resume_tailor.py exercises the real function with a fake export."""
    import resume_tailor
    monkeypatch.setattr(resume_tailor, "tailor", lambda job, base, **kw: (base, "tests: not tailored"))
