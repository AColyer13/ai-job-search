"""Workday's multi-step application wizard (Autofill with Resume, My Information, My Experience, questions, disclosures, Review).

The generic form reader handles one page. A Workday application is several pages behind a sign-in, each page drawn with
`data-automation-id` markers, so this module reads and fills one step at a time and presses Save and Continue until the
Review step, where it presses Submit. It never solves a CAPTCHA and never invents an answer: every question goes to the
`resolver` the agent passes in, which returns ("fill", value), ("skip", None) or ("giveup", reason).

    resolver(field, current_value) -> (outcome, value)

A resume upload parses the resume into the pages, so values already there are kept, except on the My Information step,
where a parsed name ("ADAM") or city is overwritten with the profile's own.
"""
import datetime
import re
import time
from dataclasses import dataclass

import apply_forms as af

NEXT = "[data-automation-id=pageFooterNextButton]"
MAX_STEPS = 14
JOB_SECONDS = 420  # one job's whole wizard: a site that stalls must not hold the queue
SELECT_ALIASES = {"personal cell": ["mobile", "cell", "cellular"], "personal mobile": ["mobile", "cell"]}
debug = None  # a print-like callable while exploring a live site

READ_JS = r"""
() => {
  const vis = e => !!(e.offsetParent || e.getClientRects().length);
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const out = [];
  document.querySelectorAll('[data-automation-id^="formField-"]').forEach(c => {
    if (c.querySelector('[data-automation-id^="formField-"]')) return;   // a group: the leaves inside it are the questions
    if (!vis(c)) return;
    const lab = c.querySelector('label, legend, [data-automation-id=fieldLabel]');
    let label = clean(lab ? lab.innerText : '');
    if (!label) label = clean((c.innerText || '').split('\n').filter(x => x.trim())[0] || '');
    const required = /\*/.test(label) || !!c.querySelector('[aria-required=true], [required]');
    label = clean(label.replace(/\*/g, ''));
    const labelFor = e => {
      const l = e.id ? document.querySelector('label[for="' + e.id + '"]') : null;
      return clean(l ? l.innerText : (e.closest('label') ? e.closest('label').innerText : ''));
    };
    const rec = {id: c.getAttribute('data-automation-id'), label, required, kind: '', ids: [], options: [], value: ''};
    const radios = [...c.querySelectorAll('input[type=radio]')];
    const boxes = [...c.querySelectorAll('input[type=checkbox]')];
    const file = c.querySelector('input[type=file]');
    const multi = c.querySelector('[data-automation-id=multiSelectContainer]');
    const drop = c.querySelector('button[aria-haspopup]');
    const area = c.querySelector('textarea');
    const dates = [...c.querySelectorAll('input[data-automation-id^=dateSection]')];
    const text = c.querySelector('input[type=text], input[type=email], input[type=tel], input[type=number], input:not([type])');
    if (file) { rec.kind = 'file'; rec.ids = [file.id || '']; }
    else if (radios.length) {
      rec.kind = 'radio';
      radios.forEach(r => { rec.ids.push(r.id); rec.options.push(labelFor(r)); if (r.checked) rec.value = labelFor(r); });
    } else if (boxes.length) {
      rec.kind = 'checkbox';
      boxes.forEach(b => { rec.ids.push(b.id); rec.options.push(labelFor(b) || label); if (b.checked) rec.value = labelFor(b) || label; });
    } else if (multi) {
      rec.kind = 'combobox';
      const t = c.querySelector('input[type=text]');
      rec.ids = [t ? t.id : ''];
      rec.value = [...multi.querySelectorAll('[data-automation-id=selectedItem]')].map(e => clean(e.innerText)).join('; ');
    } else if (drop) {
      rec.kind = 'select'; rec.ids = [drop.id];
      const v = clean(drop.innerText); rec.value = /^select one$/i.test(v) ? '' : v;
    } else if (dates.length) {
      rec.kind = 'date'; rec.ids = dates.map(d => d.id);
      const dv = dates.map(d => d.value);
      rec.value = dv.some(x => x) ? dv.join('/') : '';
    } else if (area) { rec.kind = 'textarea'; rec.ids = [area.id]; rec.value = area.value; }
    else if (text) { rec.kind = 'text'; rec.ids = [text.id]; rec.value = text.value; }
    else return;
    out.push(rec);
  });
  return out;
}
"""

