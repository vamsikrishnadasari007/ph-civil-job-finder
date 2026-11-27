"""JobStreet PH: canonical role pages (/{slug}-jobs), read from the JSON the page embeds.

robots.txt disallows /api/jobsearch/ and /graphql (which this collector used to call) and any
query string other than ?keywords / ?advertiserid. So we only fetch /{slug}-jobs and /job/{id},
both allowed and server-rendered. Every page carries its data as `window.SEEK_REDUX_DATA = {...}`;
we parse that island (results.results.jobs[] on a list page), never the HTML cards.

A page without the island, or with zero jobs, is a block (Cloudflare challenge, consent wall...),
whatever its status code. Blocked slugs are logged and skipped; if every slug is blocked the whole
source raises Blocked, which the runner records without failing CI.

Rationed on purpose: ≤6 list pages + ≤10 detail pages per run, one request at a time, 4–8 s apart,
8 min wall clock. Runs every 3 hours from its own workflow.
"""
from __future__ import annotations

import random
import time

import config
from collectors.http import Blocked, client
from collectors.islands import BROWSER_HEADERS, assigned_json, walk
from pipeline.filters import match_roles, prefilter_reason
from pipeline.model import Job, html_to_text

BASE = "https://ph.jobstreet.com"
ISLAND = "window.SEEK_REDUX_DATA"
MAX_SLUGS = 6
MAX_DETAILS = 10
WALL_S = 8 * 60
PAUSE = (4.0, 8.0)
BACKOFF = (15, 30)          # two retries before a page counts as blocked
SHORT_DESC = 200

sleep = time.sleep          # tests replace these two
monotonic = time.monotonic


def list_urls() -> list[str]:
    urls = []
    for slug in config.JOBSTREET_SLUGS:
        for area in config.JOBSTREET_AREAS:
            urls.append(f"{BASE}/{slug}-jobs" + (f"/{area}" if area else ""))
    return urls[:MAX_SLUGS]


def fetch(c, url: str) -> str:
    """One GET; returns the body whatever the status (block detection looks at the content)."""
    try:
        return c.get(url).text
    except Exception:
        return ""


def island_jobs(html: str):
    """jobs[] from a list page, or None when the island is missing / has no jobs (= blocked)."""
    data = assigned_json(html, ISLAND)
    if not isinstance(data, dict):
        return None
    jobs = (((data.get("results") or {}).get("results") or {}).get("jobs")) or []
    return jobs or None


def island_detail(html: str, job_id: str) -> dict:
    """The job object of a /job/{id} page: {content, isExpired, ...}; {} when absent."""
    data = assigned_json(html, ISLAND)
    if not isinstance(data, dict):
        return {}
    best = {}
    for d in walk(data):
        if isinstance(d.get("content"), str) and len(d["content"]) > 50:
            if str(d.get("id", "")) == job_id:
                return d
            best = best or d
    return best


def to_job(it: dict) -> Job:
    jid = str(it.get("id", ""))
    teaser = it.get("teaser", "") or ""
    bullets = [b for b in it.get("bulletPoints") or [] if isinstance(b, str)]
    return Job(
        platform="JobStreet", platform_id=jid, title=it.get("title", "") or "",
        company=(it.get("advertiser") or {}).get("description", "") or it.get("companyName", "") or "",
        url=f"{BASE}/job/{jid}",
        location=", ".join(l.get("label", "") for l in it.get("locations") or [] if isinstance(l, dict))
        or it.get("location", "") or "",
        posted_at=it.get("listingDate", "") or "", posted_precision="exact",
        salary=it.get("salaryLabel", "") or "", work_type=", ".join(it.get("workTypes") or []),
        description="\n".join([teaser, *bullets]).strip(),
    )


class _Pacer:
    """One request at a time, 4–8 s apart, inside the wall-clock budget."""

    def __init__(self):
        self.t0 = monotonic()
        self.first = True

    def left(self) -> float:
        return WALL_S - (monotonic() - self.t0)

    def wait(self, seconds: float | None = None) -> bool:
        s = random.uniform(*PAUSE) if seconds is None else seconds
        if self.first and seconds is None:
            self.first, s = False, 0
        if self.left() < s + 5:
            return False
        sleep(s)
        return True


def _get_with_island(c, url: str, pace: _Pacer, ok) -> str | None:
    """Fetch url; retry twice (15 s, 30 s) while `ok(html)` is false. None = blocked / out of time."""
    for attempt in range(len(BACKOFF) + 1):
        if not pace.wait(None if attempt == 0 else BACKOFF[attempt - 1]):
            return None
        html = fetch(c, url)
        if ok(html):
            return html
    return None


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    known = known or {}
    c = client(**BROWSER_HEADERS)
    pace = _Pacer()
    raw: dict[str, dict] = {}
    urls = list_urls()
    blocked = 0
    for url in urls:
        html = _get_with_island(c, url, pace, lambda h: island_jobs(h) is not None)
        if html is None:
            blocked += 1
            log(f"  JobStreet: BLOCKED {url.removeprefix(BASE)}")
            continue
        for it in island_jobs(html):
            if it.get("id"):
                raw.setdefault(str(it["id"]), it)
    if urls and blocked == len(urls):
        raise Blocked(f"JobStreet: all {len(urls)} role pages blocked (no SEEK_REDUX_DATA island)")
    log(f"  JobStreet: {len(raw)} postings on {len(urls) - blocked}/{len(urls)} role pages")

    jobs = [to_job(it) for it in raw.values() if match_roles(it.get("title", "") or "")]
    # Detail pages: only NEW jobs that pass the cheap pre-filter and whose listing text is short.
    need = [j for j in jobs
            if j.platform_id not in known and not prefilter_reason(j) and len(j.description) < SHORT_DESC]
    log(f"  JobStreet: {len(jobs)} match her roles; {len(need)} new need a description "
        f"(opening up to {MAX_DETAILS})")
    for j in need[:MAX_DETAILS]:
        html = _get_with_island(c, j.url, pace, lambda h: bool(island_detail(h, j.platform_id)))
        if html is None:
            log(f"    no description for {j.platform_id} (blocked or out of time)")
            if pace.left() < 15:
                break
            continue
        d = island_detail(html, j.platform_id)
        if d.get("isExpired"):
            j.title = ""
        elif d.get("content"):
            j.description = html_to_text(d["content"])
    return [j for j in jobs if j.title]
