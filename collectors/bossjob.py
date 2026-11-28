"""Bossjob PH: /jobs?keywords={role}, read from the Next.js flight payload the page embeds
(`self.__next_f`), never the DOM cards and never an internal API.

robots.txt disallows ?page=, ?sort=, ?filter= and friends, so one page per keyword (the
`?keywords=` search itself is allowed). Each list record carries job_id, job_url, title, company,
salary, location and an experience tag. The full description lives only on the /job/{id} detail
page, which Cloudflare challenge-protects ("Just a moment", unsolvable server-side), so we do NOT
fetch it — a thin listing beats a blocked run. Bossjob gives an explicit experience level; it is
written into the description as one plain sentence so the shared experience parser (and reclassify)
reads it.

Cadence 3 hours. A block (no flight records on any keyword) is a normal outcome: exit 0.
"""
from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

import config
from collectors.http import Blocked, browser_client as client
from collectors.islands import BROWSER_HEADERS
from pipeline.filters import match_roles
from pipeline.model import Job, html_to_text

BASE = "https://bossjob.ph"
SEARCH = BASE + "/jobs?keywords={kw}"
WALL_S = 5 * 60
PAUSE = (3.0, 5.0)

sleep = time.sleep
monotonic = time.monotonic

_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', re.S)
_ARRANGEMENT = re.compile(r"^\s*(On-?site|Remote|Hybrid)\s*-\s*", re.I)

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


def _flight(html: str) -> str:
    out = []
    for c in _PUSH.findall(html or ""):
        try:
            out.append(json.loads(f'"{c}"'))
        except ValueError:
            continue
    return "".join(out)


def _tag_experience(tags: list) -> str:
    """The job_tags entry that reads as an experience level ('<1 Yr Exp', '1-3 Yrs Exp', ...)."""
    for t in tags or []:
        if isinstance(t, str) and re.search(r"exp|yr|fresh|grad|student", t, re.I):
            return t
    return ""


def records(html: str) -> list[dict]:
    """Every list record the page embeds (an object carrying job_id and job_url), from the flight."""
    s = _flight(html)
    dec = json.JSONDecoder()
    out: dict[str, dict] = {}
    for m in re.finditer(r'"job_id"\s*:', s):
        for start in range(m.start(), max(0, m.start() - 6000), -1):
            if s[start] != "{":
                continue
            try:
                o, _ = dec.raw_decode(s, start)
            except ValueError:
                continue
            if isinstance(o, dict) and o.get("job_id") and o.get("job_url"):
                out.setdefault(str(o["job_id"]), o)
                break
    return list(out.values())


def to_job(d: dict) -> tuple[Job, str]:
    """(job, experience level) for one flight record."""
    jid = str(d["job_id"])
    loc = str(d.get("location") or "")
    arrangement = ""
    m = _ARRANGEMENT.match(loc)
    if m:
        arrangement = re.sub(r"onsite", "On-site", m.group(1), flags=re.I)
        loc = loc[m.end():]
    tags = d.get("job_tags") or []
    level = _tag_experience(tags)
    work = next((t for t in tags if isinstance(t, str)
                 and re.search(r"full|part|contract|intern|temp", t, re.I)), "")
    sal = str((d.get("salary_info") or {}).get("text") or "")
    if sal.strip().lower() in ("negotiable", ""):
        sal = ""
    url = str(d.get("job_url") or "")
    job = Job(
        platform="Bossjob", platform_id=jid, title=str(d.get("job_title") or "").strip(),
        company=str((d.get("company") or {}).get("company_name") or "").strip(),
        url=(BASE + url) if url.startswith("/") else url,
        location=loc.strip().title(), posted_precision="date", salary=sal,
        work_type=", ".join(p for p in (work, arrangement) if p),
        description=html_to_text(str(d.get("description_html") or "")),
    )
    return job, level


def apply_experience(j: Job, level: str) -> Job:
    _, sentence = experience(level)
    if sentence and sentence not in j.description:
        j.description = f"{sentence}\n{j.description}".strip()
    return j


def fetch(c, url: str) -> str:
    try:
        r = c.get(url)
        return r.text if r.status_code == 200 else ""
    except Exception:
        return ""


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    c = client(**BROWSER_HEADERS)
    t0 = monotonic()
    found: dict[str, tuple[Job, str]] = {}
    tried = empty = 0
    for i, kw in enumerate(config.BOSSJOB_KEYWORDS):
        pause = 0 if i == 0 else random.uniform(*PAUSE)
        if WALL_S - (monotonic() - t0) < pause + 5:
            break
        sleep(pause)
        tried += 1
        recs = records(fetch(c, SEARCH.format(kw=quote(kw))))
        if not recs:
            empty += 1
        for d in recs:
            found.setdefault(str(d["job_id"]), to_job(d))
    if tried and empty == tried:
        raise Blocked(f"Bossjob: no flight records on any of {tried} search pages")
    jobs = [apply_experience(j, lv) for j, lv in found.values() if match_roles(j.title)]
    # The list page carries no posting date, and the site only shows the last 15 days, so an
    # undated job never appears. Use the day we first saw it (kept stable across runs).
    now = datetime.now(timezone.utc).isoformat()
    for j in jobs:
        if not j.posted_at:
            j.posted_at = (known or {}).get(j.platform_id, {}).get("first_seen") or now
    log(f"  Bossjob: {len(found)} postings on {tried - empty}/{tried} pages, {len(jobs)} match her roles")
    return jobs