ACTIVE_STEP_JS = r"""
() => {
  const a = document.querySelector('[data-automation-id=progressBarActiveStep]');
  const t = a ? a.innerText.replace(/\s+/g, ' ').trim() : '';
  const m = t.match(/step (\d+) of (\d+)\s*(.*)$/i);
  return m ? [parseInt(m[1]), parseInt(m[2]), m[3]] : null;
}
"""

ERRORS_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const out = [];
  document.querySelectorAll('[data-automation-id=errorBanner], [data-automation-id=errorHeading], [data-automation-id=errorMessage], [data-automation-id=inputAlert]').forEach(e => {
    if (e.offsetParent && !/capitalized/i.test(e.innerText)) out.push(clean(e.innerText).slice(0, 140));
  });
  document.querySelectorAll('[aria-invalid=true]').forEach(e => {
    const c = e.closest('[data-automation-id^="formField-"]');
    if (c) out.push('invalid: ' + clean(c.innerText).slice(0, 80));
  });
  return [...new Set(out)];
}
"""


class WizardGiveUp(Exception):
    """A rule says this job is not Adam's to apply to (a required GPA, a role that needs living elsewhere)."""


@dataclass
class WField(af.Field):
    value: str = ""


def is_wizard(page):
    try:
        return bool(page.locator("[data-automation-id=progressBar]").count()) and "myworkdayjobs" in (page.url or "")
    except Exception:  # noqa: BLE001
        return False


def wait_wizard(page, seconds=15):
    """True once a Workday application's steps are on screen (they are drawn a few seconds after a sign-in)."""
    for _ in range(int(seconds * 2)):
        if is_wizard(page):
            return True
        page.wait_for_timeout(500)
    return is_wizard(page)


def active_step(page):
    """(number, total, name) of the step on screen, or None."""
    try:
        return tuple(page.evaluate(ACTIVE_STEP_JS) or ()) or None
    except Exception:  # noqa: BLE001
        return None


def read_fields(page):
    rows = page.evaluate(READ_JS)
    fields, seen = [], {}
    for r in rows:
        key = af.normalize_label(r["label"]) or af.normalize_label(r["id"])
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            key = f"{key} {seen[key]}"
        selectors = [f'[id="{i}"]' for i in r["ids"] if i]
        if not selectors:  # a control drawn without an id: find it inside its own question
            selectors = [f'[data-automation-id="{r["id"]}"] input:not([type=hidden])']
        fields.append(WField(kind=r["kind"], label=r["label"], name=r["id"], dom_id=r["ids"][0] if r["ids"] else "",
                             required=r["required"], options=r["options"],
                             selectors=selectors, key=key, value=r["value"]))
    return fields


def _popup_options(page):
    loc = page.locator("[role=listbox]:not([data-automation-id=selectedItemList]) [role=option]:visible")
    return loc, [t.strip() for t in loc.all_inner_texts()]


def read_dropdown_options(page, f):
    """The choices a Workday dropdown lists when opened. Nothing is chosen."""
    try:
        page.locator(f.selectors[0]).first.click(timeout=4000)
        page.wait_for_timeout(500)
        _, texts = _popup_options(page)
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        return [t for t in texts if t and not re.match(r"^select one$", t, re.I)]
    except Exception:  # noqa: BLE001
        return []


def _same(a, b):
    return bool(af.normalize_label(a)) and af.normalize_label(a) == af.normalize_label(b)


