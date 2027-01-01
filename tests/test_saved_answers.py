"""An answer the AI saved never outranks a standing answer, and a guess is never saved.

On 2026-12-31 the saved answers held "No" to relocating, "Afghanistan" as his country and "I can talk through this in an
interview." as his ZIP code. Each came from one bad draft and was sent to every later form that asked the same thing.
"""
from datetime import date

import pytest

import apply_answers as aa
from apply_forms import Field, normalize_label

PROFILE = {**aa.DEFAULT_PROFILE, "zip": "12345", "address": "1 Main St"}
YES_NO = ["Yes", "No"]


class Result:
    def __init__(self, text):
        self.ok, self.text, self.provider, self.attempts = bool(text), text, "grok", [("grok", "down")]


def says(text):
    return lambda *a, **k: Result(text)


def make(label, kind="combobox", options=None, required=True):
    return Field(kind=kind, label=label, key=normalize_label(label), required=required, options=list(options or []))


def answer(label, kind="combobox", options=None, job=None, saved=None, by="grok"):
    f = make(label, kind, options)
    bank = {} if saved is None else {f.key: {"label": label, "answer": saved, "by": by}}
    return aa.resolve(f, PROFILE, bank, {}, job)


LIVE_OR_MOVE = "Do you currently live in, or plan to relocate to, the specified location to meet this in-office requirement?*"
LIVE_OR_MOVE_OPTIONS = ["Yes, I live here", "Yes, I plan to relocate", "No"]


def test_a_wrong_saved_no_does_not_beat_his_yes_to_relocating():
    assert answer(LIVE_OR_MOVE, options=LIVE_OR_MOVE_OPTIONS, saved="No") == ("fill", "Yes, I plan to relocate", "profile")


def test_an_answer_adam_wrote_still_wins():
    assert answer(LIVE_OR_MOVE, options=LIVE_OR_MOVE_OPTIONS, saved="No", by="Adam") == ("fill", "No", "saved")


def test_he_says_he_lives_there_only_for_a_job_nearby():
    assert answer(LIVE_OR_MOVE, options=LIVE_OR_MOVE_OPTIONS, job={"location": "Minneapolis, MN"})[1] == "Yes, I live here"
    assert answer(LIVE_OR_MOVE, options=LIVE_OR_MOVE_OPTIONS, job={"location": "Salt Lake City, UT"})[1] == "Yes, I plan to relocate"


@pytest.mark.parametrize("label, options, expected", [
    ("This role requires in-office work three days per week (Mon, Wed, Thurs). Do you acknowledge and agree to this requirement?*",
     ["Yes, I’m currently located here", "Yes, I’d relocate prior to the start of the role", "No, I’m not located nearby"],
     "Yes, I’d relocate prior to the start of the role"),
    ("If this position requires being in the office, are you within a 60-minute commute or willing to relocate?",
     ["Yes: I live nearby or the role is remote", "Yes: I am willing to relocate", "No"], "Yes: I am willing to relocate"),
    ("If you are not currently located in or near NYC, are you willing to relocate?",
     ["I am currently located in or near NYC.", "I am not currently located in or near NYC, but am willing to relocate.",
      "I am not currently located in NYC, and I am not willing to relocate."],
     "I am not currently located in or near NYC, but am willing to relocate."),
    ("This role is 5 days/week in office in NYC. Are you ok with that?", YES_NO, "Yes"),
    ("This role requires working from our Chicago office 3 days per week. Are you able to meet this expectation?", YES_NO, "Yes"),
    ("I have a High School Diploma / GED?*", YES_NO, "Yes"),
    ("AI Policy for Interviewers*", YES_NO, "Yes"),
    ("This role focuses on business intelligence. Please confirm that you understand this is not a Data Engineer position "
     "and are happy to proceed on that basis.*", YES_NO, "Yes"),
    ("Are you located in one of the following countries: Canada, the United States or Mexico?", YES_NO, "Yes"),
    ("End date month*", ["January", "May", "November"], "May"),
    ("How many years of hands-on experience do you have building and deploying AI/LLM solutions in production?*",
     ["No experience", "Less than 1 year", "1–2 years", "2–4 years", "5+ years"], "1–2 years"),
    ("How many years of B2B sales experience do you have?", ["0-5", "5-10", "10-15"], "5-10"),
    ("Where did you first hear about this role?*", ["Events", "LinkedIn", "Other"], "LinkedIn"),
])
def test_questions_with_one_right_answer(label, options, expected):
    wrong = next(o for o in options if o != expected)
    assert answer(label, options=options, saved=wrong)[:2] == ("fill", expected)


