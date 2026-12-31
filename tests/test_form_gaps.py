"""Form questions that stopped real applications in December 2026, each with the answer it should have had."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
import apply_answers as aa  # noqa: E402
import apply_forms as af  # noqa: E402
import workday  # noqa: E402

PROFILE = dict(aa.DEFAULT_PROFILE)
YES_NO = ["Yes", "No"]


def field(label, kind="combobox", options=(), required=True):
    return af.Field(kind=kind, label=label, key=aa.normalize_label(label), required=required, options=list(options))


def answer(f, job=None):
    return aa.resolve(f, PROFILE, {}, [], job or {})[:2]


@pytest.mark.parametrize("kind, options", [("combobox", YES_NO), ("text", [])])
def test_a_relocation_question_that_names_a_city_is_not_answered_with_the_town(kind, options):
    label = ("This role is located in New York City and you will be required to be in the NYC office at least 50% "
             "of the work week. Are you either living in or willing to relocate to New York City?*")
    assert answer(field(label, kind=kind, options=options)) == ("fill", "Yes")


@pytest.mark.parametrize("label", ["Location (City)*", "City*", "What city do you live in?",
                                   "Where do you currently live?", "In what city are you located?"])
def test_a_question_asking_which_place_still_gets_the_place(label):
    outcome, value = answer(field(label, kind="text"))
    assert outcome == "fill" and value.startswith("Edina")


@pytest.mark.parametrize("town, wanted", [("Austin, TX", "No"), ("Remote (New York, NY)", "No"),
                                          ("Bloomington, MN", "Yes"), ("Minneapolis, MN", "Yes")])
def test_living_in_the_roles_city_depends_on_where_the_job_is(town, wanted):
    f = field("Are you currently located in the city where this role is based?", kind="select", options=YES_NO)
    assert answer(f, {"location": town}) == ("fill", wanted)


def test_living_in_the_roles_city_prefers_a_willing_to_relocate_choice():
    f = field("Are you currently located in the city where this role is based?", kind="select",
              options=["Yes", "No, but I am willing to relocate", "No"])
    assert answer(f, {"location": "Austin, TX"}) == ("fill", "No, but I am willing to relocate")


def test_living_in_the_roles_city_is_not_guessed_without_the_jobs_town():
    f = field("Are you currently located in the city where this role is based?", kind="select", options=YES_NO)
    assert answer(f, {})[0] == "ask"


DEPARTURES = ["Terminated", "Promoted", "Resigned", "Laid Off", "Currently Employed"]


def test_a_reason_for_leaving_list_gets_one_of_its_choices():
    f = field("Please share the reason for leaving your current role*", options=DEPARTURES)
    assert answer(f) == ("fill", "Currently Employed")


def test_a_reason_for_leaving_an_earlier_role_is_not_picked_blind():
    f = field("Reason for leaving your previous role", options=DEPARTURES)
    assert answer(f)[0] == "ask"
    f = field("Reason for leaving your previous role", options=["Resigned", "Contract ended"])
    assert answer(f) == ("fill", "Contract ended")


def test_a_reason_for_leaving_box_still_gets_the_written_reason():
    outcome, value = answer(field("Reason for leaving", kind="textarea"))
    assert outcome == "fill" and value.startswith("Epicor")


def test_a_required_county_box_is_filled():
    f = workday.WField(kind="text", label="County", key="county", required=True, options=[])
    resolver = workday.make_resolver(PROFILE, {}, [], {})
    assert resolver(f, "") == ("fill", "Hennepin")


def test_a_share_of_the_week_in_the_office_is_not_an_age():
    assert answer(field("Can you be in the office at least 50% of the week?")) != ("fill", "No")
    assert answer(field("Are you at least 18 years of age?")) == ("fill", "Yes")
    assert answer(field("You must be at least 21 to apply. Are you?")) == ("fill", "Yes")
    assert answer(field("Are you at least 65 years of age?")) == ("fill", "No")


# ---- the page: lists that load late, and boxes the page empties

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        try:
            chrome = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"no Chromium: {e}")
        yield chrome
        chrome.close()


@pytest.fixture()
def page(browser):
    tab = browser.new_page()
    yield tab
    tab.close()


# react-select as Greenhouse draws it: the typed text is not a choice, and this list answers two seconds later
LATE_LIST = """<div class="select__container"><div class="select__control">
<input class="select__input" id="d" role="combobox" aria-controls="lb"><span id="chosen"></span></div>
<div id="lb"></div></div>
<script>
const box = document.getElementById('d'), list = document.getElementById('lb');
box.addEventListener('input', () => {
  list.innerHTML = '';
  setTimeout(() => {
    list.innerHTML = '';
    for (const name of ['Marketing', 'Mathematics'].filter(n => n.toLowerCase().includes(box.value.toLowerCase()) && box.value)) {
      const o = document.createElement('div'); o.setAttribute('role', 'option'); o.textContent = name;
      o.onclick = () => { document.getElementById('chosen').textContent = name; box.value = ''; list.innerHTML = ''; };
      list.appendChild(o);
    }
  }, DELAY);
});
</script>"""


def test_a_list_that_answers_late_is_waited_for(page):
    page.set_content(LATE_LIST.replace("DELAY", "2000"))
    f = af.Field(kind="combobox", label="Discipline*", key="discipline", required=True, selectors=["#d"])
    assert af.fill(page, af.Form(url="", title="", ats="", fields=[f]), {"discipline": "Marketing"}) == {}
    assert page.locator("#chosen").inner_text() == "Marketing"


def test_typed_text_in_a_pick_from_the_list_box_is_not_called_a_choice(page, monkeypatch):
    monkeypatch.setattr(af, "OPTION_WAIT_MS", 500)
    page.set_content(LATE_LIST.replace("DELAY", "60000"))
    f = af.Field(kind="combobox", label="Discipline*", key="discipline", required=True, selectors=["#d"])
    errors = af.fill(page, af.Form(url="", title="", ats="", fields=[f]), {"discipline": "Marketing"})
    assert "no option matches" in errors["discipline"]


def test_a_box_the_page_empties_later_is_typed_again(page):
    page.set_content("""<input id="title"><textarea id="need"></textarea>
