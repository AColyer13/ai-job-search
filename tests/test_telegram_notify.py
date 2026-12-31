"""Telegram job notifications. No network: send is replaced by a list."""
import sys
import json
from datetime import datetime
from pathlib import Path


def test_poll_preserves_authorized_reply_context_before_advancing_offset(tmp_path, monkeypatch):
    update = {'update_id': 7, 'message': {'chat': {'id': 42}, 'from': {'id': 42},
        'text': 'My answer', 'date': 123, 'reply_to_message': {'message_id': 5, 'text': 'The original question'}}}
    other = {'update_id': 8, 'message': {'chat': {'id': 99}, 'from': {'id': 99}, 'text': 'Unrelated private message'}}
    monkeypatch.setattr(telegram_notify, '_call', lambda *args, **kwargs: [update, other])
    offset = tmp_path / 'offset.json'
    telegram_notify.poll({'TELEGRAM_BOT_TOKEN': 'test', 'TELEGRAM_CHAT_ID': '42'}, offset_path=offset)
    archived = [json.loads(line) for line in offset.with_name('telegram_history.jsonl').read_text(encoding='utf8').splitlines()]
    assert len(archived) == 1 and archived[0]['reply_context'] == 'The original question'
    assert json.loads(offset.read_text()) == 9

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
import daily_digest  # noqa: E402
import telegram_notify  # noqa: E402


def job(n, fit="high", score=80, **extra):
    row = {
        "found_on": "2026-10-28", "found_at": "10:00", "fit": fit,"fit_score": score, "title": f"Engineer {n}",
        "company": f"Co{n}", "location": "Remote", "url": f"https://example.com/jobs/{n}",
        "description": "x" * 400, "body_status": "opened", "verified": True, "disqualified": False,
    }
    row.update(extra)
    return row


