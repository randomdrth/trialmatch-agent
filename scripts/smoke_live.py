"""One live screening end to end: real ClinicalTrials.gov, real Gemini. Run from your Mac:

    uv run python scripts/smoke_live.py                  # default profile, both rounds
    uv run python scripts/smoke_live.py --profile "..."  # your own synthetic profile
    uv run python scripts/smoke_live.py --round1          # stop after round 1

Prints a summary and saves the full result to runs/smoke-<time>.json (gitignored) for Claude to read.
Uses synthetic profiles only. Never paste a real patient's details.
"""

import argparse
import asyncio
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trialmatch.pipeline import Answer, match, refine  # noqa: E402

DEFAULT = ("62-year-old woman with type 2 diabetes diagnosed 8 years ago. Takes metformin 1000 mg twice daily. "
           "Most recent HbA1c 8.4% in October 2026. BMI 33. Blood pressure controlled on lisinopril. "
           "No history of heart attack or stroke. Lives in New York, NY.")

# Canned answers for round 2, matched by keyword in the question; anything else gets "Not sure".
CANNED = [("medication", "Only metformin and lisinopril; never on GLP-1 drugs like Ozempic."),
          ("insulin", "No, she has never used insulin."), ("egfr", "eGFR was 71 in October 2026."),
          ("kidney", "eGFR was 71 in October 2026."), ("pregnan", "No, she is post-menopausal."),
          ("heart", "No heart failure."), ("pancrea", "No history of pancreatitis."),
          ("weight", "Weight has been stable for the past year."), ("glp", "She has never taken a GLP-1 drug."),
          ("cancer", "No history of cancer."), ("liver", "No liver disease.")]


def answer_for(question: str) -> str:
    q = question.lower()
    return next((a for k, a in CANNED if k in q), "Not sure.")


def show(s, label: str) -> None:
    print(f"\n=== {label}: {s.meta.get('seconds')} s, tokens {s.meta.get('tokens', {}).get('input')} in / "
          f"{s.meta.get('tokens', {}).get('output')} out, {s.meta.get('tokens', {}).get('requests')} model calls")
    if s.message:
        print("MESSAGE:", s.message)
    if s.removed:
        print("Removed:", ", ".join(s.removed))
    if s.search_note:
        print("Search:", s.search_note)
    if s.profile:
        print("Search terms:", s.profile.search_terms, "| location:", s.profile.location)
    print(f"Ruled out by age/sex in code: {len(s.filtered_out)}")
    for r in s.results:
        labels = {}
        for c in r.criteria:
            labels[c.label] = labels.get(c.label, 0) + 1
        downgraded = sum(bool(c.note) and not c.note.startswith("Checker") for c in r.criteria)
        print(f"- {r.status:16} {r.trial.nct_id} {r.trial.title[:60]}")
        print(f"    {len(r.criteria)} criteria {labels}; downgraded by code: {downgraded}; effort {r.effort}"
              f" ({r.effort_reason}); checker overturned {r.overturned}/{r.reviewed}, refused by code {r.rejected};"
              f" quotes repaired {r.repaired}; {r.seconds} s, {r.tokens.get('output', 0)} output tokens")
        for reason in r.reasons[:2]:
            print(f"    ineligible because {reason}")
    for c in s.changes:
        print(f"CHANGED {c.nct_id}: {c.before} -> {c.after}")
    for q in s.questions:
        print(f"Q: {q.question}  [{q.why}]")
    for n in s.notes:
        print("note:", n)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=DEFAULT)
    ap.add_argument("--round1", action="store_true")
    args = ap.parse_args()

    t0 = time.monotonic()
    s1 = await match(args.profile)
    show(s1, "Round 1")
    out = {"profile": args.profile, "round1": s1.model_dump()}
    if not args.round1 and s1.questions:
        answers = [Answer(question=q.question, answer=answer_for(q.question)) for q in s1.questions]
        for a in answers:
            print(f"A: {a.question} -> {a.answer}")
        s2 = await refine(s1, answers)
        show(s2, "Round 2")
        out["round2"] = s2.model_dump()
    Path("runs").mkdir(exist_ok=True)
    path = Path("runs") / f"smoke-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(out, indent=1, default=str))
    print(f"\nTotal {time.monotonic() - t0:.0f} s. Saved {path}")


if __name__ == "__main__":
    asyncio.run(main())
