"""Browser layer for the apply agent: read an application form, fill it, submit it.

Supports the three hosted forms that need no account: Greenhouse, Lever and Ashby. All three are read
the same way, from the page's own labels and inputs, so one reader covers them. No AI is involved here.

`discover` only reads. Nothing is typed, uploaded or clicked. `fill` types the approved answers.
`submit` is a separate call that the caller makes only after Adam approved on Telegram.
"""
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

ATS_HOSTS = {
    "greenhouse": ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"),
    "lever": ("jobs.lever.co", "jobs.eu.lever.co"),
    "ashby": ("jobs.ashbyhq.com",),
}
TRACKING_PARAMS = re.compile(r"^(utm_.*|gh_src|gh_jid|lever-source.*|ref|source|src)$", re.I)
NAV_TIMEOUT_MS = 45000
SUBMIT_WAIT_MS = 25000

# Phrases on the page that mean a person has to do this one.
BLOCKER_TEXT = (
    (r"verify (that )?you('| a)re (a )?human|are you a robot|complete the captcha|solve the captcha", "CAPTCHA"),
    (r"(security|verification|confirmation|one[- ]time|access|login|sign[- ]in) code|passcode|enter the (\d+[- ](digit|character) )?code|"
     r"code (we|that we|was|has been) (sent|emailed)|we (sent|emailed) (you )?a (\d+[- ](digit|character) )?code", "email verification code"),
    (r"sign in to (apply|continue)|log ?in to (apply|continue)|create an account to apply", "account or login required"),
)
BLOCKER_SELECTORS = (
    ("iframe[src*='recaptcha/api2/anchor']:visible, iframe[src*='hcaptcha.com/captcha']:visible, "
     "iframe[src*='challenges.cloudflare.com']:visible, .h-captcha:visible, .cf-turnstile:visible", "CAPTCHA"),
    # Lever draws the hCaptcha only when Submit is pressed, but its container and response field are on the page from the start.
    (".h-captcha[data-sitekey], input[name='h-captcha-response']", "hCaptcha on the form"),
    ("iframe[src*='recaptcha'][src*='bframe']:visible", "CAPTCHA"),  # reCAPTCHA (also Enterprise, which Ashby uses): the image challenge
    ("input[type=password]:visible", "account or login required"),
)
SUCCESS_URL = re.compile(r"/confirmation|/thanks|/thank-you|/submitted|application_submitted", re.I)
SUCCESS_TEXT = re.compile(
    r"thank you for (applying|your application|your interest)|application (has been |was )?(successfully )?"
    r"(submitted|received)|we('ve| have) received your application|your application (has been |was )?(sent|submitted)",
    re.I,
)

# Runs in the page. Returns every visible input a person would fill, one record per question.
DISCOVER_JS = r"""
() => {
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return st.visibility !== 'hidden' && st.display !== 'none' && (r.width > 0 || r.height > 0);
  };
  const textOf = (id) => { const n = id && document.getElementById(id); return n ? clean(n.innerText || n.textContent) : ''; };
  // A label's own words, without the select options or input text nested inside it.
  const ownText = (node) => {
    const c = node.cloneNode(true);
    c.querySelectorAll('select, option, input, textarea, button, svg').forEach(n => n.remove());
    return clean(c.innerText || c.textContent);
  };
  // The question printed near a control. Climbs only while the box holds this one question,
  // so it can never pick up the label of a neighbouring field.
  const questionText = (el, skipOptionLabels) => {
    let box = el.parentElement;
    for (let n = 0; box && n < 7; n++, box = box.parentElement) {
      const others = Array.from(box.querySelectorAll('input:not([type=hidden]), select, textarea'))
        .filter(c => c !== el && !(c.name && c.name === el.name));
      if (others.length) break;
      const cands = box.querySelectorAll('legend, label, h2, h3, h4, [class*="label"], [class*="Label"], [class*="title"], [class*="Title"]');
      for (const l of cands) {
        const holdsInput = l.querySelector('input[type=radio], input[type=checkbox]');
        const target = l.htmlFor && document.getElementById(l.htmlFor);
        if (skipOptionLabels && target && ['radio', 'checkbox'].includes(target.type)) continue;  // the label of one option, not the question
        if (skipOptionLabels && (holdsInput || l.contains(el))) continue;
        const t = l.contains(el) ? ownText(l) : clean(l.innerText);
        if (t) return t;
      }
    }
    return '';
  };
  const GENERIC_LABEL = /^(search|select|select\.\.\.|type to search|choose|please select|please select\.\.\.)$/i;
  const MACHINE_LABEL = /^(section_\d+_question_\d+|field-\d+)$/i;
  // Breezy names a question section_123_question_0 and puts the words in an h3. Rippling's custom
  // questions have no label, only a sibling heading, and their menus say aria-label "Select".
  const nearbyHeading = (el) => {
    let box = el.parentElement;
    for (let n = 0; box && n < 6; n++, box = box.parentElement) {
      for (const c of box.children) {
        if (c === el || c.contains(el)) continue;
        const t = clean(c.innerText);
        if (t && t.length < 240 && !GENERIC_LABEL.test(t)) return t;
      }
    }
    return '';
  };
  const labelOf = (el) => {
    let t = '';
    const by = el.getAttribute('aria-labelledby');
    if (by) t = clean(by.split(' ').map(textOf).join(' '));
    if (!t && el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) t = ownText(l); }
    if (!t) { const l = el.closest('label'); if (l) t = ownText(l); }
    if (!t) t = clean(el.getAttribute('aria-label'));
    if (!t) t = questionText(el, false);
    t = t || clean(el.getAttribute('placeholder')) || el.name || el.id || '';
    // A hashed id or "Select" is not the question. An option whose name is its own words ("my first startup") is.
    const bareId = (t === (el.name || '') || t === (el.id || '')) && !/\s/.test(t);
    if (!t || GENERIC_LABEL.test(t) || MACHINE_LABEL.test(t) || bareId) {
      t = nearbyHeading(el) || t;
    }
    return t;
  };
  const GENERIC = /^(attach|upload|browse|choose file|select file|add file|drop.*|or drag.*)$/i;
  const fileLabel = (el) => {
    let t = labelOf(el);
    if (!GENERIC.test(t)) return t;
    let box = el.parentElement;
    for (let n = 0; box && n < 5; n++, box = box.parentElement) {
      const l = box.querySelector('label, legend, [class*="label"], [class*="Label"], h3, h4');
      if (l && !GENERIC.test(clean(l.innerText)) && clean(l.innerText)) return clean(l.innerText);
    }
    return el.id || el.name || t;
  };
  const groupLabel = (el) => {
    const fs = el.closest('fieldset');
    const lg = fs && fs.querySelector('legend');
    if (lg && clean(lg.innerText)) return clean(lg.innerText);
    return questionText(el, true) || labelOf(el);
  };
  // The question above a set of options, skipping labels that wrap one option.
  const headingOf = (box) => {
    const heads = box.querySelectorAll('label, legend, [class*="question-title"], [class*="Label"], [class*="title"]');
    for (const h of heads) {
      if (h.querySelector('input, select, textarea')) continue;
      const t = clean(h.innerText || h.textContent);
      if (t) return t;
    }
    return '';
  };
  // Checkboxes that are one multi-select even when each option has its own name (Ashby does this).
  // Stops at the first ancestor that also holds a text box, so two consent boxes on a form stay separate.
  const radioSet = (el) => {
    const fs = el.closest('fieldset');
    if (!fs) return null;
    return fs.querySelectorAll('input[type=radio]').length > 1 ? fs : null;
  };
  const checkGroup = (el) => {
    let box = el.parentElement, found = null;
    for (let n = 0; box && n < 7; n++, box = box.parentElement) {
      const inputs = Array.from(box.querySelectorAll('input:not([type=hidden]), select, textarea'));
      if (inputs.some(c => !['radio', 'checkbox'].includes((c.getAttribute('type') || '').toLowerCase()))) break;
      const same = inputs.filter(c => (c.getAttribute('type') || '').toLowerCase() === 'checkbox');
      if (same.length > 1) found = box;
    }
    return found;
  };
  const markedRequired = (el) => {
    const box = el.closest('fieldset, [data-field-path], [class*="fieldEntry"]');
    return !!(box && box.querySelector('label[class*="required" i], legend[class*="required" i]'));
  };
  const requiredOf = (el, label) =>
    el.required || el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(label) || /\brequired\b/i.test(label) || markedRequired(el);

  const out = [];
  const seenGroups = new Map();
  const firstForm = document.querySelector('form');
  // Some ATSs split upload and contact details into separate forms within main.
  // A standalone upload widget is not the whole application.
  const uploadOnly = firstForm && firstForm.querySelector('input[type=file]') &&
    !firstForm.querySelector('input:not([type=file]):not([type=hidden]):not([type=submit]):not([type=button]), textarea, select');
  const scope = uploadOnly ? (firstForm.closest('main, [role=main]') || firstForm) : (firstForm || document.body);
  const els = scope.querySelectorAll('input, textarea, select, [role=combobox]');
  els.forEach((el, i) => {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) return;
    if (el.tagName === 'INPUT' && el.getAttribute('role') === 'combobox' && el.closest('[role=combobox]') && el.closest('[role=combobox]') !== el) return;
    const styled = (type === 'radio' || type === 'checkbox') && ((el.labels && Array.from(el.labels).some(visible)) || (el.closest('label') && visible(el.closest('label'))));  // a custom-drawn radio hides the real input behind its label
    if (type !== 'file' && !visible(el) && !styled) return;
    if (el.closest('[aria-hidden=true]') && type !== 'file') return;
    el.setAttribute('data-apply-idx', String(i));
    const sel = '[data-apply-idx="' + i + '"]';
    if (type === 'radio' || type === 'checkbox') {
      const name = el.name || '';
      const optLabel = labelOf(el);
      const grouped = type === 'checkbox' ? checkGroup(el) : radioSet(el);
      const heading = grouped ? headingOf(grouped) : '';
      const key = heading ? (type + ':group:' + heading) : (type + ':' + (name || groupLabel(el)));
      let g = seenGroups.get(key);
      if (!g) {
        const q = heading || groupLabel(el);
        const req = requiredOf(el, q) || !!(grouped && grouped.querySelector('label[class*="required" i], legend[class*="required" i]'));
        g = { kind: type, label: q, name, dom_id: el.id, required: req, options: [], selectors: [], multi: type === 'checkbox' };
        seenGroups.set(key, g); out.push(g);
      }
      g.options.push(optLabel); g.selectors.push(sel);
      if (heading) g.label = heading;
      else if (g.options.length === 1 && type === 'checkbox') g.label = optLabel;  // a lone consent box is its own question
      else if (g.options.length === 2 && type === 'checkbox' && g.label === g.options[0]) g.label = groupLabel(el);
      return;
    }
    const label = type === 'file' ? fileLabel(el) : labelOf(el);
    const legend = el.closest('fieldset') && el.closest('fieldset').querySelector('legend');
    if (legend && clean(legend.innerText) && (type === 'search' || GENERIC_LABEL.test(label) || MACHINE_LABEL.test(label))) return;
    let kind = 'text', options = [];
    if (el.tagName === 'TEXTAREA') kind = 'textarea';
    else if (el.tagName === 'SELECT') { kind = 'select'; options = Array.from(el.options).map(o => clean(o.textContent)).filter(Boolean); }
    else if (type === 'file') kind = 'file';
    else if (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox' || el.getAttribute('aria-autocomplete')) kind = 'combobox';
    else if (type === 'password') kind = 'password';
    else if (['email', 'tel', 'url', 'number', 'date'].includes(type)) kind = type;
    const around = (el.className || '') + ' ' + (el.getAttribute('placeholder') || '') + ' ' +
      ((el.closest('.react-datepicker-wrapper, [class*="datepicker"]') || {}).className || '');
    if (kind === 'text' && /pick date|input-date|datepicker/i.test(around)) kind = 'date';
    out.push({ kind, label, name: el.name || '', dom_id: el.id || '', required: requiredOf(el, label), options, selectors: [sel], multi: false,
               accept: el.getAttribute('accept') || '' });
  });
  scope.querySelectorAll('[class*="yesno" i]').forEach((box) => {
    const btns = Array.from(box.querySelectorAll('button')).filter(visible);
    if (btns.length < 2) return;
    const entry = box.closest('[data-field-path], fieldset') || box.parentElement;
    const lab = entry && entry.querySelector('label, legend');
    const q = lab ? clean(lab.innerText) : '';
    const sels = btns.map((b, k) => { const id = 'yn' + out.length + '_' + k; b.setAttribute('data-apply-idx', id); return '[data-apply-idx="' + id + '"]'; });
    out.push({ kind: 'radio', label: q, name: '', dom_id: '', required: markedRequired(box) || /\*\s*$/.test(q),
               options: btns.map((b) => clean(b.innerText)), selectors: sels, multi: false, accept: '' });
  });
  // Workable draws YES / NO as a role=radiogroup of role=radio divs around an aria-hidden input.
  scope.querySelectorAll('[role=radiogroup]').forEach((grp, gi) => {
    const opts = Array.from(grp.querySelectorAll('[role=radio]')).filter(visible);
    if (opts.length < 2 || grp.querySelector('input[data-apply-idx]')) return;
    let q = '';
    const ids = (grp.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    for (const id of ids) { const n = document.getElementById(id); if (n && clean(n.innerText)) { q = clean(n.innerText); break; } }
    if (!q) q = clean(grp.getAttribute('aria-label') || '');
    if (!q) { const lg = grp.closest('fieldset') && grp.closest('fieldset').querySelector('legend'); if (lg) q = clean(lg.innerText); }
    if (!q) { const box = grp.parentElement; const lab = box && box.querySelector('label, legend, [data-ui*=label i]'); if (lab && !lab.querySelector('input')) q = clean(lab.innerText); }
    if (!q) return;
    const req = /\*\s*$/.test(q) || !!grp.querySelector('input[required], [aria-required=true]') || grp.getAttribute('aria-required') === 'true';
    const sels = opts.map((o, k) => { const id = 'rg' + gi + '_' + k; o.setAttribute('data-apply-idx', id); return '[data-apply-idx="' + id + '"]'; });
    out.push({ kind: 'radio', label: q, name: '', dom_id: '', required: req, options: opts.map((o) => { const lb = o.closest('label'); return clean(o.innerText) || clean(lb && lb.innerText) || clean(o.getAttribute('aria-label')); }), selectors: sels, multi: false, accept: '' });
  });
  const title = clean((document.querySelector('h1') || {}).innerText);
  return { title, fields: out };
}
"""


