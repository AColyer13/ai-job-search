"""Aim the search and the apply agent at the kind of job that has answered.

By 2026-11-30 the AI had 76 applications old enough to count and no positive reply; six of the seven applications
that reached an interview were entry-level, graduate or program seats (IBM, HPE, Vanguard, Smoothstack). These
tests hold the grading, the choice of which Medium jobs are tried, and the robot-check rule in place.
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_agent  # noqa: E402
import pipeline  # noqa: E402
import scoring  # noqa: E402
from test_apply_agent import BASIC, URL, env, make_agent  # noqa: E402,F401  (env is a fixture)

ENTRY_POSTING = (
    "This entry-level program is for recent graduates and career changers. You will rotate through application "
    "development teams building web applications with JavaScript, TypeScript, React, Python and SQL, with a mentor "
    "and structured training. No prior professional experience is required. Bachelor's degree in any field. "
    "You will write code, review pull requests, write tests and ship features with an agile team. "
) * 2


def grade(title, description="", location="Remote (United States)"):
    job = {"title": title, "company": "Acme", "location": location, "skills": [], "description": description}
    if description:
        job["body_status"] = "opened"
    scoring.grade_job(job)
    return job


# The titles of the applications that reached an interview, and program titles shaped like them.
@pytest.mark.parametrize("title", [
    "Entry Level Software Developer (130369)",
    "Graduate Systems/Software Engineer I",
    "Technology Leadership Program - Application Development (TX)",
    "Technology Development Program Associate",
    "Software Engineering Apprenticeship",
    "IT Rotational Program",
    "Software Engineer, New College Grad",
])
def test_entry_and_program_seats_grade_high_once_the_posting_is_read(title):
    job = grade(title, ENTRY_POSTING)
    assert job["fit"] == "high", job.get("fit_blockers")
    assert scoring.role_family(title) == "engineering" and scoring.ENTRY_TITLE_RE.search(title)
    assert grade(title)["fit"] == "medium"  # unread: kept on the list until the text is read


@pytest.mark.parametrize("title", [
    "Sales Leadership Program",                     # no technology field
    "Leadership Development Program",
    "Make it happen: Leadership Development Program",  # "it" is not IT
    "Mechanical Engineering Rotational Program",    # a field he does not work in
    "Nursing Apprenticeship",
    "Program Manager, Technology",
])
def test_a_program_outside_software_stays_low(title):
    assert grade(title, ENTRY_POSTING)["fit"] == "low"


@pytest.mark.parametrize("title", [
    "Junior Software Engineer – Early Career (Strong Problem solving & Coding Focus) – 100% Remote within Poland",
    "QA Engineer (Remote Poland)",
    "Junior Full Stack Developer - Canada",
    "Associate Solutions Engineer, Mexico",
])
def test_a_country_in_the_title_is_another_region(title):
    job = grade(title, ENTRY_POSTING)
    assert job["fit"] == "low" and "another region" in " ".join(job["fit_blockers"])


@pytest.mark.parametrize("title", [
    "Junior Software Engineer (Remote, US or Canada)",
    "Associate Solutions Engineer - United States",
    "Junior Software Engineer, New Mexico",
])
def test_a_title_that_names_the_us_or_a_state_is_not_another_region(title):
    assert not scoring.title_names_another_country(title)


def test_the_pallet_company_and_pallet_are_one_employer():
    assert pipeline.company_key("The Pallet Company") == pipeline.company_key("Pallet") == "pallet"
    assert pipeline.company_key("The Trade Desk, Inc.") == pipeline.company_key("Trade Desk")
    assert pipeline.company_key("The") == "the"


# ---- which jobs the agent tries by itself

def test_medium_is_tried_only_with_entry_level_evidence():
    ok = apply_agent.auto_apply_ok
    assert ok({"fit": "high", "title": "Solutions Engineer"}, medium="entry")
    assert not ok({"fit": "medium", "title": "Solutions Engineer"}, medium="entry")
    assert ok({"fit": "medium", "title": "Solutions Engineer", "entry_evidence": True}, medium="entry")
    assert ok({"fit": "medium", "title": "Associate Solutions Engineer"}, medium="entry")
    assert ok({"fit": "medium", "title": "Technology Leadership Program"}, medium="entry")
    assert ok({"fit": "medium", "title": "Solutions Engineer"}, medium="all")
    assert not ok({"fit": "medium", "title": "Junior Developer", "entry_evidence": True}, medium="none")
    assert not ok({"fit": "low", "title": "Junior Developer"}, medium="all")
    assert not ok({"fit": "high", "title": "X"}, fits=("medium",), medium="all")


@pytest.mark.parametrize("value,expected", [("", "entry"), ("ALL", "all"), ("none", "none"), ("sometimes", "entry")])
def test_apply_medium_setting(monkeypatch, value, expected):
    monkeypatch.setattr(apply_agent, "setting", lambda name, default="": value or default)
    assert apply_agent.apply_medium() == expected


def test_the_queue_leaves_a_plain_medium_job_alone(env, monkeypatch):
    cands = [{"url": URL + "1", "title": "Solutions Engineer", "company": "A", "fit": "medium"},
             {"url": URL + "2", "title": "Junior Developer", "company": "B", "fit": "medium"},
             {"url": URL + "3", "title": "Solutions Engineer", "company": "C", "fit": "high"}]
    monkeypatch.setattr(apply_agent, "setting", lambda name, default="": default)
    agent, *_ = make_agent(env, BASIC)
    agent.jobs.clear()
    assert sorted(j["company"] for j in agent.queue(cands)) == ["B", "C"]
    assert env.logged == []  # the job that is not tried gets no mark and no log entry
    monkeypatch.setattr(apply_agent, "setting", lambda name, default="": "all" if name == "APPLY_MEDIUM" else default)
    assert [j["company"] for j in agent.queue(cands)] == ["A"]


# ---- a site that only ever answers with a robot check

TODAY = date(2026, 11, 30)
ROBOT = "a robot check (Cloudflare or similar) blocked the page; the agent does not solve it"


def entry(n, reason=ROBOT, days_ago=1, host="walled.example", status="attempted", company=None):
    when = (TODAY - timedelta(days=days_ago)).isoformat()
    return {"url": f"https://{host}/job/{n}", "company": company or f"Firm {n}", "status": status, "reason": reason,
            "date_attempted": when if status != "applied" else "", "date_applied": when if status == "applied" else ""}


def test_five_robot_checks_in_a_row_close_the_site():
    rows = [entry(n) for n in range(5)]
    assert apply_agent.robot_walled("https://www.walled.example/job/9", rows, TODAY) == "walled.example"
    assert apply_agent.robot_walled("https://other.example/job/9", rows, TODAY) == ""
    assert apply_agent.robot_walled("https://walled.example/job/9", rows[:4], TODAY) == ""


def test_one_job_that_went_through_reopens_the_site():
    rows = [entry(n) for n in range(5)] + [entry(5, reason="", status="applied", days_ago=0)]
    assert apply_agent.robot_walled("https://walled.example/job/9", rows, TODAY) == ""
    rows = [entry(n) for n in range(4)] + [entry(4, reason="required questions still empty: GPA")]
    assert apply_agent.robot_walled("https://walled.example/job/9", rows, TODAY) == ""


def test_the_site_is_tried_again_after_a_week_and_closes_again_on_another_check():
    old = [entry(n, days_ago=8) for n in range(5)]
    assert apply_agent.robot_walled("https://walled.example/job/9", old, TODAY) == ""
    skipped = entry(7, reason=f"Robot check 5 times {apply_agent.ROBOT_SITE_MARK} (walled.example)", days_ago=3)
    assert apply_agent.robot_walled("https://walled.example/job/9", old + [skipped], TODAY) == ""  # never opened
    assert apply_agent.robot_walled("https://walled.example/job/9", old + [entry(8, days_ago=0)], TODAY) == "walled.example"


def test_one_employers_captcha_does_not_close_a_shared_site():
    rows = [entry(n, host="job-boards.greenhouse.io", company="Acme") for n in range(6)]
    assert apply_agent.robot_walled("https://job-boards.greenhouse.io/other/jobs/1", rows, TODAY) == ""


def test_a_walled_site_is_logged_without_opening_the_page(env):
    agent, tg, forms, job = make_agent(env, BASIC)
    today = date.today()
    for n in range(5):
        env.entries[f"u{n}"] = {**entry(n, host="job-boards.greenhouse.io"), "date_attempted": today.isoformat()}
    agent.advance()
    assert job["status"] == "handed_off" and forms.submitted == 0 and forms.filled == []
    assert env.logged[0][0] == "attempted" and apply_agent.ROBOT_SITE_MARK in env.logged[0][1]["reason"]
    assert apply_agent.daily_digest.not_applied_kind(env.logged[0][1]["reason"]) == "blocked"


# ---- two resumes: the same facts, sales-led for sales and pre-sales titles

@pytest.mark.parametrize("title,sales", [
    ("Solutions Engineer", True),
    ("Associate Sales Engineer - Remote", True),
    ("Pre-Sales Consultant", True),
    ("Technical Sales Representative", True),
    ("Solutions Architect, Public Sector", True),
    ("Technical Account Manager", True),
    ("Junior Software Engineer", False),
    ("Technology Leadership Program - Application Development (TX)", False),
    ("Forward Deployed Engineer", False),      # builds for a living
    ("Implementation Engineer", False),
    ("AI Search Quality Evaluator", False),
    ("", False),
])
def test_the_resume_follows_the_title(tmp_path, title, sales):
    main, led = tmp_path / "main.pdf", tmp_path / "sales.pdf"
    main.write_bytes(b"%PDF"), led.write_bytes(b"%PDF")
    profile = {"resume_pdf": str(main), "resume_pdf_sales": str(led)}
    assert apply_agent.apply_answers.resume_for({"title": title}, profile) == str(led if sales else main)


def test_a_sales_resume_that_is_not_on_disk_is_never_chosen(tmp_path):
    resume_for = apply_agent.apply_answers.resume_for
    main = str(tmp_path / "main.pdf")
    job = {"title": "Sales Engineer"}
    assert resume_for(job, {"resume_pdf": main, "resume_pdf_sales": str(tmp_path / "missing.pdf")}) == main
    assert resume_for(job, {"resume_pdf": main, "resume_pdf_sales": ""}) == main
    assert resume_for(job, {"resume_pdf": main}) == main


def test_a_sales_engineer_job_uploads_and_logs_the_sales_resume(env):
    led = env.tmp / "sales.pdf"
    led.write_bytes(b"%PDF")
    env.profile["resume_pdf_sales"] = str(led)
    agent, tg, forms, job = make_agent(env, BASIC)
    job["title"] = "Associate Solutions Engineer"
    agent.advance()
    assert job["status"] == "applied" and forms.filled[0]["resume cv"] == str(led)
    assert env.logged[0][1]["resume"] == str(led)  # the log names the file that went up


def test_a_software_job_keeps_the_main_resume_and_the_log_names_what_was_uploaded(env):
    led = env.tmp / "sales.pdf"
    led.write_bytes(b"%PDF")
    env.profile["resume_pdf_sales"] = str(led)
    agent, tg, forms, job = make_agent(env, BASIC)
    job["title"] = "Junior Software Engineer"
    agent.advance()
    assert forms.filled[0]["resume cv"] == env.profile["resume_pdf"] == env.logged[0][1]["resume"]
    # a choice made when the form was opened is the one the log gets, even if the title is edited afterwards
    job["title"] = "Sales Engineer"
    assert agent.profile_for(job)["resume_pdf"] == env.profile["resume_pdf"]
    assert agent.profile_for(job, choose=True)["resume_pdf"] == str(led)


def test_the_sales_resume_states_nothing_the_main_resume_does_not():
    """Only the summary and the order of the sections differ, so neither file can claim what the other does not."""
    import re
    root = Path(__file__).resolve().parent.parent / "documents" / "cv"
    if not (root / "resume_sales.md").exists() or not (root / "resume.md").exists():
        pytest.skip("the resume files are local only")
    main, sales = ((root / n).read_text(encoding="utf-8") for n in ("resume.md", "resume_sales.md"))

    def sections(text):
        parts = re.split(r"^## (.+)\n", text, flags=re.M)
        return {"header": parts[0].strip(), **{parts[i].strip(): parts[i + 1].strip() for i in range(1, len(parts), 2)}}

    a, b = sections(main), sections(sales)
    assert set(a) == set(b)
    assert {k: v for k, v in a.items() if k != "Summary"} == {k: v for k, v in b.items() if k != "Summary"}
    figures = re.findall(r"\$?\d[\d.,]*[KM+]*", b["Summary"])
    assert figures and all(f in main for f in figures)


# ---- on-site seats in the states he grades higher (CLAUDE.md, 2026-11-01)

@pytest.mark.parametrize("location", ["Dallas, TX", "Austin, Texas, USA", "Huntsville, AL", "Tampa, Florida, USA",
                                      "Atlanta, GA", "Salt Lake City, UT", "Greenville, SC", "Oklahoma City, OK"])
def test_an_onsite_seat_in_a_higher_grade_state_is_its_own_tier(location):
    assert pipeline.loc_tier(location) == "pref-reloc"
    assert "pref-reloc" in pipeline.WANTED_TIERS


@pytest.mark.parametrize("location", ["Portland, OR", "Seattle, WA", "Boston, MA", "Little Rock, AR", "New Orleans, LA",
                                      "United States"])
def test_other_onsite_relocation_is_still_dropped(location):
    assert pipeline.loc_tier(location) == "us-reloc"
    assert "us-reloc" not in pipeline.WANTED_TIERS


def test_minnesota_remote_and_gulf_coast_tiers_are_unchanged():
    assert pipeline.loc_tier("Edina, MN") == "mn"
    assert pipeline.loc_tier("Remote, Texas") == "remote"
    assert pipeline.loc_tier("Remote", "remote") == "remote"
    assert pipeline.loc_tier("Biloxi, MS") == "ms"
    assert pipeline.loc_tier("Jackson, MS") == "ms-inland"
    assert pipeline.loc_tier("Duluth, MN") == "mn-other"
    assert not {"mn-other", "ms-inland"} & set(pipeline.WANTED_TIERS)


def test_a_higher_grade_state_seat_is_listed_only_when_high_or_entry_level():
    assert pipeline.reloc_worth_listing({"fit": "high", "title": "Solutions Engineer"})
    assert pipeline.reloc_worth_listing({"fit": "medium", "title": "Junior Software Engineer"})
    assert pipeline.reloc_worth_listing({"fit": "medium", "title": "Software Engineer", "entry_evidence": True})
    assert not pipeline.reloc_worth_listing({"fit": "medium", "title": "Software Engineer"})
    assert not pipeline.reloc_worth_listing({"fit": "low", "title": "Junior Software Engineer"})


def test_a_dallas_job_is_graded_and_an_oregon_job_is_not_read(monkeypatch, tmp_path):
    read = []
    monkeypatch.setattr("posting_text.enrich", lambda jobs, only=None: read.extend(j["title"] for j in jobs if only(j)) or len(read))
    monkeypatch.setattr(pipeline, "load_seen", lambda: {"seen": {}})
    rows = [{"title": "Junior Software Engineer", "company": "Acme", "location": "Dallas, TX", "url": "https://x.example/1",
             "description": "", "skills": []},
            {"title": "Junior Software Engineer", "company": "Beta", "location": "Portland, OR", "url": "https://x.example/2",
             "description": "", "skills": []}]
    monkeypatch.setattr(pipeline, "_load_run_jobs", lambda rd: ([dict(r, portal="p", src="s") for r in rows], {}))
    import types
    monkeypatch.setattr(pipeline, "run_dir", lambda args: tmp_path)
    pipeline.cmd_process(types.SimpleNamespace(run_dir=str(tmp_path)))
    import json
    out = json.loads((tmp_path / "candidates.json").read_text(encoding="utf-8"))
    assert [j["company"] for j in out["new"]] == ["Acme"] and out["new"][0]["tier"] == "pref-reloc"
    assert read == ["Junior Software Engineer"]
