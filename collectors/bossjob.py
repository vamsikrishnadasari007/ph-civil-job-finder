"""Bossjob PH: /jobs?keywords={role}, read from the JSON the page embeds (Next.js data or
schema.org JobPosting), never from the HTML cards.

robots.txt disallows ?page=, so we read page 1 for each keyword only. 3–5 s between requests,
5 min wall clock, every 3 hours. Bossjob gives an explicit experience level; it is written into
the description as one plain sentence so the shared experience parser (and reclassify) reads it.
"""
from __future__ import annotations

import random
import re
import time
from urllib.parse import quote

import config
from collectors.http import Blocked, client
from collectors.islands import BROWSER_HEADERS, json_ld, next_data, walk
from pipeline.filters import match_roles, prefilter_reason
from pipeline.model import Job, html_to_text

BASE = "https://bossjob.ph"
SEARCH = BASE + "/jobs?keywords={kw}"
WALL_S = 5 * 60
PAUSE = (3.0, 5.0)
MAX_DETAILS = 15
SHORT_DESC = 200

sleep = time.sleep
monotonic = time.monotonic

# Bossjob experience level → (label it must end up as, sentence the shared parser understands).
_EXP_RULES = [
    (re.compile(r"no\s*exp", re.I), "Fresh graduates OK", "No experience required."),
    (re.compile(r"fresh\s*grad|student", re.I), "Fresh graduates OK", "Fresh graduates welcome."),
    (re.compile(r"<\s*1|less\s*than\s*1|under\s*1", re.I), "Less than 1 year", "Experience: 6 months."),
    (re.compile(r"(\d+)\s*(?:-|–|to)\s*\d+\s*yr", re.I), None, None),
    (re.compile(r"(\d+)\s*\+?\s*yr", re.I), None, None),
]


def experience(level: str) -> tuple[str, str]:
    """Bossjob's level ("No Exp Required", "<1 Yr Exp", "1 - 3 Yrs Exp"...) → (label, sentence)."""
    level = (level or "").strip()
    for rx, label, sentence in _EXP_RULES:
        m = rx.search(level)
        if not m:
            continue
        if label:
            return label, f"Bossjob experience level: {level}. {sentence}"
        n = int(m.group(1))
        if n < 1:
            return "Less than 1 year", f"Bossjob experience level: {level}. Experience: 6 months."
        return f"Needs {n}+ years", f"Bossjob experience level: {level}. Minimum {n} years experience."
    return "", ""


def _s(v) -> str:
    if isinstance(v, dict):
        v = v.get("value") or v.get("name") or v.get("label") or ""
    if isinstance(v, list):
        return ", ".join(_s(x) for x in v if _s(x))
    return str(v).strip() if v is not None else ""


def _url(d: dict) -> str:
    u = _s(d.get("job_url") or d.get("url") or d.get("jobUrl") or "")
    if u.startswith("/"):
        u = BASE + u
    return u if u.startswith("http") else ""


def _from_next(d: dict):
    title = _s(d.get("job_title") or d.get("jobTitle"))
    jid = _s(d.get("id") or d.get("job_id") or d.get("jobId"))
    url = _url(d)
    if not (title and jid and url):
        return None
    company = d.get("company") if isinstance(d.get("company"), dict) else {}
    level = _s(d.get("xp_lvl") or d.get("job_experience") or d.get("experience") or d.get("xpLvl"))
    desc = html_to_text(_s(d.get("job_description") or d.get("description") or d.get("job_description_html")))
    return Job(
        platform="Bossjob", platform_id=jid, title=title,
        company=_s(d.get("company_name") or company.get("name") or d.get("companyName")),
        url=url,
        location=_s(d.get("job_location") or d.get("location") or d.get("full_address") or d.get("job_region")),
        salary=_s(d.get("salary_range_value") or d.get("salary_range") or d.get("salary")),
        work_type=_s(d.get("job_type") or d.get("job_type_value")),
        posted_at=_s(d.get("refreshed_at") or d.get("published_at") or d.get("created_at")),
        posted_precision="exact", description=desc, address=_s(d.get("full_address")),
    ), level