def test_read_env_file_wins_and_environment_fills_gaps(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nTELEGRAM_BOT_TOKEN=abc\n", encoding="utf-8")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "from-env")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "'42'")
    values = telegram_notify.read_env(env_file)
    assert values == {"TELEGRAM_BOT_TOKEN": "abc", "TELEGRAM_CHAT_ID": "'42'"}


def test_read_env_strips_quotes_in_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("TELEGRAM_BOT_TOKEN=abc\nTELEGRAM_CHAT_ID='42'\n", encoding="utf-8")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert telegram_notify.read_env(env_file) == {"TELEGRAM_BOT_TOKEN": "abc", "TELEGRAM_CHAT_ID": "42"}


def test_save_env_value_replaces_existing_line(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("TELEGRAM_BOT_TOKEN=abc\nTELEGRAM_CHAT_ID=1\n", encoding="utf-8")
    telegram_notify.save_env_value("TELEGRAM_CHAT_ID", "99", env_file)
    assert env_file.read_text(encoding="utf-8").splitlines() == ["TELEGRAM_BOT_TOKEN=abc", "TELEGRAM_CHAT_ID=99"]


MORNING = datetime(2026, 10, 29, 8, 0)
AFTERNOON = datetime(2026, 10, 29, 16, 0)
ENV = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}


def test_each_wrap_up_covers_only_the_time_since_the_last_one():
    store = {
        "a": job(1, found_on="2026-10-28", found_at="14:00"),  # already covered yesterday afternoon
        "b": job(2, found_on="2026-10-28", found_at="18:05"),
        "c": job(3, found_on="2026-10-29", found_at="06:04"),
        "d": job(4, found_on="2026-10-29", found_at="10:02"),
    }
    morning = telegram_notify.window_jobs({k: store[k] for k in "abc"}, MORNING)
    assert sorted(j["title"] for j in morning) == ["Engineer 2", "Engineer 3"]
    assert [j["title"] for j in telegram_notify.window_jobs(store, AFTERNOON)] == ["Engineer 4"]


def test_top_five_puts_resume_fit_first_one_per_company():
    store = {
        "a": job(1, score=95, minimums="stretch"),
        "b": job(2, score=75, minimums="yes"),
        "c": job(3, score=72, minimums="yes", entry_evidence=True),
        "d": job(4, fit="medium", score=69, minimums="yes"),
        "e": job(5, score=71, minimums="yes", company="Co2"),
        **{str(n): job(n, fit="medium", score=50, minimums="stretch") for n in range(6, 12)},
    }
    top = telegram_notify.top_jobs(telegram_notify.window_jobs(store, datetime(2026, 10, 28, 16, 0)))
    assert [j["title"] for j in top][:4] == ["Engineer 3", "Engineer 2", "Engineer 1", "Engineer 4"]
    assert len(top) == 5 and len({j["company"] for j in top}) == 5


def test_applied_closed_sent_and_old_postings_are_left_out_but_blocked_ones_stay():
    store = {str(n): job(n) for n in range(1, 6)}
    store["5"]["date"] = "2026-10-01"
    entries = {
        daily_digest._key(store["1"]["url"]): {"status": "applied"},
        daily_digest._key(store["2"]["url"]): {"status": "attempted", "reason": "The posting is closed."},
        daily_digest._key(store["3"]["url"]): {"status": "attempted", "reason": "A robot check blocks this application."},
    }
    out = telegram_notify.window_jobs(store, datetime(2026, 10, 28, 16, 0), {store["4"]["url"]}, entries)
    assert [j["title"] for j in out] == ["Engineer 3"]
    assert telegram_notify.handling_label(out[0], entries[daily_digest._key(out[0]["url"])]) == \
        "🖐 Apply by hand: the AI was blocked"


def test_a_wrap_up_is_one_message_even_when_everything_is_long():
    jobs = [job(i, title=f"<i>Dev {i}</i> & more " + "y" * 400, company=f"C{i}" + "z" * 300,
                location="w" * 300, minimums="stretch", minimums_note="n" * 500) for i in range(5)]
    notices = [f"🎉 <b>Applied:</b> ○ <b>undecided</b>\n<b>{'t' * 300}{i}</b> · Acme\nSaved." for i in range(40)]
    message = telegram_notify.build_wrap_up(jobs, 12, notices, MORNING)
    assert len(message) <= telegram_notify.MESSAGE_LIMIT
    assert "<i>" not in message and "&lt;i&gt;Dev 0" in message
    assert "Top 5 for your resume, from 12 new jobs since 4 PM yesterday" in message
    assert "AI applied to 40" in message and "and 35 more" in message


def test_agent_notices_become_a_short_count():
    notices = [
        "🤖 <b>I'm trying 2 applications.</b>",
        "🤖 <b>Could not finish:</b> ○ <b>undecided</b>\n<b>Dev</b> · Acme\nrobot check",
        "🤖 <b>Could not finish:</b> ○ <b>undecided</b>\n<b>Dev</b> · Acme\nrobot check",
        "🎉 <b>Applied:</b> ○ <b>undecided</b>\n<b>Sales Engineer</b> · Initech\nSaved in your log.",
    ]
    assert telegram_notify.agent_summary(notices).splitlines() == [
        "🎉 AI applied to 1:", "• Sales Engineer · Initech", "🖐 1 it could not finish (marked in daily/latest.docx)"]


def test_digest_rereads_a_store_caught_mid_write(monkeypatch):
    import daily_digest
    reads = iter([ValueError("half written"), {"a": job(1)}])

    def fake():
        value = next(reads)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(daily_digest, "load_store", fake)
    monkeypatch.setattr(telegram_notify.time, "sleep", lambda s: None)
    assert telegram_notify.load_store_settled() == {"a": job(1)}


def test_wrap_up_sends_one_message_and_does_not_repeat_a_job(tmp_path, monkeypatch):
    monkeypatch.setattr(telegram_notify, "SENT_PATH", tmp_path / "sent.json")
    monkeypatch.setattr(daily_digest, "result_entries", lambda: {})
    telegram_notify.queue_notice("🎉 <b>Applied:</b> ○ <b>undecided</b>\n<b>Dev</b> · Acme\nSaved.")
    store = {"a": job(1), "b": job(2)}
    sent = []
    args = dict(now=datetime(2026, 10, 28, 16, 0), env=ENV, send=lambda m, e: sent.append(m),
                company_check=lambda company: None)
    assert telegram_notify.send_wrap_up(store, **args) == 2
    assert len(sent) == 1 and "Dev · Acme" in sent[0]
    # Nothing left: the slot still gets its one message, with no job or notice repeated.
    assert telegram_notify.send_wrap_up(store, **args) == 0
    assert len(sent) == 2 and "No new jobs" in sent[1] and "Acme" not in sent[1]


def test_a_long_poll_timeout_is_retried_as_a_short_poll(tmp_path, monkeypatch):
    calls = []

    def fake(token, method, payload=None, timeout=20):
        calls.append((payload or {}).get("timeout"))
        if (payload or {}).get("timeout"):
            raise telegram_notify.TelegramError("Telegram getUpdates failed: TimeoutError")
        return [{"update_id": 7, "message": {"text": "Yes", "chat": {"id": "1"}, "from": {"id": "1"}}}]

    monkeypatch.setattr(telegram_notify, "_call", fake)
    events = telegram_notify.poll({"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}, wait=25,
                                   offset_path=tmp_path / "off.json")
    assert calls == [25, 0]
    assert events == [{"type": "text", "text": "Yes", "reply_to": None}]


def test_wrap_up_does_nothing_without_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(telegram_notify, "SENT_PATH", tmp_path / "sent.json")
    sent = []
    assert telegram_notify.send_wrap_up({"a": job(1)}, env={}, send=lambda m, e: sent.append(m)) == 0
    assert sent == []


def test_failed_send_keeps_notices_for_next_summary(tmp_path):
    outbox = tmp_path / "outbox.jsonl"
    telegram_notify.queue_notice("one", path=outbox)
    assert telegram_notify.take_notices(path=outbox) == ["one"]  # taken, send "failed", done_notices not called
    telegram_notify.queue_notice("two", path=outbox)
    assert telegram_notify.take_notices(path=outbox) == ["one", "two"]


def test_the_tests_never_touch_the_real_outbox():
    # conftest.py points the outbox at a temp folder for every test.
    assert telegram_notify.OUTBOX_PATH.parent != telegram_notify.daily_digest.DAILY
