"""A cookie dialog with a backdrop swallows every click. On 2026-11-30 Workable's dialog made 14 jobs end as
"no application form found" (VisibleThread among them). The agent now declines optional cookies, never accepts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_forms as af  # noqa: E402
from test_apply_forms import by_key, page, serve_page  # noqa: E402,F401

BANNER = """<div role="dialog" id="cb" style="position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:9">
<p>We use cookies.</p><button onclick="window.said='accept'">Accept all</button>
<button onclick="window.said='decline';document.getElementById('cb').remove()">Decline all</button></div>"""


def test_the_decline_button_is_pressed_and_accept_is_not(page):
    page.set_content("<html><body><h1>Job</h1>" + BANNER + "</body></html>")
    assert af.dismiss_cookie_banner(page) is True
    assert page.evaluate("window.said") == "decline"
    assert page.locator("#cb").count() == 0


def test_a_page_with_no_banner_is_left_alone(page):
    page.set_content("<html><body><h1>Job</h1><button>Apply now</button></body></html>")
    assert af.dismiss_cookie_banner(page) is False


def test_an_accept_only_banner_is_never_accepted(page):
    page.set_content('<html><body><button onclick="window.said=1">Accept all</button></body></html>')
    page.evaluate("window.said = null")
    assert af.dismiss_cookie_banner(page) is False
    assert page.evaluate("window.said") is None


def test_an_apply_link_behind_a_cookie_backdrop_is_followed(page):
    serve_page(page, "https://careers.example.org/jobs/9", '<html><body><h1>Engineer</h1><a href="/jobs/9/form">Apply now</a>' + BANNER + "</body></html>")
    serve_page(page, "https://careers.example.org/jobs/9/form", af_own_site())
    form = af.discover(page, "https://careers.example.org/jobs/9")
    assert form.url.endswith("/jobs/9/form")


def af_own_site():
    from test_apply_forms import OWN_SITE
    return OWN_SITE


LINKEDIN_WALL = ('<html><body><h1>Engineer</h1><button data-tracking-control-name="public_jobs_contextual-sign-in-modal" '
                 'data-modal="job-details-topcard-apply-modal">Apply</button><a href="/jobs/5/form">Apply on company website</a></body></html>')


def test_a_linkedin_sign_in_apply_button_is_skipped_for_the_real_apply_link(page):
    serve_page(page, "https://careers.example.org/jobs/5", LINKEDIN_WALL)
    serve_page(page, "https://careers.example.org/jobs/5/form", af_own_site())
    form = af.discover(page, "https://careers.example.org/jobs/5")
    assert form.url.endswith("/jobs/5/form")


def test_an_apply_button_that_cannot_be_clicked_ends_as_no_form_not_a_crash(page):
    html = ('<html><body><h1>Engineer</h1><button style="position:relative;z-index:1">Apply</button>'
            '<div style="position:fixed;inset:0;z-index:99"></div></body></html>')
    serve_page(page, "https://careers.example.org/jobs/6", html)
    import pytest
    with pytest.raises(af.FormError):
        af.discover(page, "https://careers.example.org/jobs/6")


YEARS = """<input id="g" role="combobox"><ul id="lb"></ul><p id="shown"></p>
<script>
{
const names = ["2027", "2028", "2029", "2030", "Other"];
const box = document.getElementById("g"), lb = document.getElementById("lb");
function draw() {
  lb.innerHTML = "";
  names.filter(n => n.toLowerCase().includes(box.value.toLowerCase())).forEach(n => {
    const li = document.createElement("li"); li.setAttribute("role", "option"); li.textContent = n;
    li.onclick = () => { document.getElementById("shown").textContent = n; lb.innerHTML = ""; };
    lb.appendChild(li);
  });
}
box.addEventListener("input", draw); box.addEventListener("focus", draw); box.addEventListener("click", draw);
}
</script>"""


def _grad_field(key="what is your expected graduation year"):
    return af.Field(kind="combobox", label=key, key=key, required=True, options=[], selectors=["#g"])


def test_expected_graduation_year_picks_other_when_only_future_years_are_listed(page):
    """SeatGeek's New Grad form lists 2027-2030 and Other. Adam graduated in 2019, so the answer is Other."""
    page.set_content(YEARS)
    af._fill_one(page, _grad_field(), "2019")
    assert page.locator("#shown").inner_text() == "Other"


def test_a_year_that_is_listed_is_still_chosen_as_is(page):
    page.set_content(YEARS.replace('["2027"', '["2019", "2027"'))
    af._fill_one(page, _grad_field(), "2019")
    assert page.locator("#shown").inner_text() == "2019"


def test_the_other_choice_is_only_for_graduation_questions(page):
    page.set_content(YEARS)
    af._fill_one(page, _grad_field("what year did you start"), "2019")
    assert page.locator("#shown").inner_text() == ""  # never "Other" for a question that is not about graduation