def fill_field(page, f, value):
    sel = f.selectors[0] if f.selectors else ""
    if f.kind in ("text", "textarea"):
        box = page.locator(sel).first
        box.fill(str(value), timeout=5000)
        box.press("Tab")
    elif f.kind == "select":
        box = page.locator(sel).first
        box.click(timeout=4000)
        page.wait_for_timeout(500)
        loc, texts = _popup_options(page)
        shown = [t for t in texts if not re.match(r"^select one$", t, re.I)]
        pick = next((t for t in shown if _same(t, str(value))), None) or af.best_option(shown, value)
        for alias in SELECT_ALIASES.get(str(value).strip().lower(), []) if pick is None else []:
            pick = next((t for t in shown if alias in t.lower()), None)
            if pick:
                break
        if pick is None:
            page.keyboard.press("Escape")
            raise af.FormError(f"no option matches {value!r} (choices: {texts[:6]})")
        loc.nth(texts.index(pick)).click(timeout=4000)
        page.wait_for_timeout(300)
    elif f.kind == "combobox":
        tries = [str(value)]
        if re.search(r"hear about|source", f.label or "", re.I):
            tries += ["LinkedIn", "Job Board", "Corporate Career Site", "Career Site", "Website", "Internet", "Social Media", "Other"]
        if re.search(r"^category", f.label or "", re.I):
            tries += ["Resume/CV", "CV", "Curriculum", "Other", ""]  # the kind of document: an empty search lists everything and the first one is taken
        if re.search(r"school|university", f.label or "", re.I):
            tries += ["University of Saint Thomas", "Other"]  # never a different school: "St. Thomas More College" is not his
        for term in dict.fromkeys(tries):  # the site may not list LinkedIn: fall back to the nearest general source
            if _pick_combobox(page, sel, term):
                break
        else:
            raise af.FormError(f"no option matches {value!r}")
    elif f.kind == "radio":
        pick = af.best_option(f.options, value)
        if pick is None:
            raise af.FormError(f"no option matches {value!r} (choices: {f.options[:6]})")
        page.locator(f.selectors[f.options.index(pick)]).first.check(force=True, timeout=5000)
    elif f.kind == "checkbox":
        wanted = value if isinstance(value, list) else [value]
        if wanted == [True]:
            wanted = list(f.options)
        if wanted == [False]:
            return
        for w in wanted:
            pick = af.best_option(f.options, w)
            if pick is None:
                raise af.FormError(f"no option matches {w!r}")
            _tick(page, f.selectors[f.options.index(pick)])
    elif f.kind == "date":
        _fill_date(page, f, value)
    else:
        raise af.FormError(f"cannot fill a {f.kind} field")


def _picked_items(page, sel):
    return page.evaluate("(a) => { const c = document.querySelector(a); const m = c && c.closest('[data-automation-id^=\"formField-\"]'); "
                         "return m ? [...m.querySelectorAll('[data-automation-id=selectedItem]')].map(e => e.innerText.trim()).join('; ') : ''; }", sel)


def _pick_combobox(page, sel, term):
    """Type into a Workday search box, press Enter (that runs the search; a single hit is often taken at once), then click the
    result that matches if none was taken. True once a choice shows."""
    box = page.locator(sel).first
    box.click(timeout=4000, force=True)
    page.keyboard.press("Control+a")
    page.keyboard.press("Backspace")
    page.keyboard.type(term[:40], delay=30)
    page.wait_for_timeout(700)
    page.keyboard.press("Enter")
    page.wait_for_timeout(1500)
    if not _picked_items(page, sel):
        options = page.locator("[data-automation-id=promptOption]:visible")
        texts = [options.nth(i).inner_text().strip() for i in range(options.count())]
        want = term.lower()
        # the page can hold another open list (the phone code): only choices that name the term count
        candidates = [i for i, x in enumerate(texts) if not re.search(r"\(\+\d+\)", x)]
        pick = next((i for i in candidates if texts[i].lower() == want), None)
        if pick is None:
            pick = next((i for i in candidates if want in texts[i].lower()), None)
        if pick is not None:
            options.nth(pick).click(timeout=3000)
            page.wait_for_timeout(1200)
    picked = _picked_items(page, sel)
    if not picked:
        page.keyboard.press("Escape")
        page.keyboard.press("Control+a")
        page.keyboard.press("Backspace")
    return bool(picked)


