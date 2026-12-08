"""ClinicalTrials.gov API v2 client: search recruiting trials, turn records into Trials.

The API needs no key. It publishes no hard rate limit but asks automated clients to stay near
human speed, so requests are spaced (MIN_INTERVAL_S) and cached. If the API fails or is
unreachable (e.g. it blocks a cloud IP), search() falls back to data/trials_snapshot.json and
marks those trials source="snapshot" so the page can say so.
"""

import asyncio
import json
import math
import re
import time
from pathlib import Path

import httpx

from trialmatch.criteria import parse_criteria
from trialmatch.prefilter import parse_age
from trialmatch.schemas import Trial

API = "https://clinicaltrials.gov/api/v2/studies"
STUDY_URL = "https://clinicaltrials.gov/study/{}"
SNAPSHOT = Path(__file__).resolve().parent.parent / "data" / "trials_snapshot.json"

TIMEOUT_S = 10.0
RETRIES = 2
MIN_INTERVAL_S = 0.35     # about 3 requests per second at most
PAGE_SIZE = 40
CACHE_TTL_S = 3600
MAX_LOCATIONS = 3
RADIUS_MILES = 50
MIN_NEARBY = 8

_cache: dict[tuple, tuple[float, list[dict]]] = {}
_last_request = 0.0
_lock = asyncio.Lock()


# ---------------------------------------------------------------------------
# Record -> Trial
# ---------------------------------------------------------------------------

def _location_matches(loc: dict, where: str) -> bool:
    """Whole-name match on city or state ("New York" must not match "New Port Richey")."""
    if not where:
        return True
    want = [p.strip() for p in re.split(r"[,;/]", where.lower()) if p.strip()]
    have = [str(loc.get(k) or "").lower().strip() for k in ("city", "state", "zip")]
    return any(w == h for w in want for h in have if h)


def miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in miles."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def _site_distance(loc: dict, origin: tuple[float, float] | None) -> float | None:
    gp = loc.get("geoPoint") or {}
    if origin is None or gp.get("lat") is None or gp.get("lon") is None:
        return None
    return miles(origin, (gp["lat"], gp["lon"]))


def _locations(module: dict, where: str, origin: tuple[float, float] | None = None) -> tuple[list[str], float | None]:
    """(nearest sites as text, miles to the nearest). Uses coordinates when both sides have them,
    else whole-name matching on city or state."""
    locs = module.get("locations") or []
    dist = [(_site_distance(l, origin), i, l) for i, l in enumerate(locs)]
    if any(d is not None for d, _, _ in dist):
        ordered = [l for d, _, l in sorted(dist, key=lambda x: (x[0] is None, x[0] or 0, x[1]))]
        nearest = min(d for d, _, _ in dist if d is not None)
    else:
        ordered = [l for l in locs if _location_matches(l, where)] or locs
        nearest = None
    out = []
    for l in ordered[:MAX_LOCATIONS]:
        parts = [l.get("facility"), l.get("city"), l.get("state") or l.get("country")]
        out.append(", ".join(p for p in parts if p))
    return out, (round(nearest, 1) if nearest is not None else None)


def _contact(module: dict) -> str:
    for c in module.get("centralContacts") or []:
        name = re.sub(r"[\s:]*(?:\bor\b)?[\s:]*$", "", (c.get("name") or "").strip())  # "Call: 1-877... or" -> "Call: 1-877..."
        parts = [name, c.get("phone"), c.get("email")]
        if any(parts):
            return ", ".join(p for p in parts if p)
    return ""


def trial_from_study(study: dict, where: str = "", source: str = "live",
                     origin: tuple[float, float] | None = None) -> Trial | None:
    """One API v2 study record -> Trial, or None if it has no usable criteria."""
    p = study.get("protocolSection") or {}
    ident = p.get("identificationModule") or {}
    elig = p.get("eligibilityModule") or {}
    nct = ident.get("nctId")
    if not nct or not elig.get("eligibilityCriteria"):
        return None
    inc, exc, dropped = parse_criteria(elig["eligibilityCriteria"])
    if not inc and not exc:
        return None
    sex = (elig.get("sex") or "ALL").upper()
    sites, nearest = _locations(p.get("contactsLocationsModule") or {}, where, origin)
    return Trial(
        nct_id=nct,
        title=ident.get("briefTitle") or ident.get("officialTitle") or nct,
        url=STUDY_URL.format(nct),
        conditions=(p.get("conditionsModule") or {}).get("conditions") or [],
        inclusion=inc, exclusion=exc, criteria_dropped=dropped,
        min_age_years=parse_age(elig.get("minimumAge")),
        max_age_years=parse_age(elig.get("maximumAge")),
        sex=sex if sex in ("ALL", "FEMALE", "MALE") else "ALL",
        healthy_volunteers=elig.get("healthyVolunteers"),
        locations=sites, nearest_miles=nearest,
        contact=_contact(p.get("contactsLocationsModule") or {}),
        source=source,
    )


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

