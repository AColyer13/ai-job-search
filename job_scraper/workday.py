"""Workday's multi-step application wizard (Autofill with Resume, My Information, My Experience, questions, disclosures, Review).

The generic form reader handles one page. A Workday application is several pages behind a sign-in, each page drawn with
`data-automation-id` markers, so this module reads and fills one step at a time and presses Save and Continue until the
Review step, where it presses Submit. It never solves a CAPTCHA and never invents an answer: every question goes to the
`resolver` the agent passes in, which returns ("fill", value), ("skip", None) or ("giveup", reason).

    resolver(field, current_value) -> (outcome, value)

A resume upload parses the resume into the pages, so values already there are kept, except on the My Information step,
where a parsed name ("ADAM") or city is overwritten with the profile's own.
"""
import re
from dataclasses import dataclass

import apply_forms as af

NEXT = "[data-automation-id=pageFooterNextButton]"
MAX_STEPS = 14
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
        if pick is None:
            page.keyboard.press("Escape")
            raise af.FormError(f"no option matches {value!r} (choices: {texts[:6]})")
        loc.nth(texts.index(pick)).click(timeout=4000)
        page.wait_for_timeout(300)
    elif f.kind == "combobox":
        box = page.locator(sel).first
        box.click(timeout=4000)
        page.keyboard.type(str(value)[:40], delay=30)
        page.wait_for_timeout(700)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1200)
        picked = page.evaluate("(a) => { const c = document.querySelector(a); const m = c && c.closest('[data-automation-id^=\"formField-\"]'); "
                               "return m ? [...m.querySelectorAll('[data-automation-id=selectedItem]')].map(e => e.innerText.trim()).join('; ') : ''; }", sel)
        if not picked:
            page.keyboard.press("Escape")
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
            page.locator(f.selectors[f.options.index(pick)]).first.check(force=True, timeout=5000)
    elif f.kind == "date":
        _fill_date(page, f, value)
    else:
        raise af.FormError(f"cannot fill a {f.kind} field")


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
    if label.strip() == "country":
        return "fill", "United States of America"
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
    if re.search(r"^(county|region)$", label):
        return "skip", None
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


def fill_step(page, resolver, overwrite=False):
    """Fill what this step asks. Returns {label: error} for fields that failed. A WizardGiveUp ends the job."""
    errors, answered, options = {}, {}, {}
    for _ in range(4):  # a choice (the country) can draw new questions, so read again until nothing is left to do
        did = False
        for f in read_fields(page):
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
            if outcome != "fill" or value in (None, ""):
                continue
            if f.value and not overwrite:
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


def run(page, resolver, resume_pdf, submit=True, on_step=None):
    """Drive the wizard from the first step it shows. Returns (status, detail).

    status 'submitted' (confirmation shown), 'unknown' (Submit pressed, no confirmation seen), 'invalid' (a step would not
    advance; detail says why), 'dry' (stopped at Review because submit=False). Raises WizardGiveUp or af.FormError.
    """
    for _ in range(MAX_STEPS):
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
        errors = fill_step(page, resolver, overwrite=bool(re.search(r"information", name, re.I)))
        press_next(page)
        _settle_step(page, step)
        if active_step(page) == step:  # did not advance: one more pass fills what the first pass missed, then it gives up
            errors = fill_step(page, resolver, overwrite=False)
            press_next(page)
            _settle_step(page, step)
            if active_step(page) == step:
                why = "; ".join(page.evaluate(ERRORS_JS)) or "; ".join(f"{k}: {v}" for k, v in errors.items())
                return "invalid", f"step {number} ({name}) would not continue: {why}"[:300]
    raise af.FormError("the Workday wizard did not reach Review")