@dataclass
class Field:
    kind: str
    label: str
    name: str = ""
    dom_id: str = ""
    required: bool = False
    options: list = field(default_factory=list)
    selectors: list = field(default_factory=list)
    multi: bool = False
    accept: str = ""
    key: str = ""  # normalized question text, made unique within the form by `discover`


@dataclass
class Form:
    ats: str
    url: str
    title: str = ""
    fields: list = field(default_factory=list)
    blocker: str = ""
    posting_text: str = ""  # the page text seen when the posting first opened, for the apply-time regrade


class FormError(Exception):
    pass


def normalize_label(text):
    """Stable key for a question: lowercase words only, no '*' or '(required)' marks."""
    text = re.sub(r"\(?\brequired\b\)?", " ", (text or "").lower())
    return " ".join(re.findall(r"[a-z0-9]+", text))


def detect_ats(url):
    host = urllib.parse.urlparse(url or "").netloc.lower()
    for ats, hosts in ATS_HOSTS.items():
        if host in hosts:
            return ats
    return ""


def clean_url(url):
    """The posting URL without the tracking parameters the scraper's sources add."""
    parts = urllib.parse.urlparse(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if not TRACKING_PARAMS.match(k)]
    return urllib.parse.urlunparse(parts._replace(query=urllib.parse.urlencode(query), fragment=""))


def application_url(url):
    """Where the form lives. Lever and Ashby put it on a sub-page; Greenhouse has it on the posting."""
    url = clean_url(url)
    ats = detect_ats(url)
    parts = urllib.parse.urlparse(url)
    path = parts.path.rstrip("/")
    if ats == "lever" and not path.endswith("/apply"):
        path += "/apply"
    if ats == "ashby" and not path.endswith("/application"):
        path += "/application"
    return urllib.parse.urlunparse(parts._replace(path=path))


def _body_text(page):
    try:
        return page.inner_text("body", timeout=2000)
    except Exception:  # noqa: BLE001
        return ""


def _robotish(page):
    """True when the page is showing a CAPTCHA or a bot-check interstitial. Never treated as something to solve."""
    reason = blocker_on_page(page)
    if reason in ("CAPTCHA", "hCaptcha on the form"):
        return True
    return robot_check_page(_body_text(page), _title_of(page))


def _click_named(page, pattern, roles=("link", "button")):
    try:
        for role in roles:
            loc = page.get_by_role(role, name=pattern)
            if loc.count():
                loc.first.click(timeout=4000)
                page.wait_for_timeout(400)
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


# Workday draws its email box as type=text with only data-automation-id="email"; a hidden "beecatcher" trap input sits beside it.
EMAIL_INPUT = ("input[type=email], input[name*=email i], input[autocomplete=email], "
               "input[data-automation-id=email], input[aria-label*=email i]")

EMAIL_LINK_PAGE = re.compile(
    r"check your email|verification link|verify your email|sent you an email|activate your account|email (has been|was) sent",
    re.I,
)


