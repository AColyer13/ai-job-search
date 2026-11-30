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
