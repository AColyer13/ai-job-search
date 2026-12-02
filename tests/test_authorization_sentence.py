"""SMX's Greenhouse form (2026-12) lists 'Candidate is authorized to work in the United States for any employer.'
and never says Yes, so typing Yes emptied the list and the job ended as 'no option matches Yes (choices: [])'."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "job_scraper"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_forms as af  # noqa: E402
from test_apply_forms import page  # noqa: E402,F401

AUTH = ["Candidate is authorized to work in the United States for any employer.",
        "Candidate is authorized to work in the United States for present employer only.",
        "Candidate requires sponsorship to work in the United States.",
        "Candidate's status to work in the United States is unknown."]

HTML = """<input id="a" role="combobox"><ul id="lb"></ul><p id="shown"></p>
<script>
{
const names = %s;
const box = document.getElementById("a"), lb = document.getElementById("lb");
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


def _field(key):
    return af.Field(kind="combobox", label=key, key=key, required=True, options=[], selectors=["#a"])


def test_the_picker_chooses_authorized_for_any_employer():
    assert af._sentence_option_index(AUTH) == 0
    assert af._sentence_option_index(AUTH[1:]) is None  # present-employer-only and "requires" are not Adam's answer
    assert af._sentence_option_index(["Candidate does not require sponsorship."]) == 0


def test_yes_to_work_authorization_picks_the_authorized_sentence(page):
    import json
    page.set_content(HTML % json.dumps(AUTH))
    af._fill_one(page, _field("work authorization"), "Yes")
    assert page.locator("#shown").inner_text() == AUTH[0]


def test_other_questions_are_not_given_a_sentence(page):
    import json
    page.set_content(HTML % json.dumps(AUTH))
    try:
        af._fill_one(page, _field("have you previously worked for us"), "Yes")
    except af.FormError:
        pass
    assert page.locator("#shown").inner_text() == ""