def _from_ld(d: dict):
    if d.get("@type") != "JobPosting":
        return None
    url = _s(d.get("url"))
    ident = d.get("identifier")
    jid = _s(ident.get("value") if isinstance(ident, dict) else ident) or url.rstrip("/").rsplit("-", 1)[-1]
    title = _s(d.get("title"))
    if not (title and url and jid):
        return None
    loc = d.get("jobLocation") or {}
    loc = loc[0] if isinstance(loc, list) and loc else loc
    addr = (loc.get("address") if isinstance(loc, dict) else {}) or {}
    place = ", ".join(_s(addr.get(k)) for k in ("addressLocality", "addressRegion") if _s(addr.get(k)))
    sal = d.get("baseSalary") or {}
    sv = sal.get("value") if isinstance(sal, dict) else {}
    salary = (f"{sal.get('currency', '')} {sv.get('minValue', '')}-{sv.get('maxValue', '')}".strip()
              if isinstance(sv, dict) and sv.get("minValue") else "")
    exp = d.get("experienceRequirements")
    level = _s(exp.get("monthsOfExperience") if isinstance(exp, dict) else exp)
    if level.isdigit():
        level = "<1 Yr Exp" if int(level) < 12 else f"{int(level) // 12} Yrs Exp"
    return Job(
        platform="Bossjob", platform_id=jid, title=title,
        company=_s((d.get("hiringOrganization") or {}).get("name") if isinstance(d.get("hiringOrganization"), dict) else ""),
        url=url, location=place, address=_s(addr.get("streetAddress")), salary=salary,
        work_type=_s(d.get("employmentType")), posted_at=_s(d.get("datePosted")),
        posted_precision="date", description=html_to_text(_s(d.get("description"))),
    ), level


def parse_list(html: str) -> list[tuple[Job, str]]:
    """(job, experience level) for every job the page embeds. Empty = blocked / nothing."""
    found: dict[str, tuple[Job, str]] = {}
    for root in next_data(html):
        for d in walk(root):
            r = _from_next(d)
            if r and r[0].platform_id not in found:
                found[r[0].platform_id] = r
    for d in json_ld(html):
        r = _from_ld(d)
        if r and r[0].platform_id not in found:
            found[r[0].platform_id] = r
    return list(found.values())


def apply_experience(j: Job, level: str) -> Job:
    _, sentence = experience(level)
    if sentence and sentence not in j.description:
        j.description = f"{sentence}\n{j.description}".strip()
    return j


def fetch(c, url: str) -> str:
    try:
        return c.get(url).text
    except Exception:
        return ""


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    known = known or {}
    c = client(**BROWSER_HEADERS)
    t0 = monotonic()
    left = lambda: WALL_S - (monotonic() - t0)  # noqa: E731
    found: dict[str, tuple[Job, str]] = {}
    tried = empty = 0
    for i, kw in enumerate(config.BOSSJOB_KEYWORDS):
        pause = 0 if i == 0 else random.uniform(*PAUSE)
        if left() < pause + 5:
            break
        sleep(pause)
        tried += 1
        rows = parse_list(fetch(c, SEARCH.format(kw=quote(kw))))
        if not rows:
            empty += 1
            log(f"  Bossjob: BLOCKED or empty for '{kw}'")
        for j, level in rows:
            found.setdefault(j.platform_id, (j, level))
    if tried and empty == tried:
        raise Blocked(f"Bossjob: no job data on any of {tried} search pages")

    jobs = [apply_experience(j, lv) for j, lv in found.values() if match_roles(j.title)]
    need = [j for j in jobs
            if j.platform_id not in known and not prefilter_reason(j) and len(j.description) < SHORT_DESC]
    log(f"  Bossjob: {len(found)} postings, {len(jobs)} match her roles; {len(need)} new need a description")
    for j in need[:MAX_DETAILS]:
        pause = random.uniform(*PAUSE)
        if left() < pause + 5:
            break
        sleep(pause)
        detail = parse_list(fetch(c, j.url))
        match = next((r for r in detail if r[0].platform_id == j.platform_id),
                     detail[0] if len(detail) == 1 else None)
        if match and len(match[0].description) > len(j.description):
            level = found[j.platform_id][1] or match[1]
            j.description = match[0].description
            apply_experience(j, level)
    return jobs
