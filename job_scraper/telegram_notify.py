"""Two job wrap-ups a day on Telegram: a morning one and an afternoon one.

    python job_scraper/telegram_notify.py setup     find your chat id (message the bot first) and save it to .env
    python job_scraper/telegram_notify.py setup --wait 180   listen for up to 180 seconds for your message
    python job_scraper/telegram_notify.py test      send a test message
    python job_scraper/telegram_notify.py digest    send the wrap-up now
    python job_scraper/telegram_notify.py preview   print the wrap-up without sending it or marking anything

The searches send nothing. The Windows task "Adam job alerts" runs `run_telegram_digest.cmd` (this file's
`digest`) at DIGEST_TIMES only (Adam, 2026-12-30). Each run sends exactly one message: the five jobs found since
the last wrap-up that fit his resume best, then a short count of what the apply agent did. Most sites stop the
agent with a robot check, so each job says whether he has to apply by hand.

The bot token and chat id live in .env at the repo root (gitignored). Environment variables of the
same name only fill in what the file leaves out. The bot only ever writes to the one saved chat id. It reads nothing but
the setup call. Jobs already sent are remembered in daily/telegram_sent.json, and jobs already in the
applied log are skipped.
"""
import html
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import re
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import company_standing  # noqa: E402
import daily_digest  # noqa: E402

ENV_PATH = daily_digest.ROOT / ".env"
SENT_PATH = daily_digest.DAILY / "telegram_sent.json"
API = "https://api.telegram.org/bot{token}/{method}"
MESSAGE_LIMIT = 4000  # Telegram's cap is 4096 characters
TOP_JOBS = 5
DIGEST_TIMES = ("08:00", "16:00")  # local time; the scheduled task uses these
MAX_POSTING_AGE = 7  # days; an older posting is not worth a place in the top five
APPLIED_LINES = 5
TIMEOUT = 20


class TelegramError(Exception):
    pass


def read_env(path=None):
    """Settings from .env. Environment variables only fill in what .env leaves out, because a
    machine-wide TELEGRAM_BOT_TOKEN for some other bot must not override this project's file."""
    values = {}
    path = Path(path or ENV_PATH)
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        if not values.get(key) and os.environ.get(key):
            values[key] = os.environ[key]
    return values