def _tick(page, selector):
    """Tick a checkbox. Some Workday boxes are drawn over by a styled label, so Playwright's own click is not seen as a change:
    fall back to the page's own click and then to the label."""
    box = page.locator(selector).first
    try:
        box.check(force=True, timeout=3000)
        return
    except Exception:  # noqa: BLE001 - try the other ways below
        pass
    for attempt in range(2):
        if box.is_checked():
            return
        if attempt == 0:
            box.evaluate("el => el.click()")
        else:
            box.evaluate("el => { const l = el.id && document.querySelector(`label[for=\"${el.id}\"]`); (l || el.parentElement).click(); }")
        page.wait_for_timeout(300)
    if not box.is_checked():
        raise af.FormError("the checkbox would not tick")


def _fill_date(page, f, value):
    """Workday's date is Month / Day / Year (or Month / Year) boxes that are zero-size; the visible part is a display
    next to each. Click the first display and type the digits: each box passes focus to the next when it is full."""
    parts = re.findall(r"\d+", str(value))
    boxes = len(f.selectors)
    if boxes == 3 and len(parts) == 2:
        parts = [parts[0], "1", parts[1]]
    elif boxes == 2 and len(parts) == 3:
        parts = [parts[0], parts[2]]
    if len(parts) != boxes:
        raise af.FormError(f"cannot split the date {value!r} into {boxes} boxes")
    digits = "".join(p.zfill(4 if len(p) > 2 else 2) for p in parts)
    first = page.locator(f.selectors[0]).first
    wrapper = first.locator("xpath=ancestor::*[@data-automation-id='dateInputWrapper'][1]")
    wrapper.locator("[data-automation-id$='-display']").first.click(timeout=5000)
    page.keyboard.type(digits, delay=60)
    page.keyboard.press("Tab")
    page.wait_for_timeout(300)


STRUCTURED = re.compile(r"^(company|employer|job title|title|school|university|institution|field of study|location|city)(?![a-z])", re.I)
ILLEGAL = re.compile(r'[<>\[\]"{}\\]')


def clean_illegal(text):
    """Workday refuses < > [ ] " { } and a backslash in a text box (a resume parse can leave one in a company name)."""
    return re.sub(r"\s{2,}", " ", ILLEGAL.sub(" ", text or "")).strip()


def _wanted_differs(f, value):
    if f.kind in ("text", "textarea"):
        return f.value.strip() != str(value).strip()  # "ADAM" from the resume parse is replaced by "Adam"
    if f.kind in ("select", "combobox", "radio"):
        plain = lambda s: re.sub(r"\(\+?\d+\)", "", s or "")  # noqa: E731 - "United States of America (+1)" is the country
        return not _same(f.value, str(value)) and not _same(plain(f.value), plain(str(value)))
    if f.kind == "checkbox":
        return bool(value) and not f.value
    return True


