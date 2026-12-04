"""Rippling (ProShop, 2026-12): the page lists its own address in other languages and links to marketing pages, and the
agent followed those instead of the page's 'Apply now'. SmartRecruiters (DataDome) and iCIMS (hCaptcha) end as robot checks."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_forms as af  # noqa: E402
from test_apply_forms import page, serve_page  # noqa: E402,F401

HERE = "https://ats.rippling.com/proshop/jobs/abc"


def test_the_same_posting_in_another_language_is_a_detour():
    assert af._locale_variant("https://ats.rippling.com/de-DE/proshop/jobs/abc", HERE)
    assert af._locale_variant("https://ats.rippling.com/es-419/proshop/jobs/abc", HERE)
    assert not af._locale_variant("https://ats.rippling.com/proshop/jobs/abc", HERE)        # the page itself
    assert not af._locale_variant("https://ats.rippling.com/proshop/jobs/other", HERE)      # another job
    assert not af._locale_variant("https://boards.greenhouse.io/proshop/jobs/abc", HERE)    # another host


def test_a_visible_apply_control_is_used_before_a_footer_link(page):
    posting = ('<html><head><link rel="alternate" hreflang="de" href="https://careers.example.org/de-DE/jobs/7"></head><body>'
               '<h1>Engineer</h1><button onclick="location.href=\'/jobs/7/apply\'">Apply now</button>'
               '<a href="https://other.example.net/p/careers?ref=rippling.com">Powered by</a></body></html>')
    serve_page(page, "https://careers.example.org/jobs/7", posting)
    from test_apply_forms import OWN_SITE
    serve_page(page, "https://careers.example.org/jobs/7/apply", OWN_SITE)
    form = af.discover(page, "https://careers.example.org/jobs/7")
    assert form.url.endswith("/jobs/7/apply")


def test_a_challenge_frame_is_a_robot_check(page):
    serve_page(page, "https://jobs.example.org/p/1", '<html><body><iframe src="https://geo.captcha-delivery.com/captcha/?x=1"></iframe></body></html>')
    serve_page(page, "https://geo.captcha-delivery.com/captcha/?x=1", "<html><body>verify</body></html>")
    page.goto("https://jobs.example.org/p/1")
    page.wait_for_timeout(500)
    assert af.blocker_on_page(page) == "CAPTCHA"


def test_a_markdown_copy_of_the_posting_is_not_followed(page):
    """Workable's job board links 'https://jobs.workable.com/jobs/<id>.md' (for ChatGPT or Claude). It has no form."""
    assert af.NOT_A_PAGE.search("https://jobs.workable.com/jobs/7b5fd7da-a139.md")
    assert not af.NOT_A_PAGE.search("https://jobs.workable.com/view/abc/remote-engineer")
    posting = ('<html><body><h1>Engineer</h1><a href="https://jobs.example.org/jobs/7b5f.md">Use in ChatGPT or Claude</a>'
               '<button onclick="location.href=\'/jobs/8/apply\'">Apply now</button></body></html>')
    from test_apply_forms import OWN_SITE
    serve_page(page, "https://jobs.example.org/jobs/8", posting)
    serve_page(page, "https://jobs.example.org/jobs/8/apply", OWN_SITE)
    assert af.discover(page, "https://jobs.example.org/jobs/8").url.endswith("/jobs/8/apply")