def _agree_to_terms(page):
    """Check a terms box on a signup form. Other checkboxes are left alone."""
    try:
        boxes = page.locator("input[type=checkbox]")
        for i in range(min(boxes.count(), 4)):
            box = boxes.nth(i)
            if box.is_checked():
                continue
            label = box.get_attribute("aria-label") or ""
            if box.get_attribute("data-automation-id") == "createAccountCheckbox":
                label += " agree"  # Workday's own sign-up box: its wording sits in a sibling the label lookup does not reach
            try:
                label += " " + (box.evaluate(
                    "el => ((el.closest('label') || (el.id && document.querySelector('label[for=\"' + el.id + '\"]')) || el.parentElement.parentElement || el.parentElement).innerText || '')") or "")
            except Exception:  # noqa: BLE001
                pass
            if re.search(r"agree|terms|privacy|consent", label, re.I):
                try:
                    box.check(timeout=2000, force=True)  # Workday draws its own box over the input, so a plain check is blocked
                except Exception:  # noqa: BLE001
                    try:
                        ticked = box.is_checked()  # the first click may have worked and only the check of it failed: never click it off again
                    except Exception:  # noqa: BLE001
                        ticked = False
                    if not ticked:
                        box.evaluate("el => el.click()")
    except Exception:  # noqa: BLE001
        return


def _sign_in(page, profile):
    """Fill a sign-in form that appears after the email link. A create-account form is left as it is."""
    text = _body_text(page)
    if not re.search(r"\bsign in\b|\blog in\b", text, re.I):
        return "captcha" if _robotish(page) else "opened"
    email = (profile or {}).get("email") or ""
    password = (profile or {}).get("account_password") or ""
    try:
        emails = page.locator(EMAIL_INPUT)
        passwords = page.locator("input[type=password]")
        if emails.count() and passwords.count() and email and password:
            emails.first.fill(email, timeout=4000)
            passwords.first.fill(password, timeout=4000)
    except Exception:  # noqa: BLE001
        return "stuck"
    if _robotish(page):
        return "captcha"
    try:  # Workday: its own submit button, because the header also has a "Sign In" button
        page.locator("[data-automation-id=signInSubmitButton]").first.click(timeout=3000, force=True)
    except Exception:  # noqa: BLE001
        _click_named(page, re.compile(r"^\s*(sign in|log in)\s*$", re.I), ("button",))
    page.wait_for_timeout(1500)
    for _ in range(24):  # up to 12 s for the login to finish: the password box goes away when it does
        try:
            if not page.locator("input[type=password]:visible").count():
                break
        except Exception:  # noqa: BLE001
            break
        page.wait_for_timeout(500)
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:  # noqa: BLE001
        pass
    return "captcha" if _robotish(page) else "opened"


def _settle(page, before="", seconds=6):
    """Wait out a page that is reloading after a click (Workday blanks, then draws Sign In 2-3 seconds later).

    Returns once the page text differs from `before` and a form or a "check your email" message is showing, or after `seconds`.
    """
    page.wait_for_timeout(600)
    for _ in range(int(seconds * 2)):
        text = _body_text(page) or ""
        try:
            drawn = page.locator("input:visible, textarea:visible").count() > 0
        except Exception:  # noqa: BLE001
            drawn = False
        if text != before and (drawn or EMAIL_LINK_PAGE.search(text)):
            return
        page.wait_for_timeout(500)


def _is_sign_in_page(page):
    """A Sign In form (one password box, no create-account button): where Workday lands after signup until the email link is opened."""
    try:
        return (page.locator("input[type=password]").count() == 1
                and not page.locator("[data-automation-id=createAccountSubmitButton]").count()
                and bool(re.search(r"\bsign in\b", _body_text(page), re.I)))
    except Exception:  # noqa: BLE001
        return False


def _open_email_link(page, profile, link_getter):
    """Workday emails a link instead of a code. Open that link, then sign in if the page asks."""
    url, _note = link_getter(time.time() - 600)  # a link from an earlier try on this account still works
    if not url:
        # No email: the account may already be verified, so try signing in once before giving up.
        if _is_sign_in_page(page):
            _sign_in(page, profile)
            if not _is_sign_in_page(page):
                return "captcha" if _robotish(page) else "opened"
        return "unverified"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception as e:  # noqa: BLE001
        if "Timeout" not in type(e).__name__:
            return "stuck"
    page.wait_for_timeout(1000)
    if _robotish(page):
        return "captcha"
    return _sign_in(page, profile)


def _recover_by_reset(page, profile, link_getter):
    """Sign-up on some tenants (Palo Alto, HPE) answers "created" for an email that already has an account and sends no
    verification mail, so the kept password may not be that account's. Workday's own Forgot Password sends a reset link
    (from the tenant's own mail domain); open it, set the kept password, and sign in. Returns True when signed in."""
    try:
        started = time.time()
        _reveal_email_login(page)
        page.locator("[data-automation-id=forgotPasswordLink]").first.click(force=True, timeout=5000)
        page.wait_for_timeout(2000)
        page.locator("[data-automation-id=email]").first.fill((profile or {}).get("email") or "", timeout=4000)
        page.get_by_text("Reset Password").last.click(force=True, timeout=5000)
        page.wait_for_timeout(2500)
        url, _note = link_getter(started - 30)
        if not url or "reset" not in url.lower():
            return False
        page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        page.wait_for_timeout(4000)
        boxes = page.locator("input[type=password]:visible")
        if not boxes.count():
            return False
        for i in range(boxes.count()):
            boxes.nth(i).fill(profile["account_password"], timeout=4000)
        if not _click_named(page, re.compile(r"reset|submit|save|update|continue", re.I), ("button",)):
            page.locator("[data-automation-id=click_filter]").last.click(force=True, timeout=4000)
        page.wait_for_timeout(4000)
        _reveal_email_login(page)
        return _sign_in_to_existing(page, profile)
    except Exception:  # noqa: BLE001 - recovery is a last try: the caller reports the unverified account
        return False


def _reveal_email_login(page):
    """Newer Workday sign-in pages offer Apple, Google and a "Sign in with email" button; the email and password boxes come after it."""
    try:
        button = page.locator("[data-automation-id=SignInWithEmailButton]:visible")
        if button.count():
            button.first.click(timeout=4000, force=True)
            page.wait_for_timeout(2000)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _sign_in_to_existing(page, profile):
    """An account was made on an earlier try: open the Sign In view and sign in. True when the password box went away."""
    try:
        _reveal_email_login(page)
        link = page.locator("[data-automation-id=signInLink]")
        if link.count():
            link.first.click(timeout=4000, force=True)
            page.wait_for_timeout(1500)
        if page.locator("input[type=password]:visible").count() != 1 or page.locator("[data-automation-id=createAccountSubmitButton]:visible").count():
            return False
        _sign_in(page, profile)
        page.wait_for_timeout(1500)
        # the page falling back to its "Sign in with email" choices is a refused sign-in, not a signed-in page
        return not page.locator("input[type=password]:visible, [data-automation-id=SignInWithEmailButton]:visible, [data-automation-id=signInSubmitButton]:visible").count()
    except Exception:  # noqa: BLE001 - fall back to making the account
        return False


def _show_create_account(page):
    """Workday's Sign In view has a Create Account link; click it so the sign-up form is the one filled."""
    try:
        link = page.locator("[data-automation-id=createAccountLink]")
        if link.count():
            link.first.click(timeout=4000, force=True)
            page.wait_for_timeout(1500)
    except Exception:  # noqa: BLE001
        pass


