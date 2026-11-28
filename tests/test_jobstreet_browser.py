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
