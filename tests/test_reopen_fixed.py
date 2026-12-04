"""Jobs stopped by a cause fixed on 2026-12-01 are tried once more, once, and only when the agent would try them."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_apply_agent import BASIC, URL, env, make_agent  # noqa: E402,F401

NOFORM = "no application form found on the page"
GRAD = "Could not fill a required field (what is your expected graduation year): no option matches '2019' (choices: [])"


def _jobs(agent, job):
    job.update(status="handed_off", reason=NOFORM, url="https://jobs.workable.com/view/abc/x", fit="high")
    other = dict(job, id="j2", url=URL + "2", reason=GRAD, fit="high", title="Software Engineer - New Grad")
    wall = dict(job, id="j3", url="https://www.linkedin.com/jobs/view/1", reason=NOFORM)
    medium = dict(job, id="j4", url=URL + "4", reason=GRAD, fit="medium", title="Implementation Consultant")
    for j in (other, wall, medium):
        agent.jobs[j["id"]] = j
    return other, wall, medium


def test_cookie_blocked_workable_and_graduation_jobs_go_back_in_the_queue(env):
    agent, tg, forms, job = make_agent(env, BASIC)
    other, wall, medium = _jobs(agent, job)
    assert agent.reopen_fixed() == 2
    assert job["status"] == "queued" and other["status"] == "queued"
    assert wall["status"] == "handed_off"      # a LinkedIn wall is not fixed by this change
    assert medium["status"] == "handed_off"    # Medium without entry-level evidence is not tried


def test_a_job_is_reopened_only_once(env):
    agent, tg, forms, job = make_agent(env, BASIC)
    _jobs(agent, job)
    assert agent.reopen_fixed() == 2
    job["status"] = "handed_off"
    job["reason"] = NOFORM
    assert agent.reopen_fixed() == 0 and job["status"] == "handed_off"


def test_a_work_authorization_list_stop_is_reopened(env):
    agent, tg, forms, job = make_agent(env, BASIC)
    job.update(status="handed_off", fit="high", url=URL + "9",
               reason="Could not fill a required field (work authorization): no option matches 'Yes' (choices: [])")
    assert agent.reopen_fixed() == 1 and job["status"] == "queued"


def test_a_rippling_page_that_showed_no_form_is_reopened(env):
    agent, tg, forms, job = make_agent(env, BASIC)
    job.update(status="handed_off", fit="high", url="https://ats.rippling.com/proshop/jobs/889b7b01", reason=NOFORM + " (no resume upload)")
    assert agent.reopen_fixed() == 1 and job["status"] == "queued"


def test_saving_state_survives_a_brief_file_lock(env, monkeypatch):
    """2026-12-01 21:20: Windows refused the swap of apply_state.tmp while another process read the file, and the listener crashed."""
    import pathlib
    agent, tg, forms, job = make_agent(env, BASIC)
    real, calls = pathlib.Path.replace, {"n": 0}

    def flaky(self, target):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("[WinError 5] Access is denied")
        return real(self, target)

    monkeypatch.setattr(pathlib.Path, "replace", flaky)
    monkeypatch.setattr("time.sleep", lambda s: None)
    agent.save()
    assert calls["n"] == 3 and agent.state_path.exists()


def test_a_workable_job_stopped_for_no_confirmation_is_reopened_once(env):
    agent, tg, forms, job = make_agent(env, BASIC)
    job.update(status="handed_off", fit="high", url="https://apply.workable.com/x/j/1/apply/",
               reason="No confirmation page, and no confirmation email, after a second attempt.")
    assert agent.reopen_fixed() == 1 and job["status"] == "queued"
    job["status"], job["reason"] = "handed_off", "No confirmation page, and no confirmation email, after a second attempt."
    assert agent.reopen_fixed() == 0
