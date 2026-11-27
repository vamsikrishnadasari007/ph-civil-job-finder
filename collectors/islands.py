"""Read the JSON a server-rendered page embeds for itself (no DOM scraping, no browser).

- assigned_json(html, "window.SEEK_REDUX_DATA"): the object assigned to a JS variable.
- json_ld(html): every schema.org object in <script type="application/ld+json">.
- next_data(html): Next.js page data (__NEXT_DATA__ and app-router flight chunks).
- walk(obj): every dict nested anywhere inside parsed JSON.
"""
from __future__ import annotations

import json
import re

# Headers a normal browser sends for a top-level page load.
BROWSER_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-PH,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

_DECODER = json.JSONDecoder()
# serialize-javascript can emit bare `undefined`, which JSON does not allow.
_UNDEFINED = re.compile(r"(?<=[:\[,])\s*undefined\s*(?=[,\]}])")


def assigned_json(html: str, var: str):
    """Parse `var = {...};` out of raw HTML. None when absent or unparseable."""
    m = re.search(re.escape(var) + r"\s*=\s*", html or "")
    if not m:
        return None
    start = html.find("{", m.end() - 1)
    if start < 0 or start - m.end() > 2:
        return None
    text = html[start:]
    for candidate in (text, _UNDEFINED.sub("null", text[:20_000_000])):
        try:
            return _DECODER.raw_decode(candidate)[0]
        except ValueError:
            continue
    return None


_LD = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


def json_ld(html: str) -> list[dict]:
    out = []
    for block in _LD.findall(html or ""):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        for d in walk(data):
            out.append(d)
    return out


_NEXT_DATA = re.compile(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[\d+,\s*("(?:[^"\\]|\\.)*")\]\)', re.S)


def next_data(html: str) -> list:
    """Parsed JSON values from Next.js pages (pages router and app router)."""
    out = []
    m = _NEXT_DATA.search(html or "")
    if m:
        try:
            out.append(json.loads(m.group(1)))
        except ValueError:
            pass
    flight = ""
    for s in _FLIGHT.findall(html or ""):
        try:
            flight += json.loads(s)
        except ValueError:
            continue
    for line in flight.splitlines():
        _, sep, payload = line.partition(":")
        if not sep or not payload[:1] in "[{":
            continue
        try:
            out.append(json.loads(payload))
        except ValueError:
            continue
    return out


def walk(obj):
    """Yield every dict inside obj (depth-first)."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            yield o
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
