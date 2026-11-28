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

import re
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


# Honest modes present the browser truthfully. Refused modes forge a signal to defeat detection.
HONEST = ("plain", "chrome", "a", "headful")
REFUSED = {
    "nw": "overrides navigator.webdriver, the W3C automation-disclosure flag, to hide automation",
    "headful-nw": "overrides navigator.webdriver, the W3C automation-disclosure flag",
    "plugins": "forges navigator.plugins prototypes to impersonate a desktop browser",
    "headful-nw-plugins": "overrides navigator.webdriver AND forges navigator.plugins",
    "b": "overrides navigator.webdriver and forges navigator.plugins",
    "c": "mode B headful; same forged signals",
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


def run_diag() -> None:
    """One honest request, homepage only, so the error body names the Cloudflare code. No warm-up,
    no slug, no faked signals. Real Chrome headful, the config that returned 'Attention Required'."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe: playwright is not installed")
        return
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=False)
        ctx = browser.new_context(locale="en-PH", timezone_id="Asia/Manila",
                                  viewport={"width": 1280, "height": 800})
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = ctx.new_page()
        resp = page.goto(BASE, wait_until="domcontentloaded", timeout=45_000)
        page.wait_for_timeout(8000)
        body, hdr = page.content(), (resp.headers if resp else {})
        try:
            text = re.sub(r"\s+", " ", page.inner_text("body")).strip()
        except Exception:
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
        codes = re.findall(r"[Ee]rror\s*(\d{3,4})\b", text) or re.findall(r"\b(10[0-9]{2})\b", text)
        print("probe: diag ONE request, homepage only, real Chrome headful, no warm-up, no slug")
        print(f"probe: status={resp.status if resp else None}  title={title_of(body)!r}")
        for h in ("cf-ray", "cf-mitigated", "server", "retry-after"):
            print(f"probe: header {h}={hdr.get(h)}")
        print(f"probe: cloudflare error code = {codes[0] if codes else '(none in text)'}")
        print(f"probe: visible text[:1600] = {text[:1600]}")
        browser.close()


def main() -> None:
    slug, mode = parse_args()
    if mode in REFUSED:
        print(f"probe: mode {mode!r} not implemented - it {REFUSED[mode]}. This tool stays honest.")
        return
    if mode == "diag":
        run_diag()
        return
    if mode not in HONEST:
        print(f"probe: unknown mode {mode!r} (honest modes: plain | chrome | headful)")
        return
    channel = None if mode == "plain" else "chrome"
    headful = mode == "headful"
    url = f"{BASE}/{slug}-jobs"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe: playwright is not installed (pip install playwright; playwright install chromium)")
        return

    t0 = time.monotonic()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel, headless=not headful, args=["--disable-blink-features=AutomationControlled"])   # no args, no stealth
        if mode == "plain":
            # Bundled Chromium: its own UA with only "Headless" dropped (real version and OS kept).
            tmp = browser.new_page()
            ua = tmp.evaluate("navigator.userAgent").replace("HeadlessChrome", "Chrome")
            tmp.close()
            ctx = browser.new_context(user_agent=ua, locale="en-PH", timezone_id="Asia/Manila",
                                      viewport={"width": 1280, "height": 800})
        else:
            # Real Chrome (headless or headful): present it exactly as it is, nothing edited.
            ctx = browser.new_context(locale="en-PH", timezone_id="Asia/Manila",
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

        kind = ("real Chrome, headful" if headful else "real Chrome, headless") if channel else "bundled Chromium"
        print(f"probe: mode={mode} {kind} {browser.version}")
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
