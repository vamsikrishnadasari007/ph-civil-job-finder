import os, subprocess, sys, time, urllib.request
from playwright.sync_api import sync_playwright

BASE = "https://ph.jobstreet.com"
SLUG = sys.argv[1] if len(sys.argv) > 1 else "site-engineer"
PROFILE = os.path.abspath(".cache/jobstreet-cdp")
PORT = 9333

CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]
chrome = next((p for p in CANDIDATES if os.path.exists(p)), None)
if not chrome:
    sys.exit("chrome.exe not found")

proc = subprocess.Popen([
    chrome, f"--remote-debugging-port={PORT}", f"--user-data-dir={PROFILE}",
    "--no-first-run", "--no-default-browser-check", "--window-size=1366,900", "about:blank",
])

url = f"http://127.0.0.1:{PORT}/json/version"
for _ in range(30):
    try:
        urllib.request.urlopen(url, timeout=1)
        break
    except Exception:
        time.sleep(1)
else:
    sys.exit("devtools port never opened")

def settle(p, secs=60):
    t0 = time.time()
    while time.time() - t0 < secs:
        if "Just a moment" not in p.title():
            return time.time() - t0
        time.sleep(2)
    return time.time() - t0

with sync_playwright() as pw:
    browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
    ctx = browser.contexts[0]
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(BASE, wait_until="domcontentloaded", timeout=60000)
    print("home", round(settle(page)), "s title=", page.title()[:60])
    print("webdriver=", page.evaluate("navigator.webdriver"))
    page.goto(BASE + "/" + SLUG + "-jobs", wait_until="domcontentloaded", timeout=60000)
    print("slug", round(settle(page)), "s title=", page.title()[:60])
    html = page.content()
    print("island=", "SEEK_REDUX_DATA" in html, "bytes=", len(html))
    browser.close()
proc.terminate()