<script>
// the form redraws once, half a second after the last box is typed into (Ashby after it reads the resume)
let done = false;
document.getElementById('need').addEventListener('input', () => {
  if (done) return; done = true;
  setTimeout(() => { document.getElementById('title').value = ''; document.getElementById('need').value = ''; }, 500);
});
</script>""")
    fields = [af.Field(kind="text", label="Most Recent Job Title", key="title", required=True, selectors=["#title"]),
              af.Field(kind="textarea", label="Sponsorship Needs", key="need", required=True, selectors=["#need"])]
    errors = af.fill(page, af.Form(url="", title="", ats="", fields=fields), {"title": "AI Generalist Expert", "need": "No"})
    assert errors == {}
    assert (page.input_value("#title"), page.input_value("#need")) == ("AI Generalist Expert", "No")


def test_a_box_emptied_as_it_is_typed_is_typed_again_before_it_is_called_a_number_box(page):
    page.set_content("""<input id="title"><script>
let n = 0; const b = document.getElementById('title');
b.addEventListener('input', () => { if (n++ === 0) b.value = ''; });
</script>""")
    f = af.Field(kind="text", label="Most Recent Job Title", key="title", required=True, selectors=["#title"])
    assert af.fill(page, af.Form(url="", title="", ats="", fields=[f]), {"title": "AI Generalist Expert"}) == {}
    assert page.input_value("#title") == "AI Generalist Expert"


def test_a_dropdown_that_redraws_mid_click_is_opened_once_more(page, monkeypatch):
    calls = []

    def flaky(tab, f, value):
        calls.append(value)
        if len(calls) == 1:
            raise playwright.TimeoutError("Locator.click: Timeout 4000ms exceeded.")

    monkeypatch.setattr(af, "_fill_combobox", flaky)
    f = af.Field(kind="combobox", label="Are you Hispanic/Latino?*", key="hispanic", required=True, selectors=["#d"])
    assert af.fill(page, af.Form(url="", title="", ats="", fields=[f]), {"hispanic": "Decline To Self Identify"}) == {}
    assert len(calls) == 2


# ---- repost sites are not queued without the employer's own link

import pipeline  # noqa: E402


@pytest.mark.parametrize("url", [
    "https://www.recruit.net/job/junior-software-engineer-jobs/0FD138",
    "https://career.io/job/solutions-specialist-networking",
    "https://us.experteer.com/career/view-jobs/solution-engineer",
    "https://devsunite.com/jobs/full-stack-developer-1",
    "https://jobs.digitalhire.com/job-listing/opening/7PygqB",
    "https://testerjobusa.wpcomstaging.com/junior-software-tester-remote/",
    "https://jobverse.kozow.com/remote-jobs/junior-developer",
    "https://hiring.zycto.com/jobs/web-developer-entry-level/",
])
def test_a_repost_site_counts_as_a_job_board(url):
    assert pipeline._is_aggregator({"url": url})


def test_an_employers_own_job_page_is_not_a_job_board():
    for url in ("https://job-boards.greenhouse.io/acme/jobs/1", "https://acme.wd1.myworkdayjobs.com/careers/job/1",
                "https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html"):
        assert not pipeline._is_aggregator({"url": url})


def test_an_emptied_prose_box_is_never_cut_down_to_its_digits(page):
    page.set_content("""<textarea id="why"></textarea><script>
const b = document.getElementById('why'); b.addEventListener('input', () => { b.value = ''; });
</script>""")
    f = af.Field(kind="textarea", label="Why us?", key="why us", required=True, selectors=["#why"])
    assert af.fill(page, af.Form(url="", title="", ats="", fields=[f]), {"why us": "5 years selling software."}) == {}
    assert page.input_value("#why") == ""  # left empty for Submit to report, not filled with "5"
