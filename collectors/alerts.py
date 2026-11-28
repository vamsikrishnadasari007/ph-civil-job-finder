"""JobStreet jobs from alert e-mails: JobStreet's own job alerts and Google Alerts for
`site:ph.jobstreet.com`. Both are read over IMAP (TLS) and reduced to a JobStreet job id.

- Credentials from env: ALERTS_IMAP_USER, ALERTS_IMAP_PASSWORD (Gmail: an app password),
  optional ALERTS_IMAP_HOST / ALERTS_FOLDER / ALERTS_PROCESSED_FOLDER (defaults in config.py).
- Reads every mail in the alerts folder, then marks it read and moves it to the processed
  folder. Nothing is ever deleted. A mail that yields no job is moved too (logged as skipped).
- Idempotent: processed mails leave the folder, and rows are keyed by the JobStreet id, so a
  re-run inserts nothing new.
- No JobStreet page is fetched here; the alert's own title / company / location is stored.
"""
from __future__ import annotations

import email
import imaplib
import os
import re
from email.header import decode_header, make_header
from email.message import Message
from urllib.parse import unquote

from selectolax.lexbor import LexborHTMLParser as HTMLParser

import config
from pipeline.model import Job

PLATFORM = "JobStreet"          # rows are JobStreet postings; the runner logs the source as "Alerts"
_JOB_ID = re.compile(r"ph\.jobstreet\.com/(?:[a-z-]+/)*job/(\d{5,})", re.I)
_PAGE_TITLE = re.compile(r"^(.*?)\s+Job\s+in\s+(.*?)\s*[-|–]\s*Job\s*street.*$", re.I)
_SUFFIX = re.compile(r"\s*[-|–]\s*Job\s*street.*$", re.I)
_SKIP_TEXT = re.compile(r"^(view|apply|see|more|unsubscribe|flag as irrelevant|jobstreet)\b", re.I)


def configured() -> bool:
    return bool(os.environ.get("ALERTS_IMAP_USER") and os.environ.get("ALERTS_IMAP_PASSWORD"))


# ------------------------------------------------------------------ parsing (pure, tested)
def _unwrap(href: str) -> str:
    """Undo URL-encoding of tracking / Google redirect links (url=https%3A%2F%2Fph.jobstreet...)."""
    for _ in range(3):
        nxt = unquote(href)
        if nxt == href:
            break
        href = nxt
    return href


def _html_of(msg: Message) -> str:
    parts = msg.walk() if msg.is_multipart() else [msg]
    html = text = ""
    for p in parts:
        ctype = p.get_content_type()
        if ctype not in ("text/html", "text/plain"):
            continue
        try:
            body = p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", "replace")
        except Exception:
            continue
        if ctype == "text/html":
            html += body
        else:
            text += body
    if html:
        return html
    # Plain-text alert: turn bare URLs into links so one parser handles both.
    return re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', text.replace("<", "&lt;"))


def _lines_near(node, title: str) -> list[str]:
    """Up to two short text lines after the title in the alert's job block (company, location)."""
    block = node
    for _ in range(4):
        if block.parent is None:
            break
        block = block.parent
        txt = block.text(separator="\n")
        if len(set(_JOB_ID.findall(_unwrap(block.html or "")))) > 1:   # grew into a neighbouring job
            break
        lines = [l.strip() for l in txt.splitlines() if l.strip()]
        if title in lines and len(lines) > lines.index(title) + 1:
            after = lines[lines.index(title) + 1:]
            return [l for l in after if len(l) < 120 and not _SKIP_TEXT.match(l)][:2]
    return []