def create_account(page, profile, code_getter=None, link_getter=None, existing=False):
    """Open Create account (or apply as a guest) and submit it with Adam's email.

    `existing` means an account was made on an earlier try, so signing in comes first.
    Returns 'opened' when the next page can be read, 'captcha' when a robot check is in the way,
    'unverified' when a verification email did not arrive, or 'stuck' when there is no signup form to fill.
    This never solves a CAPTCHA. A Workday verification link is opened from Adam's own mailbox.
    """
    if _robotish(page):
        return "captcha"
    _reveal_email_login(page)
    if existing:
        if _sign_in_to_existing(page, profile):
            return "captcha" if _robotish(page) else "opened"
        _reveal_email_login(page)
        _show_create_account(page)  # the kept password was never an account here (an earlier try stopped at the wall): make it now
    if _click_named(page, re.compile(r"apply without|continue as guest|without an account|apply as guest", re.I), ("link", "button")):
        return "captcha" if _robotish(page) else "opened"
    # A link only. The submit button is clicked after the fields are filled.
    _click_named(page, re.compile(r"create (an )?account|sign up|register", re.I), ("link",))
    if _robotish(page):
        return "captcha"
    email = (profile or {}).get("email") or ""
    password = (profile or {}).get("account_password") or ""
    if not email or not password:
        return "stuck"
    try:
        emails = page.locator(EMAIL_INPUT)
        passwords = page.locator("input[type=password]")
        if not emails.count() or not passwords.count():
            return "stuck"
        emails.first.fill(email, timeout=4000)
        for i in range(min(passwords.count(), 2)):
            passwords.nth(i).fill(password, timeout=4000)
        first = page.locator("input[autocomplete=given-name], input[name*=first i]")
        last = page.locator("input[autocomplete=family-name], input[name*=last i]")
        if first.count() and profile.get("first_name"):
            first.first.fill(profile["first_name"], timeout=4000)
        if last.count() and profile.get("last_name"):
            last.first.fill(profile["last_name"], timeout=4000)
        _agree_to_terms(page)
    except Exception:  # noqa: BLE001
        return "stuck"
    if _robotish(page):
        return "captcha"
    before = _body_text(page) or ""
    if not _click_named(page, re.compile(r"create account|sign up|register|continue", re.I), ("button",)):
        try:
            page.locator("button[type=submit], input[type=submit]").first.click(timeout=4000)
        except Exception:  # noqa: BLE001
            return "stuck"
    _settle(page, before)
    if _robotish(page):
        return "captcha"
    if code_getter and blocker_on_page(page) == "email verification code":
        code, _note = code_getter(time.time() - 30)
        if code and enter_code(page, code):
            _click_named(page, re.compile(r"submit|continue|verify", re.I))
        return "opened"
    try:  # some Workday tenants (Palo Alto) send no mail: signup lands back on the sign-in choices, so sign in with what was just made
        if page.locator("[data-automation-id=SignInWithEmailButton]:visible").count():
            if _sign_in_to_existing(page, profile) or (link_getter and _recover_by_reset(page, profile, link_getter)):
                return "captcha" if _robotish(page) else "opened"
    except Exception:  # noqa: BLE001
        pass
    if link_getter and (EMAIL_LINK_PAGE.search(_body_text(page) or "") or _is_sign_in_page(page)):
        return _open_email_link(page, profile, link_getter)
    try:  # the sign-up form still on screen after 10 s: nothing was created, so the next page was never reached
        for _ in range(20 if existing else 0):
            if not page.locator("[data-automation-id=createAccountSubmitButton]:visible").count():
                break
            page.wait_for_timeout(500)
        else:
            if existing:
                return "stuck"
    except Exception:  # noqa: BLE001
        pass
    return "opened"


CAPTCHA_FRAME = re.compile(r"hcaptcha\.com/captcha|captcha-delivery\.com|challenges\.cloudflare\.com|recaptcha/api2/bframe", re.I)


def blocker_on_page(page):
    """A reason a person must take over (CAPTCHA, login, code), or ''."""
    for selector, reason in BLOCKER_SELECTORS:
        try:
            if page.locator(selector).count():
                return reason
        except Exception:  # noqa: BLE001 - a selector problem is not a blocker
            continue
    try:
        # A challenge can sit in a frame inside a frame (iCIMS holds the form in one and hCaptcha in another) or be
        # DataDome's page (SmartRecruiters). Those jobs ended as "no application form found"; they are robot checks.
        if any(CAPTCHA_FRAME.search(fr.url or "") for fr in page.frames):
            return "CAPTCHA"
    except Exception:  # noqa: BLE001
        pass
    text = _scan_text(page)
    for pattern, reason in BLOCKER_TEXT:
        if re.search(pattern, text, re.I):
            return reason
    return ""


def _combobox_options(page, f):
    """The choices a dropdown lists when opened. Opening it types nothing. A typed-search box lists none."""
    try:
        box = page.locator(f.selectors[0]).first
        listbox = box.get_attribute("aria-controls")
        box.click(timeout=2500)
        page.wait_for_timeout(300)
        scope = f"[id='{listbox}'] [role=option]" if listbox and page.locator(f"[id='{listbox}']").count() else "[role=option]:visible"
        options = [t.strip() for t in page.locator(scope).all_inner_texts() if t.strip()][:40]
        page.keyboard.press("Escape")
        return options
    except Exception:  # noqa: BLE001
        return []


def discover(page, url):
    """Open the application page and read its fields. Types nothing.

    The returned Form carries the page text seen when the posting opened (`posting_text`), so the agent can
    grade the job again on what the posting actually says before it applies.
    """
    seen = {}
    form = _discover(page, url, seen)
    if not getattr(form, "posting_text", ""):
        form.posting_text = seen.get("text", "")
    return form


