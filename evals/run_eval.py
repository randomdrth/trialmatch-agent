"""Offline eval: TrialMatch verdicts vs TREC 2021 expert labels, plus the follow-up experiment.

Conditions (same patients, same trials, no search step):
  A  full note                       the ceiling: everything TREC's annotators saw
  B  short note (first 2 sentences)  what a user might type
  C  short note + one follow-up round, answered by a simulated patient holding the full note

Deterministic check per pair: gold "eligible" is correct if the verdict is likely eligible or
possible; gold "excluded" is correct if the verdict is ineligible. "not checked" is wrong.

    uv run python evals/run_eval.py                       # all 15 patients, A B C
    uv run python evals/run_eval.py --patients 5 --conditions A
    uv run python evals/run_eval.py --conditions A --repeats 3     # pass^3 on A
    TRIALMATCH_EFFORT=default TRIALMATCH_CHECKER=off uv run python evals/run_eval.py   # ablation

Needs Vertex (run on your Mac). Writes evals/results/eval-<time>.json and prints a summary.
"""

import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evals.simulated_patient import answer, build_patient  # noqa: E402
from trialmatch import aggregate, pipeline  # noqa: E402
from trialmatch.agents import build_agents  # noqa: E402
from trialmatch.pipeline import Screening  # noqa: E402
from trialmatch.recorder import Recorder  # noqa: E402
from trialmatch.schemas import Trial  # noqa: E402

DATA = Path(__file__).parent / "data" / "trec2021_subset.json"
RESULTS = Path(__file__).parent / "results"
PATIENT_CONCURRENCY = 3
MATCH_BUDGET_S = 300   # per patient and condition; the app's whole request deadline is 150 s
POSITIVE = {"likely eligible", "possible"}


def short_note(note: str, sentences: int = 2) -> str:
    parts = re.split(r"(?<=[.!?])\s+", note.strip())
    return " ".join(parts[:sentences])


def correct(gold: str, status: str) -> bool:
    return status in POSITIVE if gold == "eligible" else status == "ineligible"


def trials_of(p: dict) -> list[Trial]:
    return [Trial(nct_id=t["nct_id"], title=t["title"], conditions=t["conditions"], inclusion=t["inclusion"],
                  exclusion=t["exclusion"], criteria_dropped=t["criteria_dropped"], source="trec") for t in p["trials"]]


def pair_rows(p: dict, results, extra: dict | None = None) -> list[dict]:
    by_id = {r.trial.nct_id: r for r in results}
    rows = []
    for t in p["trials"]:
        r = by_id[t["nct_id"]]
        rows.append({"patient_id": p["patient_id"], "nct_id": t["nct_id"], "gold": t["gold"], "status": r.status,
                     "correct": correct(t["gold"], r.status), "criteria": len(r.criteria), "open": r.open_count,
                     "downgraded": sum(bool(c.note) and not c.note.startswith("Checker") for c in r.criteria),
                     "effort": r.effort, "reviewed": r.reviewed, "overturned": r.overturned,
                     "rejected": r.rejected, "repaired": r.repaired, "tokens": r.tokens, "seconds": r.seconds,
                     # why it was marked ineligible: the failing criteria with the quoted evidence
                     "fails": [f"{c.criterion_id}: {c.text[:140]} | evidence: {c.evidence[:100]}"
                               for c in r.criteria if c.label in aggregate.NEGATIVE],
                     **(extra or {})})
    return rows


