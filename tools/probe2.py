import sys, time
from playwright.sync_api import sync_playwright

BASE = "https://ph.jobstreet.com"
SLUG = sys.argv[1] if len(sys.argv) > 1 else "site-engineer"
PROFILE = ".cache/jobstreet-profile"

def title(p):
    try:
        return p.title()
    except Exception:
        return ""

def settle(p, secs=60):
    t0 = time.time()
    while time.time() - t0 < secs:
        if "Just a moment" not in title(p):
            return time.time() - t0
        time.sleep(2)
    return time.time() - t0

with sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        PROFILE, channel="chrome", headless=False,
        args=["--disable-blink-features=AutomationControlled"],
        locale="en-PH", timezone_id="Asia/Manila",
        viewport={"width": 1366, "height": 850},
    )
    ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(BASE, wait_until="domcontentloaded", timeout=60000)
    print("home", round(settle(page)), "s title=", title(page)[:60])
    page.goto(BASE + "/" + SLUG + "-jobs", wait_until="domcontentloaded", timeout=60000)
    print("slug", round(settle(page)), "s title=", title(page)[:60])
    html = page.content()
    print("island=", "SEEK_REDUX_DATA" in html, "bytes=", len(html))
    ctx.close()
