"""The TrialMatch pipeline. Code decides the flow; agents make the judgment calls.

Round 1, match():
    redact ─► Intake (input guardrail) ─► search API ─► age/sex prefilter
        ─► Matcher per trial (parallel) ─► evidence check + verdicts (code)
        ─► Question writer ─► Screening (results + up to 3 questions)

Round 2+, refine(): the user's answers are added to the profile, only the trials those
questions touch are re-matched, and the page is told which verdicts changed.

The server keeps no state: the page holds the Screening and sends it back with the answers.
Every step has a time budget inside one deadline, and a late or failed step degrades
(a trial is marked "not checked") rather than failing the request.
"""

import asyncio
import os
import time
from typing import Callable

from agents import Agent, InputGuardrailTripwireTriggered, Runner
from pydantic import BaseModel, ValidationError

from trialmatch import aggregate, ctgov
from trialmatch.agents import build_agents, with_effort
from trialmatch.effort import effort_for
from trialmatch.aggregate import TrialResult
from trialmatch.guardrails import ADVICE_REPLY, asks_for_advice, redact
from trialmatch.prefilter import demographic_mismatch
from trialmatch.recorder import Recorder
from trialmatch.schemas import FollowUpQuestion, PatientProfile, QuestionSet, Review, Trial, TrialAssessment

DEADLINE_S = float(os.environ.get("TRIALMATCH_DEADLINE_S", 150))
INTAKE_MAX_S = 30
SEARCH_MAX_S = 30
QUESTIONS_MAX_S = 25
QUESTIONS_RESERVE_S = 20
CHECKER_MAX_S = 30
CHECKER_ON = os.environ.get("TRIALMATCH_CHECKER", "on").lower() != "off"
REPAIR_ON = os.environ.get("TRIALMATCH_REPAIR", "on").lower() != "off"
REPAIR_MAX_S = 30
MAX_REPAIR_CRITERIA = 12
RETRY_MIN_S = 25           # retry failed trials only if this much of the match budget is left
MAX_TRIALS = int(os.environ.get("TRIALMATCH_MAX_TRIALS", 6))
MAX_PROFILE_CHARS = 4_000
MAX_ANSWER_CHARS = 300
AGENT_TURNS = 3

NOT_A_PATIENT = ("I couldn't find a condition to search for. Describe the patient: age, sex, diagnoses, "
                 "current medications, recent lab results and where they live.")
NO_TRIALS = "No recruiting trials matched this profile. Try a broader condition name or a different location."
DISCLAIMER = "Screening aid only. Eligibility is decided by each trial's study team."

_team: dict[str, Agent] | None = None


def default_team() -> dict[str, Agent]:
    global _team
    if _team is None:
        _team = build_agents()
    return _team


class Answer(BaseModel):
    question: str
    answer: str


class Change(BaseModel):
    nct_id: str
    title: str
    before: str
    after: str


