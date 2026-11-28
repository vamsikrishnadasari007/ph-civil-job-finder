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
