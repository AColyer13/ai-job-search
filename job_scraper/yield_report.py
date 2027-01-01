"""Which applications get replies: job_search_tracker.csv grouped by what could have caused them.

    python job_scraper/yield_report.py [--today 2026-11-20] [--min-n 25]

Applications and applications-sent are costs, not results. The result is a positive reply (an interview,
assessment, offer), so every row below reads "positive / applications" for one group: where the job was
found, its fit score, the resume version, who submitted it, and the kind of role.

Two rules keep the numbers honest:

  * Only applications at least 21 days old count in a rate. A job applied to last week has not had time to
    answer, and counting it as a miss would punish whatever you did most recently. Newer applications are
    listed once, not graded.
  * A rate comes with a 95% interval (Wilson). With a handful of applications the interval spans most of 0 to
    100%, which is the point: the report says "thin" instead of letting a 0 out of 5 look like a finding.

A group with at least 40 graded applications is also tested against all the others (2026-12-10): if it had
the same reply rate as the rest, how likely is a positive count this far from theirs? Under 5% is printed as
"act on this". A gap that size is real enough to change a source, a cutoff or a resume, even before the whole
search reaches the 100 applications and 10 positive replies it once had to wait for (0 positive replies from
98 AI applications against 6 from Adam's own was a finding long before that).

Nothing here changes the pipeline. It prints; you decide.
"""
import argparse
import csv
import io
import math
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRACKER_PATH = ROOT / "job_search_tracker.csv"

MATURE_DAYS = 21
MIN_APPLICATIONS_TO_DECIDE = 100  # below these the whole report is labelled thin data; a tested gap still counts
MIN_POSITIVES_TO_DECIDE = 10
MIN_TESTED = 40
ACT_BELOW = 0.05

POSITIVE = {"interview", "offer", "hired", "offer declined", "interview only"}
NEGATIVE = {"rejected"}
EXCLUDED = {"withdrawn"}  # not a result of the application itself


# A rejection that came after an interview is still an application that got one ("Rejected by email after
# interviews on ..."). applied_log.set_tracker_status writes this wording when an interview turns into a rejection.
_AFTER_INTERVIEW_RE = re.compile(r"\bafter (?:an? |the |\w+ )?interviews?\b", re.I)


def _status(row):
    return (row.get("status") or "").strip().lower().replace("_", " ")


def is_positive(row):
    """True when the application itself earned a reply worth having, however it ended."""
    if _status(row) in POSITIVE:
        return True
    return _status(row) in NEGATIVE and bool(_AFTER_INTERVIEW_RE.search(row.get("notes") or ""))


def wilson(positive, n, z=1.96):
    """95% interval for positive/n. (0, 0) for n == 0."""
    if n == 0:
        return 0.0, 0.0
    p = positive / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def binomial_tail(k, n, p, lower):
    """P(X <= k) when lower, else P(X >= k), for X ~ Binomial(n, p)."""
    ks = range(0, k + 1) if lower else range(k, n + 1)
    return min(1.0, sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in ks))


def against_the_rest(positive, n, rest_positive, rest_n):
    """(direction, chance) for a group whose rate differs from the rest; None when it does not or cannot.

    direction is "fewer" or "more"; chance is the one-sided binomial probability of a count this far from the
    rest's rate if the group shared it. When the rest have no positive replies at all, a group with none is
    not "fewer"; one with some is tested with a rate of half a reply among the rest, so it is never zero."""
    if n < MIN_TESTED or rest_n == 0:
        return None
    rate = max(rest_positive, 0.5) / rest_n
    if positive / n < rate:
        return ("fewer", binomial_tail(positive, n, rate, lower=True)) if rest_positive else None
    if positive / n > rate:
        return "more", binomial_tail(positive, n, rate, lower=False)
    return None


def score_bucket(row):
    raw = (row.get("score") or "").strip()
    if not raw:
        return "score unknown"
    score = int(float(raw))
    if score >= 70:
        return "70+ (High)"
    if score >= 50:
        return "50-69 (Medium)"
    if score >= 1:
        return "1-49 (Low)"
    return "0 (Low gate)"


DIMENSIONS = (
    ("Where the job was found", lambda r: (r.get("discovery_source") or "").strip() or "unknown"),
    ("Fit score at the time", score_bucket),
    ("Resume version", lambda r: (r.get("resume_version") or "").strip() or "unknown"),
    ("Who submitted it", lambda r: (r.get("apply_mode") or "").strip() or "unknown"),
    ("Kind of role", lambda r: (r.get("role_type") or "").strip() or "unknown"),
    ("Application form", lambda r: (r.get("channel") or "").strip() or "unknown"),
)