class Screening(BaseModel):
    """Everything the page shows, and everything refine() needs to continue."""
    round: int = 1
    message: str = ""                       # set when the run stopped early (advice request, no trials...)
    disclaimer: str = DISCLAIMER
    profile_text: str = ""                  # redacted profile, plus follow-up answers after round 1
    removed: list[str] = []                 # kinds of identifiers redacted
    profile: PatientProfile | None = None
    search_note: str = ""                   # set when results came from the saved snapshot
    found: int = 0                          # recruiting trials the search returned
    filtered_out: list[str] = []            # trials ruled out by age/sex in code, "NCT...: reason"
    results: list[TrialResult] = []
    questions: list[FollowUpQuestion] = []
    asked: list[str] = []                   # questions already answered, so they are not asked again
    answers: list[Answer] = []
    changes: list[Change] = []
    notes: list[str] = []
    meta: dict = {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse(model: type[BaseModel], output) -> BaseModel | None:
    if isinstance(output, model):
        return output
    if isinstance(output, str):
        try:
            return model.model_validate_json(output)
        except ValidationError:
            return None
    return None


def matcher_input(profile_text: str, trial: Trial) -> str:
    lines = [f"{cid} ({kind}): {text}" for cid, kind, text in trial.numbered_criteria()]
    conditions = ", ".join(trial.conditions) or "not listed"
    return (f"Patient profile:\n\"\"\"\n{profile_text}\n\"\"\"\n\n"
            f"Trial {trial.nct_id}: {trial.title}\nConditions studied: {conditions}\n\n"
            f"Eligibility criteria:\n" + "\n".join(lines) + "\n\n"
            f"Label every id above ({len(lines)} in total), then call submit_assessment with nct_id {trial.nct_id}.")


def repair_input(profile_text: str, trial: Trial, ungrounded) -> str:
    lines = [f"{c.criterion_id} ({c.kind}): {c.text}\n   your label: '{c.label}', your quote: \"{c.evidence}\""
             for c in ungrounded]
    return (f"Patient profile:\n\"\"\"\n{profile_text}\n\"\"\"\n\n"
            f"Trial {trial.nct_id}: {trial.title}\n\n"
            "Quote repair. You gave these criteria a decisive label, but the quote was empty or is not in the "
            "profile word for word, so code could not accept it:\n" + "\n".join(lines) + "\n\n"
            "For each id: keep the label and give one short span copied exactly from the profile that settles it, "
            "or, if no such span exists, change the label to \"not enough information\" with missing_info. "
            f"Call submit_assessment with nct_id {trial.nct_id} and only these ids.")


def checker_input(profile_text: str, trial: Trial, fails) -> str:
    lines = [f"{c.criterion_id} ({c.kind}, labeled '{c.label}'): {c.text}\n   quote: \"{c.evidence}\""
             for c in fails]
    conditions = ", ".join(trial.conditions) or "not listed"
    return (f"Patient profile:\n\"\"\"\n{profile_text}\n\"\"\"\n\n"
            f"Trial {trial.nct_id}: {trial.title}\nConditions studied: {conditions}\n\n"
            f"Failed criteria to review:\n" + "\n".join(lines) + f"\n\nCall submit_review with nct_id {trial.nct_id}.")


def questions_input(profile_text: str, candidates: list[dict], asked: list[str]) -> str:
    lines = [f"- {c['ref']}: missing {c['missing_info']}  (criterion: {c['criterion']})" for c in candidates]
    trials = len({c["ref"].split(":")[0] for c in candidates})
    already = ("\n\nAlready answered (do not ask again):\n- " + "\n- ".join(asked)) if asked else ""
    return (f"Patient profile:\n\"\"\"\n{profile_text}\n\"\"\"\n\n"
            f"Open criteria ({len(candidates)} across {trials} trials):\n" + "\n".join(lines) + already)


class _Clock:
    def __init__(self, deadline_s: float):
        self.start, self.deadline_s = time.monotonic(), deadline_s

    def left(self) -> float:
        return self.deadline_s - (time.monotonic() - self.start)


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

async def _review(team, trial: Trial, profile_text: str, fails, rec: Recorder) -> Review | None:
    """Generator/critic: the Checker re-reads every failed criterion before it can rule the patient out."""
    agent = team["checker"].clone(name=f"Checker {trial.nct_id}")
    try:
        r = await asyncio.wait_for(Runner.run(agent, checker_input(profile_text, trial, fails),
                                              max_turns=AGENT_TURNS, hooks=rec), timeout=CHECKER_MAX_S)
        return _parse(Review, r.final_output)
    except Exception as e:  # noqa: BLE001 -- a failed review keeps the Matcher's labels
        rec.note(agent.name, f"Review did not finish ({type(e).__name__}); kept the Matcher's labels.")
        return None


async def _repair(agent, trial: Trial, profile_text: str, assessment: TrialAssessment, criteria,
                  rec: Recorder) -> tuple[TrialAssessment, int]:
    """One retry for decisive labels whose quote the evidence check rejected: the Matcher may keep the
    label with an exact quote, or downgrade it. The evidence check then runs again on the answers."""
    ungrounded = [c for c in criteria if "not backed by a quote" in c.note][:MAX_REPAIR_CRITERIA]
    if not ungrounded:
        return assessment, 0
    original = {v.criterion_id.strip().upper(): v for v in assessment.verdicts}
    for c in ungrounded:   # show the Matcher its own label, which the check had replaced
        c.label = original[c.criterion_id].label
    try:
        r = await asyncio.wait_for(Runner.run(agent, repair_input(profile_text, trial, ungrounded),
                                              max_turns=AGENT_TURNS, hooks=rec), timeout=REPAIR_MAX_S)
        fixed = _parse(TrialAssessment, r.final_output)
    except Exception as e:  # noqa: BLE001 -- a failed repair keeps the downgrades
        rec.note(agent.name, f"Quote repair did not finish ({type(e).__name__}).")
        fixed = None
    if fixed is None:
        return assessment, 0
    wanted = {c.criterion_id for c in ungrounded}
    merged = dict(original)
    merged.update({v.criterion_id.strip().upper(): v for v in fixed.verdicts
                   if v.criterion_id.strip().upper() in wanted})
    repaired_assessment = assessment.model_copy(update={"verdicts": list(merged.values())})
    after = {c.criterion_id: c for c in aggregate.check_assessment(trial, repaired_assessment, profile_text)}
    saved = sum(after[i].label in aggregate.DECISIVE for i in wanted if i in after)
    return repaired_assessment, saved


async def _review(team, trial: Trial, profile_text: str, fails, rec: Recorder) -> Review | None:
    """Generator/critic: the Checker re-reads every failed criterion before it can rule the patient out."""
    agent = team["checker"].clone(name=f"Checker {trial.nct_id}")
    try:
        r = await asyncio.wait_for(Runner.run(agent, checker_input(profile_text, trial, fails),
                                              max_turns=AGENT_TURNS, hooks=rec), timeout=CHECKER_MAX_S)
        return _parse(Review, r.final_output)
    except Exception as e:  # noqa: BLE001 -- a failed review keeps the Matcher's labels
        rec.note(agent.name, f"Review did not finish ({type(e).__name__}); kept the Matcher's labels.")
        return None


def _add_usage(total: dict, result) -> None:
    u = result.context_wrapper.usage
    details = getattr(u, "output_tokens_details", None)
    total["input"] = total.get("input", 0) + (u.input_tokens or 0)
    total["output"] = total.get("output", 0) + (u.output_tokens or 0)
    total["reasoning"] = total.get("reasoning", 0) + (getattr(details, "reasoning_tokens", 0) or 0)


async def _match_one(team, trial: Trial, profile_text: str, rec: Recorder) -> TrialResult:
    """Matcher -> evidence check -> quote repair (once) -> Checker on fails -> verdict.
    Raises if the Matcher call itself fails, so _match_all can retry the trial."""
    t0 = time.monotonic()
    effort, why = effort_for(trial)
    matcher = team["matcher"]
    agent = matcher.clone(name=f"Matcher {trial.nct_id}", model_settings=with_effort(matcher.model_settings, effort))
    tokens: dict = {}
    result = await Runner.run(agent, matcher_input(profile_text, trial), max_turns=AGENT_TURNS, hooks=rec)
    _add_usage(tokens, result)
    assessment = _parse(TrialAssessment, result.final_output)
    if assessment is None:
        raise ValueError("the Matcher ended without a usable assessment")
    criteria = aggregate.check_assessment(trial, assessment, profile_text)
    repaired = 0
    if REPAIR_ON:
        assessment, repaired = await _repair(agent, trial, profile_text, assessment, criteria, rec)
        criteria = aggregate.check_assessment(trial, assessment, profile_text)
    fails = aggregate.failed(criteria)
    review = await _review(team, trial, profile_text, fails, rec) if fails and CHECKER_ON else None
    tr = aggregate.trial_result(trial, assessment, profile_text, review=review, criteria=criteria)
    tr.effort, tr.effort_reason, tr.repaired = effort or "default", why, repaired
    tr.tokens, tr.seconds = tokens, round(time.monotonic() - t0, 1)
    rec.emit({"type": "trial", "nct_id": trial.nct_id, "title": trial.title, "status": tr.status,
              "open": tr.open_count, "effort": tr.effort, "overturned": tr.overturned})
    return tr


async def _attempt(team, trials: list[Trial], profile_text: str, rec: Recorder, budget_s: float) -> dict:
    """{nct_id: TrialResult | Exception | None (out of time)} for one parallel pass."""
    tasks = {asyncio.create_task(_match_one(team, t, profile_text, rec)): t for t in trials}
    done, pending = await asyncio.wait(tasks, timeout=max(budget_s, 1))
    out: dict = {}
    for task, trial in tasks.items():
        if task in pending:
            task.cancel()
            out[trial.nct_id] = None
        else:
            out[trial.nct_id] = task.exception() or task.result()
    return out


async def _match_all(team, trials: list[Trial], profile_text: str, rec: Recorder, budget_s: float) -> list[TrialResult]:
    """Every trial in parallel (the model wrapper caps concurrent calls). A trial whose Matcher failed
    (an API error after the SDK's own retries, or no usable answer) is retried once if time allows; a
    trial still unchecked is shown as "not checked" rather than failing the whole request."""
    t0 = time.monotonic()
    rec.stage("match", "start", count=len(trials), trials=[{"nct_id": t.nct_id, "title": t.title} for t in trials])
    out = await _attempt(team, trials, profile_text, rec, budget_s)
    failed = [t for t in trials if isinstance(out[t.nct_id], Exception)]
    left = budget_s - (time.monotonic() - t0)
    if failed and left >= RETRY_MIN_S:
        for t in failed:
            e = out[t.nct_id]
            rec.note(f"Matcher {t.nct_id}", f"Failed ({type(e).__name__}: {str(e)[:120]}); retrying once.")
        out.update(await _attempt(team, failed, profile_text, rec, left))
    results, errors = [], []
    for t in trials:
        r = out[t.nct_id]
        if isinstance(r, TrialResult):
            results.append(r)
            continue
        if r is None:
            rec.note(f"Matcher {t.nct_id}", f"Ran out of time ({budget_s:.0f}s budget).")
        else:
            errors.append(r)
            rec.note(f"Matcher {t.nct_id}", f"Failed: {type(r).__name__}: {str(r)[:200]}")
        results.append(aggregate.trial_result(t, None, profile_text))
    if errors and len(errors) == len(trials):
        raise errors[0]   # every Matcher failed the same way (e.g. auth): surface it
    rec.stage("match", "done", statuses={r.trial.nct_id: r.status for r in results})
    return aggregate.rank(results)


async def _questions(team, results: list[TrialResult], asked: list[str], rec: Recorder,
                     budget_s: float, profile_text: str = "") -> list[FollowUpQuestion]:
    candidates = aggregate.question_candidates(results)
    if not candidates or budget_s < 5:
        return []
    rec.stage("questions", "start", candidates=len(candidates))
    try:
        r = await asyncio.wait_for(Runner.run(team["questions"], questions_input(profile_text, candidates, asked),
                                              max_turns=AGENT_TURNS, hooks=rec), timeout=budget_s)
        qs = _parse(QuestionSet, r.final_output)
    except Exception as e:  # noqa: BLE001 -- questions are a bonus; never sink the results
        rec.note("Question writer", f"Did not finish ({type(e).__name__}).")
        qs = None
    out = aggregate.clean_questions(qs.questions if qs else [], results,
                                    asked={aggregate._key(a) for a in asked})
    rec.stage("questions", "done", count=len(out))
    return out


def _finish(s: Screening, rec: Recorder, clock: _Clock) -> Screening:
    s.notes = rec.notes
    s.meta = {"seconds": round(time.monotonic() - clock.start, 1), "tokens": rec.token_summary(),
              "statuses": {r.trial.nct_id: r.status for r in s.results}}
    return s


# ---------------------------------------------------------------------------
# Round 1
# ---------------------------------------------------------------------------

async def match(text: str, team: dict[str, Agent] | None = None,
                on_event: Callable[[dict], None] | None = None) -> Screening:
    team = team or default_team()
    rec, clock = Recorder(on_event), _Clock(DEADLINE_S)
    clean, removed = redact((text or "").strip()[:MAX_PROFILE_CHARS])
    s = Screening(profile_text=clean, removed=removed)
    if removed:
        rec.emit({"type": "redacted", "removed": removed})
    if not clean:
        s.message = NOT_A_PATIENT
        return _finish(s, rec, clock)

    # 1. Intake, behind the advice guardrail.
    rec.stage("intake", "start")
    try:
        r = await asyncio.wait_for(Runner.run(team["intake"], clean, max_turns=AGENT_TURNS, hooks=rec),
                                   timeout=min(INTAKE_MAX_S, clock.left()))
        s.profile = _parse(PatientProfile, r.final_output)
    except InputGuardrailTripwireTriggered:
        rec.stage("intake", "done", guardrail="no_medical_advice")
        s.message = ADVICE_REPLY
        return _finish(s, rec, clock)
    except asyncio.TimeoutError:
        rec.note("Intake", "Reading the profile timed out.")
    rec.stage("intake", "done")
    terms = (s.profile.search_terms or s.profile.conditions[:1]) if s.profile else []
    if not terms:
        s.message = NOT_A_PATIENT
        return _finish(s, rec, clock)

    # 2. Search, then rule out by age and sex in code.
    p = s.profile
    origin = (p.latitude, p.longitude) if p.latitude is not None and p.longitude is not None else None
    rec.stage("search", "start", terms=terms, location=p.location)
    try:
        found, s.search_note = await asyncio.wait_for(ctgov.search(terms, p.location, origin),
                                                      timeout=min(SEARCH_MAX_S, clock.left()))
    except asyncio.TimeoutError:
        found, s.search_note = ctgov.search_snapshot(terms), "Live search timed out; showing saved trials."
    s.found = len(found)
    trials = []
    for t in found:
        why = demographic_mismatch(t, s.profile.age, s.profile.sex)
        if why:
            s.filtered_out.append(f"{t.nct_id}: {why}")
        elif len(trials) < MAX_TRIALS:
            trials.append(t)
    rec.stage("search", "done", found=len(found), kept=len(trials), filtered_out=len(s.filtered_out),
              snapshot=bool(s.search_note))
    if not trials:
        s.message = NO_TRIALS
        return _finish(s, rec, clock)

    # 3. Match every trial in parallel.
    s.results = await _match_all(team, trials, clean, rec, budget_s=clock.left() - QUESTIONS_RESERVE_S)

    # 4. Follow-up questions.
    s.questions = await _questions(team, s.results, [], rec, budget_s=min(QUESTIONS_MAX_S, clock.left() - 2),
                                   profile_text=clean)
    return _finish(s, rec, clock)


# ---------------------------------------------------------------------------
# Round 2+
# ---------------------------------------------------------------------------

async def refine(state: Screening, answers: list[Answer], team: dict[str, Agent] | None = None,
                 on_event: Callable[[dict], None] | None = None) -> Screening:
    """Add the answers to the profile and re-check only the trials the answered questions touch."""
    team = team or default_team()
    rec, clock = Recorder(on_event), _Clock(DEADLINE_S)
    s = state.model_copy(deep=True)
    s.message, s.changes = "", []

    given, removed = [], []
    by_question = {q.question: q for q in s.questions}
    for a in answers:
        text, kinds = redact(a.answer.strip()[:MAX_ANSWER_CHARS])
        removed += [k for k in kinds if k not in removed]
        if text and a.question in by_question:
            given.append(Answer(question=a.question, answer=text))
    if removed:
        s.removed = list(dict.fromkeys(s.removed + removed))
        rec.emit({"type": "redacted", "removed": removed})
    if any(asks_for_advice(a.answer) for a in given):
        s.message = ADVICE_REPLY
        return _finish(s, rec, clock)
    if not given:
        s.message = "Answer at least one question to re-check the trials."
        return _finish(s, rec, clock)

    s.answers += given
    s.asked += [a.question for a in given]
    s.profile_text += ("\n\nFollow-up answers:" if s.round == 1 else "") + "".join(
        f"\nQ: {a.question}\nA: {a.answer}" for a in given)
    touched = aggregate.affected_trials([by_question[a.question] for a in given])
    redo = [r.trial for r in s.results if r.trial.nct_id in touched and r.status != "ineligible"
            or r.status == "not checked"]
    keep = [r for r in s.results if r.trial not in redo]
    before = {r.trial.nct_id: r.status for r in s.results}

    rec.stage("refine", "start", answers=len(given), rechecking=len(redo))
    fresh = await _match_all(team, redo, s.profile_text, rec, budget_s=clock.left() - QUESTIONS_RESERVE_S) if redo else []
    s.results = aggregate.rank(keep + fresh)
    s.changes = [Change(nct_id=r.trial.nct_id, title=r.trial.title, before=before[r.trial.nct_id], after=r.status)
                 for r in fresh if before.get(r.trial.nct_id) != r.status]
    rec.stage("refine", "done", changed=len(s.changes))

    s.questions = await _questions(team, s.results, s.asked, rec, budget_s=min(QUESTIONS_MAX_S, clock.left() - 2),
                                   profile_text=s.profile_text)
    s.round += 1
    return _finish(s, rec, clock)
