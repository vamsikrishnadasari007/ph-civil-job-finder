"""Talent.com PH: an aggregator of company career sites and smaller boards (jobslin, Workable,
SmartRecruiters, Zoho, Oracle...), so it reaches postings the big boards don't carry.

We fetch /jobs?k={role}&l={area}&date=7 (robots.txt only disallows /search-jobs/*, /api/ and
/ajax/). The page is Next.js; every job is a JSON record in its `self.__next_f` payload, which we
read instead of the HTML cards. Long descriptions are stored once in that payload as a text row
("32:T<hexlen>,<html>") and referenced as "$32"; we resolve the reference, so no detail page is
ever opened. 20 jobs per page, page 1 only, 2–4 s between requests.
"""
from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import config
from collectors.http import Blocked, client
from collectors.islands import BROWSER_HEADERS
from pipeline.filters import match_roles
from pipeline.model import Job, html_to_text

BASE = "https://ph.talent.com"
SEARCH = BASE + "/jobs?k={kw}&l={loc}&date=7"
PAUSE = (2.0, 4.0)
WALL_S = 6 * 60
WORK_TYPES = {"FULL_TIME": "Full time", "PART_TIME": "Part time", "CONTRACTOR": "Contract",
              "TEMPORARY": "Temporary", "INTERN": "Internship"}

sleep = time.sleep
monotonic = time.monotonic

_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', re.S)
_RECORD = re.compile(r'\{"id":"\d+","source_title"')
_NO_DESC = re.compile(r"no description", re.I)


def payload(html: str) -> str:
    """The concatenated Next.js flight payload of a page ('' when absent)."""
    out = []
    for chunk in _PUSH.findall(html or ""):
        try:
            out.append(json.loads(f'"{chunk}"'))
        except ValueError:
            continue
    return "".join(out)


def _deref(s: str, v) -> str:
    """Resolve a flight reference like "$32" to its text row; plain strings pass through."""
    if not isinstance(v, str):
        return ""
    m = re.fullmatch(r"\$([0-9a-f]+)", v)
    if not m:
        return v
    row = re.search(rf"(?<![0-9a-f]){m.group(1)}:T([0-9a-f]+),", s)   # rows may follow without a newline
    if not row:
        return ""
    raw = s[row.end():].encode("utf-8")[: int(row.group(1), 16)]
    return raw.decode("utf-8", "ignore")


def records(html: str) -> list[dict]:
    s = payload(html)
    dec = json.JSONDecoder()
    out: dict[str, dict] = {}
    for m in _RECORD.finditer(s):
        try:
            o, _ = dec.raw_decode(s, m.start())
        except ValueError:
            continue
        o["_desc"] = _deref(s, o.get("enrich_jobdesc_html"))
        out.setdefault(str(o["id"]), o)
    return list(out.values())


def _salary(o: dict) -> str:
    lo, hi = o.get("enrich_salary_min") or 0, o.get("enrich_salary_max") or 0
    if not (o.get("show_salary_on_front") and lo):
        return ""
    cur = "₱" if (o.get("enrich_salary_currency") or "PHP") == "PHP" else f"{o['enrich_salary_currency']} "
    s = f"{cur}{int(lo):,}" + (f" – {cur}{int(hi):,}" if hi and hi != lo else "")
    return s + (f" per {str(o['enrich_salary_type']).lower()}" if o.get("enrich_salary_type") else "")


def to_job(o: dict) -> Job:
    jid = str(o["id"])
    full = html_to_text(o.get("_desc") or "")
    snippet = (o.get("source_jobdesc_text") or "").strip()
    desc = full if len(full) > len(snippet) and not _NO_DESC.search(full[:40]) else snippet
    posted = o.get("system_date_re_found") or o.get("system_date_found") or ""
    return Job(
        platform="Talent.com", platform_id=jid,
        title=re.sub(r"^[\s•·*-]+", "", o.get("source_title") or "").strip(),
        company=(o.get("enrich_company_name") or o.get("system_company_name") or "").strip(),
        url=f"{BASE}/view?id={jid}",
        location=", ".join(p for p in (o.get("enrich_geo_city"), o.get("enrich_geo_region1")) if p)
        or (o.get("source_location") or ""),
        posted_at=posted, posted_precision="date", salary=_salary(o),
        work_type=WORK_TYPES.get(o.get("display_employment_type") or "", ""),
        description=desc,
    )


def _fresh(j: Job, cutoff: datetime) -> bool:
    try:
        return datetime.fromisoformat(j.posted_at.replace("Z", "+00:00")) >= cutoff
    except ValueError:
        return False


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    c = client(**BROWSER_HEADERS)
    t0 = monotonic()
    cutoff = datetime.now(timezone.utc) - timedelta(days=config.DAYS_BACK)
    locations = config.SEARCH_LOCATIONS if mode == "full" else config.SEARCH_LOCATIONS[:1]
    found: dict[str, Job] = {}
    tried = empty = 0
    for loc in locations:
        for kw in config.SEARCH_KEYWORDS_LIGHT:
            pause = 0 if tried == 0 else random.uniform(*PAUSE)
            if WALL_S - (monotonic() - t0) < pause + 5:
                break
            sleep(pause)
            tried += 1
            try:
                html = c.get(SEARCH.format(kw=quote_plus(kw), loc=quote_plus(loc))).text
            except Exception:
                html = ""
            recs = records(html)
            if not recs:
                empty += 1
            for o in recs:
                found.setdefault(str(o["id"]), to_job(o))
    if tried and empty == tried:
        raise Blocked(f"Talent.com: no job data on any of {tried} search pages")
    jobs = [j for j in found.values() if j.title and match_roles(j.title) and _fresh(j, cutoff)]
    log(f"  Talent.com: {len(found)} postings on {tried - empty}/{tried} pages, {len(jobs)} match her roles")
    return jobs