async def _get(params: dict, client: httpx.AsyncClient) -> list[dict]:
    global _last_request
    key = tuple(sorted(params.items()))
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    last_error: Exception | None = None
    for attempt in range(RETRIES + 1):
        async with _lock:
            wait = MIN_INTERVAL_S - (time.monotonic() - _last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            _last_request = time.monotonic()
        try:
            r = await client.get(API, params=params, timeout=TIMEOUT_S)
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.HTTPStatusError(f"status {r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            studies = r.json().get("studies") or []
            _cache[key] = (time.monotonic(), studies)
            return studies
        except (httpx.HTTPError, ValueError) as e:
            last_error = e
            if attempt < RETRIES:
                await asyncio.sleep(1.5 * 2 ** attempt)
    raise RuntimeError(f"ClinicalTrials.gov request failed: {last_error}")


def search_params(term: str, origin: tuple[float, float] | None = None, radius_miles: int = RADIUS_MILES,
                  page_size: int = PAGE_SIZE) -> dict:
    """Recruiting trials for a condition, within radius_miles of origin if given.
    (query.locn looked right but matched almost nothing: 5 NYC diabetes trials vs 883 overall.)"""
    params = {"query.cond": term, "filter.overallStatus": "RECRUITING", "pageSize": page_size, "format": "json"}
    if origin is not None:
        params["filter.geo"] = f"distance({origin[0]:.4f},{origin[1]:.4f},{radius_miles}mi)"
    return params


async def search_live(terms: list[str], location: str = "", client: httpx.AsyncClient | None = None,
                      origin: tuple[float, float] | None = None) -> list[Trial]:
    """Recruiting trials for each term (in order), de-duplicated."""
    own = client is None
    client = client or httpx.AsyncClient(headers={"User-Agent": "TrialMatch (Columbia class project)"})
    try:
        seen, trials = set(), []
        for term in [t for t in terms if t.strip()][:2]:
            for study in await _get(search_params(term, origin), client):
                t = trial_from_study(study, location, origin=origin)
                if t and t.nct_id not in seen:
                    seen.add(t.nct_id)
                    trials.append(t)
        return trials
    finally:
        if own:
            await client.aclose()


# ---------------------------------------------------------------------------
# Snapshot fallback
# ---------------------------------------------------------------------------

def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def search_snapshot(terms: list[str], path: Path = SNAPSHOT) -> list[Trial]:
    """Trials in the saved snapshot whose conditions or title share words with the terms,
    best overlap first."""
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    want = set().union(*(_words(t) for t in terms)) if terms else set()
    scored = []
    for d in data.get("trials", []):
        t = Trial.model_validate({**d, "source": "snapshot"})
        overlap = len(want & _words(" ".join(t.conditions) + " " + t.title))
        if overlap:
            scored.append((-overlap, len(scored), t))
    return [t for *_, t in sorted(scored)]


async def search(terms: list[str], location: str = "",
                 origin: tuple[float, float] | None = None) -> tuple[list[Trial], str]:
    """(trials, note). Nearby trials first; if fewer than MIN_NEARBY are near the patient, trials
    from anywhere are added after them. note is '' for live results, else why the snapshot was used."""
    try:
        trials = await search_live(terms, location, origin=origin)
        if origin is not None and len(trials) < MIN_NEARBY:
            seen = {t.nct_id for t in trials}
            trials += [t for t in await search_live(terms, location) if t.nct_id not in seen]
        return trials, ""
    except RuntimeError as e:
        return search_snapshot(terms), f"Live search unavailable ({str(e)[:120]}); showing saved trials."