def parse_message(raw: bytes) -> list[Job]:
    """Jobs in one alert e-mail (JobStreet alert or Google Alert). [] when malformed / none."""
    try:
        msg = email.message_from_bytes(raw)
        sender = str(make_header(decode_header(msg.get("From", "")))).lower()
        html = _html_of(msg)
    except Exception:
        return []
    if not html:
        return []
    google = "google" in sender
    tree = HTMLParser(html)
    best: dict[str, Job] = {}
    for a in tree.css("a[href]"):
        m = _JOB_ID.search(_unwrap(a.attributes.get("href") or ""))
        if not m:
            continue
        jid = m.group(1)
        text = " ".join((a.text() or "").split())
        if not text or _SKIP_TEXT.match(text) or text.startswith("http"):
            best.setdefault(jid, None)
            continue
        title, company, location = text, "", ""
        pm = _PAGE_TITLE.match(text)
        if pm:                                     # Google Alerts: "Site Engineer Job in Makati - Jobstreet"
            title, location = pm.group(1).strip(), pm.group(2).strip()
        elif google:
            title = _SUFFIX.sub("", text).strip()
        else:                                      # JobStreet alert: title, then company, location
            near = _lines_near(a, text)
            company = near[0] if near else ""
            location = near[1] if len(near) > 1 else ""
        job = Job(platform=PLATFORM, platform_id=jid, title=title, company=company,
                  url=f"https://ph.jobstreet.com/job/{jid}",
                  location=location or config.ALERTS_DEFAULT_LOCATION, posted_precision="date")
        old = best.get(jid)
        if old is None or len(job.title) > len(old.title):
            best[jid] = job
    return [j for j in best.values() if j and j.title]


# ------------------------------------------------------------------ mailbox
class Mailbox:
    """The few IMAP operations we need. Tests pass a fake with the same methods."""

    def __init__(self):
        self.im = imaplib.IMAP4_SSL(os.environ.get("ALERTS_IMAP_HOST") or config.ALERTS_IMAP_HOST)
        self.im.login(os.environ["ALERTS_IMAP_USER"], os.environ["ALERTS_IMAP_PASSWORD"])
        self.src = os.environ.get("ALERTS_FOLDER") or config.ALERTS_FOLDER
        self.dst = os.environ.get("ALERTS_PROCESSED_FOLDER") or config.ALERTS_PROCESSED_FOLDER
        self.can_move = b"MOVE" in b" ".join(c if isinstance(c, bytes) else c.encode() for c in self.im.capabilities)
        self.im.create(_q(self.src))                       # harmless if it exists; an empty
        self.im.create(_q(self.dst))                       # label just means "no mails yet"
        typ, _ = self.im.select(_q(self.src))
        if typ != "OK":
            raise RuntimeError(f"IMAP folder '{self.src}' not found")

    def uids(self) -> list[bytes]:
        # With MOVE, processed mail leaves the folder; without it, only unread mail is new.
        _, data = self.im.uid("SEARCH", None, "ALL" if self.can_move else "UNSEEN")
        return (data[0] or b"").split()

    def fetch(self, uid: bytes) -> bytes:
        _, data = self.im.uid("FETCH", uid, "(BODY.PEEK[])")
        return next((d[1] for d in data if isinstance(d, tuple)), b"")

    def done(self, uid: bytes) -> None:
        self.im.uid("STORE", uid, "+FLAGS", r"(\Seen)")
        if self.can_move:
            self.im.uid("MOVE", uid, _q(self.dst))
        else:
            self.im.uid("COPY", uid, _q(self.dst))       # copy + read; never delete

    def close(self) -> None:
        try:
            self.im.logout()
        except Exception:
            pass


def _q(folder: str) -> str:
    return '"' + folder.replace('"', "") + '"'


def collect(mode: str = "quick", known: dict | None = None, log=print, mailbox=None) -> list[Job]:
    box = mailbox or Mailbox()
    jobs: dict[str, Job] = {}
    seen = skipped = 0
    try:
        for uid in box.uids():
            seen += 1
            found = parse_message(box.fetch(uid))
            if not found:
                skipped += 1
            for j in found:
                if j.platform_id not in jobs or len(j.title) > len(jobs[j.platform_id].title):
                    jobs[j.platform_id] = j
            box.done(uid)
    finally:
        box.close()
    known = known or {}
    log(f"  Alerts: {seen} mails, {skipped} skipped (no job link), {len(jobs)} jobs, "
        f"{sum(1 for k in jobs if k not in known)} not stored yet")
    return list(jobs.values())
