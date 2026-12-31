# Job Sources

Everything `pipeline.py` can pull from, plus sources that need a key or were
considered and rejected. Queries for the CLI portals live in `queries.json`;
HTTP sources are enabled/disabled via the `http_sources` list there (or
`--only` / `--skip` on the command line).

## Run schedule

The Windows task "Adam daily job search" runs `run_daily.cmd` at 6 AM, 8 AM, 10 AM, noon, 2 PM, 4 PM and 6 PM, and every run searches every source. The daily Word files are rewritten on each run from the jobs found so far.

Rate limits at 12 runs a day:

- **Remotive** publishes a limit of 4 fetches a day, so it runs only at 6, 10, 13 and 16 and skips the other runs.
- **Jobicy** asks for at most one automated check an hour; a run every two hours is within that.
- **JSearch** is a paid plan: about 1,800 requests a month of 10,000.
- **LinkedIn and FreeHire** retry 429 and 5xx with backoff in their own CLIs. No 429 appears in the last week of run logs.
- **Every other HTTP source** has no published limit. `_get` retries a 429 or 5xx twice, waiting out `Retry-After`; a source that still fails reports FAIL for that run and tries again the next hour.

## Tier 1 — CLI portals (`.agents/skills/`, run via `bun`)

| Portal | Coverage | Notes |
|---|---|---|
| `linkedin-search` | US / MSP / remote | Public guest API. ToS-sensitive — keep volume low. |
| `freehire-search` | US tech, multi-market | Aggregates ~50 ATS platforms. Self-hostable backend. |

## Tier 2 — Keyless HTTP sources (implemented in `pipeline.py`)

| Source | Endpoint | Coverage |
|---|---|---|
| RemoteOK | `remoteok.com/api` | Remote tech, worldwide |
| Remotive | `remotive.com/api/remote-jobs` | Remote tech (the public API now returns about 10 jobs per call); `candidate_required_location` used for US filtering |
| Arbeitnow | `arbeitnow.com/api/job-board-api` | EU-heavy; only `remote: true` jobs kept. A non-US location stays international. An empty location is not tagged as US remote. |
| Jobicy | `jobicy.com/api/v2/remote-jobs?geo=usa` | Remote, geo-filtered to USA |
| Workable | `jobs.workable.com/api/v1/jobs` (8 queries, 4 pages, US, 21 days) | Every company on Workable; full text. |
| SimplifyJobs | public `listings.json` on GitHub | Entry-level tech roles, active and posted in 21 days; no text, so the reader opens each. |
| The Muse | `themuse.com/api/public/jobs` (4 categories, remote and Minneapolis) | **Dead since 2026-11-07:** the endpoint answers 404. The source makes one request, sees the 404 and is skipped. It returns by itself if the API comes back. |
| Himalayas | `himalayas.app/jobs/api/search` (12 queries, 2 pages) | Remote, US; returns the full posting text. Its job pages return 403 to scripts, so this API is the only way to read them. |
| WeWorkRemotely | RSS (`/categories/remote-programming-jobs.rss`) | Remote programming |
| Working Nomads | `workingnomads.com/api/exposed_jobs/` | Remote tech |
| HN "Who is hiring" | Algolia API (`hn.algolia.com`) | Monthly thread posted by the `whoishiring` account (a title search alone finds copycat threads first, which returned 0 jobs until 2026-11-30); comments mentioning "remote", capped at 100 |

All are fetched with a descriptive User-Agent, one request per source (two for
Arbeitnow pagination), and failures are isolated — one source dying does not
abort the run.

## Tier 3 — Free API key required (implemented, gated on env vars)

These are skipped silently until the env vars are set:

