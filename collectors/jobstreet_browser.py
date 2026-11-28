"""JobStreet PH through a stock Chrome attached over CDP.

The slug pages (/{role}-jobs) are robots-allowed and server-rendered, but Cloudflare
challenges any client it can fingerprint as automated. Playwright's own launch leaks
--enable-automation and its CDP pipe, so instead we start a normal Chrome from the shell and
attach Playwright to it. Reads the window.SEEK_REDUX_DATA island, never the DOM cards, never
/api/jobsearch/, never /graphql.
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import time
import urllib.request

import config
from collectors.http import Blocked
from pipeline.filters import match_roles, prefilter_reason
from pipeline.model import Job, html_to_text

BASE = "https://ph.jobstreet.com"
PROFILE = os.path.abspath(".cache/jobstreet-cdp")
CDP_PORT = 9333

SLUGS = getattr(config, "JOBSTREET_SLUGS", [
    "site-engineer", "quantity-surveyor", "cost-estimator",
    "office-engineer", "project-engineer", "civil-engineer",
])

MAX_SLUGS = 6
MAX_DETAILS = 10
WALL_S = 10 * 60
PAUSE = (4.0, 8.0)
SETTLE_S = 45
SHORT_DESC = 200

sleep = time.sleep
monotonic = time.monotonic

fetch = None   # tests replace this with url -> html; set = skip the browser

_MARK = re.compile(r"window\.SEEK_REDUX_DATA\s*=")


def _s(v) -> str:
    if isinstance(v, dict):
        return str(v.get("label") or v.get("name") or v.get("description") or "").strip()
    return str(v).strip() if v is not None else ""


def island(html: str) -> dict:
    m = _MARK.search(html or "")
    if not m:
        return {}
    start = html.find("{", m.end())
    if start < 0:
        return {}
    try:
        obj, _ = json.JSONDecoder().raw_decode(html, start)
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _jobs(data: dict) -> list[dict]:
    res = data.get("results") or {}
    if isinstance(res, dict) and isinstance(res.get("results"), dict):
        res = res["results"]
    js = (res.get("jobs") if isinstance(res, dict) else None) or []
    return [j for j in js if isinstance(j, dict)]


def to_job(d: dict) -> Job | None:
    jid = _s(d.get("id") or d.get("jobId"))
    title = _s(d.get("title") or d.get("jobTitle"))
    if not (jid and title):
        return None
    company = d.get("companyName") or d.get("advertiser") or d.get("company")
    if isinstance(company, dict):
        company = company.get("description") or company.get("name") or ""
    url = _s(d.get("jobUrl") or d.get("url"))
    if url.startswith("/"):
        url = BASE + url
    return Job(
        platform="JobStreet", platform_id=jid, title=title,
        company=_s(company), url=url,
        location=_s(d.get("location") or d.get("jobLocation")),
        salary=_s(d.get("salary")), posted_at=_s(d.get("listingDate")),
        posted_precision="date",
        description=html_to_text(_s(d.get("teaser") or d.get("description"))),
    )


def parse_page(html: str) -> list[Job]:
    out: dict[str, Job] = {}
    for d in _jobs(island(html)):
        j = to_job(d)
        if j and j.platform_id not in out:
            out[j.platform_id] = j
    return list(out.values())


def detail_description(html: str, jid: str) -> str:
    for d in _jobs(island(html)):
        if _s(d.get("id") or d.get("jobId")) == jid:
            return html_to_text(_s(d.get("description") or d.get("teaser")))
    return ""


AREAS = ["Metro Manila", "Cavite", "Laguna", "Rizal", "Bulacan", "Pampanga", "Batangas"]


def areas() -> list[str]:
    """Two areas per run, advancing each hour, so all seven are covered in four runs."""
    i = int(time.time() // 3600) % len(AREAS)
    return [AREAS[i], AREAS[(i + 3) % len(AREAS)]]


def list_urls() -> list[str]:
    out = []
    for a in areas():
        slug = a.replace(" ", "-")
        out += [f"{BASE}/{s}-jobs/in-{slug}" for s in SLUGS[:MAX_SLUGS]]
    return out


def national_urls() -> list[str]:
    return [f"{BASE}/{s}-jobs" for s in SLUGS[:MAX_SLUGS]]


def _sweep(visit, urls, t0, log) -> tuple[dict[str, Job], int, int]:
    found: dict[str, Job] = {}
    tried = blocked = 0
    for i, url in enumerate(urls):
        if i:
            pause = random.uniform(*PAUSE)
            if WALL_S - (monotonic() - t0) < pause + 10:
                break
            sleep(pause)
        tried += 1
        try:
            rows = parse_page(visit(url))
        except Exception as e:
            blocked += 1
            log(f"  JobStreet: {type(e).__name__}: {e}")
            continue
        if not rows:
            blocked += 1
            log(f"  JobStreet: BLOCKED {url}")
            continue
        for j in rows:
            found.setdefault(j.platform_id, j)
        log(f"  JobStreet: {len(rows)} postings from {url}")
    return found, tried, blocked


AREAS = ["Metro Manila", "Cavite", "Laguna", "Rizal", "Bulacan", "Pampanga", "Batangas"]


def area() -> str:
    """One target area per run, rotated hourly, so a sweep stays in-area without extra requests."""
    return AREAS[int(time.time() // 3600) % len(AREAS)]


def list_urls() -> list[str]:
    a = area().replace(" ", "-")
    return [f"{BASE}/{s}-jobs/in-{a}" for s in SLUGS[:MAX_SLUGS]]


def national_urls() -> list[str]:
    return [f"{BASE}/{s}-jobs" for s in SLUGS[:MAX_SLUGS]]


def _sweep(visit, urls, t0, log) -> tuple[dict[str, Job], int, int]:
    found: dict[str, Job] = {}
    tried = blocked = 0
    for i, url in enumerate(urls):
        if i:
            pause = random.uniform(*PAUSE)
            if WALL_S - (monotonic() - t0) < pause + 10:
                break
            sleep(pause)
        tried += 1
        try:
            rows = parse_page(visit(url))
        except Exception as e:
            blocked += 1
            log(f"  JobStreet: {type(e).__name__}: {e}")
            continue
        if not rows:
            blocked += 1
            log(f"  JobStreet: BLOCKED {url}")
            continue
        for j in rows:
            found.setdefault(j.platform_id, j)
        log(f"  JobStreet: {len(rows)} postings from {url}")
    return found, tried, blocked


AREAS = ["Metro Manila", "Cavite", "Laguna", "Rizal", "Bulacan", "Pampanga", "Batangas"]


def area() -> str:
    """One target area per run, rotated hourly, so a sweep stays in-area without extra requests."""
    return AREAS[int(time.time() // 3600) % len(AREAS)]


def list_urls() -> list[str]:
    a = area().replace(" ", "-")
    return [f"{BASE}/{s}-jobs/in-{a}" for s in SLUGS[:MAX_SLUGS]]


def national_urls() -> list[str]:
    return [f"{BASE}/{s}-jobs" for s in SLUGS[:MAX_SLUGS]]


def _sweep(visit, urls, t0, log) -> tuple[dict[str, Job], int, int]:
    found: dict[str, Job] = {}
    tried = blocked = 0
    for i, url in enumerate(urls):
        if i:
            pause = random.uniform(*PAUSE)
            if WALL_S - (monotonic() - t0) < pause + 10:
                break
            sleep(pause)
        tried += 1
        try:
            rows = parse_page(visit(url))
        except Exception as e:
            blocked += 1
            log(f"  JobStreet: {type(e).__name__}: {e}")
            continue
        if not rows:
            blocked += 1
            log(f"  JobStreet: BLOCKED {url}")
            continue
        for j in rows:
            found.setdefault(j.platform_id, j)
        log(f"  JobStreet: {len(rows)} postings from {url}")
    return found, tried, blocked


def run(visit, known=None, log=print) -> list[Job]:
    known = known or {}
    t0 = monotonic()

    found, tried, blocked = _sweep(visit, list_urls(), t0, log)
    if tried and blocked == tried:
        log(f"  JobStreet: area path '{area()}' gave nothing; retrying national")
        found, tried, blocked = _sweep(visit, national_urls(), t0, log)
    if tried and blocked == tried:
        raise Blocked(f"JobStreet: no island on any of {tried} pages")

    jobs = [j for j in found.values() if match_roles(j.title)]
    need = [j for j in jobs if not prefilter_reason(j) and len(j.description) < SHORT_DESC
            and (j.platform_id not in known
                 or known[j.platform_id].get("has_description") is False)]
    log(f"  JobStreet: {len(found)} postings, {len(jobs)} match her roles, {len(need)} need a description")

    for j in need[:MAX_DETAILS]:
        pause = random.uniform(*PAUSE)
        if WALL_S - (monotonic() - t0) < pause + 10:
            break
        sleep(pause)
        try:
            text = detail_description(visit(j.url), j.platform_id)
        except Exception:
            continue
        if len(text) > len(j.description):
            j.description = text
    return jobs


def _settle(page) -> None:
    t0 = monotonic()
    while monotonic() - t0 < SETTLE_S:
        try:
            if "Just a moment" not in page.title():
                return
        except Exception:
            pass
        page.wait_for_timeout(2000)


def _chrome() -> str:
    for c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")):
        if os.path.exists(c):
            return c
    raise Blocked("chrome.exe not found")


def _open():
    from playwright.sync_api import sync_playwright

    proc = subprocess.Popen([
        _chrome(), f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={PROFILE}",
        "--no-first-run", "--no-default-browser-check", "--window-size=1366,900", "about:blank",
    ])
    probe = f"http://127.0.0.1:{CDP_PORT}/json/version"
    for _ in range(30):
        try:
            urllib.request.urlopen(probe, timeout=1)
            break
        except Exception:
            sleep(1)
    else:
        proc.terminate()
        raise Blocked("devtools port never opened")
    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
    ctx = browser.contexts[0]
    return proc, pw, browser, (ctx.pages[0] if ctx.pages else ctx.new_page())


def collect(mode: str = "quick", known: dict | None = None, log=print) -> list[Job]:
    if fetch is not None:
        return run(fetch, known, log)

    def visit(page, url: str) -> str:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        _settle(page)
        return page.content()

    proc, pw, browser, page = _open()
    try:
        visit(page, BASE)          # warm up, never start cold on a slug
        return run(lambda u: visit(page, u), known, log)
    finally:
        try:
            browser.close()
        finally:
            pw.stop()
            proc.terminate()


if __name__ == "__main__":
    for job in collect():
        print(job.title, "|", job.company, "|", job.location)