def save_env_value(key, value, path=None):
    path = Path(path or ENV_PATH)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [ln for ln in lines if not ln.startswith(key + "=")]
    lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _call(token, method, payload=None, timeout=TIMEOUT):
    url = API.format(token=token, method=method)
    data = urllib.parse.urlencode(payload or {}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise TelegramError(f"Telegram {method} failed: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise TelegramError(f"Telegram {method} failed: {type(e).__name__}") from None
    if not body.get("ok"):
        raise TelegramError(f"Telegram {method} failed: {body.get('description', 'unknown error')}")
    return body["result"]


def send_message(text, env=None, buttons=None):
    """Send one message. `buttons` is a list of rows of (label, callback_data) shown under it."""
    env = read_env() if env is None else env
    token, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise TelegramError("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set (run: telegram_notify.py setup)")
    payload = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}
    if buttons:
        payload["reply_markup"] = json.dumps({"inline_keyboard": [
            [{"text": label, "callback_data": data} for label, data in row] for row in buttons]})
    return _call(token, "sendMessage", payload)


OFFSET_PATH = daily_digest.DAILY / "telegram_offset.json"


def _load_offset(path=None):
    try:
        return int(json.loads(Path(path or OFFSET_PATH).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return 0


def _save_offset(value, path=None):
    path = Path(path or OFFSET_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def parse_updates(updates, chat_id):
    """Button taps and text replies from `chat_id` only. Anything else is dropped: the bot obeys one person."""
    events = []
    for u in updates:
        cb = u.get("callback_query")
        msg = u.get("message")
        if cb and str((cb.get("message") or {}).get("chat", {}).get("id")) == str(chat_id) and str((cb.get("from") or {}).get("id")) == str(chat_id):
            events.append({"type": "button", "data": cb.get("data", ""), "callback_id": cb.get("id"),
                           "message_id": (cb.get("message") or {}).get("message_id")})
        elif msg and str((msg.get("chat") or {}).get("id")) == str(chat_id) and str((msg.get("from") or {}).get("id")) == str(chat_id) and msg.get("text"):
            events.append({"type": "text", "text": msg["text"],
                           "reply_to": (msg.get("reply_to_message") or {}).get("message_id")})
    return events


def poll(env=None, wait=0, offset_path=None):
    """New button taps and replies since the last call. Marks them read, so each arrives once."""
    env = read_env() if env is None else env
    token, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise TelegramError("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set")
    offset = _load_offset(offset_path)
    payload = {"offset": offset, "timeout": wait, "allowed_updates": json.dumps(["message", "callback_query"])}
    try:
        updates = _call(token, "getUpdates", payload, timeout=TIMEOUT + wait)
    except TelegramError as e:
        # A long poll that dies at the socket timeout can drop the reply Adam just sent. One short poll picks it up.
        if not wait or "TimeoutError" not in str(e):
            raise
        updates = _call(token, "getUpdates", {**payload, "timeout": 0}, timeout=TIMEOUT)
    if updates:
        # Preserve only Adam's accepted events before advancing the offset. Never
        # turn arbitrary chat prose into an application answer automatically.
        archive = Path(offset_path or OFFSET_PATH).with_name("telegram_history.jsonl")
        archive.parent.mkdir(parents=True, exist_ok=True)
        try:
            with archive.open("a", encoding="utf-8") as file:
                for update in updates:
                    accepted = parse_updates([update], chat)
                    if accepted:
                        message = update.get("message") or {}
                        file.write(json.dumps({"update_id": update["update_id"], "events": accepted,
                            "date": message.get("date"), "reply_context":
                            (message.get("reply_to_message") or {}).get("text")}, ensure_ascii=False) + "\n")
        except OSError as exc:
            raise TelegramError("Could not preserve Telegram history; offset was not advanced") from exc
        _save_offset(max(u["update_id"] for u in updates) + 1, offset_path)
    return parse_updates(updates, chat)


def answer_button(callback_id, text="Got it", env=None):
    """Stop the spinner on a tapped button."""
    env = read_env() if env is None else env
    try:
        _call(env["TELEGRAM_BOT_TOKEN"], "answerCallbackQuery", {"callback_query_id": callback_id, "text": text})
    except (TelegramError, KeyError):
        pass


def find_chat_id(env=None, wait=0):
    """The chat id of the most recent private message sent to the bot, or None.

    With `wait` seconds, keeps listening (long polling) so a message sent while this runs is caught.
    """
    env = read_env() if env is None else env
    token = env.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise TelegramError("TELEGRAM_BOT_TOKEN is not set in .env")
    deadline = time.monotonic() + wait
    while True:
        poll = 25 if wait else 0
        updates = _call(token, "getUpdates", {"timeout": poll, "allowed_updates": json.dumps(["message"])},
                        timeout=TIMEOUT + poll)
        for update in reversed(updates):
            chat = (update.get("message") or {}).get("chat") or {}
            if chat.get("type") == "private":
                return str(chat["id"])
        if time.monotonic() >= deadline:
            return None


def _rank(job):
    return (daily_digest.ORDER.get(job.get("fit"), 2), -(job.get("fit_score") or 0))


def load_sent(path=None):
    path = Path(path or SENT_PATH)
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def save_sent(urls, path=None):
    path = Path(path or SENT_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(urls)), encoding="utf-8")


OUTBOX_PATH = daily_digest.DAILY / "telegram_outbox.jsonl"


def queue_notice(text, path=None):
    """Hold an automatic notice for the next job summary (DIGEST_TIMES) instead of sending it now."""
    path = Path(path or OUTBOX_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.time(), "text": text}, ensure_ascii=False) + "\n")


def take_notices(path=None):
    """Everything waiting in the outbox, oldest first. The file is moved aside first so a notice queued
    meanwhile is kept for the next summary."""
    path = Path(path or OUTBOX_PATH)
    if not path.exists():
        return []
    taken = path.with_suffix(".sending")
    try:
        if taken.exists():  # a send that failed earlier: keep its notices first
            with taken.open("a", encoding="utf-8") as out:
                out.write(path.read_text(encoding="utf-8"))
            path.unlink()
        else:
            path.replace(taken)
    except OSError:
        return []
    notices = []
    for line in taken.read_text(encoding="utf-8").splitlines():
        try:
            notices.append(json.loads(line)["text"])
        except (ValueError, KeyError, TypeError):
            continue
    return notices


def done_notices(path=None):
    taken = Path(path or OUTBOX_PATH).with_suffix(".sending")
    try:
        taken.unlink()
    except OSError:
        pass


def peek_notices(path=None):
    """The waiting notices, left where they are."""
    path = Path(path or OUTBOX_PATH)
    notices = []
    for source in (path.with_suffix(".sending"), path):
        try:
            lines = source.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                notices.append(json.loads(line)["text"])
            except (ValueError, KeyError, TypeError):
                continue
    return notices


def window_start(now):
    """(day, "HH:MM") of the earlier wrap-up. A morning one covers since yesterday afternoon, an afternoon one since
    this morning."""
    morning, afternoon = DIGEST_TIMES
    if now.hour < 12:
        return (now.date() - timedelta(days=1)).isoformat(), afternoon
    return now.date().isoformat(), morning


def resume_rank(job):
    """Best resume match first: High, then meets the stated minimums, then entry-level wording, then score."""
    import scoring
    entry = bool(job.get("entry_evidence")) or bool(scoring.ENTRY_TITLE_RE.search(job.get("title") or ""))
    minimums = {"yes": 0, "unchecked": 1, "stretch": 2}.get(job.get("minimums"), 1)
    return (daily_digest.ORDER.get(job.get("fit"), 2), minimums, not entry, -(job.get("fit_score") or 0))


def _done_with(entry):
    """True when the log says there is nothing left to do: applied, or closed, skipped or ruled out."""
    if not entry:
        return False
    if entry.get("status") == "applied":
        return True
    reason = entry.get("reason") or ""
    return entry.get("status") == "attempted" and (
        daily_digest.not_applied_kind(reason) == "closed" or "graded low" in reason.lower())


def window_jobs(store, now, sent=(), entries=None):
    """Every fit job found since the last wrap-up that is still open to him, best resume match first."""
    since = window_start(now)
    seen = {daily_digest._key(u) for u in sent}
    entries = entries or {}
    found = [j for j in store.values() if (j.get("found_on") or "", j.get("found_at") or "00:00") >= since]
    jobs = []
    for job in daily_digest.fit_jobs(found):
        if daily_digest._key(job.get("url")) in seen or _done_with(daily_digest.log_entry(job, entries)):
            continue
        try:
            age = (now.date() - date.fromisoformat((job.get("date") or "")[:10])).days
        except ValueError:
            age = 0
        if age <= MAX_POSTING_AGE:
            jobs.append(job)
    return sorted(jobs, key=resume_rank)


def top_jobs(jobs, n=TOP_JOBS):
    """The first `n`, one per company."""
    picked, companies = [], set()
    for job in jobs:
        company = (job.get("company") or "").strip().lower()
        if company and company in companies:
            continue
        companies.add(company)
        picked.append(job)
        if len(picked) == n:
            break
    return picked


def handling_label(job, entry=None):
    """Who has to apply."""
    if entry and entry.get("status") == "attempted":
        kind = daily_digest.not_applied_kind(entry.get("reason") or "")
        why = "was blocked" if kind == "blocked" else "could not finish"
        return f"🖐 Apply by hand: the AI {why}"
    if entry:
        return "🖐 Apply by hand"
    import apply_agent  # imported here: apply_agent imports this module
    if apply_agent.auto_apply_ok(job) and not apply_agent.not_queued_reason(job):
        return "🤖 The AI will try this one"
    return "🖐 Apply by hand"


def _short(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _resume_line(job):
    """What in the posting matches the resume, and what it asks for that he is short of."""
    lines = []
    for reason in job.get("fit_reasons") or []:
        if reason.startswith("The posting overlaps your stack and work:"):
            lines.append("Matches: " + _short(reason.split(":", 1)[1].strip().rstrip("."), 110))
            break
    if job.get("minimums") == "stretch":
        lines.append("⚠ Stretch: " + _short(job.get("minimums_note"), 110))
    elif job.get("minimums") == "unchecked":
        lines.append("⚠ Requirements not read; check them before applying")
    return lines


def format_job(number, job, entry=None, detail=True):
    esc = html.escape
    link = daily_digest.apply_link(job)
    title = esc(_short(job.get("title") or "Untitled", 90))
    head = f'<a href="{esc(link, quote=True)}">{title}</a>' if link else title
    score = job.get("fit_score")
    meta = [esc(_short(job.get("company") or "Company not listed", 40)), esc(_short(daily_digest._where(job), 45)),
            (job.get("fit") or "").capitalize() + (f" {score}" if score is not None else "")]
    lines = [f"<b>{number}. {head}</b>", " · ".join(meta)]
    if detail:
        lines += [esc(line) for line in _resume_line(job)]
    mark = company_standing.mark_line(job.get("company"))
    if mark and not mark.startswith("○"):
        lines.append(mark)
    lines.append(handling_label(job, entry))
    return "\n".join(lines)


_NAMED = re.compile(r"^<b>(?!Applied:|Could not|Over to|Not applied)(.+?)</b> · (.+)$", re.M)


def agent_summary(notices):
    """A few lines for the queued notices: what was applied to, and how many it could not do."""
    applied, unfinished, problems = [], set(), 0
    for text in notices:
        named = _NAMED.search(text)
        name = f"{named.group(1)} · {named.group(2)}" if named else text.splitlines()[0]
        if "<b>Applied:</b>" in text:
            if name not in applied:
                applied.append(name)
        elif "<b>Could not finish:</b>" in text or "<b>Over to you:</b>" in text:
            unfinished.add(name)
        elif "<b>Tracking problem" in text:
            problems += 1
    lines = []
    if applied:
        lines.append(f"🎉 AI applied to {len(applied)}:")
        lines += [f"• {_short(name, 90)}" for name in applied[:APPLIED_LINES]]
        if len(applied) > APPLIED_LINES:
            lines.append(f"• and {len(applied) - APPLIED_LINES} more")
    if unfinished:
        lines.append(f"🖐 {len(unfinished)} it could not finish (marked in daily/latest.docx)")
    if problems:
        lines.append("⚠ A tracking problem was found. Send /audit")
    return "\n".join(lines)


def build_wrap_up(jobs, total, notices, now, entries=None):
    """The one message of a wrap-up."""
    entries = entries or {}
    morning = now.hour < 12
    since = "4 PM yesterday" if morning else "8 AM today"
    head = f"<b>{'🌅 Morning' if morning else '🌇 Afternoon'} wrap-up · {now:%a %b} {now.day}</b>"
    if jobs:
        intro = f"Top {len(jobs)} for your resume, from {total} new job{'s' if total != 1 else ''} since {since}:"
    else:
        intro = f"No new jobs that fit your resume since {since}."
    summary = agent_summary(notices)
    for detail in (True, False):  # Telegram takes one message; drop the match lines before splitting anything
        blocks = [f"{head}\n{intro}"]
        blocks += [format_job(n, j, daily_digest.log_entry(j, entries), detail) for n, j in enumerate(jobs, 1)]
        if summary:
            blocks.append(summary)
        message = "\n\n".join(blocks)
        if len(message) <= MESSAGE_LIMIT:
            break
    return message


def send_wrap_up(store, now=None, env=None, send=send_message, company_check=None):
    """Send one wrap-up. Returns how many jobs were in it.

    Each company in the top five is checked once, the first time it arrives.
    """
    env = read_env() if env is None else env
    if not env.get("TELEGRAM_BOT_TOKEN") or not env.get("TELEGRAM_CHAT_ID"):
        return 0
    now = now or datetime.now()
    entries = daily_digest.result_entries()
    sent = load_sent()
    jobs = window_jobs(store, now, sent, entries)
    top = top_jobs(jobs)
    check = company_standing.ensure if company_check is None else company_check
    for job in top:
        try:
            check(job.get("company") or "")
        except Exception:
            pass
    notices = take_notices()
    send(build_wrap_up(top, len(jobs), notices, now, entries), env)  # a failed send keeps the notices for next time
    done_notices()
    save_sent(sent | {j.get("url") for j in top if j.get("url")})
    return len(top)


def load_store_settled(tries=6, pause=20):
    """The job store, read again if a search is writing it at this moment (a half-written file is not JSON)."""
    for attempt in range(tries):
        try:
            return daily_digest.load_store()
        except ValueError:
            if attempt == tries - 1:
                raise
            time.sleep(pause)


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    cmd = args[0] if args else "digest"
    try:
        if cmd == "setup":
            wait = 0
            if "--wait" in args:
                wait = int(args[args.index("--wait") + 1]) if len(args) > args.index("--wait") + 1 else 180
            chat = find_chat_id(wait=wait)
            if not chat:
                print("No message found. Open t.me/Jobseekme_bot in Telegram, press Start, send any message, then run this again.")
                return 1
            save_env_value("TELEGRAM_CHAT_ID", chat)
            print("Chat id saved to .env.")
            return 0
        if cmd == "test":
            send_message("Job search bot is connected.")
            print("Sent.")
            return 0
        if cmd == "digest":
            store = load_store_settled()
            print(f"sent {send_wrap_up(store)} job(s)")
            return 0
        if cmd == "preview":
            now, entries = datetime.now(), daily_digest.result_entries()
            jobs = window_jobs(load_store_settled(), now, load_sent(), entries)
            sys.stdout.reconfigure(encoding="utf-8")
            print(build_wrap_up(top_jobs(jobs), len(jobs), peek_notices(), now, entries))
            return 0
    except TelegramError as e:
        print(e)
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