async def run_patient(p: dict, conditions: list[str], team, patient_agent, rec: Recorder) -> dict[str, list[dict]]:
    trials = trials_of(p)
    out: dict[str, list[dict]] = {}

    async def matched(text: str):
        """The app's own path (parallel Matchers, quote repair, Checker, one retry of failed trials)."""
        try:
            return await pipeline._match_all(team, trials, text, rec, budget_s=MATCH_BUDGET_S)
        except Exception:  # noqa: BLE001 -- every Matcher failed: count all as not checked
            return [aggregate.trial_result(t, None, text) for t in trials]

    def settle(text, results):
        return results

    if "A" in conditions:
        out["A"] = pair_rows(p, settle(p["note"], await matched(p["note"])))
    if "B" in conditions or "C" in conditions:
        short = short_note(p["note"])
        b = settle(short, await matched(short))
        if "B" in conditions:
            out["B"] = pair_rows(p, b)
        if "C" in conditions:
            questions = await pipeline._questions(team, aggregate.rank(b), [], rec, budget_s=60, profile_text=short)
            answers = await answer(patient_agent, p["note"], [q.question for q in questions]) if questions else []
            state = Screening(profile_text=short, results=aggregate.rank(b), questions=questions)
            refined = await pipeline.refine(state, answers, team=team) if answers else None
            if refined:   # refine() counts its own tokens; fold them into the eval total
                for agent, t in refined.meta["tokens"]["by_agent"].items():
                    for k in ("input", "output", "requests"):
                        rec.tokens[agent][k] += t[k]
            c = refined.results if refined else b
            out["C"] = pair_rows(p, c, {"questions": len(questions), "answered": len(answers),
                                        "asked": [q.question for q in questions],
                                        "answers": [f"{a.question} -> {a.answer}" for a in answers]})
    return out


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    exc = [r for r in rows if r["gold"] == "excluded"]
    pred_exc = [r for r in rows if r["status"] == "ineligible"]
    tp = sum(r["gold"] == "excluded" for r in pred_exc)
    crit = sum(r["criteria"] for r in rows) or 1
    s = {"pairs": n, "accuracy": round(sum(r["correct"] for r in rows) / n, 3),
         "eligible_correct": f"{sum(r['correct'] for r in rows if r['gold'] == 'eligible')}/{n - len(exc)}",
         "excluded_correct": f"{sum(r['correct'] for r in exc)}/{len(exc)}",
         "excluded_precision": round(tp / len(pred_exc), 3) if pred_exc else None,
         "open_rate": round(sum(r["open"] for r in rows) / crit, 3),
         "downgraded_by_evidence_check": sum(r["downgraded"] for r in rows),
         "not_checked": sum(r["status"] == "not checked" for r in rows),
         "checker_overturned": f"{sum(r.get('overturned', 0) for r in rows)}/{sum(r.get('reviewed', 0) for r in rows)}",
         "checker_rejected_by_code": sum(r.get("rejected", 0) for r in rows),
         "quotes_repaired": sum(r.get("repaired", 0) for r in rows),
         "effort": dict(sorted(__import__("collections").Counter(r.get("effort", "") for r in rows).items())),
         # mean Matcher tokens per trial by effort level: what dynamic effort saves (or doesn't)
         "matcher_tokens_by_effort": {
             e: {**{k: round(sum(r["tokens"].get(k, 0) for r in rs) / len(rs)) for k in ("input", "output", "reasoning")},
                 "seconds": round(sum(r.get("seconds", 0) for r in rs) / len(rs), 1)}
             for e in sorted({r.get("effort", "") for r in rows})
             if (rs := [r for r in rows if r.get("effort", "") == e and r.get("tokens")])}}
    if rows and "questions" in rows[0]:
        per_patient = {r["patient_id"]: (r["questions"], r["answered"]) for r in rows}
        s["questions_asked"] = sum(q for q, _ in per_patient.values())
        s["questions_answered_from_record"] = sum(a for _, a in per_patient.values())
    return s


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patients", type=int, default=15)
    ap.add_argument("--conditions", default="A,B,C")
    ap.add_argument("--repeats", type=int, default=1, help="runs of every condition, for pass@1 and pass^k")
    args = ap.parse_args()
    conditions = [c.strip().upper() for c in args.conditions.split(",") if c.strip()]
    patients = json.loads(DATA.read_text())["patients"][: args.patients]

    team, patient_agent, rec = build_agents(), build_patient(), Recorder()
    sem = asyncio.Semaphore(PATIENT_CONCURRENCY)
    t0 = time.monotonic()
    runs: list[dict[str, list[dict]]] = []
    for k in range(args.repeats):
        done = 0

        async def one(p):
            nonlocal done
            async with sem:
                res = await run_patient(p, conditions, team, patient_agent, rec)
            done += 1
            print(f"  run {k + 1}/{args.repeats}: {done}/{len(patients)} patients ({time.monotonic() - t0:.0f} s)",
                  flush=True)
            return res

        per_patient = await asyncio.gather(*(one(p) for p in patients))
        runs.append({c: [row for res in per_patient for row in res.get(c, [])] for c in conditions})

    report = {"when": dt.datetime.now().isoformat(timespec="seconds"), "patients": len(patients),
              "config": {"effort": os.environ.get("TRIALMATCH_EFFORT", "dynamic"),
                         "checker": "on" if pipeline.CHECKER_ON else "off"},
              "repeats": args.repeats, "seconds": round(time.monotonic() - t0), "tokens": rec.token_summary(),
              "summary": {}, "rows": runs}
    for c in conditions:
        report["summary"][c] = summarize(runs[0][c])
        if args.repeats > 1:
            keys = [(r["patient_id"], r["nct_id"]) for r in runs[0][c]]
            ok = [{(r["patient_id"], r["nct_id"]): r["correct"] for r in run[c]} for run in runs]
            report["summary"][c]["pass@1"] = round(sum(sum(o[key] for o in ok) for key in keys)
                                                   / (len(keys) * len(ok)), 3)
            report["summary"][c][f"pass^{args.repeats}"] = round(sum(all(o[key] for o in ok) for key in keys)
                                                                 / len(keys), 3)
            accs = [summarize(run[c])["accuracy"] for run in runs]
            report["summary"][c]["accuracy_per_run"] = accs
            report["summary"][c]["excluded_correct_per_run"] = [summarize(run[c])["excluded_correct"] for run in runs]
            report["summary"][c]["not_checked_per_run"] = [summarize(run[c])["not_checked"] for run in runs]

    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"eval-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(report, indent=1))
    names = {"A": "A full note", "B": "B short note", "C": "C short + follow-up"}
    print(f"\nConfig: {report['config']}")
    print(f"{len(patients)} patients, {report['seconds']} s, tokens {report['tokens']['input']:,} in / "
          f"{report['tokens']['output']:,} out")
    for c, s in report["summary"].items():
        print(f"{names[c]:22} " + "  ".join(f"{k}={v}" for k, v in s.items()))
    print(f"Saved {path}")


if __name__ == "__main__":
    asyncio.run(main())