| Source | Env vars | Get a key |
|---|---|---|
| Jooble | `JOOBLE_API_KEY` (set as a Windows user environment variable) | https://jooble.org/api/about. Aggregates US boards. 10 queries × 2 locations (Minnesota, remote), 1 page of 20 each, 3-day window, so 20 requests a run. Text is a short snippet; the reader opens the link. Queries are in `queries.json` under `jooble`. |
| USAJobs (federal) | `USAJOBS_API_KEY`, `USAJOBS_EMAIL` | https://developer.usajobs.gov/ |
| JSearch (OpenWebNinja) | `JSEARCH_API_KEY` (a RapidAPI key in `RAPIDAPI_KEY` also works) | https://www.openwebninja.com/api/jsearch. Google for Jobs results: Indeed, ZipRecruiter, Glassdoor and others, through a licensed API. The plan allows 10,000 requests a month. Each run sends every query (22), so 12 runs a day is about 7,900 requests a month, and it stops at `monthly_limit` (9,500). The count is kept in `job_scraper/jsearch_runs.json`. Each successful call is charged `pages` requests; a failed call is not charged, and a run that lands nothing is not counted. A corrupt budget file skips the source instead of resetting the count. `runs_per_day` is optional. Queries are in `queries.json` under `jsearch`. |

## Tier 4 — Free key, not yet implemented

Worth adding if coverage gaps appear (follow the `src_jooble` pattern in
`pipeline.py`):

- **Careerjet** — https://www.careerjet.com/partners/api/ (free affiliate key)

## Tier 5 — Target-company board APIs (implemented as the `boards` source)

Greenhouse (`boards-api.greenhouse.io/v1/boards/<company>/jobs`), Lever
(`api.lever.co/v0/postings/<company>`), and Ashby (`api.ashbyhq.com/posting-api/job-board/<company>`)
all expose keyless public JSON per company. `pipeline.py`'s `src_boards()`
polls every entry in `queries.json`'s `company_boards` list; one company
failing (bad slug, board closed) never aborts the others.

**Verify a slug before adding it** — guessed slugs 404 far more often than
they hit:

```bash
python tools/probe_company_board.py greenhouse <slug>
python tools/probe_company_board.py lever <slug>
python tools/probe_company_board.py ashby <slug>
```

Currently seeded: 225 boards (Greenhouse, Lever and Ashby), each probed live and returning open roles. A full run reads about 8,900 postings from them in about a minute. Slugs that resolved to a different company (Orca, Invisible, Vast, Pure, Alloy, Neon) were left out.
Several other Twin Cities employers were tried (SPS Commerce, Arctic Wolf,
Calabrio, Workiva, Seeq, Garmin under various slug guesses) and all 404'd —
their real slugs, if they use one of these three platforms at all, aren't
guessable from the company name.

## Tier 6 — Employers' own Workday sites (the `workday_boards` source, 2026-12-10)

Five of Adam's seven interviews came from large employers' early-career programs on their own career sites
(IBM, Vanguard TLP, HPE Graduate, Smoothstack, Anthropic Fellows); none came from a job board. `src_workday_boards()`
posts each query in `WORKDAY_QUERIES` (software engineer, associate, early career, new grad, graduate,
technology program, apprentice) to the public search every Workday career site's own page uses,
`https://HOST/wday/cxs/TENANT/SITE/jobs`, for every entry in `queries.json`'s `workday_boards` list. A row that
says only "2 Locations" is opened (`posting_text.workday_detail`) so it can be placed in a location tier.
Workday answers 429 when pressed, so the detail lookups run four at a time.

Seeded with 37 sites, each answering the search when added: boards in `seen_jobs.json` with 3 or more High or
Medium jobs, and large Twin Cities employers seen there (Medtronic, U.S. Bank, Ecolab, 3M, Thrivent, C.H. Robinson,
SPS Commerce, Polaris, Xcel Energy, Pentair, Ameriprise). BMO, TD Bank, Wolters Kluwer and Thomson Reuters did not
answer and were left out. A full run reads about 1,200 titled rows in under a minute.

## Rejected

- **Scraping Indeed / ZipRecruiter / Glassdoor directly** — no public API, scraping violates their terms and they block bots. Use JSearch (Tier 3) instead. Wellfound, Built In, Adzuna, WhatJobs and startup.jobs arrive through FreeHire.

## Duplicates

The same job often appears on LinkedIn, an aggregator and the employer page. `collapse_duplicates` (run in `pipeline.py process`) treats same company + title + city (or both remote) as one job and keeps the employer's own link. `daily_digest.py` also skips a job already stored from another site and cleans old copies out of the store.
- **Google Jobs via SerpApi** — paid only.
- **Reed.co.uk** — UK-only, not this market.
