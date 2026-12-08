"""Why does a search return few trials? Prints raw API counts with and without the location filter.

    uv run python scripts/diag_search.py "type 2 diabetes" "asthma"
"""

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from trialmatch.ctgov import API, search_params, trial_from_study  # noqa: E402

for term in sys.argv[1:] or ["type 2 diabetes", "asthma"]:
    for where, origin in (("New York", (40.71, -74.01)), ("", None)):
        params = {**search_params(term, origin), "countTotal": "true"}
        r = httpx.get(API, params=params, timeout=20)
        data = r.json()
        studies = data.get("studies") or []
        parsed = [trial_from_study(s, where, origin=origin) for s in studies]
        statuses = {}
        for s in studies:
            st = s.get("protocolSection", {}).get("statusModule", {}).get("overallStatus")
            statuses[st] = statuses.get(st, 0) + 1
        print(f"{term!r:26} locn={where!r:12} http={r.status_code} total={data.get('totalCount')} "
              f"page={len(studies)} parsed={sum(p is not None for p in parsed)} statuses={statuses}")
        near = [p for p in parsed if p and p.nearest_miles is not None][:3]
        for p in near:
            print(f"    {p.nct_id} nearest site {p.nearest_miles} mi: {p.locations[0]}")
