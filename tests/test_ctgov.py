import asyncio
import json
from pathlib import Path

import httpx
import pytest

from trialmatch import ctgov
from trialmatch.prefilter import demographic_mismatch, parse_age

FIX = Path(__file__).parent / "fixtures"
STUDY = json.loads((FIX / "ctgov_study.json").read_text())


def test_trial_from_study():
    t = ctgov.trial_from_study(STUDY, "New York")
    assert t.nct_id == "NCT09999991" and t.url.endswith("NCT09999991")
    assert (t.min_age_years, t.max_age_years, t.sex) == (40, 75, "ALL")
    assert t.locations == ["Clinic B, New York, New York"]   # nearest first, not Boston
    assert t.contact == "Study Desk, 555-0100, study@example.org"
    assert [c[0] for c in t.numbered_criteria()] == ["I1", "I2", "I3", "I4", "E1", "E2", "E3"]


def test_study_without_criteria_is_skipped():
    s = json.loads(json.dumps(STUDY))
    s["protocolSection"]["eligibilityModule"]["eligibilityCriteria"] = ""
    assert ctgov.trial_from_study(s) is None


def test_parse_age():
    assert parse_age("18 Years") == 18 and parse_age("6 Months") == 0.5
    assert parse_age("N/A") is None and parse_age(None) is None


def test_demographic_mismatch():
    t = ctgov.trial_from_study(STUDY)
    assert demographic_mismatch(t, 30, "female") == "Minimum age is 40"
    assert demographic_mismatch(t, 80, "male") == "Maximum age is 75"
    assert demographic_mismatch(t, None, "unknown") is None
    assert demographic_mismatch(t.model_copy(update={"sex": "FEMALE"}), 50, "male") == "Enrolls female participants only"


def _mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_search_live_with_mock_api(monkeypatch):
    monkeypatch.setattr(ctgov, "MIN_INTERVAL_S", 0)
    ctgov._cache.clear()
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"studies": [STUDY, STUDY]})

    async def run():
        async with _mock_client(handler) as c:
            return await ctgov.search_live(["type 2 diabetes"], "New York", client=c)

    trials = asyncio.run(run())
    assert len(trials) == 1  # de-duplicated
    assert seen[0]["filter.overallStatus"] == "RECRUITING" and "query.locn" not in seen[0]


def test_search_live_retries_then_fails(monkeypatch):
    monkeypatch.setattr(ctgov, "MIN_INTERVAL_S", 0)
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    ctgov._cache.clear()
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503)

    async def run():
        async with _mock_client(handler) as c:
            return await ctgov.search_live(["asthma"], client=c)

    with pytest.raises(RuntimeError):
        asyncio.run(run())
    assert len(calls) == ctgov.RETRIES + 1


async def _no_sleep(_):
    return None


def test_search_falls_back_to_snapshot(monkeypatch, tmp_path):
    t = ctgov.trial_from_study(STUDY)
    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps({"trials": [t.model_dump()]}))

    async def broken(*a, **k):
        raise RuntimeError("blocked")

    monkeypatch.setattr(ctgov, "search_live", broken)
    monkeypatch.setattr(ctgov, "SNAPSHOT", snap)
    monkeypatch.setattr(ctgov.search_snapshot, "__defaults__", (snap,))
    trials, note = asyncio.run(ctgov.search(["type 2 diabetes"], "New York"))
    assert [x.nct_id for x in trials] == ["NCT09999991"] and trials[0].source == "snapshot"
    assert "saved trials" in note
    assert ctgov.search_snapshot(["glaucoma"], snap) == []


def test_location_whole_name_match():
    assert not ctgov._location_matches({"city": "New Port Richey", "state": "Florida"}, "New York")
    assert ctgov._location_matches({"city": "Brooklyn", "state": "New York"}, "New York")
    assert ctgov._location_matches({"city": "New York", "state": "New York"}, "New York, NY")


def test_geo_search_params_and_site_distance():
    p = ctgov.search_params("asthma", (40.71, -74.01))
    assert p["filter.geo"] == "distance(40.7100,-74.0100,50mi)"
    study = json.loads(json.dumps(STUDY))
    locs = study["protocolSection"]["contactsLocationsModule"]["locations"]
    locs[0]["geoPoint"] = {"lat": 42.36, "lon": -71.06}   # Boston
    locs[1]["geoPoint"] = {"lat": 40.76, "lon": -73.98}   # Manhattan
    t = ctgov.trial_from_study(study, "Brooklyn, NY", origin=(40.68, -73.94))
    assert t.locations[0].startswith("Clinic B") and t.nearest_miles < 10


def test_search_widens_when_few_nearby(monkeypatch):
    calls = []

    async def fake_live(terms, location="", client=None, origin=None):
        calls.append(origin)
        near = ctgov.trial_from_study(STUDY)
        far = near.model_copy(update={"nct_id": "NCT00000002"})
        return [near] if origin else [near, far]

    monkeypatch.setattr(ctgov, "search_live", fake_live)
    trials, note = asyncio.run(ctgov.search(["asthma"], "New York", (40.71, -74.01)))
    assert calls == [(40.71, -74.01), None] and [t.nct_id for t in trials] == ["NCT09999991", "NCT00000002"]


def test_contact_strips_trailing_or():
    m = {"centralContacts": [{"name": "Trial questions: 1-877-CTLILLY or", "phone": "317-615-4559", "email": "x@lilly.com"}]}
    assert ctgov._contact(m) == "Trial questions: 1-877-CTLILLY, 317-615-4559, x@lilly.com"
