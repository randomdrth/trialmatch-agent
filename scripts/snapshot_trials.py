"""Save recruiting trials for the demo conditions to data/trials_snapshot.json.

The app falls back to this file when ClinicalTrials.gov is unreachable. Run it from a machine
that can reach the API (Claude's build shell cannot):

    uv run python scripts/snapshot_trials.py
"""

import asyncio
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trialmatch.ctgov import SNAPSHOT, search_live  # noqa: E402

NYC = (40.71, -74.01)
DEMO = [  # (condition, location, coordinates): the example patients on the page, plus a couple more
    ("type 2 diabetes", "New York", NYC),
    ("breast cancer", "New York", NYC),
    ("heart failure", "Brooklyn", (40.68, -73.94)),
    ("asthma", "New York", NYC),
    ("major depressive disorder", "New York", NYC),
]


async def main() -> None:
    trials, seen, counts = [], set(), {}
    for term, where, origin in DEMO:
        found = await search_live([term], where, origin=origin)
        counts[term] = len(found)
        for t in found:
            if t.nct_id not in seen:
                seen.add(t.nct_id)
                trials.append(t.model_dump(exclude={"source"}))
    SNAPSHOT.parent.mkdir(exist_ok=True)
    SNAPSHOT.write_text(json.dumps({"saved_at": dt.date.today().isoformat(), "trials": trials}, indent=1))
    crit = [len(t["inclusion"]) + len(t["exclusion"]) for t in trials]
    print(f"Saved {len(trials)} trials to {SNAPSHOT}")
    for term, n in counts.items():
        print(f"  {term}: {n}")
    if crit:
        print(f"Criteria per trial: min {min(crit)}, median {sorted(crit)[len(crit)//2]}, max {max(crit)}; "
              f"{sum(t['criteria_dropped'] > 0 for t in trials)} trials hit the {30}-item cap")


if __name__ == "__main__":
    asyncio.run(main())
