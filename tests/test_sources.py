"""Offline checks for the JobStreet / Bossjob / alert-mail collectors (fixtures only, no network)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import config  # noqa: E402

from collectors import alerts, bossjob, jobstreet  # noqa: E402
from collectors.http import Blocked  # noqa: E402
from pipeline.filters import experience_label  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


# ------------------------------------------------------------------ JobStreet
class FakeSite:
    """Stands in for jobstreet.fetch: list pages return `list_html`, /job/{id} returns a detail page."""

    def __init__(self, list_html, detail_html=None):
        self.list_html, self.detail_html = list_html, detail_html or fx("jobstreet_detail.html")
        self.calls = []

    def __call__(self, c, url):
        self.calls.append(url)
        return self.detail_html if "/job/" in url else self.list_html

    def details(self):
        return [u for u in self.calls if "/job/" in u]


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(jobstreet, "sleep", lambda s: None)
    monkeypatch.setattr(jobstreet, "monotonic", lambda: 0.0)


def test_island_parses_every_field():
    jobs = jobstreet.island_jobs(fx("jobstreet_list.html"))
    assert len(jobs) == 2
    j = jobstreet.to_job(jobs[0])
    assert (j.platform, j.platform_id, j.title) == ("JobStreet", "88000001", "Site Engineer")
    assert j.company == "Acme Builders Inc."
    assert j.url == "https://ph.jobstreet.com/job/88000001"
    assert j.location == "Makati City, Metro Manila"
    assert j.posted_at == "2026-11-27T02:15:00Z" and j.posted_precision == "exact"
    assert j.salary == "₱25,000 – ₱30,000 per month"
    assert j.work_type == "Full time"
    assert "Fresh graduates welcome" in j.description and "HMO" in j.description
    assert "must NOT be used" not in j.description            # island, not the DOM card


def test_detail_island():
    d = jobstreet.island_detail(fx("jobstreet_detail.html"), "88000001")
    assert d["isExpired"] is False and "Site Engineer" in d["content"]


def test_urls_are_canonical_slug_pages_only():
    urls = jobstreet.list_urls()
    assert 0 < len(urls) <= jobstreet.MAX_SLUGS
    for u in urls:
        assert u.startswith("https://ph.jobstreet.com/") and u.endswith("-jobs")
        assert "?" not in u and "/api/" not in u and "graphql" not in u


@pytest.mark.parametrize("page", ["jobstreet_blocked.html", "jobstreet_empty.html"])
def test_missing_island_or_empty_jobs_is_blocked(no_wait, monkeypatch, page):
    assert jobstreet.island_jobs(fx(page)) is None
    site = FakeSite(fx(page))
    monkeypatch.setattr(jobstreet, "fetch", site)
    with pytest.raises(Blocked):
        jobstreet.collect(log=lambda m: None)
    # two retries per slug before declaring it blocked, and never a detail page
    assert len(site.calls) == 3 * len(jobstreet.list_urls())
    assert not site.details()


def test_all_blocked_run_exits_zero(no_wait, monkeypatch, capsys):
    import run_scrape
    from collectors import jobstreet_browser as jsb
    monkeypatch.setattr(jsb, "fetch", FakeSite(fx("jobstreet_blocked.html")))
    monkeypatch.setattr(jsb, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "argv", ["run_scrape.py", "--dry-run", "--only", "jobstreet"])
    run_scrape.main()                                          # must not raise SystemExit(1)
    out = capsys.readouterr().out
    assert "'blocked': True" in out and "::warning::JobStreet" in out


def test_long_listing_description_skips_detail_fetch(no_wait, monkeypatch):
    long = "Fresh graduates welcome. " + "Supervise site works. " * 20
    html = fx("jobstreet_list.html").replace("Fresh graduates welcome. Licensed CE.", long)
    site = FakeSite(html)
    monkeypatch.setattr(jobstreet, "fetch", site)
    jobs = jobstreet.collect(log=lambda m: None)
    assert [j.platform_id for j in jobs] == ["88000001"]
    assert not site.details()


def test_short_description_fetches_detail_for_new_jobs_only(no_wait, monkeypatch):
    site = FakeSite(fx("jobstreet_list.html"))
    monkeypatch.setattr(jobstreet, "fetch", site)
    jobs = jobstreet.collect(log=lambda m: None)
    assert site.details() == ["https://ph.jobstreet.com/job/88000001"]
    assert "Makati project" in jobs[0].description
    site2 = FakeSite(fx("jobstreet_list.html"))
    monkeypatch.setattr(jobstreet, "fetch", site2)
    jobstreet.collect(known={"88000001": {"has_description": False}}, log=lambda m: None)
    assert not site2.details()                                 # stored job: never re-opened


def test_detail_cap(no_wait, monkeypatch):
    items = ",".join(
        f'{{"id":"8800{n:04d}","title":"Site Engineer","advertiser":{{"description":"Co {n}"}},'
        f'"locations":[{{"label":"Pasig City, Metro Manila"}}],"teaser":"short"}}' for n in range(25))
    html = f'<script>window.SEEK_REDUX_DATA = {{"results":{{"results":{{"jobs":[{items}]}}}}}};</script>'
    site = FakeSite(html)
    monkeypatch.setattr(jobstreet, "fetch", site)
    jobstreet.collect(log=lambda m: None)
    assert len(site.details()) == jobstreet.MAX_DETAILS == 10


# ------------------------------------------------------------------ Bossjob
@pytest.mark.parametrize("level,label", [
    ("No Exp Required", "Fresh graduates OK"),
    ("Fresh Graduate/Student", "Fresh graduates OK"),
    ("<1 Yr Exp", "Less than 1 year"),
    ("1 - 3 Yrs Exp", "Needs 1+ years"),
])
def test_bossjob_experience_mapping(level, label):
    got, sentence = bossjob.experience(level)
    assert got == label
    # the sentence written into the description leads the shared parser to the same label
    assert experience_label("Site Engineer", sentence)[0] == label


# ------------------------------------------------------------------ Alerts
def raw(name: str) -> bytes:
    return (FIX / name).read_bytes()


def test_jobstreet_alert_parses():
    jobs = {j.platform_id: j for j in alerts.parse_message(raw("alert_jobstreet.eml"))}
    assert set(jobs) == {"88000011", "88000012"}
    a = jobs["88000011"]
    assert (a.platform, a.title, a.company) == ("JobStreet", "Site Engineer", "Acme Builders Inc.")
    assert a.location == "Pasig City, Metro Manila"
    assert a.url == "https://ph.jobstreet.com/job/88000011"
    assert jobs["88000012"].company == "Bright Homes Realty"


def test_google_alert_parses():
    jobs = {j.platform_id: j for j in alerts.parse_message(raw("alert_google.eml"))}
    assert set(jobs) == {"88000021", "88000022"}
    assert jobs["88000021"].title == "Assistant Quantity Surveyor"
    assert jobs["88000021"].location == "Taguig City, Metro Manila"
    assert jobs["88000022"].title == "Cost Estimator"


def test_malformed_mail_is_skipped():
    assert alerts.parse_message(raw("alert_malformed.eml")) == []
    assert alerts.parse_message(b"\x00\x01 garbage") == []


class FakeBox:
    """Folder of alert mails; done() moves a mail out (to 'processed'), never deletes."""

    def __init__(self, mails):
        self.inbox = dict(enumerate(mails))
        self.processed = {}

    def uids(self):
        return list(self.inbox)

    def fetch(self, uid):
        return self.inbox[uid]

    def done(self, uid):
        self.processed[uid] = self.inbox.pop(uid)

    def close(self):
        pass


def test_alerts_rerun_inserts_nothing():
    box = FakeBox([raw("alert_jobstreet.eml"), raw("alert_google.eml"),
                   raw("alert_jobstreet.eml"), raw("alert_malformed.eml")])
    first = alerts.collect(mailbox=box, log=lambda m: None)
    assert sorted(j.platform_id for j in first) == ["88000011", "88000012", "88000021", "88000022"]
    assert len(box.processed) == 4 and not box.inbox          # all moved, malformed included
    assert alerts.collect(mailbox=box, log=lambda m: None) == []


# ------------------------------------------------------------------ Talent.com
from collectors import talent  # noqa: E402


def test_talent_records_and_fields():
    recs = talent.records(fx("talent_list.html"))
    assert [r["id"] for r in recs] == ["700000000000000001", "700000000000000002", "700000000000000003"]
    a, b = (talent.to_job(r) for r in recs[:2])
    assert (a.platform, a.title, a.company) == ("Talent.com", "Site Engineer", "Acme Builders Inc.")
    assert a.url == "https://ph.talent.com/view?id=700000000000000001"
    assert a.location == "Pasig, Metro Manila" and a.work_type == "Full time"
    assert a.posted_at == "2026-11-26T05:00:00Z"                 # re-found date wins
    assert a.salary == "₱25,000 – ₱30,000 per month"
    assert "Pasig project" in a.description                      # "$2a" text row resolved
    assert b.description.startswith("Fresh graduates welcome")   # "No description" → preview text


def test_talent_collect_filters_and_blocks(monkeypatch):
    import datetime as dt
    monkeypatch.setattr(talent, "sleep", lambda s: None)
    page = fx("talent_list.html")

    class C:
        def __init__(self, text): self.text = text
        def get(self, url): return type("R", (), {"text": self.text})()

    monkeypatch.setattr(talent, "client", lambda **h: C(page))
    monkeypatch.setattr(talent, "datetime", type("D", (dt.datetime,), {
        "now": classmethod(lambda cls, tz=None: dt.datetime(2026, 11, 28, tzinfo=dt.timezone.utc))}))
    ids = sorted(j.platform_id for j in talent.collect(log=lambda m: None))
    assert ids == ["700000000000000001", "700000000000000002"]    # SRE dropped by role match
    monkeypatch.setattr(talent, "client", lambda **h: C("<html>Just a moment...</html>"))
    with pytest.raises(Blocked):
        talent.collect(log=lambda m: None)


# ------------------------------------------------------------------ Workable
from collectors import workable  # noqa: E402

WK_JOB = {"id": "w-1", "state": "published", "title": "Quantity Surveyor",
          "company": {"title": "Twoconnect", "website": "http://twoconnect.com.au"},
          "url": "https://jobs.workable.com/view/abc/quantity-surveyor", "workplace": "remote",
          "location": {"city": "", "subregion": "Metro Manila", "countryName": "Philippines"},
          "created": "2026-11-26T06:39:11.084Z", "employmentType": "Full-time",
          "description": "<p>Prepare BOQs.</p>", "requirementsSection": "<ul><li>Fresh graduates welcome</li></ul>"}


def test_workable_fields_and_filters(monkeypatch):
    import datetime as dt
    j = workable.to_job(WK_JOB)
    assert (j.platform, j.title, j.company, j.location) == ("Workable", "Quantity Surveyor", "Twoconnect", "Metro Manila")
    assert j.work_type == "Full-time, Remote" and "Fresh graduates welcome" in j.description
    old = dict(WK_JOB, id="w-2", created="2025-01-01T00:00:00Z")
    sre = dict(WK_JOB, id="w-3", title="Site Reliability Engineer")

    class C:
        def get(self, url, params=None):
            return type("R", (), {"status_code": 200, "json": lambda s: {"jobs": [WK_JOB, old, sre]}})()

    monkeypatch.setattr(workable, "sleep", lambda s: None)
    monkeypatch.setattr(workable, "client", lambda **h: C())
    monkeypatch.setattr(workable, "datetime", type("D", (dt.datetime,), {
        "now": classmethod(lambda cls, tz=None: dt.datetime(2026, 11, 28, tzinfo=dt.timezone.utc))}))
    assert [x.platform_id for x in workable.collect(log=lambda m: None)] == ["w-1"]

    class Bad:
        def get(self, url, params=None):
            return type("R", (), {"status_code": 403, "json": lambda s: {}})()

    monkeypatch.setattr(workable, "client", lambda **h: Bad())
    with pytest.raises(Blocked):
        workable.collect(log=lambda m: None)


# ------------------------------------------------------------------ Company sites (Oracle Recruiting)
from collectors import companies  # noqa: E402


def test_company_sites_oracle(monkeypatch):
    import datetime as dt
    reqs = [
        {"Id": "101", "Title": "Civil Engineer", "PrimaryLocation": "Pasig City, National Capital Region (NCR), Philippines",
         "PrimaryLocationCountry": "PH", "PostedDate": "2026-11-26", "ShortDescriptionStr": "Fresh graduates welcome.",
         "JobSchedule": "Full time"},
        {"Id": "102", "Title": "Civil Engineer", "PrimaryLocation": "Perth, Australia",
         "PrimaryLocationCountry": "AU", "PostedDate": "2026-11-26"},
        {"Id": "103", "Title": "Civil Engineer", "PrimaryLocation": "Makati, Philippines",
         "PrimaryLocationCountry": "PH", "PostedDate": "2026-09-01"},
        {"Id": "104", "Title": "Tax Accountant", "PrimaryLocation": "Pasig City, Philippines",
         "PrimaryLocationCountry": "PH", "PostedDate": "2026-11-26"},
    ]
    urls = []

    class C:
        def get(self, url):
            urls.append(url)
            return type("R", (), {"status_code": 200, "json": lambda s: {"items": [{"requisitionList": reqs}]}})()

    monkeypatch.setattr(companies, "ORACLE_SITES", [("WSP", "emit.example.com", "CX_2")])
    monkeypatch.setattr(companies, "sleep", lambda s: None)
    monkeypatch.setattr(companies, "client", lambda **h: C())
    monkeypatch.setattr(companies, "datetime", type("D", (dt.datetime,), {
        "now": classmethod(lambda cls, tz=None: dt.datetime(2026, 11, 28, tzinfo=dt.timezone.utc))}))
    jobs = companies.collect(log=lambda m: None)
    assert [j.platform_id for j in jobs] == ["wsp-101"]          # not abroad, not stale, in her roles
    j = jobs[0]
    assert (j.platform, j.company, j.location) == ("Company sites", "WSP", "Pasig City, Metro Manila")
    assert j.url == "https://emit.example.com/hcmUI/CandidateExperience/en/sites/CX_2/job/101"
    assert "location=Philippines" in urls[0] and len(urls) == 1   # short page: no second request

    class Bad:
        def get(self, url):
            return type("R", (), {"status_code": 403, "json": lambda s: {}})()

    monkeypatch.setattr(companies, "client", lambda **h: Bad())
    with pytest.raises(Blocked):
        companies.collect(log=lambda m: None)


# ------------------------------------------------------------------ Jobslin
from collectors import jobslin  # noqa: E402


def test_jobslin_cards():
    jobs = {j.platform_id: j for j in jobslin.parse_list(fx("jobslin_list.html"))}
    assert set(jobs) == {"552132", "552133", "552134"}
    j = jobs["552132"]
    assert (j.platform, j.title, j.company) == ("Jobslin", "Site Engineer", "Dempsey Inc.")
    assert j.url == "https://ph.jobslin.com/job/552132/site-engineer-in-national-capital-region"
    assert j.location == "EDSA, Quezon City, Metro Manila" and j.posted_at == "2026-11-26"
    assert j.work_type == "Full Time" and j.description.startswith("Fresh graduates welcome")


def test_jobslin_collect(monkeypatch):
    import datetime as dt
    page = fx("jobslin_list.html")
    ld = ('<script type="application/ld+json">{"@type":"JobPosting","title":"Site Engineer",'
          '"description":"<p>Fresh graduates welcome. Full duties for the Quezon City project.</p>"}</script>')
    calls = []

    def fake(c, url):
        calls.append(url)
        return ld if "/job/" in url else page

    monkeypatch.setattr(jobslin, "fetch", fake)
    monkeypatch.setattr(jobslin, "sleep", lambda s: None)
    monkeypatch.setattr(jobslin, "monotonic", lambda: 0.0)
    monkeypatch.setattr(jobslin, "datetime", type("D", (dt.datetime,), {
        "now": classmethod(lambda cls, tz=None: dt.datetime(2026, 11, 28, tzinfo=dt.timezone.utc))}))
    jobs = jobslin.collect(log=lambda m: None)
    assert [j.platform_id for j in jobs] == ["552132"]            # old one and SRE dropped
    assert "Quezon City project" in jobs[0].description           # full text from the job page
    assert [u for u in calls if "/job/" in u] == [jobs[0].url]
    calls.clear()
    jobslin.collect(known={"552132": {}}, log=lambda m: None)
    assert not [u for u in calls if "/job/" in u]                 # stored job: page not reopened
    monkeypatch.setattr(jobslin, "fetch", lambda c, url: "<html>Just a moment...</html>")
    with pytest.raises(Blocked):
        jobslin.collect(log=lambda m: None)


def test_town_in_other_province_is_outside():
    from pipeline.filters import area_of
    assert area_of("PLaridel, Quezon") == ""                 # Quezon province, not Plaridel, Bulacan
    assert area_of("Plaridel, Bulacan") == "Bulacan"
    assert area_of("EDSA, Quezon City, Metro Manila") == "Metro Manila"
    assert area_of("Talisay, Cebu") == ""


def test_bossjob_records_and_fields():
    recs = {str(d["job_id"]): d for d in bossjob.records(fx("bossjob_list.html"))}
    assert set(recs) == {"617328", "523783", "512368"}
    j, lvl = bossjob.to_job(recs["617328"])
    assert (j.platform, j.title, j.company) == ("Bossjob", "Civil Engineer", "R&M Construction")
    assert j.url == "https://bossjob.ph/job/project-site-engineer-laguna-617328"
    assert j.location == "Laguna" and j.salary == "₱50-60K"
    assert j.work_type == "Full-time, On-site"
    assert lvl == "<1 Yr Exp" and bossjob.experience(lvl)[0] == "Less than 1 year"
    j2, l2 = bossjob.to_job(recs["523783"])
    assert j2.salary == "" and bossjob.experience(l2)[0] == "Needs 1+ years"   # Negotiable dropped


def test_bossjob_collect_filters_and_blocks(monkeypatch):
    page = fx("bossjob_list.html")
    monkeypatch.setattr(bossjob, "sleep", lambda s: None)
    monkeypatch.setattr(bossjob, "client", lambda **h: object())
    monkeypatch.setattr(bossjob, "fetch", lambda c, url: page)
    monkeypatch.setattr(config, "BOSSJOB_KEYWORDS", ["civil engineer"])
    jobs = bossjob.collect(log=lambda m: None)
    assert all(j.posted_at for j in jobs)  # undated list rows get first-seen, else the site drops them
    ids = sorted(j.platform_id for j in jobs)
    assert ids == ["523783", "617328"]                 # Field Service Engineer dropped by role match
    assert "Bossjob experience level: <1 Yr Exp" in next(j for j in jobs if j.platform_id == "617328").description
    monkeypatch.setattr(bossjob, "fetch", lambda c, url: "<html>Just a moment...</html>")
    with pytest.raises(Blocked):
        bossjob.collect(log=lambda m: None)