@pytest.mark.parametrize("label", [
    "Do you require relocation assistance?",
    "Do you currently live within commuting distance of our Denver office?",
    "Do you require an accommodation to work in the office 3 days per week?",
    "Do you have the required Microsoft Office experience?",
    "How many years of experience do you have working with customers in a pre-sales, technical consulting or solutions architect role?",
    "How many years of paid professional experience do you have as a software developer?",
])
def test_the_new_rules_leave_these_alone(label):
    options = ["0-1 years", "2-4 years", "5-7 years"] if label.startswith("How many") else YES_NO
    assert aa._always_true(make(label, options=options), PROFILE, {"location": "Denver, CO"}) is None


@pytest.mark.parametrize("label", ["Please choose the country in which you are located.*", "Current Country*", "Preferred work countries*"])
def test_his_country_is_never_the_first_one_on_the_list(label):
    cut = [f"Country {n}" for n in range(aa.LIST_CUT)]
    assert answer(label, options=cut, saved="Country 0")[:2] == ("fill", "United States")


@pytest.mark.parametrize("label, expected", [
    ("What is the zip code of your primary residence?*", "12345"),
    ("Please enter your ZIP code.*", "12345"),
    ("Full Middle Name*", "N/A"),
    ("Are you related to anyone that is a current employee of Acme, if so who?*", "None"),
    ("Date (mm/dd/yyyy)*", date.today().strftime("%m/%d/%Y")),
])
def test_text_boxes_never_get_the_interview_line(label, expected):
    assert answer(label, "text", saved=aa.FILLER)[:2] == ("fill", expected)


def test_the_second_address_line_1_on_a_form_is_the_street():
    f = make("Address Line 1", "text")
    f.key = "address line 1 2"  # the reader numbers a repeated label
    assert aa.resolve(f, PROFILE, {}, {})[:2] == ("fill", "1 Main St")


@pytest.mark.parametrize("where, expected", [
    ("Remote (United States)", "Yes"), ("Minnetonka, MN", "Yes"), ("Salt Lake City, UT", "No"),
])
def test_living_in_the_listed_location_depends_on_the_job(where, expected):
    label = "Do you live in the listed location for this position?"
    assert answer(label, "radio", YES_NO, job={"location": where}, saved="Yes")[:2] == ("fill", expected)


def test_a_saved_answer_that_is_not_on_this_list_is_not_used():
    label = "Which team fits you best?"
    assert answer(label, "select", ["Red", "Blue"], saved="Green")[0] == "ask"
    assert answer(label, "select", ["Red", "Green"], saved="Green") == ("fill", "Green", "saved")


@pytest.mark.parametrize("label, text, by, kind", [
    ("Favorite color", "Red", "needs facts only Adam has", "select"),
    ("Favorite color", "Red", "no AI provider answered (grok: down)", "select"),
    ("Middle name", aa.FILLER, "generated", "text"),
    ("Select", "Yes", "grok", "combobox"),
    ("To", "Some words", "grok", "date"),
    ("Do you live in the listed location for this position?", "Yes", "grok", "radio"),
    ("Date", "11/30/2026", "grok", "text"),
    ("Professional references", r"C:\Resumes\a.pdf", "resume", "file"),
])
def test_guesses_and_one_job_answers_are_not_saved(tmp_path, label, text, by, kind):
    path = tmp_path / "bank.json"
    assert aa.save_to_bank(normalize_label(label), label, text, path=path, by=by, kind=kind) is False
    assert not path.exists()


def test_an_old_guess_is_not_reused():
    assert answer("Have you had any moving violations?", "radio", YES_NO, saved="No", by="needs facts only Adam has")[0] == "ask"


def test_a_real_answer_is_saved_with_who_wrote_it(tmp_path):
    path = tmp_path / "bank.json"
    assert aa.save_to_bank("are you a cpa", "Are you a CPA?", "No", path=path, by="grok", kind="radio")
    assert aa.load_bank(path)["are you a cpa"]["by"] == "grok"


def test_a_choice_missing_from_a_cut_short_list_is_typed_not_replaced():
    f = make("Which city do you want to work in?", options=[f"City {n}" for n in range(aa.LIST_CUT)])
    assert aa.generate_answer(f, PROFILE, {}, says("Minneapolis")) == ("Minneapolis", "grok")
