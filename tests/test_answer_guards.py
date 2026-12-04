"""A model's note to a reviewer must never be saved or submitted as an application answer.

The texts below are the real replies found in daily/apply_answer_log.json and daily/apply_answers.json on
2026-11-30 (file paths shortened). Antigravity in plan mode wrote four of them; the fifth is a wrong pick on a
yes/no location question.
"""
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
import agent_runner  # noqa: E402
import apply_answers  # noqa: E402
import apply_forms  # noqa: E402

PLAN_NOTES = [
    "I have created a detailed implementation plan artifact for the answer. Please review the plan in the artifact "
    "below and let me know if it looks good or if you’d like any changes. "
    "[motivation_answer_plan.md](file:///C:/Users/x/.gemini/antigravity-cli/brain/6a8d/motivation_answer_plan.md)",
    "I’ve drafted a detailed implementation plan for the cover letter. Please review the plan and let me know if "
    "you’d like any changes or have answers to the open questions before I generate the final text.",
    "I’ve created a concise planning artifact outlining the draft answer for the “What interests you in working at "
    "Stedi?” question. Please review the plan here: [stedi_interest_answer_plan.md](file:///C:/Users/x/plan.md)",
    "I’ve drafted a detailed implementation plan for the cover letter. You can review it here: "
    "[cover_letter_plan.md](file:///C:/Users/x/cover_letter_plan.md) **Open questions for you** - The resume lists PyTorch.",
    "I have created [implementation_plan.md](file:///C:/Users/x/implementation_plan.md) for your review. Before I "
    "output the final submission-ready text, please confirm what the `Company` field on the GAF application expects:",
]
REAL_ANSWERS = [
    "I ran 100+ live product demos for police chiefs, mayors and city councils.",
    "Yes. I read and write TypeScript, JavaScript, Python and SQL in the apps I ship.",
    "https://acolyer13.github.io/WebPortfolio/",
    "No. I have not used Google Tag Manager.",
]
JOB = {"title": "Solutions Engineer", "company": "Acme"}
LOCATION_Q = ("Can you work in the location and workplace type (remote, hybrid, or onsite) listed in the job posting? "
              "If the role is fully remote and you can work from where you live right now, select “Yes, I can work this way now.\"*")


def runner(text):
    return lambda *a, **k: SimpleNamespace(ok=True, text=text, provider="antigravity", attempts=[])


def field(label, kind="radio", options=()):
    return apply_forms.Field(kind=kind, label=label, key=apply_answers.normalize_label(label), required=True,
                             options=list(options))


@pytest.mark.parametrize("note", PLAN_NOTES)
def test_a_note_to_a_reviewer_is_not_an_answer(note):
    assert apply_answers.draft_problem(note)


@pytest.mark.parametrize("answer", REAL_ANSWERS)
def test_a_real_answer_is_left_alone(answer):
    assert apply_answers.draft_problem(answer) is None


@pytest.mark.parametrize("note", PLAN_NOTES)
def test_draft_refuses_a_note_to_a_reviewer(note):
    text, why = apply_answers.draft("Why us?", JOB, runner(note))
    assert text is None and why


@pytest.mark.parametrize("note", PLAN_NOTES)
def test_a_note_to_a_reviewer_is_never_saved(tmp_path, note):
    log, bank = tmp_path / "log.json", tmp_path / "bank.json"
    assert apply_answers.log_answer("Cover letter", note, "AI draft (antigravity)", JOB, path=log) is False
    assert apply_answers.save_to_bank("cover letter", "Cover letter", note, path=bank) is False
    assert not log.exists() and not bank.exists()


def test_adams_own_words_are_still_logged(tmp_path):
    log = tmp_path / "log.json"
    assert apply_answers.log_answer("Anything else?", "Please let me know if you need references.", "Adam", JOB, path=log)


def test_antigravity_plan_reply_fails_so_the_next_provider_is_tried(monkeypatch):
    reply = subprocess.CompletedProcess([], 0, stdout='{"status": "SUCCESS", "response": %s}' % __import__("json").dumps(PLAN_NOTES[0]),
                                        stderr="")
    monkeypatch.setattr(agent_runner, "_run", lambda *a, **k: reply)
    with pytest.raises(agent_runner.ProviderFailed, match="a plan, not the answer"):
        agent_runner.run_antigravity("p", ".", 5, 1)
    result = agent_runner.run_agent("p", providers=[("antigravity", agent_runner.run_antigravity),
                                                    ("grok", lambda *a, **k: "A real answer.")])
    assert result.ok and result.provider == "grok" and result.attempts[0][0] == "antigravity"


def test_the_prompt_says_nobody_reviews_the_draft():
    prompt = apply_answers.draft_prompt("Why us?", JOB, "answer", history=[])
    assert "A person will read your draft" not in prompt
    assert "Nobody reviews this" in prompt and "Answer the question that was asked" in prompt


def test_work_in_the_listed_location_is_a_yes_and_prefers_the_relocation_choice():
    options = ["Yes, I can work this way now.", "Yes, I am willing to relocate.", "No, I cannot work this way."]
    assert apply_answers.resolve(field(LOCATION_Q, options=options), apply_answers.DEFAULT_PROFILE, {}) == (
        "fill", "Yes, I am willing to relocate.", "profile")
    two = ["Yes, I can work this way now.", "No, I cannot work this way."]
    assert apply_answers.resolve(field(LOCATION_Q, options=two), apply_answers.DEFAULT_PROFILE, {}) == (
        "fill", "Yes, I can work this way now.", "profile")


def test_a_negated_listed_location_question_is_not_answered_yes():
    label = "Are you unable to work in the location listed in the job posting?"
    outcome = apply_answers.resolve(field(label, options=["Yes", "No"]), apply_answers.DEFAULT_PROFILE, {})
    assert outcome[:2] != ("fill", "Yes")
