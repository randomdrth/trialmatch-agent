"""Build the eval subset from TrialGPT's copy of the TREC 2021 Clinical Trials track.

Source: github.com/ncbi-nlp/TrialGPT, dataset/trec_2021/ (synthetic patient notes written like
admission notes, with expert labels per patient-trial pair: 2 eligible, 1 excluded, 0 not relevant).
We keep eligible vs excluded only: both are trials the patient is a plausible candidate for, and
telling them apart is exactly the criterion-level judgment TrialMatch makes.

    git clone --depth 1 https://github.com/ncbi-nlp/TrialGPT /tmp/TrialGPT
    uv run python evals/build_subset.py /tmp/TrialGPT --patients 15 --per-label 2
"""

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from trialmatch.criteria import parse_trec  # noqa: E402

OUT = Path(__file__).parent / "data" / "trec2021_subset.json"
SEED = 7
MIN_CRITERIA = 4


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("trialgpt_dir")
    ap.add_argument("--patients", type=int, default=15)
    ap.add_argument("--per-label", type=int, default=2)
    ap.add_argument("--reparse", action="store_true",
                    help="keep the existing patients and trials; only re-parse their criteria (after a parser fix)")
    args = ap.parse_args()

    rows = json.loads((Path(args.trialgpt_dir) / "dataset/trec_2021/retrieved_trials.json").read_text())
    if args.reparse:
        raw = {t["NCTID"]: t for row in rows for label in ("1", "2") for t in row.get(label, [])}
        data = json.loads(OUT.read_text())
        changed = 0
        for p in data["patients"]:
            for t in p["trials"]:
                r = raw[t["nct_id"]]
                inc, exc, dropped = parse_trec(r["inclusion_criteria"], r["exclusion_criteria"])
                changed += (inc, exc) != (t["inclusion"], t["exclusion"])
                t.update(inclusion=inc, exclusion=exc, criteria_dropped=dropped)
        OUT.write_text(json.dumps(data, indent=1))
        print(f"Re-parsed criteria for the same {sum(len(p['trials']) for p in data['patients'])} pairs; {changed} changed.")
        return
    rng = random.Random(SEED)
    rng.shuffle(rows)
    patients = []
    for row in rows:
        pairs = []
        for label, gold in (("2", "eligible"), ("1", "excluded")):
            usable = []
            for t in row.get(label, []):
                inc, exc, dropped = parse_trec(t["inclusion_criteria"], t["exclusion_criteria"])
                if len(inc) + len(exc) >= MIN_CRITERIA:
                    usable.append({"nct_id": t["NCTID"], "title": t["brief_title"], "conditions": t["diseases_list"],
                                   "inclusion": inc, "exclusion": exc, "criteria_dropped": dropped, "gold": gold})
            if len(usable) < args.per_label:
                break
            pairs += rng.sample(usable, args.per_label)
        else:
            patients.append({"patient_id": row["patient_id"], "note": row["patient"].strip(), "trials": pairs})
        if len(patients) == args.patients:
            break

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "source": "TREC 2021 Clinical Trials track via github.com/ncbi-nlp/TrialGPT (dataset/trec_2021)",
        "labels": "eligible = TREC label 2, excluded = TREC label 1", "seed": SEED, "patients": patients}, indent=1))
    n = sum(len(p["trials"]) for p in patients)
    crit = [len(t["inclusion"]) + len(t["exclusion"]) for p in patients for t in p["trials"]]
    print(f"{len(patients)} patients, {n} pairs, criteria per trial median {sorted(crit)[len(crit)//2]}, "
          f"max {max(crit)}. Wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
