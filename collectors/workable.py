"""Workable job board (jobs.workable.com): the public JSON the board's own search page uses.

robots.txt disallows /search?…, not /api/. One request per keyword (country = Philippines), plus
a next page when the board returns a nextPageToken. Each job carries its full description, so
no detail page is opened. Mostly companies that hire through Workable (often outsourcing firms).
"""
from __future__ import annotations

import random
import time
from datetime import datetime, timedelta, timezone

import config
from collectors.http import Blocked, client
from pipeline.filters import match_roles
from pipeline.model import Job, html_to_text

API = "https://jobs.workable.com/api/v1/jobs"
PAUSE = (1.5, 3.0)
MAX_PAGES = 2
sleep = time.sleep


def to_job(it: dict) -> Job:
    loc = it.get("location") or {}
    place = ", ".join(p for p in (loc.get("city"), loc.get("subregion")) if p and p != "Philippines")
    remote = (it.get("workplace") or "") == "remote"
    desc = "\n".join(html_to_text(it.get(k) or "") for k in ("description", "requirementsSection", "benefitsSection"))
    return Job(
        platform="Workable", platform_id=str(it["id"]), title=(it.get("title") or "").strip(),
        company=((it.get("company") or {}).get("title") or "").strip(),
        url=it.get("url") or "",
        location=place or ("Remote, Philippines" if remote else "Philippines"),
        posted_at=it.get("created") or "", posted_precision="exact",
        work_type=", ".join(p for p in (it.get("employmentType"), "Remote" if remote else "") if p),
        description=desc.strip(),
        company_url=(it.get("company") or {}).get("website") or "",
    )


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    c = client(Accept="application/json")
    cutoff = datetime.now(timezone.utc) - timedelta(days=config.DAYS_BACK)
    found: dict[str, Job] = {}
    tried = failed = 0
    for kw in config.SEARCH_KEYWORDS_LIGHT:
        token = None
        for _ in range(MAX_PAGES):
            if tried:
                sleep(random.uniform(*PAUSE))
            tried += 1
            params = {"query": kw, "location": "Philippines"}
            if token:
                params["pageToken"] = token
            try:
                r = c.get(API, params=params)
                data = r.json() if r.status_code == 200 else None
            except Exception:
                data = None
            if not isinstance(data, dict) or "jobs" not in data:
                failed += 1
                break
            for it in data["jobs"]:
                if it.get("state", "published") == "published" and it.get("id"):
                    found.setdefault(str(it["id"]), to_job(it))
            token = data.get("nextPageToken")
            if not token:
                break
    if tried and failed == tried:
        raise Blocked(f"Workable: no JSON from any of {tried} requests")

    def fresh(j: Job) -> bool:
        try:
            return datetime.fromisoformat(j.posted_at.replace("Z", "+00:00")) >= cutoff
        except ValueError:
            return False

    jobs = [j for j in found.values() if j.title and match_roles(j.title) and fresh(j)]
    log(f"  Workable: {len(found)} postings, {len(jobs)} recent and match her roles")
    return jobs
