"""Company careers sites: engineering firms with large Manila offices that post on Oracle
Recruiting Cloud. The careers site's own JSON (the same requests its job search page makes),
filtered to the Philippines and sorted newest first; each record already carries the short
description, qualifications and responsibilities, so no job page is opened.

Adding a company = one line in ORACLE_SITES (host and site number are in its careers URL:
https://{host}/hcmUI/CandidateExperience/en/sites/{site}/...).

Checked and left out (Nov 2026): San Miguel (SuccessFactors; no civil roles), Jacobs (blocks
scripts), Black & Veatch (no PH jobs), Arup / AECOM / Worley (Taleo / login wall / no PH list),
MDC, EEI, Megawide, DMCI, Ayala Land and other local firms (no feed: they post on JobStreet,
LinkedIn or by e-mail).
"""
from __future__ import annotations

import random
import time
from datetime import datetime, timedelta, timezone

import config
from collectors.http import Blocked, client
from pipeline.filters import match_roles
from pipeline.model import Job, html_to_text

NAME = "Company sites"          # registry name in run_scrape (no PLATFORM: rows are its own)
ORACLE_SITES = [
    # (company, host, site number)
    ("GHD", "ejov.fa.ca2.oraclecloud.com", "CX"),
    ("WSP", "emit.fa.ca3.oraclecloud.com", "CX_2"),
]
PAGE = 100
MAX_PAGES = 3
PAUSE = (2.0, 4.0)
sleep = time.sleep


def oracle_url(host: str, site: str, offset: int = 0) -> str:
    finder = (f"findReqs;siteNumber={site},limit={PAGE},offset={offset},"
              "location=Philippines,sortBy=POSTING_DATES_DESC")
    return (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            f"?onlyData=true&expand=requisitionList&finder={finder}")


def to_job(company: str, host: str, site: str, r: dict) -> Job:
    jid = str(r.get("Id", ""))
    desc = "\n".join(html_to_text(r.get(k) or "") for k in
                     ("ShortDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr"))
    loc = (r.get("PrimaryLocation") or "").replace(", Philippines", "").replace(" (NCR)", "")
    loc = loc.replace("National Capital Region", "Metro Manila")
    return Job(
        platform=NAME, platform_id=f"{company.lower()}-{jid}", title=(r.get("Title") or "").strip(),
        company=company, url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{jid}",
        location=loc, posted_at=(r.get("PostedDate") or "")[:10], posted_precision="date",
        work_type=", ".join(p for p in (r.get("JobSchedule"), r.get("WorkplaceType")) if p),
        description=desc.strip(),
    )


def _ph(r: dict) -> bool:
    return r.get("PrimaryLocationCountry") == "PH" or "Philippines" in (r.get("PrimaryLocation") or "")


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    c = client(Accept="application/json")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=config.DAYS_BACK)).date().isoformat()
    jobs: dict[str, Job] = {}
    ok = 0
    for n, (company, host, site) in enumerate(ORACLE_SITES):
        got = 0
        for page in range(MAX_PAGES):
            if n or page:
                sleep(random.uniform(*PAUSE))
            try:
                r = c.get(oracle_url(host, site, page * PAGE))
                item = (r.json().get("items") or [{}])[0] if r.status_code == 200 else None
            except Exception:
                item = None
            if item is None:
                log(f"  Company sites: {company} unreachable / blocked")
                break
            if page == 0:
                ok += 1
            reqs = item.get("requisitionList") or []
            for q in reqs:
                if _ph(q):
                    j = to_job(company, host, site, q)
                    jobs.setdefault(j.platform_id, j)
                    got += 1
            oldest = min(((q.get("PostedDate") or "")[:10] for q in reqs), default="")
            if len(reqs) < PAGE or (oldest and oldest < cutoff):
                break
        log(f"  Company sites: {company} {got} PH openings")
    if ORACLE_SITES and not ok:
        raise Blocked("Company sites: no careers site answered")
    out = [j for j in jobs.values() if j.title and match_roles(j.title) and j.posted_at >= cutoff]
    log(f"  Company sites: {len(jobs)} PH openings, {len(out)} recent and match her roles")
    return out