def load_rows(path=None):
    path = path or TRACKER_PATH
    if not path.exists():
        return []
    return list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8-sig"))))


def age_days(row, today):
    try:
        return (today - date.fromisoformat(row["date"])).days
    except (KeyError, ValueError):
        return None


def summarize(rows, today):
    """Split the tracker into the graded cohort and the rest. Returns (matured, too_new, undated)."""
    matured, too_new, undated = [], [], []
    for row in rows:
        if _status(row) in EXCLUDED:
            continue
        age = age_days(row, today)
        if age is None:
            undated.append(row)
        elif age >= MATURE_DAYS:
            matured.append(row)
        else:
            too_new.append(row)
    return matured, too_new, undated


def group_table(title, key, matured, min_n, findings=None):
    groups = defaultdict(list)
    total_positive = sum(is_positive(r) for r in matured)
    for row in matured:
        groups[key(row)].append(row)
    lines = [title, f"  {'group':<34}{'apps':>5}{'positive':>9}{'rejected':>9}{'rate (95% range)':>24}"]
    for name, members in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        n = len(members)
        positive = sum(is_positive(r) for r in members)
        rejected = sum(_status(r) in NEGATIVE for r in members)
        low, high = wilson(positive, n)
        rate = f"{positive / n:>4.0%} ({low:.0%}-{high:.0%})"
        note = "  thin: read as noise" if n < min_n else ""
        tested = against_the_rest(positive, n, total_positive - positive, len(matured) - n)
        if tested and tested[1] < ACT_BELOW:
            note = f"  act on this: {tested[0]} replies than the rest (chance {tested[1]:.1%})"
            if findings is not None:
                findings.append(f"{title}: {name} has {tested[0]} replies than the rest "
                                f"({positive}/{n}; chance {tested[1]:.1%} if it were the same)")
        lines.append(f"  {name[:33]:<34}{n:>5}{positive:>9}{rejected:>9}{rate:>24}{note}")
    return lines


def build_report(rows, today, min_n=25):
    matured, too_new, undated = summarize(rows, today)
    positives = sum(is_positive(r) for r in matured)
    early = sum(is_positive(r) for r in too_new)
    out = [
        f"Yield report, {today.isoformat()}",
        f"{len(rows)} tracked. Graded below: {len(matured)} at least {MATURE_DAYS} days old. "
        f"Not graded: {len(too_new)} newer ({early} of them already have a positive reply).",
    ]
    if undated:
        out.append(f"{len(undated)} rows have no readable date and are left out.")
    out.append("")
    if not matured:
        out.append("Nothing is old enough to grade yet.")
    findings = []
    for title, key in DIMENSIONS:
        if matured:
            out.extend(group_table(title, key, matured, min_n, findings))
            out.append("")
    if findings:
        out.append(f"Act on these ({len(findings)}): each gap is under a {ACT_BELOW:.0%} chance of being luck.")
        out.extend(f"  - {f}" for f in findings)
    else:
        out.append(f"No group of {MIN_TESTED}+ differs from the rest beyond chance. Do not drop a source, change the "
                   "score cutoffs or pick a resume from these numbers.")
    if len(matured) < MIN_APPLICATIONS_TO_DECIDE or positives < MIN_POSITIVES_TO_DECIDE:
        short = [f"{len(matured)} graded applications (under {MIN_APPLICATIONS_TO_DECIDE})"
                 if len(matured) < MIN_APPLICATIONS_TO_DECIDE else "",
                 f"{positives} positive replies (under {MIN_POSITIVES_TO_DECIDE})"
                 if positives < MIN_POSITIVES_TO_DECIDE else ""]
        out.append(f"Thin data overall: {' and '.join(x for x in short if x)}. Groups marked thin are noise.")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--today", help="ISO date to measure ages from, default today")
    ap.add_argument("--min-n", type=int, default=25, help="groups smaller than this are marked thin")
    ap.add_argument("--tracker", type=Path, help="tracker CSV, default job_search_tracker.csv")
    args = ap.parse_args(argv)
    try:
        today = date.fromisoformat(args.today) if args.today else date.today()
    except ValueError:
        print("error: --today must be an ISO date like 2026-11-20", file=sys.stderr)
        return 1
    print(build_report(load_rows(args.tracker), today, args.min_n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
