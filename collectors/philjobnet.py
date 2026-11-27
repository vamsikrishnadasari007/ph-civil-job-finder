"""PhilJobNet (DOLE): keyword search, one page per keyword, once a day.

The site sits behind an Azure App Service IP restriction ("Ip Forbidden"), which answers 403 to
most non-PH addresses, GitHub's runners included. A 403 is logged as blocked and never retried
or worked around. Jobs are read from schema.org JobPosting data when the page has it, otherwise
from links to vacancy pages (the id comes from the URL).
"""
from __future__ import annotations

import random
import re
import time
from urllib.parse import quote, urljoin

import config
from collectors.http import Blocked, client
from collectors.islands import BROWSER_HEADERS, json_ld
from pipeline.filters import match_roles
from pipeline.model import Job, html_to_text

BASE = "https://philjobnet.gov.ph"
PAUSE = (3.0, 5.0)
sleep = time.sleep

_LINK = re.compile(r'<a[^>]+href="([^"]*(?:job|vacanc)[^"]*?(\d{3,})[^"]*)"[^>]*>(.*?)</a>', re.I | re.S)


def parse(html: str) -> list[Job]:
    out: dict[str, Job] = {}
    for d in json_ld(html):
        if d.get("@type") != "JobPosting" or not d.get("title") or not d.get("url"):
            continue
        m = re.search(r"(\d{3,})", str(d["url"]))
        if not m:
            continue
        org = d.get("hiringOrganization") if isinstance(d.get("hiringOrganization"), dict) else {}
        loc = d.get("jobLocation") or {}
        loc = loc[0] if isinstance(loc, list) and loc else loc
        addr = (loc.get("address") if isinstance(loc, dict) else {}) or {}
        out.setdefault(m.group(1), Job(
            platform="PhilJobNet", platform_id=m.group(1), title=str(d["title"]).strip(),
            company=str(org.get("name", "")).strip(), url=urljoin(BASE, str(d["url"])),
            location=", ".join(str(addr.get(k)) for k in ("addressLocality", "addressRegion") if addr.get(k)),
            posted_at=str(d.get("datePosted", "")), posted_precision="date",
            description=html_to_text(str(d.get("description", ""))),
        ))
    for href, jid, text in _LINK.findall(html or ""):
        title = html_to_text(text).strip()
        if jid in out or not title or len(title) > 150:
            continue
        out[jid] = Job(platform="PhilJobNet", platform_id=jid, title=title, company="",
                       url=urljoin(BASE, href), posted_precision="date")
    return list(out.values())


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    c = client(**BROWSER_HEADERS)
    jobs: dict[str, Job] = {}
    for i, kw in enumerate(config.PHILJOBNET_KEYWORDS):
        if i:
            sleep(random.uniform(*PAUSE))
        try:
            r = c.get(config.PHILJOBNET_SEARCH.format(kw=quote(kw)))
        except Exception as e:
            raise Blocked(f"PhilJobNet unreachable: {type(e).__name__}") from e
        if r.status_code == 403:
            raise Blocked("PhilJobNet 403 (IP restriction)")
        if r.status_code >= 400:
            raise Blocked(f"PhilJobNet {r.status_code}")
        for j in parse(r.text):
            jobs.setdefault(j.platform_id, j)
    out = [j for j in jobs.values() if match_roles(j.title)]
    log(f"  PhilJobNet: {len(jobs)} vacancies, {len(out)} match her roles")
    return out