def workday_fix(f, profile):
    """Answers that are the same on every Workday site but that the generic rules read wrongly: ("fill", v) / ("skip", None) / None."""
    label = (f.label or "").lower()
    if re.fullmatch(r"country( ?/ ?territory)?\*?", label.strip()):
        return "fill", "United States of America"  # not "United States", which also matches "United States Minor Outlying Islands"
    if re.search(r"phone (device )?type", label):
        return "fill", "Personal Cell"
    if re.search(r"phone extension|^extension", label):
        return "skip", None
    if re.search(r"country phone code|phone code", label):
        return "fill", "United States of America (+1)"
    if label.strip() in ("city", "city/town", "town"):
        city = (profile.get("city") or re.split(r",", profile.get("location") or "")[0]).strip()
        return ("fill", city) if city else None
    if re.search(r"how did you hear", label) and f.kind == "combobox":
        return "fill", "LinkedIn"
    if re.search(r"^(region|state|state/province|state / province)\*?$", label.strip()):
        state = (profile.get("state") or "").strip()
        return ("fill", state) if state else None
    if not f.required and re.fullmatch(r"county\*?", label.strip()):
        return "skip", None  # a required one is filled from the profile like any other question
    if f.kind in ("select", "radio", "combobox") and re.match(r"\s*do you (agree|consent|acknowledge)", label):
        agree = next((o for o in f.options if re.match(r"\s*(yes|i agree|agree)", o, re.I) and not re.search(r"\bnot\b|\bdo no|\bdon", o, re.I)), None)
        if agree:
            return "fill", agree  # "Yes, I agree" - a consent question must not fall to the location rule ("New York City residents")
    first = not re.search(r"\s\d+$", f.key or "")  # the first entry of a repeating section: "company", not "company 2"
    plain = label.strip().rstrip("*: ")
    if first and f.kind == "text" and plain in ("job title", "title"):
        return "fill", "AI Generalist Expert"  # his current role (Mercor, since Aug 2026)
    if first and f.kind == "date" and plain == "from":
        return "fill", "08/2026"
    if f.kind == "date" and plain == "to":
        return "skip", None  # a current role has no end date
    if first and f.kind == "checkbox" and re.search(r"currently work", label):
        return "fill", True
    if first and f.kind == "textarea" and plain in ("role description", "description", "responsibilities"):
        return "fill", "Providing expertise in AI to improve models for a top AI lab."
    if f.kind == "combobox" and plain == "category":
        return "fill", "Resume"  # the kind of document the uploaded file is
    if first and f.kind in ("text", "combobox") and re.fullmatch(r"(school|university|school or university|institution)", plain):
        return "fill", "University of St. Thomas"
    if first and f.kind in ("text", "combobox") and plain == "field of study":
        return "fill", "Marketing"
    if f.kind in ("select", "radio", "combobox") and f.options and re.search(r"degree", label) and len(label) < 40:
        degree = (next((o for o in f.options if re.search(r"bachelor of arts|\bb\.?a\.?\b", o, re.I)), None)
                  or next((o for o in f.options if re.search(r"bachelor", o, re.I)), None))
        if degree:
            return "fill", degree  # his degree is a B.A. (Marketing); the list may spell it "Bachelor of Arts (BA)"
    if f.kind in ("select", "radio") and set(x.lower() for x in f.options if x.lower() != "select one") == {"yes", "no"}             and re.search(r"outside (employment|business|work|activit)|side business|conflict of interest|secondary (job|employment)", label):
        return "fill", "Yes"  # the Mercor contract is current work he would keep: the honest answer; a drafted detail follows from the resume
    if f.kind == "text" and plain == "name" and profile.get("first_name") and profile.get("last_name"):
        return "fill", f"{profile['first_name']} {profile['last_name']}"  # the disability form's signature line
    if f.kind == "date" and plain == "date":
        return "fill", datetime.date.today().strftime("%m/%d/%Y")  # the same form's date line
    if f.kind == "date" and re.search(r"available|availability|start date|earliest|begin", label):
        return "fill", datetime.date.today().strftime("%m/%d/%Y")  # the standing answer is "immediately": today
    return None


def make_resolver(profile, bank, standard, job, runner=None, record=None):
    """The resolver `run` calls: Workday's own fixes first, then the agent's rules, then a written answer for a required one."""
    import apply_answers as aa

    def resolver(f, current):
        fix = workday_fix(f, profile)
        if fix:
            return fix
        outcome, value, source = aa.resolve(f, profile, bank, standard, job)
        if outcome == "giveup":
            return "giveup", source
        if outcome == "consent":
            return "fill", True
        if outcome in ("ask", "draft") and f.kind == "text" and STRUCTURED.search(f.label or ""):
            return "skip", None  # a blank company / title / school box is a spare entry: never a written answer
        if outcome in ("ask", "draft") and f.required and not current:
            written, why = aa.generate_answer(f, profile, job, runner)
            if written:
                if record:
                    record(f, written, why)
                return "fill", written
            return "skip", None
        if outcome == "draft":
            return "skip", None
        return outcome, value
    return resolver


