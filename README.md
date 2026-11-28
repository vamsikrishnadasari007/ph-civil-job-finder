# Jobs for My Love 💛

Entry-level civil engineering jobs in Metro Manila and nearby: Site Engineer, Cost Estimator, Assistant QS,
Office Engineer, Project Engineer, Cost Control Engineer. Collected from JobStreet, Bossjob, Indeed, LinkedIn,
Kalibrr and job-alert e-mails, and stored in Supabase. A phone-friendly site on Vercel shows them with filters, Saved/Applied marks and an
Excel download.

## Filters applied automatically
- **Male only / male required / male preferred** ads are removed. "Male or female" and female-only ads stay.
- Senior roles, overseas jobs, other disciplines (electrical, mechanical, IT…), and places outside
  Metro Manila, Cavite, Laguna, Rizal, Bulacan, Pampanga and Batangas are removed.
- The same job on several sites becomes one card with every link.
- Recruiter emails, phones and office address are pulled from the description when present.

## How it runs
```
scheduler ─┬─ every 30 min: run_scrape.py --mode quick   (JobStreet+Kalibrr 30 min, Indeed 1 h, LinkedIn 3 h)
           └─ 2 AM Manila : run_scrape.py --mode full    (14-day sweep, expire + purge)
                 │  cheap pre-filters first → full description only for NEW jobs that pass
                 ▼
     Supabase schema `jobfinder` (postings, job_status, scrape_runs, meta + views feed/hidden/…)
                 ▼
     Vercel: site/ + api/jobs · api/status · api/pin · api/refresh   (service key stays server-side)
```

## Sources and how often each is read
| Source | How | Cadence | Notes |
|---|---|---|---|
| JobStreet | `/{role}-jobs` pages, JSON island `window.SEEK_REDUX_DATA` | 3 h, own workflow `jobstreet.yml` | robots.txt disallows `/api/jobsearch/`, `/graphql` and `?page=`; ≤6 list + ≤10 detail pages per run |
| Bossjob | `/jobs?keywords=` page 1, embedded Next.js / JobPosting JSON | 3 h | robots.txt disallows `?page=` |
| Kalibrr | public job-board JSON | daily | IT/BPO board: almost never lists civil roles (0 matches in 200 runs), so checked once a day |
| Indeed | python-jobspy | 1 h | |
| LinkedIn | public guest pages | 3 h | |
| PhilJobNet | off | – | Azure IP restriction: 403 from GitHub and the home PC (even robots.txt); never returned a page. Linked on the site instead |
| Talent.com | `/jobs?k=&l=&date=7` page 1, Next.js flight payload (no detail pages) | 2 h | aggregator of company career sites; Metro Manila in quick runs, all areas nightly |
| Jobslin | `/job-offers/{role}` cards (no JSON on list pages); JobPosting JSON on ≤10 new job pages | 2 h | robots.txt only disallows `/auth/google/` |
| Workable | jobs.workable.com public JSON (`/api/v1/jobs`), country Philippines | 3 h | robots.txt disallows `/search?…` only; mostly outsourcing firms |
| Company sites | Oracle Recruiting JSON of GHD and WSP (Manila offices), filtered to the Philippines | 6 h | add a company with one line in `collectors/companies.py` |
| Alerts | IMAP: JobStreet alert mails + Google Alerts | 30 min | skipped until the mailbox secrets are set |

A blocked site (403, Cloudflare challenge, page without its data) is logged in `scrape_runs` and shown on the
site, but never fails the workflow. JobStreet, Bossjob and PhilJobNet count their cadence from the last attempt,
so a block never makes them retry sooner, and `--force` / "Search now" cannot bypass it.
`keepalive.yml` makes one empty commit a month so GitHub doesn't disable the schedules after 60 days.

## Job-alert e-mails (JobStreet coverage without crawling)
1. Use a Gmail account for alerts. Turn on 2-Step Verification, then create an **app password**
   (Google Account → Security → App passwords).
2. **JobStreet alerts:** on ph.jobstreet.com, search each role (Site Engineer, Cost Estimator, Quantity Surveyor,
   Office Engineer, Project Engineer, Civil Engineer) in Metro Manila and nearby, then *Save search* with daily e-mails.
3. **Google Alerts** (google.com/alerts), one per role, "As-it-happens", "All results", delivered to that Gmail:
   `site:ph.jobstreet.com "site engineer"`, `site:ph.jobstreet.com "cost estimator"`,
   `site:ph.jobstreet.com "quantity surveyor"`, `site:ph.jobstreet.com "office engineer"`,
   `site:ph.jobstreet.com "project engineer"`, `site:ph.jobstreet.com "civil engineer"`.
4. **No filter needed** when the Gmail is used only for alerts: the scraper reads the Inbox and moves each
   handled mail to `JobAlerts/processed` (created automatically; nothing is deleted). For a shared mailbox, set
   `ALERTS_FOLDER` to a label and filter alert mails into it instead.
5. GitHub repo secrets: `ALERTS_IMAP_USER` (the Gmail address) and `ALERTS_IMAP_PASSWORD` (the app password).
   Locally, put the same two lines in `.env.local`.

## One-time setup
1. **Supabase → SQL Editor:** run `supabase/schema.sql` (only creates the `jobfinder` schema; it doesn't touch JARVIS tables).
2. **Supabase → Project Settings → Data API → Exposed schemas:** add `jobfinder`.
3. **Vercel:** new project from this folder. Env vars: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `APP_PIN`.
   Optional for "Search now": `GITHUB_TOKEN`, `GITHUB_REPO`.
4. **Scheduler** (GitHub Actions, `.github/workflows/scrape.yml`): repo secrets `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`.

## Local use
```
python -m venv .venv && .venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m pytest -q tests                  # filter + collector tests (offline fixtures)
.venv\Scripts\python run_scrape.py --mode full            # first fill
.venv\Scripts\python run_scrape.py --mode quick           # what the scheduler runs
.venv\Scripts\python run_scrape.py --dry-run --only jobstreet
node dev_server.js                                        # http://localhost:4321 (site + API)
```
Secrets for local runs are read from `.env.local` (gitignored): `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `APP_PIN`.

## Where to change things
`config.py` holds roles, title patterns, keywords, areas, the male-only patterns, the seniority threshold and the extra links.
Add a test in `tests/test_filters.py` for every filter change.
