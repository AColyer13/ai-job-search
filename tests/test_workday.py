"""Workday's step-by-step application wizard, against a page built like the real one (Nelnet, 2026-11-30)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))

playwright = pytest.importorskip("playwright.sync_api")

import apply_answers  # noqa: E402
import workday  # noqa: E402

URL = "https://acme.wd1.myworkdayjobs.com/en-US/Careers/apply/applyManually"

WIZARD = """<!doctype html><html><body>
<ol data-automation-id="progressBar"><li data-automation-id="progressBarActiveStep" id="bar"></li></ol>
<div id="banner"></div>
<div id="stepbody"></div>
<div data-automation-id="pageFooter"><button data-automation-id="pageFooterBackButton">Back</button>
<button data-automation-id="pageFooterNextButton" id="next">Continue</button></div>
<style>.zero{width:.1px;height:.1px;border:0;padding:0;position:absolute}</style>
<script>
const NAMES = ['My Information', 'Application Questions', 'Review'];
let step = 0, state = {first: 'ADAM', country: '', source: [], worked: '', eligible: '', date: ['', '', '']};
const $ = s => document.querySelector(s);

function field(id, label, req, inner) {
  return '<div data-automation-id="formField-' + id + '"><label>' + label + (req ? '<abbr>*</abbr>' : '') + '</label>' + inner + '</div>';
}
function dropdown(id, value) {
  return '<button aria-haspopup="listbox" type="button" id="' + id + '">' + (value || 'Select One') + '</button>';
}
function render() {
  $('#bar').innerText = 'current step ' + (step + 1) + ' of 3\\n' + NAMES[step];
  $('#next').innerText = step == 2 ? 'Submit' : 'Continue';
  let h = '';
  if (step == 0) {
    h += field('source', 'How Did You Hear About Us?', true,
      '<div data-automation-id="multiSelectContainer"><div>' + state.source.map(s => '<div data-automation-id="selectedItem">' + s + '</div>').join('') +
      '</div><input type="text" id="source--source"></div>');
    h += field('candidateIsPreviousWorker', 'Have you previously worked for an Acme Company?', true,
      '<input type="radio" name="w" id="w1" ' + (state.worked == 'Yes' ? 'checked' : '') + '><label for="w1">Yes</label>' +
      '<input type="radio" name="w" id="w2" ' + (state.worked == 'No' ? 'checked' : '') + '><label for="w2">No</label>');
    h += field('country', 'Country', true, dropdown('country--country', state.country));
    h += field('legalName--firstName', 'First Name', true, '<input type="text" id="name--first" value="' + state.first + '">');
  } else if (step == 1) {
    h += field('q1', 'Are you eligible to work in the country for which you are applying?', true, dropdown('q--eligible', state.eligible));
    h += field('q2', 'Date Available to Start:', true,
      '<div data-automation-id="dateInputWrapper"><span data-automation-id="dateSectionMonth-display">MM</span>' +
      '<input class="zero" data-automation-id="dateSectionMonth-input" id="d-m" value="' + state.date[0] + '">' +
      '<span data-automation-id="dateSectionDay-display">DD</span>' +
      '<input class="zero" data-automation-id="dateSectionDay-input" id="d-d" value="' + state.date[1] + '">' +
      '<span data-automation-id="dateSectionYear-display">YYYY</span>' +
      '<input class="zero" data-automation-id="dateSectionYear-input" id="d-y" value="' + state.date[2] + '"></div>');
  } else {
    h += '<p>Review your application</p>';
  }
  $('#stepbody').innerHTML = h;
  wire();
}
function wire() {
  document.querySelectorAll('button[aria-haspopup]').forEach(b => b.addEventListener('click', () => {
    document.querySelectorAll('ul[role=listbox]').forEach(u => u.remove());
    const ul = document.createElement('ul'); ul.setAttribute('role', 'listbox');
    const choices = b.id == 'country--country' ? ['Afghanistan', 'United States Minor Outlying Islands', 'United States of America'] : ['Yes', 'No'];
    ['Select One'].concat(choices).forEach(c => {
      const li = document.createElement('li'); li.setAttribute('role', 'option'); li.innerText = c;
      li.addEventListener('click', () => {
        if (b.id == 'country--country') state.country = c; else state.eligible = c;
        ul.remove(); render();
      });
      ul.appendChild(li);
    });
    document.body.appendChild(ul);
  }));
  const src = $('#source--source');
  if (src) src.addEventListener('keydown', e => { if (e.key == 'Enter' && /linkedin/i.test(src.value)) { state.source = ['LinkedIn']; render(); } });
  const first = $('#name--first'); if (first) first.addEventListener('input', () => state.first = first.value);
  ['w1', 'w2'].forEach(id => { const r = document.getElementById(id); if (r) r.addEventListener('change', () => state.worked = id == 'w1' ? 'Yes' : 'No'); });
  const ids = ['d-m', 'd-d', 'd-y'];
  document.querySelectorAll('[data-automation-id$=-display]').forEach(d => d.addEventListener('click', () => $('#d-m').focus()));
  ids.forEach((id, i) => { const el = document.getElementById(id); if (!el) return;
    el.addEventListener('input', () => { state.date[i] = el.value; if (el.value.length >= (i == 2 ? 4 : 2) && ids[i + 1]) document.getElementById(ids[i + 1]).focus(); }); });
}
function problems() {
  const p = [];
  if (step == 0) {
    if (!state.source.length) p.push('How Did You Hear About Us?');
    if (!state.worked) p.push('Have you previously worked for an Acme Company?');
    if (state.country != 'United States of America') p.push('Country');
    if (state.first != 'Adam') p.push('First Name');
  }
  if (step == 1) {
    if (!state.eligible) p.push('Are you eligible to work');
    if (state.date.join('').length < 8) p.push('Date Available to Start:');
  }
  return p;
}
$('#next').addEventListener('click', () => {
  const p = problems();
  if (p.length) {
    $('#banner').innerHTML = p.map(x => '<div data-automation-id="errorHeading">Error: The field ' + x + ' is required and must have a value.</div>').join('');
    return;
  }
  $('#banner').innerHTML = '';
  if (step == 2) { document.body.innerHTML = '<h2>Application Submitted</h2><p>Thank you for applying.</p>'; return; }
  step++; setTimeout(render, 200);
});
render();
</script></body></html>"""


@pytest.fixture(scope="module")
def page():
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def open_wizard(page, html=WIZARD):
    page.route(URL, lambda route: route.fulfill(status=200, content_type="text/html", body=html))
    page.goto(URL)


def resolver(job=None):
    profile = dict(apply_answers.DEFAULT_PROFILE)
    return workday.make_resolver(profile, {}, {}, job or {"title": "Solutions Consultant", "company": "Acme"})


def test_the_wizard_is_recognised_and_its_step_is_read(page):
    open_wizard(page)
    assert workday.is_wizard(page)
    assert workday.active_step(page) == (1, 3, "My Information")


def test_every_step_is_filled_and_review_is_submitted(page):
    open_wizard(page)
    steps = []
    status, _ = workday.run(page, resolver(), "unused.pdf", on_step=steps.append)
    assert status == "submitted"
    assert [s[2] for s in steps] == ["My Information", "Application Questions", "Review"]


def test_a_dry_run_stops_on_review_without_submitting(page):
    open_wizard(page)
    status, where = workday.run(page, resolver(), "unused.pdf", submit=False)
    assert (status, where) == ("dry", "Review")
    assert workday.is_wizard(page)


def test_the_country_is_the_exact_one_not_the_first_that_starts_the_same(page):
    open_wizard(page)
    workday.fill_step(page, resolver(), overwrite=True)
    assert page.inner_text("#country--country") == "United States of America"


def test_a_resume_parsed_name_in_capitals_is_replaced_on_the_information_step(page):
    open_wizard(page)
    assert page.input_value("#name--first") == "ADAM"
    workday.fill_step(page, resolver(), overwrite=True)
    assert page.input_value("#name--first") == "Adam"


def test_the_date_is_typed_into_the_masked_boxes(page):
    open_wizard(page)
    fields = {f.label: f for f in workday.read_fields(page)}
    page.evaluate("step = 1; render()")
    date = next(f for f in workday.read_fields(page) if f.kind == "date")
    assert date.value == ""
    workday.fill_field(page, date, "11/30/2026")
    assert [page.input_value(i) for i in ("#d-m", "#d-d", "#d-y")] == ["11", "30", "2026"]
    assert fields  # the first step had questions to read


def test_a_step_that_will_not_continue_says_what_it_is_missing(page):
    open_wizard(page)
    status, why = workday.run(page, lambda f, current: ("skip", None), "unused.pdf")
    assert status == "invalid"
    assert "My Information" in why and "required" in why


def test_a_rule_that_says_stop_ends_the_job(page):
    open_wizard(page)
    with pytest.raises(workday.WizardGiveUp, match="living in that area"):
        workday.run(page, lambda f, current: ("giveup", "The role requires living in that area"), "unused.pdf")


def test_workday_fixes_cover_phone_city_and_how_you_heard():
    f = lambda label, kind="text": workday.WField(kind=kind, label=label, key=label.lower())  # noqa: E731
    profile = dict(apply_answers.DEFAULT_PROFILE)
    assert workday.workday_fix(f("Phone Device Type", "select"), profile) == ("fill", "Personal Cell")
    assert workday.workday_fix(f("Phone Extension"), profile) == ("skip", None)
    assert workday.workday_fix(f("City"), profile) == ("fill", "Edina")
    assert workday.workday_fix(f("How Did You Hear About Us?", "combobox"), profile) == ("fill", "LinkedIn")
    assert workday.workday_fix(f("Country", "select"), profile) == ("fill", "United States of America")
    assert workday.workday_fix(f("Favourite colour"), profile) is None


def test_a_job_that_runs_past_its_time_limit_is_stopped(page, monkeypatch):
    open_wizard(page)
    monkeypatch.setattr(workday, "JOB_SECONDS", -1)
    with pytest.raises(workday.af.FormError, match="took longer"):
        workday.run(page, resolver(), "unused.pdf")


def test_personal_cell_falls_back_to_mobile_when_the_site_has_no_such_choice(page):
    html = """<div data-automation-id="formField-phone"><label>Phone Device Type</label>
    <button aria-haspopup="listbox" id="pd">Select One</button></div>
    <script>document.getElementById('pd').onclick = () => { const u = document.createElement('ul'); u.setAttribute('role','listbox');
    ['Select One','Mobile','Telephone'].forEach(c => { const li = document.createElement('li'); li.setAttribute('role','option'); li.innerText = c;
    li.onclick = () => { document.getElementById('pd').innerText = c; u.remove(); }; u.appendChild(li); }); document.body.appendChild(u); };</script>"""
    page.set_content(html)
    field = workday.WField(kind="select", label="Phone Device Type", key="phone device type", selectors=["#pd"])
    workday.fill_field(page, field, "Personal Cell")
    assert page.inner_text("#pd") == "Mobile"


def test_a_character_workday_refuses_is_dropped_from_a_resume_parsed_value(page):
    html = """<div data-automation-id="formField-company"><label>Company</label>
    <input type="text" id="co" value='Citizen [Observer] "Inc" {MN}'></div>"""
    page.set_content(html)
    assert workday.clean_illegal('Citizen [Observer] "Inc" {MN}') == "Citizen Observer Inc MN"
    workday.fill_step(page, lambda f, current: ("skip", None))
    assert page.input_value("#co") == "Citizen Observer Inc MN"


def test_a_required_region_gets_the_state_and_a_county_is_skipped():
    f = lambda label: workday.WField(kind="select", label=label, key=label.lower())  # noqa: E731
    profile = dict(apply_answers.DEFAULT_PROFILE)
    assert workday.workday_fix(f("Region"), profile) == ("fill", "Minnesota")
    assert workday.workday_fix(f("State"), profile) == ("fill", "Minnesota")
    assert workday.workday_fix(f("County"), profile) == ("skip", None)


def test_a_required_date_available_is_today():
    import datetime
    f = workday.WField(kind="date", label="Date Available:", key="date")
    outcome, value = workday.workday_fix(f, dict(apply_answers.DEFAULT_PROFILE))
    assert outcome == "fill" and value == datetime.date.today().strftime("%m/%d/%Y")


def test_country_territory_is_the_united_states_of_america_not_the_outlying_islands():
    f = workday.WField(kind="select", label="Country / Territory", key="c")
    assert workday.workday_fix(f, dict(apply_answers.DEFAULT_PROFILE)) == ("fill", "United States of America")
    p = workday.WField(kind="combobox", label="Country / Territory Phone Code", key="p")
    assert workday.workday_fix(p, dict(apply_answers.DEFAULT_PROFILE)) == ("fill", "United States of America (+1)")


def test_a_blank_company_box_is_skipped_not_written():
    f = workday.WField(kind="text", label="Company", key="co2", required=True)
    resolver = workday.make_resolver(dict(apply_answers.DEFAULT_PROFILE), {}, {}, {"title": "t", "company": "c"}, runner=lambda *a, **k: None)
    assert resolver(f, "") == ("skip", None)


def test_a_do_you_agree_question_picks_the_yes_i_agree_option():
    f = workday.WField(kind="select", label="Do you agree to the use of an automated tool? New York City residents are opted out.",
                       key="ai", options=["Select One", "Yes, I agree", "No, I do not agree"])
    assert workday.workday_fix(f, dict(apply_answers.DEFAULT_PROFILE)) == ("fill", "Yes, I agree")


def test_degree_picks_bachelor_of_arts_and_outside_work_is_yes():
    profile = dict(apply_answers.DEFAULT_PROFILE)
    d = workday.WField(kind="select", label="Degree", key="d", options=["Select One", "Associate of Arts (AA)", "Bachelor of Arts (BA)", "Bachelor of Engineering (BE)"])
    assert workday.workday_fix(d, profile) == ("fill", "Bachelor of Arts (BA)")
    c = workday.WField(kind="select", label="Conflict of Interest If hired, do you expect outside employment?", key="c", options=["Select One", "Yes", "No"])
    assert workday.workday_fix(c, profile) == ("fill", "Yes")


def test_how_did_you_hear_falls_back_to_a_general_source(page):
    html = """<div data-automation-id="formField-source"><div data-automation-id="multiSelectContainer"><input id="src" data-automation-id="searchBox"></div></div>"""
    page.set_content(html)
    assert workday._pick_combobox(page, '[id="src"]', "LinkedIn") is False  # nothing listed, nothing chosen, no crash


def test_an_empty_first_work_entry_is_filled_with_the_current_role_and_a_second_is_left_alone():
    profile = dict(apply_answers.DEFAULT_PROFILE)
    W = workday.WField
    assert workday.workday_fix(W(kind="text", label="Job Title", key="job title"), profile) == ("fill", "AI Generalist Expert")
    assert workday.workday_fix(W(kind="text", label="Job Title", key="job title 2"), profile) is None
    assert workday.workday_fix(W(kind="date", label="From", key="from"), profile) == ("fill", "08/2026")
    assert workday.workday_fix(W(kind="date", label="To", key="to"), profile) == ("skip", None)
    assert workday.workday_fix(W(kind="checkbox", label="I currently work here", key="cw"), profile) == ("fill", True)


def test_a_resume_box_on_the_experience_step_gets_the_resume_but_a_cover_letter_box_does_not(page, tmp_path):
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    page.set_content(
        '<ol data-automation-id="progressBar"><li data-automation-id="progressBarActiveStep">current step 2 of 6\nMy Experience</li></ol>'
        '<div data-automation-id="formField-resume"><label>Resume</label><input type="file" id="r"></div>'
        '<div data-automation-id="formField-cover"><label>Cover Letter</label><input type="file" id="c"></div>')
    assert workday.upload_missing(page, pdf) == 1
    assert page.evaluate("document.querySelector('#r').files.length") == 1
    assert page.evaluate("document.querySelector('#c').files.length") == 0


def test_the_self_identify_signature_lines_are_filled_with_his_name_and_todays_date():
    import datetime
    profile = {"first_name": "Adam", "last_name": "Colyer"}
    name = workday.WField(kind="text", label="Name", key="name")
    when = workday.WField(kind="date", label="Date", key="date")
    assert workday.workday_fix(name, profile) == ("fill", "Adam Colyer")
    assert workday.workday_fix(when, profile) == ("fill", datetime.date.today().strftime("%m/%d/%Y"))


def test_school_combobox_and_document_category_are_answered():
    profile = dict(apply_answers.DEFAULT_PROFILE)
    school = workday.WField(kind="combobox", label="School or University", key="school or university")
    category = workday.WField(kind="combobox", label="Category", key="category")
    assert workday.workday_fix(school, profile) == ("fill", "University of St. Thomas")
    assert workday.workday_fix(category, profile) == ("fill", "Resume")
