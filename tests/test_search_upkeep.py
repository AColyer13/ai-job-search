"""The search must get back to a one-day window, and seen_jobs.json must stop growing without limit.

Found 2026-11-30: The Muse API answered 404 on every run from Nov 7, cmd_search refused to record a finished
search while any source failed, and so every one of 7 daily runs asked LinkedIn and freehire for 14 days.
The Hacker News source read a copycat thread and returned nothing. seen_jobs.json was 162 MB.
"""
import email.message
import json
import sys
import urllib.error
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
import pipeline  # noqa: E402


def _search(tmp_path, monkeypatch, cli_rc=0, http=None):
    monkeypatch.setattr(pipeline, "_run_cli_query", lambda *a, **k: cli_rc)
    monkeypatch.setattr(pipeline, "LAST_RUN_PATH", tmp_path / "last_run.json")
    monkeypatch.setattr(pipeline, "QUERIES_PATH", tmp_path / "queries.json")
    monkeypatch.setattr(pipeline, "HTTP_SOURCES", http or {})
    (tmp_path / "queries.json").write_text(json.dumps({
        "cli_queries": [{"name": "li_t", "portal": "linkedin-search", "args": ["search"]}],
        "http_sources": list(http or {}),
    }), encoding="utf-8")
    monkeypatch.setattr(pipeline, "run_dir", lambda args: tmp_path / "run")
    args = type("A", (), {"only": None, "skip": None, "workers": 1, "window_days": None})()
    assert pipeline.cmd_search(args) == 0
    return (tmp_path / "last_run.json").exists()


def _boom():
    raise RuntimeError("all 8 The Muse request(s) failed: HTTP Error 404: Not Found")


def test_a_dead_http_source_does_not_hold_the_search_window_open(tmp_path, monkeypatch, capsys):
    assert _search(tmp_path, monkeypatch, http={"muse": _boom, "ok": lambda: []})
    out = capsys.readouterr().out
    assert "FAIL muse" in out and "DONE fails=1" in out


def test_a_failed_cli_query_still_keeps_the_window_open(tmp_path, monkeypatch):
    assert not _search(tmp_path, monkeypatch, cli_rc=1, http={"ok": lambda: []})


def test_muse_404_is_a_skip_after_one_request(monkeypatch):
    calls = []

    def gone(url, headers=None, **k):
        calls.append(url)
        raise urllib.error.HTTPError(url, 404, "Not Found", email.message.Message(), None)

    monkeypatch.setattr(pipeline, "_get_json", gone)
    with pytest.raises(pipeline.SkipSource, match="404"):
        pipeline.src_muse()
    assert len(calls) == 1


def test_hn_reads_the_whoishiring_thread_not_a_copycat(monkeypatch):
    asked = []

    def fake(url, **k):
        asked.append(url)
        if "search_by_date" in url:
            return {"hits": [
                {"objectID": "1", "title": "Ask HN: Who wants to be hired? (November 2026)"},
                {"objectID": "2", "title": "Ask HN: Who is hiring? (November 2026)"},
                {"objectID": "3", "title": "Ask HN: Who is hiring? (October 2026)"},
            ]}
        return {"children": [{"id": 9, "created_at": "2026-11-02T10:00:00Z",
                              "text": "Acme | Junior Software Engineer | Remote (US)  We build things."}]}

    monkeypatch.setattr(pipeline, "_get_json", fake)
    rows = pipeline.src_hn_hiring()
    assert "author_whoishiring" in asked[0] and asked[1].endswith("/items/2")
    assert rows[0]["company"] == "Acme" and rows[0]["title"] == "Junior Software Engineer"


def _old(days):
    return (date.today() - timedelta(days=days)).isoformat()


def test_expire_drops_only_old_skipped_entries_from_dated_sources(tmp_path, monkeypatch, capsys):
    seen = {
        "old_low": {"status": "skipped", "first_seen": _old(60), "portal": "freehire-search"},
        "old_expired": {"status": "expired", "first_seen": _old(60), "portal": "linkedin-search"},
        "old_board": {"status": "skipped", "first_seen": _old(60), "portal": "boards-greenhouse"},  # still listed while open
        "old_new": {"status": "new", "first_seen": _old(10), "portal": "jooble"},
        "recent": {"status": "skipped", "first_seen": _old(30), "portal": "freehire-search"},
        "no_date": {"status": "skipped", "portal": "freehire-search"},
    }
    path = tmp_path / "seen_jobs.json"
    path.write_text(json.dumps({"seen": seen}), encoding="utf-8")
    monkeypatch.setattr(pipeline, "SEEN_PATH", path)

    dry = type("A", (), {"days": 21, "dry_run": True, "prune_days": 45})()
    assert pipeline.cmd_expire(dry) == 0
    assert "would drop 2" in capsys.readouterr().out
    assert set(json.loads(path.read_text(encoding="utf-8"))["seen"]) == set(seen)

    assert pipeline.cmd_expire(type("A", (), {"days": 21, "dry_run": False, "prune_days": 45})()) == 0
    assert set(pipeline.load_seen()["seen"]) == {"old_board", "old_new", "recent", "no_date"}

    keep = type("A", (), {"days": 21, "dry_run": False, "prune_days": 0})()
    path.write_text(json.dumps({"seen": seen}), encoding="utf-8")
    assert pipeline.cmd_expire(keep) == 0
    assert set(pipeline.load_seen()["seen"]) == set(seen)


def test_seen_file_is_stored_slim_and_reads_back_the_same(tmp_path, monkeypatch):
    path = tmp_path / "seen_jobs.json"
    monkeypatch.setattr(pipeline, "SEEN_PATH", path)
    seen = {
        "https://a.example/1": {"title": "Développeur “junior”", "company": "A", "url": "https://a.example/1",
                                "first_seen": "2026-11-01", "fit": "low", "status": "skipped", "portal": "jooble"},
        "https://b.example/2?utm=x": {"title": "SWE", "company": "B", "url": "https://b.example/2", "status": "new"},
    }
    pipeline.save_seen({"seen": seen})
    text = path.read_text(encoding="utf-8")
    assert text.count("https://a.example/1") == 1          # the key, not a second copy
    assert text.count("https://b.example/2") == 2          # a url that differs from its key is kept
    assert len(text.splitlines()) == 4 and not (tmp_path / "seen_jobs.json.tmp").exists()
    assert pipeline.load_seen() == {"seen": seen}
    pipeline.save_seen({"seen": {}})
    assert pipeline.load_seen() == {"seen": {}}
