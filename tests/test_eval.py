"""The eval harness runs end to end on the fake model (no Vertex)."""

import asyncio

from evals import run_eval
from evals.simulated_patient import build_patient
from tests.fake_model import FakeModel
from tests.test_pipeline import SCRIPTS
from trialmatch.agents import build_agents


def test_short_note():
    assert run_eval.short_note("One. Two two. Three.") == "One. Two two."


def test_correct_rule():
    assert run_eval.correct("eligible", "possible") and run_eval.correct("excluded", "ineligible")
    assert not run_eval.correct("eligible", "not checked") and not run_eval.correct("excluded", "possible")


def test_harness_runs_all_conditions_with_fake_model():
    import json
    patients = json.loads(run_eval.DATA.read_text())["patients"][:1]
    assert len(patients[0]["trials"]) == 4

    def matcher(turn, inp):     # labels nothing decisively: every trial stays "possible"
        return [("submit_assessment", {"assessment": {"nct_id": "x", "verdicts": [], "summary": ""}})]

    def questions(turn, inp):
        return [("submit_questions", {"questions": {"questions": []}})]

    scripts = {**SCRIPTS, "matcher": matcher, "questions": questions}
    team = build_agents(lambda role: FakeModel(role, scripts[role]))
    patient = build_patient(lambda role: None)
    res = asyncio.run(run_eval.run_patient(patients[0], ["A", "B", "C"], team, patient, run_eval.Recorder()))
    assert {k: len(v) for k, v in res.items()} == {"A": 4, "B": 4, "C": 4}
    a = run_eval.summarize(res["A"])
    assert a["pairs"] == 4 and a["accuracy"] == 0.5          # 2 eligible right, 2 excluded missed
    assert run_eval.summarize(res["C"])["questions_asked"] == 0