def _check_time(deadline):
    if deadline and time.monotonic() > deadline:
        raise af.FormError(f"the Workday steps took longer than {JOB_SECONDS // 60} minutes, so this one was stopped")


def fill_step(page, resolver, overwrite=False, deadline=None):
    """Fill what this step asks. Returns {label: error} for fields that failed. A WizardGiveUp ends the job."""
    errors, answered, options = {}, {}, {}
    for _ in range(4):  # a choice (the country) can draw new questions, so read again until nothing is left to do
        did = False
        for f in read_fields(page):
            _check_time(deadline)
            if f.kind == "file":
                continue
            if f.kind == "select" and not f.options:
                if f.key not in options:
                    options[f.key] = read_dropdown_options(page, f)
                f.options = options[f.key]
            if f.key not in answered:
                answered[f.key] = resolver(f, f.value)
            outcome, value = answered[f.key]
            if outcome == "giveup":
                raise WizardGiveUp(value)
            if f.kind in ("text", "textarea") and f.value and ILLEGAL.search(f.value):
                outcome, value = "fill", clean_illegal(f.value)  # the resume parse left a character Workday will not take: keep the text, drop the character
            elif outcome != "fill" or value in (None, ""):
                continue
            elif f.value and not overwrite:
                continue  # parsed from the resume on an experience step: keep it
            if not _wanted_differs(f, value):
                continue
            try:
                fill_field(page, f, value)
                errors.pop(f.label or f.key, None)
                did = True
            except Exception as e:  # noqa: BLE001 - one bad field must not stop the step; the Continue check catches a required one
                if errors.get(f.label or f.key) != str(e)[:140]:
                    did = True
                errors[f.label or f.key] = str(e)[:140]
                if debug:
                    debug(f"fill failed: {f.label!r} {value!r}: {str(e)[:200]}")
        if not did:
            break
    return errors


def upload_resume(page, path):
    box = page.locator("[data-automation-id=file-upload-input-ref]")
    if not box.count():
        return False
    box.first.set_input_files(str(path))
    for _ in range(30):
        if page.locator("[data-automation-id=file-upload-successful]").count():
            return True
        page.wait_for_timeout(500)
    return False


def upload_missing(page, path):
    """The resume box of a My Experience step. Some tenants draw only a "Select files" button (no file input until it is
    clicked), so the file chooser it opens is answered. Only called on an experience/resume step: the Application
    Questions step has a box for cover letters and other extras that must stay empty."""
    done = 0
    try:
        for _ in range(20):  # the Resume/CV section is drawn a few seconds after the rest of the step
            if page.locator("input[type=file], [data-automation-id=select-files]").count():
                break
            page.wait_for_timeout(500)
        current = active_step(page)
        if not current or not re.search(r"experience|resume", current[2], re.I):
            return 0  # the page moved on while waiting: its file box is for other documents
        boxes = page.locator("input[type=file]")
        for i in range(boxes.count()):
            box = boxes.nth(i)
            near = box.evaluate("e => { const c = e.closest('[data-automation-id^=\"formField-\"]'); return c ? c.innerText : ''; }")
            if re.search("cover letter", near or "", re.I):
                continue
            box.set_input_files(str(path))
            done += 1
            break  # one resume: a second file box on the step is for other documents and would ask for its own category
        if not done:
            buttons = page.locator("[data-automation-id=select-files]")
            if buttons.count() and not page.locator("[data-automation-id=file-upload-successful]").count():
                with page.expect_file_chooser(timeout=8000) as chooser:
                    buttons.first.click(timeout=4000)
                chooser.value.set_files(str(path))
                done += 1
        if done:
            for _ in range(30):
                if page.locator("[data-automation-id=file-upload-successful]").count():
                    break
                page.wait_for_timeout(500)
    except Exception:  # noqa: BLE001 - a missing upload shows up as the step's own required-field error
        pass
    return done


