import subprocess, time, urllib.request
from playwright.sync_api import sync_playwright

URL = "https://ph.jobstreet.com/civil-engineer-jobs/in-Cavite"
ATTEMPTS, SETTLE = 4, 120

def warp_reset() -> str:
    subprocess.run(["sudo", "sysctl", "-w", "net.ipv6.conf.all.disable_ipv6=1"], capture_output=True)
    subprocess.run(["sudo", "sysctl", "-w", "net.ipv6.conf.default.disable_ipv6=1"], capture_output=True)
    for cmd in (["disconnect"], ["registration", "delete"]):
        subprocess.run(["warp-cli", "--accept-tos", *cmd], capture_output=True)
    subprocess.run(["warp-cli", "--accept-tos", "registration", "new"], capture_output=True)
    subprocess.run(["warp-cli", "--accept-tos", "connect"], capture_output=True)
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

def attempt(n: int) -> str:
    addr = warp_reset()
    print(f"--- attempt {n}: egress {addr}", flush=True)
    if "warp=off" in addr:
        return "no-warp"
    if "(v6)" in addr:
        print("still IPv6 - sysctl did not take", flush=True)
    proc = subprocess.Popen([
        "/usr/bin/google-chrome", "--remote-debugging-port=9333",
        "--user-data-dir=/tmp/jscdp", "--no-first-run", "--no-default-browser-check",
        "--window-size=1366,900", "--enable-unsafe-swiftshader", "about:blank",
    ])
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
            b.close(); pw.stop()
        except Exception:
            pass
        proc.terminate()
        time.sleep(3)

for n in range(1, ATTEMPTS + 1):
    v = attempt(n)
    if v in ("cleared", "stalled"):
        print(f"FINAL: {v} on attempt {n}", flush=True)
        break
    if n < ATTEMPTS:
        print("rotating address", flush=True)
else:
    print("FINAL: all attempts 1020", flush=True)
