"""Where the follow-up round helps: re-reads saved eval results, makes no model calls.

For every paired B/C run (runs 4, 5 and 6, three repeats each) it reports how much of the A-B gap
C closes, overall and for patients whose simulated patient could answer at least one question,
and lists every pair whose verdict changed with the answer that changed it.

    uv run python evals/analyze_followup.py
"""

import collections
import json
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
RUNS = {"run 4": "eval-20261207-200200.json", "run 5": "eval-20261207-215112.json",
        "run 6": "eval-20261207-214427.json"}


def key(r: dict) -> tuple[str, str]:
    return r["patient_id"], r["nct_id"]


def closed(a: float, b: float, c: float) -> float:
    return (c - b) / (a - b) if a != b else 0.0


def main() -> None:
    totals = {"all": [0, 0, 0, 0], "answered": [0, 0, 0, 0]}   # pairs, A right, B right, C right
    asked = answered = patient_runs = with_answer = with_change = 0
    flips = []
    for name, file in RUNS.items():
        data = json.loads((RESULTS / file).read_text())
        for i, rep in enumerate(data["rows"], 1):
            a_by = {key(r): r for r in rep["A"]}
            b_by = {key(r): r for r in rep["B"]}
            by_patient = collections.defaultdict(list)
            for r in rep["C"]:
                by_patient[r["patient_id"]].append(r)
            for rows in by_patient.values():
                patient_runs += 1
                asked += rows[0]["questions"]
                answered += rows[0]["answered"]
                has_answer = rows[0]["answered"] > 0
                with_answer += has_answer
                changed = False
                for c in rows:
                    a, b = a_by[key(c)], b_by[key(c)]
                    for bucket in ["all"] + (["answered"] if has_answer else []):
                        t = totals[bucket]
                        t[0] += 1
                        t[1] += a["correct"]
                        t[2] += b["correct"]
                        t[3] += c["correct"]
                    if b["status"] != c["status"]:
                        changed = True
                        flips.append((name, i, c, b))
                with_change += changed

    print(f"Questions asked {asked}, answerable from the record {answered} ({answered / asked:.0%})")
    print(f"Patient-runs {patient_runs}, with at least one answer {with_answer}, "
          f"with a verdict change {with_change}")
    for bucket, (n, a, b, c) in totals.items():
        print(f"{bucket:>9}: {n} pairs  A {a / n:.3f}  B {b / n:.3f}  C {c / n:.3f}  "
              f"gap closed {closed(a, b, c):.0%}")

    kinds = collections.Counter(("fixed" if c["correct"] else "broken" if b["correct"] else "still wrong",
                                 b["status"], c["status"]) for _, _, c, b in flips)
    print("\nVerdict changes B -> C:")
    for (kind, before, after), n in kinds.most_common():
        print(f"  {n:>3}  {kind}: {before} -> {after}")

    print("\nEach pair that changed, with the answer and the failing criterion:")
    seen = collections.Counter(key(c) for _, _, c, _ in flips)
    shown = set()
    for _, _, c, b in flips:
        if key(c) in shown:
            continue
        shown.add(key(c))
        verdict = "fixed" if c["correct"] else "broken" if b["correct"] else "still wrong"
        print(f"\n  {c['patient_id']} / {c['nct_id']}  gold {c['gold']}  {b['status']} -> {c['status']}  "
              f"({verdict}, {seen[key(c)]} of 9 runs)")
        for ans in c["answers"]:
            print(f"    answer: {ans[:200]}")
        for f in c["fails"]:
            print(f"    fails:  {f[:200]}")


if __name__ == "__main__":
    main()