def wait_ready(page, seconds=25):
    """A step is drawn late: wait for its first question (or an enabled button) before reading it."""
    for _ in range(int(seconds * 2)):
        try:
            if page.evaluate("() => !!document.querySelector('[data-automation-id^=\"formField-\"]') || "
                             "!!document.querySelector('[data-automation-id=applyFlowAutoFillPage]')"):
                break
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(500)
    page.wait_for_timeout(800)


def press_next(page):
    for _ in range(40):  # the button stays disabled while a resume parses or a step loads
        try:
            if page.locator(NEXT).first.is_enabled():
                break
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(500)
    page.locator(NEXT).first.click(force=True, timeout=5000)


def _settle_step(page, before):
    """Wait for the next step to draw, or for the page to say why it will not (an error banner)."""
    for _ in range(24):
        page.wait_for_timeout(500)
        now = active_step(page)
        if now != before or "Application Submitted" in af._body_text(page):
            return
        try:
            if page.evaluate(ERRORS_JS):
                return
        except Exception:  # noqa: BLE001
            pass


def run(page, resolver, resume_pdf, submit=True, on_step=None, deadline=None):
    """Drive the wizard from the first step it shows. Returns (status, detail).

    status 'submitted' (confirmation shown), 'unknown' (Submit pressed, no confirmation seen), 'invalid' (a step would not
    advance; detail says why), 'dry' (stopped at Review because submit=False). Raises WizardGiveUp or af.FormError.
    """
    deadline = deadline or time.monotonic() + JOB_SECONDS
    for _ in range(MAX_STEPS):
        _check_time(deadline)
        step = active_step(page)
        if step is None:
            if af.SUCCESS_TEXT.search(af._body_text(page)) or "Application Submitted" in af._body_text(page):
                return "submitted", ""
            raise af.FormError("the Workday step could not be read")
        number, total, name = step
        wait_ready(page, 2 if re.search(r"review", name, re.I) else 25)  # Review has no questions to wait for
        if on_step:
            on_step(step)
        if page.locator("[data-automation-id=applyFlowAutoFillPage]").count():
            upload_resume(page, resume_pdf)
            press_next(page)
            _settle_step(page, step)
            continue
        if re.search(r"review", name, re.I) or number == total:
            if not submit:
                return "dry", name
            press_next(page)
            for _ in range(40):
                page.wait_for_timeout(500)
                now = active_step(page)
                if now is None:  # the progress bar goes away once the application is in
                    text = af._body_text(page)
                    if af.SUCCESS_TEXT.search(text) or re.search(r"application submitted|thank you|successfully", text, re.I):
                        return "submitted", ""
                    return "unknown", ""
                if now != step:
                    return "unknown", ""
            return "invalid", "; ".join(page.evaluate(ERRORS_JS))[:300] or "Submit did not go through"
        if resume_pdf and re.search(r"experience|resume", name, re.I):
            upload_missing(page, resume_pdf)
        errors = fill_step(page, resolver, overwrite=bool(re.search(r"information", name, re.I)), deadline=deadline)
        press_next(page)
        _settle_step(page, step)
        if active_step(page) == step:  # did not advance: one more pass fills what the first pass missed, then it gives up
            if resume_pdf and re.search(r"experience|resume", name, re.I):
                try:
                    shown = page.evaluate(ERRORS_JS)
                except Exception:  # noqa: BLE001
                    shown = []
                if re.search(r"upload|resume|file", " ".join(shown), re.I):
                    upload_missing(page, resume_pdf)  # the file box may only be drawn once the step has been refused
            errors = fill_step(page, resolver, overwrite=False, deadline=deadline)
            press_next(page)
            _settle_step(page, step)
            if active_step(page) == step:
                why = "; ".join(page.evaluate(ERRORS_JS)) or "; ".join(f"{k}: {v}" for k, v in errors.items())
                return "invalid", f"step {number} ({name}) would not continue: {why}"[:300]
    raise af.FormError("the Workday wizard did not reach Review")
