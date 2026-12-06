import os, subprocess, time, urllib.request
from playwright.sync_api import sync_playwright

URL = os.environ.get("PROBE_URL", "https://ph.jobstreet.com/civil-engineer-jobs/in-Cavite")
ATTEMPTS, SETTLE = 1, 120

def set_family(fam: str) -> None:
    off = "1" if fam == "v4" else "0"
    for key in ("all", "default"):
        subprocess.run(["sudo", "sysctl", "-w", f"net.ipv6.conf.{key}.disable_ipv6={off}"],
                       capture_output=True)
    time.sleep(2)

def warp_reset() -> str:
    for cmd in (["disconnect"], ["registration", "delete"]):
        pass  # warp off for this probe
    pass  # warp off for this probe
    time.sleep(8)
    try:
        out = subprocess.run(["curl", "-s", "https://www.cloudflare.com/cdn-cgi/trace"],
                             capture_output=True, text=True, timeout=20).stdout
        ip = next((l.split("=", 1)[1] for l in out.splitlines() if l.startswith("ip=")), "?")
        on = any(l.strip() == "warp=on" for l in out.splitlines())
        fam = "v4" if "." in ip else "v6"
        return f"{ip} ({fam}) warp={'on' if on else 'off'}"
    except Exception:
        return "?"

def attempt(n: int, fam: str) -> str:
    set_family(fam)
    addr = warp_reset()
    print(f"--- attempt {n} [{fam}]: egress {addr}", flush=True)
    got = "v4" if "(v4)" in addr else "v6"
    if got != fam:
        print(f"family mismatch: asked {fam}, got {got}", flush=True)
    proc = subprocess.Popen([
        "/usr/bin/google-chrome", "--remote-debugging-port=9333",
        "--user-data-dir=/tmp/jscdp", "--no-first-run", "--no-default-browser-check",
        "--window-size=1366,900", "--enable-unsafe-swiftshader",
        "--disable-blink-features=AutomationControlled",
        "--disable-features=IsolateOrigins,site-per-process", "--lang=en-US", "about:blank",
    ])
    b = pw = None
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:9333/json/version", timeout=1)
                break
            except Exception:
                time.sleep(1)
        pw = sync_playwright().start()
        b = pw.chromium.connect_over_cdp("http://127.0.0.1:9333")
        c = b.contexts[0]
        pg = c.pages[0] if c.pages else c.new_page()
        print("webdriver:", pg.evaluate("navigator.webdriver"), flush=True)
        pg.goto(URL, wait_until="domcontentloaded", timeout=90000)
        if "Attention Required" in pg.title():
            print("verdict: 1020", flush=True)
            return "1020"
        try:
            pg.bring_to_front()
            pg.mouse.move(680, 450)
            pg.wait_for_timeout(4000)
            fr = pg.query_selector("iframe[src*='challenges.cloudflare.com']")
            if fr and fr.bounding_box():
                bb = fr.bounding_box()
                pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                pg.wait_for_timeout(300)
                pg.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                print("clicked turnstile box", flush=True)
            else:
                print("no turnstile iframe found", flush=True)
        except Exception as e:
            print("click failed:", e, flush=True)
        for s in range(0, SETTLE + 1, 10):
            h = pg.content()
            print(f"t+{s:03d}s title={pg.title()[:45]!r} island={'SEEK_REDUX_DATA' in h} bytes={len(h)}", flush=True)
            if "SEEK_REDUX_DATA" in h:
                print("verdict: CLEARED", flush=True)
                return "cleared"
            if s >= 20 and "Attention Required" in pg.title():
                print("verdict: 1020-late", flush=True)
                return "1020"
            time.sleep(10)
        print("verdict: STALLED", flush=True)
        return "stalled"
    finally:
        try:
            if b: b.close()
            if pw: pw.stop()
        except Exception:
            pass
        proc.terminate()
        time.sleep(3)

for n in range(1, ATTEMPTS + 1):
    fam = "v4" if n % 2 else "v6"
    v = attempt(n, fam)
    if v in ("cleared", "stalled"):
        print(f"FINAL: {v} on attempt {n} ({fam})", flush=True)
        break
    if n < ATTEMPTS:
        print("rotating", flush=True)
else:
    print("FINAL: all attempts 1020", flush=True)
