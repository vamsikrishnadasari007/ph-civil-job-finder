"""Probe: can an HONEST browser read one JobStreet role page? No signals are faked.

Two honest modes only:
  plain  - the bundled Playwright Chromium, no args/init scripts; its own UA with the word
           "Headless" removed, so the real version and OS stay.
  chrome - the actual Google Chrome binary (channel="chrome"), no args, no init scripts, nothing
           patched. It presents itself exactly as it is and solves the challenge on its own merits.

Neither mode overrides navigator.webdriver, forges navigator.plugins, or reuses a clearance
cookie: those exist only to defeat automation detection, so this tool does not implement them.
If an honest browser cannot clear the challenge, that is the finding.

It warms up on the homepage, opens one robots-allowed role page (/{slug}-jobs, no query string),
and reads window.SEEK_REDUX_DATA with the same parser the collector uses. It never reads the DOM
cards and never calls /api/jobsearch/ or /graphql. Two requests in total.

Run:  python tools/probe_jobstreet.py [slug] [--mode plain|chrome]   (defaults: site-engineer, plain)
Exit code is always 0: a block is a result, not a failure.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.islands import assigned_json  # noqa: E402

BASE = "https://ph.jobstreet.com"
ISLAND = "window.SEEK_REDUX_DATA"
WAIT_S = 20            # how long to let the page settle and the island appear


def jobs_in(html: str):
    data = assigned_json(html, ISLAND)
    if not isinstance(data, dict):
        return None
    return ((data.get("results") or {}).get("results") or {}).get("jobs") or []


def title_of(html: str) -> str:
    lo = html.lower()
    i, j = lo.find("<title>"), lo.find("</title>")
    return " ".join(html[i + 7:j].split())[:80] if 0 <= i < j else ""


REFUSED = {
    "b": "mode B fakes navigator.webdriver and navigator.plugins to defeat automation detection",
    "c": "mode C is B headful; same faked signals",
}


def parse_args() -> tuple[str, str]:
    args = sys.argv[1:]
    slug, mode = "site-engineer", "plain"
    i = 0
    while i < len(args):
        if args[i] == "--mode":
            mode = args[i + 1].lower() if i + 1 < len(args) else mode
            i += 2
        else:
            slug, i = args[i], i + 1
    return slug, mode


def main() -> None:
    slug, mode = parse_args()
    if mode in REFUSED:
        print(f"probe: {mode.upper()} not implemented - {REFUSED[mode]}. This tool stays honest.")
        return
    if mode not in ("plain", "chrome", "a"):
        print(f"probe: unknown mode {mode!r} (use: plain | chrome)")
        return
    channel = "chrome" if mode in ("chrome", "a") else None
    url = f"{BASE}/{slug}-jobs"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe: playwright is not installed (pip install playwright; playwright install chromium)")
        return

    t0 = time.monotonic()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)        # no args, no stealth
        if channel:
            # Real Chrome: present it exactly as it is, no UA edit.
            ctx = browser.new_context(locale="en-PH", timezone_id="Asia/Manila",
                                      viewport={"width": 1280, "height": 800})
        else:
            # Bundled Chromium: its own UA with only "Headless" dropped (real version and OS kept).
            tmp = browser.new_page()
            ua = tmp.evaluate("navigator.userAgent").replace("HeadlessChrome", "Chrome")
            tmp.close()
            ctx = browser.new_context(user_agent=ua, locale="en-PH", timezone_id="Asia/Manila",
                                      viewport={"width": 1280, "height": 800})
        page = ctx.new_page()

        def visit(target: str):
            t = time.monotonic()
            resp = page.goto(target, wait_until="domcontentloaded", timeout=45_000)
            status = resp.status if resp else None
            html = page.content()
            # A real browser may finish a page after load; give the island time to appear.
            deadline = time.monotonic() + WAIT_S
            while jobs_in(html) is None and time.monotonic() < deadline:
                page.wait_for_timeout(1000)
                html = page.content()
            return status, html, time.monotonic() - t

        print(f"probe: mode={mode} {'real Chrome' if channel else 'bundled Chromium'} {browser.version}")
        print(f"probe: user-agent {page.evaluate('navigator.userAgent')}")
        print(f"probe: navigator.webdriver={page.evaluate('navigator.webdriver')} (not overridden)")
        hs, hhtml, ht = visit(BASE)
        print(f"probe: homepage  status={hs}  title={title_of(hhtml)!r}  {ht:.1f}s")
        page.wait_for_timeout(5000)
        ss, shtml, st = visit(url)
        jobs = jobs_in(shtml)
        print(f"probe: {url.removeprefix(BASE)}  status={ss}  title={title_of(shtml)!r}  {st:.1f}s")
        print(f"probe: island present={jobs is not None}  jobs={len(jobs) if jobs else 0}")
        if jobs:
            for it in jobs[:3]:
                print(f"probe:   - {it.get('title', '')!s:.60}  | {(it.get('advertiser') or {}).get('description', '')!s:.30}")
        browser.close()

    verdict = "PASS: real jobs from the island" if jobs else "BLOCKED: no island / no jobs"
    print(f"probe: RESULT {verdict}  (total {time.monotonic() - t0:.1f}s, 2 requests)")


if __name__ == "__main__":
    main()
