import pathlib

import pytest

from collectors import jobstreet_browser as jsb
from collectors.http import Blocked

FX = pathlib.Path(__file__).parent / "fixtures"


def fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(jsb, "sleep", lambda s: None)


def test_island_parses():
    jobs = jsb.run(lambda u: fx("jobstreet_island.html"), log=lambda m: None)
    assert [j.platform_id for j in jobs] == ["91112223", "91112224"]
    j = jobs[0]
    assert (j.platform, j.title, j.company) == ("JobStreet", "Site Engineer", "ABC Builders")
    assert j.url.endswith("/job/91112223")


def test_blocked_when_no_island():
    with pytest.raises(Blocked):
        jsb.run(lambda u: "<html>Just a moment...</html>", log=lambda m: None)


def test_detail_cap(monkeypatch):
    monkeypatch.setattr(jsb, "MAX_DETAILS", 1)
    calls = []
    page = fx("jobstreet_island.html")

    def visit(u):
        calls.append(u)
        return page

    jsb.run(visit, log=lambda m: None)
    assert sum(1 for c in calls if "/job/" in c) == 1


def test_known_without_description_is_fetched():
    page = fx("jobstreet_island.html")
    calls = []

    def visit(u):
        calls.append(u)
        return page

    known = {"91112223": {"has_description": None}, "91112224": {"has_description": None}}
    jsb.run(visit, known=known, log=lambda m: None)
    assert sum(1 for c in calls if "/job/" in c) == 2


def test_known_with_description_is_skipped():
    page = fx("jobstreet_island.html")
    calls = []

    def visit(u):
        calls.append(u)
        return page

    known = {"91112223": {"has_description": True}, "91112224": {"has_description": True}}
    jsb.run(visit, known=known, log=lambda m: None)
    assert sum(1 for c in calls if "/job/" in c) == 0


def test_areas_cover_all_seven_in_four_runs(monkeypatch):
    seen = set()
    for h in range(4):
        monkeypatch.setattr(jsb.time, "time", lambda h=h: h * 3600)
        seen.update(jsb.areas())
    assert seen == set(jsb.AREAS)


def test_backlog_is_fetched_when_pages_are_all_described():
    page = fx("jobstreet_island.html")
    calls = []

    def visit(u):
        calls.append(u)
        return page

    known = {"91112223": {"has_description": True}, "91112224": {"has_description": True},
             "99900001": {"has_description": False, "first_seen": "2026-11-01T00:00:00Z"}}
    jsb.run(visit, known=known, log=lambda m: None)
    assert sum(1 for c in calls if c.endswith("/job/99900001")) == 1


DETAIL_ID = "96163269"


def test_detail_description_reads_detail_island():
    text = jsb.detail_description(fx("jobstreet_detail_island.html"), DETAIL_ID)
    assert len(text) > jsb.SHORT_DESC
    assert text.startswith("About SMEC")
    assert "quay wall" in text
    assert jsb.detail_description(fx("jobstreet_detail_island.html"), "1") == ""


def test_backlog_appends_detail_job_once():
    calls = []

    def visit(u):
        calls.append(u)
        return fx("jobstreet_detail_island.html") if "/job/" in u else fx("jobstreet_island.html")

    known = {"91112223": {"has_description": True}, "91112224": {"has_description": True},
             DETAIL_ID: {"has_description": False, "first_seen": "2026-11-27T00:00:00Z"}}
    jobs = jsb.run(visit, known=known, log=lambda m: None)
    assert sum(1 for c in calls if c.endswith(f"/job/{DETAIL_ID}")) == 1
    extra = [j for j in jobs if j.platform_id == DETAIL_ID]
    assert len(extra) == 1
    j = extra[0]
    assert (j.title, j.company) == ("Senior Structural Engineer", "SMEC Philippines, Inc.")
    assert j.url == f"{jsb.BASE}/job/{DETAIL_ID}"
    assert len(j.description) > jsb.SHORT_DESC


def test_detail_page_without_job_is_empty_not_error():
    for html in (fx("jobstreet_island.html"), "<html>Just a moment...</html>",
                 '<script>window.SEEK_REDUX_DATA = {"jobdetails":{"result":null}};</script>'):
        assert jsb.detail_job(html) == {}
        assert jsb.detail_description(html, DETAIL_ID) == ""

    known = {"91112223": {"has_description": True}, "91112224": {"has_description": True},
             DETAIL_ID: {"has_description": False}}
    jobs = jsb.run(lambda u: fx("jobstreet_island.html"), known=known, log=lambda m: None)
    assert DETAIL_ID not in {j.platform_id for j in jobs}


def test_card_without_job_url_links_and_fetches_detail_page():
    card = ('<script>window.SEEK_REDUX_DATA = {"results":{"results":{"jobs":[{"id":"96163269",'
            '"title":"Site Engineer","companyName":"SMEC","teaser":"Short."}]}}};</script>')
    calls = []

    def visit(u):
        calls.append(u)
        return fx("jobstreet_detail_island.html") if "/job/" in u else card

    jobs = jsb.run(visit, log=lambda m: None)
    assert jobs[0].url == f"{jsb.BASE}/job/{DETAIL_ID}"
    assert calls.count(f"{jsb.BASE}/job/{DETAIL_ID}") == 1
    assert jobs[0].description.startswith("About SMEC")


class _NavPage:
    """Fake page whose first reads fail like Playwright does mid-navigation."""
    def __init__(self, fails, err="Page.content: Unable to retrieve content because the page is navigating and changing the content."):
        self.fails, self.err, self.waits = fails, err, 0
    def content(self):
        if self.fails:
            self.fails -= 1
            raise RuntimeError(self.err)
        return "<html>ok</html>"
    def wait_for_load_state(self, *a, **k):
        self.waits += 1
    def wait_for_timeout(self, ms):
        pass


def test_content_waits_out_navigation():
    page = _NavPage(fails=2)
    assert jsb._content(page) == "<html>ok</html>"
    assert page.waits == 2


def test_content_gives_up_after_tries():
    import pytest
    with pytest.raises(RuntimeError):
        jsb._content(_NavPage(fails=9), tries=3)


def test_content_does_not_swallow_other_errors():
    import pytest
    with pytest.raises(RuntimeError, match="boom"):
        jsb._content(_NavPage(fails=1, err="boom"))
