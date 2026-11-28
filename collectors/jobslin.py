"""Jobslin PH (ph.jobslin.com): role pages /job-offers/{role}, server-rendered.

robots.txt only disallows /auth/google/. The list page has no JSON, so the job cards are read
(title, company, preview, job type, location, DD/MM/YYYY date). For NEW jobs in her roles that pass
the cheap pre-filter, the job page is opened once (≤10 per run) for its schema.org JobPosting,
which has the full description. Page 1 per role in quick runs, up to 3 pages nightly.
"""
from __future__ import annotations

import random
import re
import time
from datetime import datetime, timedelta, timezone

from selectolax.lexbor import LexborHTMLParser as HTMLParser

import config
from collectors.http import Blocked, client
from collectors.islands import BROWSER_HEADERS, json_ld
from pipeline.filters import match_roles, prefilter_reason
from pipeline.model import Job, html_to_text

BASE = "https://ph.jobslin.com"
ROLES = ["site-engineer", "civil-engineer", "quantity-surveyor", "estimator", "cost-estimator",
         "project-engineer", "office-engineer"]
PAUSE = (2.0, 4.0)
WALL_S = 6 * 60
MAX_DETAILS = 10
SHORT_DESC = 400          # the card preview is cut at ~300 characters
_ID = re.compile(r"^/job/(\d+)/")
_DATE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")

sleep = time.sleep
monotonic = time.monotonic


def parse_list(html: str) -> list[Job]:
    tree = HTMLParser(html or "")
    out: dict[str, Job] = {}
    for a in tree.css("div.card a[href^='/job/']"):
        m = _ID.match(a.attributes.get("href") or "")
        h3 = a.css_first("h3")
        if not m or not h3:
            continue
        co = a.css_first("p.text-secondary")
        prev = a.css_first("p.font_4")
        spans = [" ".join(s.text().split()) for s in a.css("span.text-dark")]
        loc = next((s for s in spans if not _DATE.match(s)), "")
        d = next((_DATE.match(s) for s in spans if _DATE.match(s)), None)
        badges = [" ".join(b.text().split()) for b in a.css("span.badge")]
        out.setdefault(m.group(1), Job(
            platform="Jobslin", platform_id=m.group(1), title=" ".join(h3.text().split()),
            company=" ".join(co.text().split()) if co else "",
            url=BASE + a.attributes["href"],
            location=loc.replace("National Capital Region", "Metro Manila"),
            posted_at=f"{d.group(3)}-{d.group(2)}-{d.group(1)}" if d else "", posted_precision="date",
            work_type=", ".join(b for b in badges if b),
            description=" ".join(prev.text().split()) if prev else "",
        ))
    return list(out.values())


def detail(html: str) -> dict:
    return next((d for d in json_ld(html) if d.get("@type") == "JobPosting"), {})


def fetch(c, url: str) -> str:
    try:
        r = c.get(url)
        return r.text if r.status_code == 200 else ""
    except Exception:
        return ""


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    known = known or {}
    c = client(**BROWSER_HEADERS)
    t0 = monotonic()
    left = lambda: WALL_S - (monotonic() - t0)  # noqa: E731
    cutoff = (datetime.now(timezone.utc) - timedelta(days=config.DAYS_BACK)).date().isoformat()
    pages = 3 if mode == "full" else 1
    found: dict[str, Job] = {}
    tried = empty = 0
    for role in ROLES:
        for p in range(1, pages + 1):
            pause = 0 if tried == 0 else random.uniform(*PAUSE)
            if left() < pause + 5:
                break
            sleep(pause)
            tried += 1
            rows = parse_list(fetch(c, f"{BASE}/job-offers/{role}" + (f"?page={p}" if p > 1 else "")))
            if not rows:
                empty += 1
                break
            for j in rows:
                found.setdefault(j.platform_id, j)
            if all(j.posted_at and j.posted_at < cutoff for j in rows):
                break                                       # the rest of this role is older
    if tried and empty == tried:
        raise Blocked(f"Jobslin: no job cards on any of {tried} role pages")

    jobs = [j for j in found.values() if match_roles(j.title) and j.posted_at >= cutoff]
    need = [j for j in jobs
            if j.platform_id not in known and not prefilter_reason(j) and len(j.description) < SHORT_DESC]
    log(f"  Jobslin: {len(found)} postings, {len(jobs)} recent in her roles; {len(need)} new need a description")
    for j in need[:MAX_DETAILS]:
        pause = random.uniform(*PAUSE)
        if left() < pause + 5:
            break
        sleep(pause)
        d = detail(fetch(c, j.url))
        if d.get("description"):
            j.description = html_to_text(str(d["description"]))
        org = d.get("hiringOrganization")
        if isinstance(org, dict) and org.get("name") and not j.company:
            j.company = str(org["name"]).strip()
    return jobs