def _discover(page, url, seen):
    ats = detect_ats(url)  # only names the site for the log and picks Lever's and Ashby's /apply sub-page; any link is tried
    target = application_url(url)
    try:
        page.goto(target, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        page.wait_for_load_state("networkidle", timeout=NAV_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        if "Timeout" not in type(e).__name__:
            raise FormError(f"could not open the page: {type(e).__name__}") from None
    page_text = ""
    try:
        page_text = page.inner_text("body", timeout=5000)
    except Exception:  # noqa: BLE001
        pass
    seen["text"] = page_text
    if robot_check_page(page_text, _title_of(page)):
        raise FormError("a robot check (Cloudflare or similar) blocked the page; the agent does not get around robot checks")
    if posting_closed(page_text, page.url):
        raise FormError("the posting is closed or gone")
    try:
        result = read_form(page, ats, target)
        if result.fields and all(f.kind == "file" for f in result.fields):
            page.wait_for_timeout(1500)  # resume widgets can precede the contact/questions UI
            result = read_form(page, ats, target)
            if all(f.kind == "file" for f in result.fields):
                raise FormError("incomplete application form: only uploads were discovered; contact/questions are not ready")
        return result
    except FormError as first:
        if "no application form" not in str(first):
            raise
        page.wait_for_timeout(3000)  # a single-page app may draw the form late
        closed = _closed_now(page)
        if closed:
            raise FormError("the posting is closed or gone")
        try:
            return read_form(page, ats, target)
        except FormError as again:
            if "no application form" not in str(again):
                raise
            return _follow_until_form(page, again)


ROBOT_PAGE = re.compile(r"performing security verification|verifying you are human|verify you are human|checking if the site connection is secure|"
                        r"checking your browser|enable javascript and cookies to continue|protect against malicious bots", re.I)


def robot_check_page(text, title=""):
    """True when the whole page is a bot-check interstitial (Cloudflare's 'Just a moment...') and not the posting."""
    return bool(re.match(r"\s*just a moment", title or "", re.I) or (len(text or "") < 1200 and ROBOT_PAGE.search(text or "")))


def _title_of(page):
    try:
        return page.title()
    except Exception:  # noqa: BLE001
        return ""


APPLY_LINK = re.compile(r"^\s*(apply( now| here| today| online| to position| for (this )?(job|position|role))?|apply to (this )?(job|position|role)|start (your )?application|i'?m interested)\s*$", re.I)


CLOSED_PAGE = re.compile(r"no longer (open|available|accepting)|job (is )?not found|this (job|position) (has been|is) (closed|filled)|"
                         r"page (you are looking for )?(does not|doesn't) exist|^\s*404|404\s*(error|not found|page)|error\s*404|"
                         r"^\s*page not found|the page you requested was not found|job (posting )?(is )?no longer exists|"
                         r"\bnotFound=1\b", re.I | re.M)


def posting_closed(text, url=""):
    """True when the posting itself is gone, including an iCIMS frame whose address says notFound=1."""
    blob = f"{text or ''}\n{url or ''}"
    return bool(CLOSED_PAGE.search(blob[:2500]))


def _closed_now(page):
    try:
        text = page.inner_text("body", timeout=3000)
    except Exception:  # noqa: BLE001
        text = ""
    urls = " ".join(frame.url or "" for frame in page.frames)
    return posting_closed(text, urls)


def _frame_is_form(url):
    """An embedded application (Greenhouse's job_app frame), not a map or a CAPTCHA frame."""
    parts = urllib.parse.urlparse(url or "")
    host = parts.netloc.lower()
    if any(host == known or host.endswith("." + known) for hosts in ATS_HOSTS.values() for known in hosts):
        return True
    return bool(re.search(r"apply|application|job_app", url or "", re.I)) and "recaptcha" not in host


def _open_embedded_form(page):
    """A posting that shows the application in an iframe (Comeet, an embedded Greenhouse): open the frame's own page. True when it did."""
    here = urllib.parse.urlparse(page.url).netloc
    for frame in page.frames[1:]:
        url = frame.url
        if url.startswith("http") and urllib.parse.urlparse(url).netloc != here and _frame_is_form(url):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 - a frame that will not open leaves the page as it was
                return False
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:  # noqa: BLE001 - a page that never goes quiet is still read
                pass
            page.wait_for_timeout(3000)  # the frame's form is drawn by script
            return True
    return False


def _follow_apply(page, el):
    """Open this Apply control. An address is followed directly, because a banner can sit over the click."""
    href = el.get_attribute("href") or ""
    if href.startswith(("http://", "https://", "/")) and not href.startswith("#"):
        page.goto(urllib.parse.urljoin(page.url, href), wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    else:
        _click_for_form(page, el)
        return True
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(2000)  # the form may open on the same address (Rippling), so a changed page is not the test
    return True


def _click_for_form(page, el):
    """Click an Apply control, and open the new tab when the form is handed off that way."""
    opened = {}

    def grab(popup):
        try:
            popup.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT_MS)
        except Exception:  # noqa: BLE001
            pass
        opened["url"] = popup.url

    page.once("popup", grab)
    el.click(timeout=5000)
    page.wait_for_timeout(1500)
    url = opened.get("url") or ""
    if url.startswith("http") and not _same_doc(url, page.url):
        page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:  # noqa: BLE001
        pass
    return True


HOSTED_APPLY = re.compile(
    r"greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|smartrecruiters\.com|"
    r"workable\.com|icims\.com|jobvite\.com|breezy\.hr|rippling\.com|comeet\.co|recruitee\.com",
    re.I,
)
APPLY_CONTROL = re.compile(
    r"^(apply\b|start(?: your)? application|continue to (?:the )?application|i'?m interested)\b",
    re.I,
)
SKIP_APPLY_TEXT = re.compile(
    r"find me a job|share|save (this )?job|job alert|similar|tracker|privacy|accommodation|sign in|log ?in",
    re.I,
)
SKIP_APPLY_URL = re.compile(
    r"mailto:|javascript:|/auth/|login|sign-?in|application-tracker|facebook\.com|twitter\.com|linkedin\.com/share",
    re.I,
)
APPLY_HREF = re.compile(r"(?:^|[/?#=&_-])apply(?:[/?#=&_.-]|$)|gh_jid|applyredirect|job_app", re.I)


def _clean_url(raw):
    text = (raw or "").replace("\\/", "/").replace("\\u0026", "&").strip()
    text = text.split("\\")[0].strip(".,);\"' ")
    return text if text.startswith("http") else ""


def _same_doc(a, b):
    def parts(url):
        parsed = urllib.parse.urlsplit(url or "")
        return (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), parsed.query)
    return parts(a) == parts(b)


def _job_url(url):
    """An address worth opening. A script, a stylesheet, or a login page is not an application."""
    cleaned = _clean_url(url)
    if not cleaned or SKIP_APPLY_URL.search(cleaned):
        return ""
    if re.search(r"\.(js|css|png|jpe?g|svg|gif|webp)(?:$|\?)", cleaned, re.I):
        return ""
    if "/embed/job_board/js" in cleaned:
        return ""
    return cleaned


def _page_html(page):
    try:
        return page.content()
    except Exception:  # noqa: BLE001
        return ""


def _apply_urls(html, page_url):
    """Where the application actually is, including an address that is not a button.

    The first list is the page's own apply address (a Greenhouse embed, or applyLink in the page).
    The second is any other Greenhouse, Lever, Ashby, or Workday job linked from the page.
    """
    html = html or ""
    primary, hosted = [], []
    board = re.search(r"greenhouse\.io/embed/job_board/js\?for=([A-Za-z0-9_-]+)", html, re.I)
    jid = re.search(r"[?&]gh_jid=(\d+)", page_url or "") or re.search(r"[?&]gh_jid=(\d+)", html)
    if board and jid:
        primary.append(f"https://job-boards.greenhouse.io/{board.group(1)}/jobs/{jid.group(1)}")
    for match in re.finditer(r'"(?:applyLink|applyUrl|apply_url|applicationUrl)"\s*:\s*"([^"]+)"', html):
        primary.append(_clean_url(match.group(1)))
    for match in re.finditer(r"https?:(?:\\?/\\?/|//)[^\"'\s<>]{8,400}", html, re.I):
        url = _job_url(match.group(0))
        if url and HOSTED_APPLY.search(url) and re.search(r"/jobs?/|gh_jid=", url, re.I):
            hosted.append(url)
    def unique(urls):
        kept = []
        for url in urls:
            url = _job_url(url)
            if url and url not in kept and not _same_doc(url, page_url):
                kept.append(url)
        return kept
    return unique(primary), unique(hosted)


SIGNIN_CONTROL = re.compile(r"sign-?in|log-?in|join-?now", re.I)


def _split_controls(page):
    leaving, clicks = [], []
    try:
        loc = page.locator("a[href], button, [role=button], [role=link]")
        count = min(loc.count(), 120)
    except Exception:  # noqa: BLE001
        return leaving, clicks
    for index in range(count):
        el = loc.nth(index)
        try:
            if not el.is_visible():
                continue
            text = re.sub(r"\s+", " ", el.inner_text(timeout=1000) or "").strip().strip(" .>•")
            href = el.get_attribute("href") or ""
            tracking = (el.get_attribute("data-tracking-control-name") or "") + " " + (el.get_attribute("data-modal") or "")
        except Exception:  # noqa: BLE001
            continue
        if SIGNIN_CONTROL.search(tracking):  # LinkedIn's public Apply button only opens its sign-in wall
            continue
        if not text or SKIP_APPLY_TEXT.search(text) or len(text) > 80:
            continue
        if re.match(r"apply (these|filters|filter)\b", text, re.I):
            continue
        absolute = urllib.parse.urljoin(page.url, href) if href.startswith(("http://", "https://", "/")) else ""
        if absolute and SKIP_APPLY_URL.search(absolute):
            continue
        if not (APPLY_CONTROL.match(text) or (href and APPLY_HREF.search(href))):
            continue
        if absolute and not href.startswith("#") and not _same_doc(absolute, page.url):
            leaving.append((absolute, el))
        else:
            clicks.append((text, el))
    return leaving, clicks


COOKIE_DECLINE = re.compile(
    r"^(decline|reject|deny|refuse)( all| optional| non-?essential)?( cookies)?$|^(only )?(necessary|essential)( cookies)?( only)?$",
    re.I,
)


def dismiss_cookie_banner(page):
    """Decline optional cookies. Workable and others draw a backdrop that swallows every click until it is answered.
    Only a decline or necessary-only button is pressed, never Accept. True when one was pressed."""
    try:
        button = page.get_by_role("button", name=COOKIE_DECLINE).first
        if not button.count() or not button.is_visible():
            return False
        button.click(timeout=3000)
        page.wait_for_timeout(500)
        return True
    except Exception:  # noqa: BLE001 - a banner that will not close is no worse than before
        return False


def _goto_url(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(2000)
    dismiss_cookie_banner(page)
    return True


NOT_A_PAGE = re.compile(r"\.(md|txt|json|xml|rss|pdf)(\?|#|$)", re.I)  # Workable links a markdown copy of the posting "for ChatGPT or Claude"
LOCALE_SEGMENT = re.compile(r"^/[a-z]{2}(?:-[A-Za-z0-9]{2,4})?(?=/)")


def _locale_variant(url, here):
    """The same posting in another language (Rippling lists /de-DE/, /en-AU/ ... as alternates). Opening it is a detour."""
    a, b = urllib.parse.urlparse(url), urllib.parse.urlparse(here)
    strip = lambda path: LOCALE_SEGMENT.sub("", path, count=1).rstrip("/")  # noqa: E731
    return a.netloc == b.netloc and a.path != b.path and strip(a.path) == strip(b.path)


def _open_next_application(page, seen):
    """One step toward the form: the page's apply address, then a visible Apply control, then a hosted job link."""
    dismiss_cookie_banner(page)
    primary, hosted = _apply_urls(_page_html(page), page.url)
    for url in primary:
        if url in seen:
            continue
        seen.add(url)
        return _goto_url(page, url)
    try:
        leaving, clicks = _split_controls(page)
    except Exception:  # noqa: BLE001
        leaving, clicks = [], []
    for url, el in leaving:
        if url in seen:
            continue
        seen.add(url)
        return _follow_apply(page, el)
    hosted = [u for u in hosted if not _locale_variant(u, page.url) and not NOT_A_PAGE.search(u)]
    for url in hosted:
        if url in seen:
            continue
        seen.add(url)
        return _goto_url(page, url)
    if not hosted and not clicks and _follow_hosted_apply(page, seen):  # a visible Apply control comes first: the page's own footer links are not the form
        return True
    for text, el in clicks:
        key = "click:" + text[:80]
        if key in seen:
            continue
        seen.add(key)
        try:
            return _click_for_form(page, el)
        except Exception:  # noqa: BLE001 - a control that cannot be clicked (covered, or a login prompt) is skipped, not fatal
            continue
    return False


def _follow_hosted_apply(page, seen=None):
    """A posting with no form of its own often links to Greenhouse, Lever, Ashby, or Workday. Follow that link once."""
    here = urllib.parse.urlparse(page.url or "").netloc.lower()
    try:
        for el in page.locator("a[href]").all()[:40]:
            href = el.get_attribute("href") or ""
            if not HOSTED_APPLY.search(href):
                continue
            absolute = urllib.parse.urljoin(page.url, href)
            if not _job_url(absolute) or _same_doc(absolute, page.url):
                continue
            host = urllib.parse.urlparse(absolute).netloc.lower()
            if not host or host == here:
                continue
            if seen is not None:
                if absolute in seen:
                    continue
                seen.add(absolute)
            return _follow_apply(page, el)
    except Exception:  # noqa: BLE001 - no usable link means no form was found, which is reported
        return False
    return False


def _open_apply_link(page):
    """On a posting page that is not itself a form, follow its own Apply link once. True when it did."""
    return _open_next_application(page, set())


def _scroll_for_apply(page):
    """An Apply button often sits below the posting. Bring it into view and let a late one draw."""
    try:
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(800)
    except Exception:  # noqa: BLE001
        return


def _follow_until_form(page, last):
    """The posting was not the form. Keep following Apply steps until the form is open."""
    seen = set()
    tried_frame = False
    for _ in range(4):
        if _closed_now(page):
            raise FormError("the posting is closed or gone")
        moved = _open_embedded_form(page) if not tried_frame else False
        tried_frame = True
        if not moved:
            moved = _open_next_application(page, seen)
        if not moved:
            _scroll_for_apply(page)
            moved = _open_next_application(page, seen)
        if not moved:
            break
        try:
            text = page.inner_text("body", timeout=3000)
        except Exception:  # noqa: BLE001
            text = ""
        if robot_check_page(text, _title_of(page)):
            raise FormError("a robot check (Cloudflare or similar) blocked the page; the agent does not get around robot checks")
        if _closed_now(page):
            raise FormError("the posting is closed or gone")
        try:
            return read_form(page, detect_ats(page.url), page.url)
        except FormError as err:
            if "no application form" not in str(err):
                raise
            last = err
    raise last


def read_form(page, ats, target):
    """Read the fields of the form on the current page. Types nothing."""
    raw = page.evaluate(DISCOVER_JS)
    form = Form(ats=ats, url=target, title=raw.get("title", ""))
    form.fields = [Field(**f) for f in raw["fields"]]
    seen = {}
    for f in form.fields:
        f.label = re.split(r"No location found|Couldn't auto-read|Analyzing resume|Autofill", f.label)[0].strip() or f.label
        f.label = re.sub(r"([A-Za-z])(Select a state)\b", r"\1 \2", f.label, flags=re.I)
        f.label = re.split(r"\bSelect a state\b", f.label, maxsplit=1, flags=re.I)[0].strip(" -:") or f.label
        base = normalize_label(f.label or f.name or f.dom_id) or "field"
        seen[base] = seen.get(base, 0) + 1
        f.key = base if seen[base] == 1 else f"{base} {seen[base]}"
        if f.kind == "combobox" and not f.options:
            f.options = _combobox_options(page, f)
    if not [f for f in form.fields if f.kind != "file" or f.required]:
        walled = blocker_on_page(page)
        if walled == "CAPTCHA":
            raise FormError("a robot check (a captcha frame) blocked the page; the agent does not get around robot checks")
        if not walled and re.search(r"(^|\.)(linkedin|indeed)\.com", urllib.parse.urlparse(page.url).netloc or "", re.I):
            walled = "account or login required: the Apply button on this job board needs the board's own sign-in"
        raise FormError("no application form found on the page" + (f" ({walled})" if walled else ""))
    form.blocker = blocker_on_page(page)
    if not ats and not form.blocker and not any(f.kind == "file" for f in form.fields):
        # an unknown site: without a resume upload this is a search box or a newsletter sign-up, never an application
        raise FormError("no application form found on the page (no resume upload)")
    return form


OPTION_ALIASES = {
    "united states": ("united states of america", "usa", "us", "u s"),
    "minnesota": ("mn",),
    "bachelor s degree": ("bachelor s", "bachelors", "bachelor of arts", "bachelor of arts b a", "ba", "b a"),
}


def best_option(options, wanted):
    """The listed option that matches `wanted`: exact, then starts-with, then contains. None if nothing fits."""
    want = normalize_label(wanted)
    if not want:
        return None
    normed = [(normalize_label(o), o) for o in options]
    for test in (lambda n: n == want, lambda n: n.startswith(want + " ") or n.startswith(want),
                 lambda n: want in n, lambda n: n and n in want):
        for n, original in normed:
            if n and test(n):
                return original
    for alias in OPTION_ALIASES.get(want, ()):  # "United States" is listed as "USA" on some forms; exact only, "us" sits inside "Australia"
        for n, original in normed:
            if n == alias:
                return original
    return None


def _visible_options(page, field_selector):
    box = page.locator(field_selector).first
    listbox = box.get_attribute("aria-controls")
    scope = f"[id='{listbox}'] [role=option]" if listbox and page.locator(f"[id='{listbox}']").count() else "[role=option]:visible"
    return page.locator(scope)


NOT_A_YEAR_OPTION = re.compile(r"^(other|n/?a|not applicable|already graduated|graduated|none of the above)$", re.I)


def _is_past_year(value):
    text = str(value).strip()
    from datetime import date
    return bool(re.fullmatch(r"(19|20)\d\d", text)) and int(text) <= date.today().year


def _other_graduation_option(page, box, selector):
    try:
        box.press("Control+a")
        box.press("Backspace")
        page.wait_for_timeout(500)
        options = _visible_options(page, selector)
        texts = [t.strip() for t in options.all_inner_texts()]
        pick = next((t for t in texts if NOT_A_YEAR_OPTION.match(t)), None)
        if pick is None:
            return False
        options.nth(texts.index(pick)).click(timeout=4000)
        return True
    except Exception:  # noqa: BLE001
        return False


def _sentence_option_index(texts):
    """The sentence-style choice that says Adam is authorized and needs no sponsorship, else None."""
    for i, t in enumerate(texts):
        low = t.lower()
        negated = bool(re.search(r"\b(does not|do not|not|no)\b.{0,12}\b(require|need)", low))
        needs = bool(re.search(r"\b(requires?|needs?)\b", low)) and not negated
        if not needs and "present employer only" not in low and re.search(r"authorized to work|eligible to work|not require|no sponsorship", low):
            return i
    return None


def _pick_sentence_option(page, box, selector):
    try:
        box.press("Control+a")
        box.press("Backspace")
        page.wait_for_timeout(500)
        options = _visible_options(page, selector)
        texts = [t.strip() for t in options.all_inner_texts()]
        i = _sentence_option_index(texts)
        if i is None:
            return False
        options.nth(i).click(timeout=4000)
        return True
    except Exception:  # noqa: BLE001
        return False


OPTION_WAIT_MS = 5000  # how long a list fetched from the server (Greenhouse's Discipline) is given to answer the typing


def _selection_only(box):
    """A react-select box: text typed into it is not a choice until an option is picked."""
    try:
        return bool(box.evaluate("e => !!e.closest('[class*=select__]')", timeout=1000))
    except Exception:  # noqa: BLE001
        return False


def _fill_combobox(page, f, value):
    box = page.locator(f.selectors[0]).first
    box.click(timeout=4000)
    # Type the form's own wording when the list read earlier knows it. Brex lists "USA", so typing
    # "United States" filtered the list to nothing and the dropdown stayed on "Select...".
    typed_value = best_option(f.options, value) or value
    page.keyboard.type(str(typed_value)[:40], delay=25)
    page.wait_for_timeout(700)
    waited, first_is_fine = 0, f.key.startswith(("location", "current location", "home location", "your location"))
    while True:
        options = _visible_options(page, f.selectors[0])
        texts = [t.strip() for t in options.all_inner_texts()]
        pick = best_option(texts, typed_value) or best_option(texts, value) or (texts[0] if texts and first_is_fine else None)
        if pick is not None or waited >= OPTION_WAIT_MS or not _selection_only(box):
            break
        page.wait_for_timeout(250)
        waited += 250
    if pick is None and _is_past_year(value) and "graduat" in f.key:
        # "Expected graduation year" lists only future years plus "Other" (SeatGeek: 2027-2030, Other). Adam finished in 2019,
        # so the true answer is the list's "Other", never a made-up future year. Typing the year emptied the list: clear it.
        other = _other_graduation_option(page, box, f.selectors[0])
        if other:
            return
    if pick is None and not texts and ((str(value).strip().lower() == "yes" and re.search(r"authoriz|eligib|right to work", f.key)) or (str(value).strip().lower() == "no" and re.search(r"sponsor", f.key))):
        # SMX lists "Candidate is authorized to work in the United States for any employer." and never says Yes,
        # so typing "Yes" emptied the list. Clear the box and choose the sentence that means the answer.
        if _pick_sentence_option(page, box, f.selectors[0]):
            return
    if pick is None and _selection_only(box):  # Enter would take whatever row is highlighted, or leave nothing chosen
        page.keyboard.press("Escape")
        raise FormError(f"no option matches {value!r} (choices: {texts[:6]})")
    if pick is None:
        page.keyboard.press("Enter")
        try:
            typed = (box.input_value(timeout=1000) or "").strip()
        except Exception:  # noqa: BLE001
            typed = ""
        if typed and (normalize_label(value) in normalize_label(typed) or normalize_label(typed) in normalize_label(value)):
            return  # a searchable box that accepts the typed major, city, or country
        page.keyboard.press("Escape")
        raise FormError(f"no option matches {value!r} (choices: {texts[:6]})")
    options.nth(texts.index(pick)).click(timeout=4000)


def _fill_date(page, sel, value):
    """A calendar (Ashby's react-datepicker) rejects words like 'Immediately'. Type a date, or click today."""
    text = str(value).strip()
    if not re.match(r"\d{1,2}/\d{1,2}/\d{4}$", text):
        from datetime import date
        text = date.today().strftime("%m/%d/%Y")
    box = page.locator(sel).first
    box.click(timeout=4000)
    box.fill(text, timeout=5000)
    try:
        stuck = (box.input_value(timeout=2000) or "").strip()
    except Exception:  # noqa: BLE001
        stuck = ""
    if stuck:
        return
    today = page.locator(".react-datepicker__day--today").first
    if today.count():
        today.click(timeout=4000)
        return
    raise FormError(f"could not set the date {text}")


def _number_in(text):
    """The low end of a pay figure as digits: '$90-100,000' -> '90000', '$120,000 - $150,000' -> '120000'."""
    nums = [n.replace(",", "") for n in re.findall(r"\d[\d,]*", text or "")]
    nums = [n for n in nums if n]
    if not nums:
        return ""
    low = int(nums[0])
    if low < 1000 and len(nums) > 1 and int(nums[-1]) >= 1000:
        low *= 1000
    return str(low)


TEXT_KINDS = ("text", "email", "tel", "url", "number", "textarea", "password")


def _box_text(box):
    return (box.input_value(timeout=2000) or "").strip()


def _fill_text(page, f, box, value):
    box.fill(value, timeout=5000)
    if f.kind not in ("text", "number", "textarea") or not value.strip() or _box_text(box):
        return
    page.wait_for_timeout(800)  # Ashby redraws the form while a resume is read and empties what was just typed
    box.fill(value, timeout=5000)
    if _box_text(box) or f.kind == "textarea":  # prose is never cut to its digits; `fill` tries it once more
        return
    digits = _number_in(value)  # a numeric-only box (Workable's pay field) drops words
    if not digits:
        raise FormError(f"the box stayed empty after typing {value[:40]!r} (it may accept only a number)")
    box.fill(digits, timeout=5000)
    if not _box_text(box):
        raise FormError(f"the box rejected {digits!r}")


def _refill_emptied(page, form, answers, errors):
    """Type again into a text box the page emptied after it was filled (a later upload or choice redraws the form)."""
    typed = [f for f in form.fields
             if f.kind in TEXT_KINDS and f.key in answers and f.key not in errors and str(answers[f.key]).strip()]
    for _ in range(2):
        if not typed:
            return
        page.wait_for_timeout(1000)
        emptied = []
        for f in typed:
            try:
                box = page.locator(f.selectors[0]).first
                if not _box_text(box):
                    _fill_text(page, f, box, str(answers[f.key]))
                    box.press("Tab")  # leaving the box is what makes the form keep the value
                    emptied.append(f)
            except Exception:  # noqa: BLE001 - Submit still reports a required box that is empty
                pass
        typed = emptied


def _fill_one(page, f, value):
    sel = f.selectors[0]
    if f.kind == "file":
        page.locator(sel).first.set_input_files(str(value))
    elif f.kind == "date":
        _fill_date(page, sel, value)
    elif f.kind in TEXT_KINDS:
        _fill_text(page, f, page.locator(sel).first, str(value))
    elif f.kind == "select":
        pick = best_option([o for o in f.options if not re.match(r"^(select|choose)\b", o, re.I)], value)
        if pick is None:
            raise FormError(f"no option matches {value!r} (choices: {f.options[:6]})")
        page.locator(sel).first.select_option(label=pick, timeout=5000)
    elif f.kind == "combobox":
        try:
            _fill_combobox(page, f, value)
        except FormError:
            raise
        except Exception:  # noqa: BLE001 - the list redrew between reading it and the click: open it once more
            page.keyboard.press("Escape")
            page.wait_for_timeout(1000)
            _fill_combobox(page, f, value)
    elif f.kind == "radio":
        pick = best_option(f.options, value)
        if pick is None:
            raise FormError(f"no option matches {value!r} (choices: {f.options[:6]})")
        choice = page.locator(f.selectors[f.options.index(pick)]).first
        tag = choice.evaluate("e => e.tagName")
        label = choice.locator("label").first if choice.locator("label").count() else choice.locator("xpath=ancestor::label[1]")
        if tag != "INPUT" and label.count():  # Workable's role=radio div only reacts to a click on its label
            choice.scroll_into_view_if_needed(timeout=5000)
            label.click(force=True, timeout=5000)
        elif tag != "INPUT":  # Ashby's Yes / No buttons
            choice.scroll_into_view_if_needed(timeout=5000)
            choice.evaluate("e => e.click()")  # a sticky logo can sit over the button and swallow a real click
        else:
            choice.check(force=True, timeout=5000)
    elif f.kind == "checkbox":
        wanted = value if isinstance(value, list) else [value]
        if wanted == [True]:
            wanted = list(f.options)
        for w in wanted:
            pick = best_option(f.options, w)
            if pick is None:
                raise FormError(f"no option matches {w!r}")
            page.locator(f.selectors[f.options.index(pick)]).first.check(force=True, timeout=5000)
    else:
        raise FormError(f"cannot fill a {f.kind} field")


def fill(page, form, answers):
    """Type the answers into the form. `answers` maps a field key to a value (a file path for uploads).

    Fields with no answer are left alone. Returns {field key: error text} for the ones that failed.
    """
    errors = {}
    for f in form.fields:
        if f.key not in answers:
            continue
        try:
            _fill_one(page, f, answers[f.key])
        except Exception as e:  # noqa: BLE001 - one bad field must not stop the rest
            errors[f.key] = str(e)[:160] if isinstance(e, FormError) else f"{type(e).__name__}: {str(e)[:120]}"
    _refill_emptied(page, form, answers, errors)
    return errors


def _scan_text(page):
    try:
        scope = page.locator("form").first if page.locator("form").count() else page.locator("body")
        return scope.inner_text(timeout=3000)
    except Exception:  # noqa: BLE001
        return ""


def _validation_messages(page):
    try:
        bad = page.locator("[aria-invalid='true']:visible, .field-error:visible, [class*='error' i]:visible")
        texts = [t.strip() for t in bad.all_inner_texts() if t.strip()]
    except Exception:  # noqa: BLE001
        return []
    return [t[:120] for t in dict.fromkeys(texts)][:6]


def confirmed(page, before_url=""):
    """True when the page shows that the application was received."""
    if before_url and page.url != before_url and SUCCESS_URL.search(page.url):
        return True
    if page.locator('input[required]:visible:not([disabled]), textarea[required]:visible:not([disabled]), select[required]:visible:not([disabled])').count():
        return False  # boilerplate thanks text beside a still-editable form is not a receipt
    return bool(SUCCESS_TEXT.search(_scan_text(page)) or SUCCESS_TEXT.search(_page_text(page)))


CODE_BOXES = (
    "input[autocomplete='one-time-code']:visible, input[id*='security' i]:visible, input[name*='security' i]:visible, "
    "input[aria-label*='security' i]:visible, input[aria-label*='verification' i]:visible, input[aria-label*='code' i]:visible, "
    "input[name*='code' i]:visible, input[id*='code' i]:visible, input[placeholder*='code' i]:visible"
)
SINGLE_CHARACTER_BOXES = "input[maxlength='1']:visible"


def enter_code(page, code):
    """Type an emailed security code into the box, or the row of one-character boxes, the page shows. True when typed."""
    try:
        singles = page.locator(SINGLE_CHARACTER_BOXES)
        if singles.count() >= len(code) > 1:  # Greenhouse draws one box per character
            for i, ch in enumerate(code):
                singles.nth(i).fill(ch)
            return True
        box = page.locator(CODE_BOXES).first
        if box.count():
            box.fill(code)
            return True
    except Exception:  # noqa: BLE001 - a page that will not take the code is reported, not guessed at
        return False
    return False


def _find_submit(page):
    application = page.get_by_role('button', name=re.compile(r'^submit application|^send application|^apply for this job', re.I)).first
    if application.count():
        return application
    scope = page.locator('main, [role=main]').first
    scope = scope if scope.count() else page
    button = scope.locator("button[type=submit]:visible, input[type=submit]:visible").first
    if not button.count():
        button = page.get_by_role("button", name=re.compile(r"submit|apply", re.I)).first
    if not button.count():
        button = page.locator("a, button, [role=button], input[type=submit]").filter(
            has_text=re.compile(r"^\s*(submit( application)?|send application|apply( now)?)\s*$", re.I)).first
    return button


def submit(page, code_getter=None):
    """Click the form's submit button and watch for the result. Call only after Adam approved.

    Returns ("submitted", "") when a confirmation shows, ("blocked", reason) when a CAPTCHA or a code
    prompt appears, ("invalid", messages) when the form refused it, or ("unknown", note) otherwise.
    "unknown" means the click went through but no confirmation was seen, so the application may exist.

    code_getter(since) -> (code, note) reads the emailed security code, so a site that mails one after Submit
    (Greenhouse) is finished by the script: the code is typed in and Submit is pressed once more.
    """
    clicked = time.time()
    status, detail = _press_submit(page)
    if status == "blocked" and detail == "email verification code" and code_getter:
        code, note = code_getter(clicked)
        if not code:
            return "blocked", f"email verification code: {note or 'no code arrived'}"
        if not enter_code(page, code):
            return "blocked", "email verification code: the page had no box I could type it in"
        status, detail = _press_submit(page)
        if status == "blocked" and detail == "email verification code":
            return "blocked", "email verification code: the site did not accept the code"
    return status, detail


UNANSWERED_JS = r"""
() => {
  const out = [];
  document.querySelectorAll('[data-field-path], fieldset').forEach((e) => {
    const lab = e.querySelector('label[class*="required" i], legend[class*="required" i]');
    if (!lab || e.querySelector('input[type=file]')) return;
    let filled = !!e.querySelector('[aria-pressed=true]');
    e.querySelectorAll('input, textarea, select').forEach((i) => {
      if (i.type === 'radio' || i.type === 'checkbox') { if (i.checked) filled = true; }
      else if ((i.value || '').trim()) filled = true;
    });
    const text = (lab.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    if (!filled && text && !out.includes(text)) out.push(text);
  });
  // Native required inputs and role=radiogroup groups (Workable) that are still empty.
  const say = (el) => {
    const id = el.getAttribute('aria-labelledby');
    const n = id && document.getElementById(id.split(/\s+/)[0]);
    const t = (n && n.innerText) || el.getAttribute('aria-label') || (el.labels && el.labels[0] && el.labels[0].innerText) || el.name || '';
    return t.replace(/\s+/g, ' ').trim().slice(0, 80);
  };
  document.querySelectorAll('input[required]:not([type=radio]):not([type=checkbox]):not([type=hidden]):not([type=file]), textarea[required], select[required]').forEach((i) => {
    if (!i.offsetParent || (i.value || '').trim()) return;
    const t = say(i);
    if (t && !out.includes(t)) out.push(t);
  });
  document.querySelectorAll('[role=radiogroup]').forEach((g) => {
    const opts = Array.from(g.querySelectorAll('[role=radio]'));
    if (!opts.length || !g.querySelector('input[required], [aria-required=true]') && g.getAttribute('aria-required') !== 'true') return;
    if (opts.some((o) => o.getAttribute('aria-checked') === 'true' || (o.querySelector('input') || {}).checked)) return;
    const t = say(g);
    if (t && !out.includes(t)) out.push(t);
  });
  return out;
}
"""


def _unanswered_required(page):
    """The required questions on the page that have no answer, so a refusal says why."""
    try:
        return list(page.evaluate(UNANSWERED_JS))
    except Exception:  # noqa: BLE001
        return []


SPAM_REPLY = re.compile(r"spam|recaptcha|captcha|bot detected|suspicious activity|unusual activity", re.I)


def _watch_submit_replies(page):
    """Collect what the site answers to the Submit click (the POST responses), so a click that shows nothing on the page
    still leaves a reason in the log. The list fills while the click is being waited on; bodies are cut short."""
    replies = []

    def on_response(resp):
        try:
            if resp.request.method != "POST":
                return
            url = resp.url.split("?")[0]
            if not re.search(r"submit|apply|application|graphql|form", url, re.I):
                return
            body = (resp.text() or "")[:240].replace(chr(10), " ")
            replies.append(f"{resp.status} {url[-60:]} {body}".strip())
        except Exception:  # noqa: BLE001 - a response that cannot be read adds nothing
            pass

    try:
        page.on("response", on_response)
    except Exception:  # noqa: BLE001
        pass
    return replies


def _press_submit(page):
    button = _find_submit(page)
    if not button.count():
        return "invalid", "no submit button found"
    before = page.url
    try:
        page.wait_for_load_state("networkidle", timeout=10000)  # a resume upload still in flight makes the site ignore the click
    except Exception:  # noqa: BLE001 - a page that never goes quiet is still clicked
        pass
    replies = _watch_submit_replies(page)
    try:
        button.click(timeout=8000)
    except Exception as e:  # noqa: BLE001
        if "Timeout" in type(e).__name__:  # a robot-check overlay (Lever's hCaptcha) keeps the button from taking the click
            return "blocked", "robot check: the site would not take the click"
        raise
    waited = 0
    while waited < SUBMIT_WAIT_MS:
        page.wait_for_timeout(700)
        waited += 700
        if confirmed(page, before):
            return "submitted", ""
        reason = blocker_on_page(page)
        if reason:
            return "blocked", reason
        if any(SPAM_REPLY.search(r) for r in replies):  # the site's own answer to the click says the bot score failed
            return "blocked", "robot check: the site flagged the submission as spam"
        if waited >= 4000:
            messages = _validation_messages(page)
            if messages:
                return "invalid", "; ".join(messages)
    empty = _unanswered_required(page)
    if empty:
        return "invalid", "the site did not take it; required questions still empty: " + "; ".join(empty[:5])
    seen = "; ".join(replies[:3])
    return "unknown", "no confirmation page appeared within %d seconds" % (SUBMIT_WAIT_MS // 1000) + (f" (the site replied: {seen})" if seen else "")


def assist(page, url, answers, wait_seconds=1200, auto_submit=False, on_blocked=None, code_getter=None):
    """Open the form in a visible browser, type the approved answers, and wait for a person to finish it.

    Sites with a robot check (Ashby, Lever) cannot be submitted by a script, and this code never solves
    one. Adam presses Submit and clears the check himself. Returns ("submitted", ""), ("closed", "") when
    the window was closed first, ("timeout", "") or ("error", text).

    With auto_submit the script presses Submit itself, as any browser user would, and only falls back to
    waiting for a person when the site answers with a robot check, a validation error or no confirmation.
    on_blocked(status, detail) is called then, so the person can be told the window needs them.

    With auto_submit and no on_blocked nobody is pulled in: a refusal returns ("blocked", reason) at once so the
    caller can log it for fixing.
    """
    try:
        form = discover(page, url)
        errors = fill(page, form, answers)
        missing = [f.label for f in form.fields if f.required and f.key not in answers]
        if auto_submit and not missing:
            status, detail = submit(page, code_getter=code_getter)
            if status == "submitted":
                return "submitted", ""
            if not on_blocked:
                return "blocked", f"{status}: {detail}"
            page.bring_to_front()
            on_blocked(status, detail)
        else:
            if auto_submit and not on_blocked:
                return "blocked", "incomplete: " + "; ".join(missing[:3] + [f"{k}: {v}" for k, v in list(errors.items())[:2]])
            page.bring_to_front()
            if auto_submit and on_blocked:
                on_blocked("incomplete", "; ".join(missing[:3]))
        before, waited = page.url, 0
        while waited < wait_seconds * 1000:
            page.wait_for_timeout(1500)
            waited += 1500
            if confirmed(page, before):
                return "submitted", ""
        note = "; ".join(missing[:3] + [f"{k}: {v}" for k, v in list(errors.items())[:2]])
        return "timeout", note
    except FormError as e:
        return "error", str(e)
    except Exception as e:  # noqa: BLE001 - closing the window ends the wait
        return ("closed", "") if "closed" in str(e).lower() else ("error", type(e).__name__)


def _page_text(page):
    try:
        return page.inner_text("body", timeout=3000)
    except Exception:  # noqa: BLE001
        return ""


def screenshot(page, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception:  # noqa: BLE001
        return ""


COVER_LETTER_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{font-family:Georgia,'Times New Roman',serif;font-size:11.5pt;line-height:1.45;margin:0;color:#111}
h1{font-size:15pt;margin:0 0 2px}.contact{color:#444;font-size:10pt;margin-bottom:22px}p{margin:0 0 12px}
</style></head><body><h1>{name}</h1><div class="contact">{contact}</div><p>{date}</p>{body}<p>Sincerely,<br>{name}</p></body></html>"""


def render_pdf(page, path, name, contact, date_text, text):
    """Print a plain cover letter to a PDF at `path`. `text` is the letter body, blank lines between paragraphs."""
    import html as _html
    body = "".join(f"<p>{_html.escape(par.strip())}</p>" for par in re.split(r"\n\s*\n", text.strip()) if par.strip())
    doc = (COVER_LETTER_HTML.replace("{name}", _html.escape(name)).replace("{contact}", _html.escape(contact))
           .replace("{date}", _html.escape(date_text)).replace("{body}", body))
    page.set_content(doc)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    page.pdf(path=str(path), format="Letter", margin={"top": "0.9in", "bottom": "0.9in", "left": "1in", "right": "1in"})
    return str(path)
