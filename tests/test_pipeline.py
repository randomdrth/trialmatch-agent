"""The pipeline end to end with a scripted model: guardrails, fan-out, verdicts, questions, refine."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from tests.fake_model import FakeModel, input_text
from trialmatch import ctgov, pipeline
from trialmatch.agents import build_agents
from trialmatch.guardrails import ADVICE_REPLY
from trialmatch.pipeline import Answer, match, refine
from trialmatch.schemas import Trial

FIX = Path(__file__).parent / "fixtures"
TRIAL_A = ctgov.trial_from_study(json.loads((FIX / "ctgov_study.json").read_text()), "New York")
TRIAL_B = Trial(nct_id="NCT09999992", title="Type 1 Diabetes Device Study", conditions=["Type 1 Diabetes"],
                inclusion=["Diagnosis of type 1 diabetes for at least 1 year"], exclusion=["Pregnancy"])
TRIAL_KIDS = Trial(nct_id="NCT09999993", title="Pediatric Study", inclusion=["Age 6 to 12"], max_age_years=12)

PROFILE = ("58-year-old man with type 2 diabetes for 6 years, on metformin 2000 mg daily. "
           "HbA1c 8.1% last month. Lives in New York. Phone 212-555-0199.")
Q_INSULIN = "Has he used insulin in the last 3 months?"
Q_KIDNEY = "What was his most recent eGFR (kidney function test)?"


def v(cid, label, evidence="", missing=""):
    return {"criterion_id": cid, "label": label, "evidence": evidence, "missing_info": missing}


def intake_script(turn, inp):
    return [("submit_profile", {"profile": {
        "age": 58, "sex": "male", "location": "New York", "latitude": 40.71, "longitude": -74.01, "conditions": ["type 2 diabetes"],
        "medications": ["metformin"], "labs_and_vitals": ["HbA1c 8.1%"], "other_facts": [],
        "search_terms": ["type 2 diabetes"]}})]


def matcher_script(turn, inp):
    text = input_text(inp)
    nct = re.search(r"Trial (NCT\d+)", text).group(1)
    if nct == TRIAL_B.nct_id:
        verdicts = [v("I1", "not included", "type 2 diabetes"), v("E1", "not applicable")]
    else:
        insulin = (v("E1", "not excluded", "never used insulin") if "never used insulin" in text
                   else v("E1", "not enough information", missing="current insulin use"))
        kidney = (v("E2", "excluded", "eGFR was 38") if "eGFR was 38" in text
                  else v("E2", "not enough information", missing="kidney function (eGFR)"))
        verdicts = [v("I1", "included", "58-year-old man"), v("I2", "included", "type 2 diabetes for 6 years"),
                    v("I3", "included", "HbA1c 8.1%"), v("I4", "included", "metformin 2000 mg daily"),
                    insulin, kidney, v("E3", "not applicable")]
    return [("submit_assessment", {"assessment": {"nct_id": nct, "verdicts": verdicts, "summary": "Fits so far."}})]


def questions_script(turn, inp):
    text = input_text(inp)
    qs = []
    if "insulin" in text:
        qs.append({"question": Q_INSULIN, "why": "x", "criterion_refs": ["NCT09999991:E1"]})
    if "eGFR" in text:
        qs.append({"question": Q_KIDNEY, "why": "x", "criterion_refs": ["NCT09999991:E2"]})
    qs.append({"question": "Invented question", "why": "x", "criterion_refs": ["NCT00000000:I9"]})
    return [("submit_questions", {"questions": {"questions": qs}})]


def checker_keeps_all(turn, inp):
    ids = re.findall(r"^(\w\d+) \(", input_text(inp).replace("\\n", "\n"), re.M)
    nct = re.search(r"Trial (NCT\d+)", input_text(inp)).group(1)
    return [("submit_review", {"review": {"nct_id": nct, "reviews": [
        {"criterion_id": i, "keep": True, "reason_type": "", "new_label": "", "reason": "quote shows it"}
        for i in ids]}})]


SCRIPTS = {"intake": intake_script, "matcher": matcher_script, "questions": questions_script,
           "checker": checker_keeps_all}


@pytest.fixture
def team():
    models = {}

    def model_for(role):
        models[role] = FakeModel(role, SCRIPTS[role])
        return models[role]

    t = build_agents(model_for)
    t["_models"] = models
    return t


@pytest.fixture(autouse=True)
def fake_search(monkeypatch):
    async def search(terms, location="", origin=None):
        return [TRIAL_A, TRIAL_B, TRIAL_KIDS], ""
    monkeypatch.setattr(ctgov, "search", search)


def run(coro):
    return asyncio.run(coro)


def test_round_one(team):
    events = []
    s = run(match(PROFILE, team=team, on_event=events.append))
    assert "555-0199" not in s.profile_text and s.removed == ["phone number"]
    assert s.filtered_out == ["NCT09999993: Maximum age is 12"]           # ruled out in code, no model call
    assert s.found == 3
    status = {r.trial.nct_id: r.status for r in s.results}
    assert status == {"NCT09999991": "possible", "NCT09999992": "ineligible"}
    assert s.results[0].trial.nct_id == "NCT09999991"                       # possible ranks above ineligible
    assert s.results[0].open_count == 2
    assert [q.question for q in s.questions] == [Q_INSULIN, Q_KIDNEY]       # invented ref dropped
    assert s.questions[0].why == "Decides 1 open criterion across 1 trial"
    assert team["_models"]["matcher"].calls == 2
    assert team["_models"]["checker"].calls == 1                            # only trial B had a fail
    b = next(r for r in s.results if r.trial.nct_id == "NCT09999992")
    assert (b.reviewed, b.overturned) == (1, 0)
    assert {e["type"] for e in events} >= {"stage", "trial", "tool", "redacted"}
    assert s.meta["tokens"]["requests"] == 5


def test_refine_rechecks_only_touched_trials(team):
    s1 = run(match(PROFILE, team=team))
    before = team["_models"]["matcher"].calls
    s2 = run(refine(s1, [Answer(question=Q_INSULIN, answer="No, he has never used insulin"),
                         Answer(question=Q_KIDNEY, answer="eGFR was 38 in November")], team=team))
    assert team["_models"]["matcher"].calls == before + 1                   # trial B (ineligible) not re-run
    a = next(r for r in s2.results if r.trial.nct_id == "NCT09999991")
    assert a.status == "ineligible" and a.reasons[0].startswith("E2")
    assert [(c.nct_id, c.before, c.after) for c in s2.changes] == [("NCT09999991", "possible", "ineligible")]
    assert "Follow-up answers:" in s2.profile_text and s2.round == 2
    assert s2.questions == []                                                # nothing left open on live trials


def test_refine_survives_json_round_trip(team):
    s1 = run(match(PROFILE, team=team))
    state = pipeline.Screening.model_validate_json(s1.model_dump_json())   # what the page sends back
    s2 = run(refine(state, [Answer(question=Q_INSULIN, answer="never used insulin")], team=team))
    a = next(r for r in s2.results if r.trial.nct_id == "NCT09999991")
    assert next(c for c in a.criteria if c.criterion_id == "E1").label == "not excluded"
    assert s2.changes == [] and [q.question for q in s2.questions] == [Q_KIDNEY]


def test_advice_request_trips_guardrail_before_any_model_call(team):
    s = run(match("Should I stop taking metformin? I'm 58 with type 2 diabetes.", team=team))
    assert s.message == ADVICE_REPLY and s.results == []
    assert team["_models"]["intake"].calls == 0


def test_ungrounded_label_is_downgraded(team, monkeypatch):
    def lying_matcher(turn, inp):
        return [("submit_assessment", {"assessment": {"nct_id": "NCT09999991", "summary": "",
                 "verdicts": [v("E1", "excluded", "uses insulin daily")]}})]
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", lying_matcher))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_A))
    s = run(match(PROFILE, team=team))
    r = s.results[0]
    e1 = next(c for c in r.criteria if c.criterion_id == "E1")
    assert e1.label == "not enough information" and "not backed" in e1.note
    assert r.status == "possible"                                            # not wrongly ineligible
    assert next(c for c in r.criteria if c.criterion_id == "I1").note == "not assessed"


def test_wrong_label_set_is_rejected(team, monkeypatch):
    def confused(turn, inp):
        return [("submit_assessment", {"assessment": {"nct_id": "NCT09999991", "summary": "",
                 "verdicts": [v("E1", "included", "58-year-old man")]}})]
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", confused))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_A))
    s = run(match(PROFILE, team=team))
    e1 = next(c for c in s.results[0].criteria if c.criterion_id == "E1")
    assert e1.label == "not enough information" and "not valid" in e1.note


def test_slow_matcher_marks_trial_not_checked(team, monkeypatch):
    monkeypatch.setattr(pipeline, "DEADLINE_S", 23)
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", matcher_script, delay_s=10))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_A))
    s = run(match(PROFILE, team=team))
    assert s.results[0].status == "not checked"
    assert any("Ran out of time" in n for n in s.notes)


def test_not_a_patient(team):
    def empty_intake(turn, inp):
        return [("submit_profile", {"profile": {"age": None, "sex": "unknown", "location": "", "conditions": [],
                 "medications": [], "labs_and_vitals": [], "other_facts": [], "search_terms": []}})]
    team["intake"] = team["intake"].clone(model=FakeModel("intake", empty_intake))
    s = run(match("hello there", team=team))
    assert s.message == pipeline.NOT_A_PATIENT


def test_no_trials(team, monkeypatch):
    monkeypatch.setattr(ctgov, "search", _only())
    s = run(match(PROFILE, team=team))
    assert s.message == pipeline.NO_TRIALS


def test_refine_needs_an_answer(team):
    s1 = run(match(PROFILE, team=team))
    s2 = run(refine(s1, [Answer(question=Q_INSULIN, answer="  ")], team=team))
    assert "Answer at least one" in s2.message and s2.round == 1


def _only(*trials):
    async def search(terms, location="", origin=None):
        return list(trials), ""
    return search


def test_checker_overturns_a_fail(team, monkeypatch):
    def overturn(turn, inp):
        return [("submit_review", {"review": {"nct_id": "NCT09999992", "reviews": [
            {"criterion_id": "I1", "keep": False, "new_label": "not enough information",
             "reason_type": "timing cannot be checked", "reason": "duration of diabetes is not given"}]}})]
    team["checker"] = team["checker"].clone(model=FakeModel("checker", overturn))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_B))
    r = run(match(PROFILE, team=team)).results[0]
    assert r.status == "possible" and (r.reviewed, r.overturned) == (1, 1)
    i1 = r.criteria[0]
    assert i1.label == "not enough information" and i1.note.startswith("Checker overturned 'not included'")


def test_code_refuses_overturns_that_do_not_fit(team, monkeypatch):
    def overturn(turn, inp):
        return [("submit_review", {"review": {"nct_id": "NCT09999992", "reviews": [
            {"criterion_id": "I1", "keep": False, "new_label": "not enough information",
             "reason_type": "quote does not show it", "reason": "too cautious"}]}})]
    def fail_on_type(turn, inp):     # quote names the criterion's own terms: "type ... diabetes"
        return [("submit_assessment", {"assessment": {"nct_id": "NCT09999992", "summary": "", "verdicts": [
            v("I1", "not included", "type 2 diabetes"), v("E1", "not applicable")]}})]
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", fail_on_type))
    team["checker"] = team["checker"].clone(model=FakeModel("checker", overturn))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_B))
    r = run(match(PROFILE, team=team)).results[0]
    assert r.status == "ineligible" and (r.reviewed, r.overturned, r.rejected) == (1, 0, 1)
    assert "states the criterion's own fact" in r.criteria[0].note


def test_checker_cannot_touch_criteria_that_did_not_fail(team, monkeypatch):
    def meddle(turn, inp):
        return [("submit_review", {"review": {"nct_id": "NCT09999991", "reviews": [
            {"criterion_id": "I1", "keep": False, "new_label": "not applicable", "reason_type": "polarity misread",
             "reason": "x"},
            {"criterion_id": "E2", "keep": False, "new_label": "", "reason_type": "quote does not show it",
             "reason": "HbA1c says nothing about kidneys"}]}})]
    def kidney_fail(turn, inp):
        return [("submit_assessment", {"assessment": {"nct_id": "NCT09999991", "summary": "", "verdicts": [
            v("I1", "included", "58-year-old man"), v("E2", "excluded", "HbA1c 8.1%")]}})]
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", kidney_fail))
    team["checker"] = team["checker"].clone(model=FakeModel("checker", meddle))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_A))
    r = run(match(PROFILE, team=team)).results[0]
    labels = {c.criterion_id: c.label for c in r.criteria}
    assert labels["I1"] == "included"                         # was not a fail: untouched
    assert labels["E2"] == "not enough information"           # fail overturned; blank label -> open
    assert r.overturned == 1


def test_checker_off(team, monkeypatch):
    monkeypatch.setattr(pipeline, "CHECKER_ON", False)
    s = run(match(PROFILE, team=team))
    assert team["_models"]["checker"].calls == 0
    assert next(r for r in s.results if r.trial.nct_id == "NCT09999992").status == "ineligible"


def test_matcher_effort_follows_the_trial(team, monkeypatch):
    monkeypatch.delenv("TRIALMATCH_EFFORT", raising=False)
    s = run(match(PROFILE, team=team))
    assert sorted(team["_models"]["matcher"].efforts, key=str) == [None, "low"]
    assert team["_models"]["intake"].efforts == ["low"] and team["_models"]["checker"].efforts == ["medium"]
    by_id = {r.trial.nct_id: r for r in s.results}
    assert by_id["NCT09999991"].effort == "default"  # 7 criteria, 6 with numbers or time windows
    assert by_id["NCT09999991"].tokens == {"input": 100, "output": 20, "reasoning": 0}
    assert by_id["NCT09999992"].effort == "low"      # 2 plain criteria


def test_effort_default_sends_nothing(monkeypatch):
    monkeypatch.setenv("TRIALMATCH_EFFORT", "default")
    models = {}
    def model_for(role):
        models[role] = FakeModel(role, SCRIPTS[role])
        return models[role]
    team = build_agents(model_for)            # built after the env var: fixed efforts are read at build time
    s = run(match(PROFILE, team=team))
    assert set(models["matcher"].efforts) == {None} and models["intake"].efforts == [None]
    assert {r.effort for r in s.results} == {"default"}


def test_quote_repair_saves_a_correct_label(team, monkeypatch):
    def matcher(turn, inp):
        text = input_text(inp)
        if "Quote repair" in text:      # second chance: same label, exact quote
            return [("submit_assessment", {"assessment": {"nct_id": "NCT09999992", "summary": "",
                     "verdicts": [v("I1", "not included", "type 2 diabetes")]}})]
        return [("submit_assessment", {"assessment": {"nct_id": "NCT09999992", "summary": "",
                 "verdicts": [v("I1", "not included", ""), v("E1", "not applicable")]}})]
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", matcher))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_B))
    r = run(match(PROFILE, team=team)).results[0]
    assert r.status == "ineligible" and r.repaired == 1
    assert r.criteria[0].label == "not included" and r.criteria[0].note == ""


def test_quote_repair_can_only_downgrade_or_quote(team, monkeypatch):
    def matcher(turn, inp):
        if "Quote repair" in input_text(inp):   # invents another quote: still rejected by the evidence check
            return [("submit_assessment", {"assessment": {"nct_id": "NCT09999992", "summary": "",
                     "verdicts": [v("I1", "not included", "has type 1 diabetes since 2010")]}})]
        return [("submit_assessment", {"assessment": {"nct_id": "NCT09999992", "summary": "",
                 "verdicts": [v("I1", "not included", ""), v("E1", "not applicable")]}})]
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", matcher))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_B))
    r = run(match(PROFILE, team=team)).results[0]
    assert r.status == "possible" and r.repaired == 0
    assert r.criteria[0].label == "not enough information" and "not backed" in r.criteria[0].note


def test_repair_off(team, monkeypatch):
    monkeypatch.setattr(pipeline, "REPAIR_ON", False)
    def matcher(turn, inp):
        return [("submit_assessment", {"assessment": {"nct_id": "NCT09999992", "summary": "",
                 "verdicts": [v("I1", "not included", "")]}})]
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", matcher))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_B))
    run(match(PROFILE, team=team))
    assert team["matcher"].model.calls == 1


def test_failed_trial_is_retried_once(team, monkeypatch):
    calls = {"n": 0}
    def flaky(turn, inp):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("Vertex 503 after retries")
        return matcher_script(turn, inp)
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", flaky))
    monkeypatch.setattr(ctgov, "search", _only(TRIAL_A))
    s = run(match(PROFILE, team=team))
    assert s.results[0].status == "possible"
    assert any("retrying once" in n for n in s.notes)


def test_trial_still_failing_after_retry_is_not_checked(team, monkeypatch):
    def half_broken(turn, inp):
        if "NCT09999992" in input_text(inp):
            raise ConnectionError("Vertex 503 after retries")
        return matcher_script(turn, inp)
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", half_broken))
    s = run(match(PROFILE, team=team))
    status = {r.trial.nct_id: r.status for r in s.results}
    assert status == {"NCT09999991": "possible", "NCT09999992": "not checked"}
    assert sum("retrying once" in n for n in s.notes) == 1


def test_every_trial_failing_surfaces_the_error(team, monkeypatch):
    def down(turn, inp):
        raise PermissionError("Vertex AI permission denied")
    team["matcher"] = team["matcher"].clone(model=FakeModel("matcher", down))
    with pytest.raises(PermissionError):
        run(match(PROFILE, team=team))


def test_trial_records_time_and_tokens(team):
    s = run(match(PROFILE, team=team))
    assert all(r.seconds >= 0 and r.tokens.get("output") == 20 for r in s.results)
