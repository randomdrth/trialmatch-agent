"""From criterion labels to a trial verdict, and from open criteria to follow-up questions.

All deterministic. The Matchers judge single criteria; code combines them, so the same labels
always give the same verdict and the rules can be stated and tested.

Verdict rules:
  - any inclusion "not included" or exclusion "excluded"   -> ineligible
  - else any "not enough information" (an open criterion)   -> possible
  - else                                                      -> likely eligible
A decisive label must quote the profile; if the quote isn't there it is downgraded to
"not enough information" first (guardrails.evidence_found).
"""

import re
from collections import defaultdict

from pydantic import BaseModel

from trialmatch.guardrails import evidence_found
from trialmatch.schemas import (EXCLUSION_LABELS, INCLUSION_LABELS, CriterionVerdict, FollowUpQuestion, Review,
                                Trial, TrialAssessment)

UNKNOWN = "not enough information"
NEGATIVE = {"not included", "excluded"}
DECISIVE = {"included", "not included", "excluded", "not excluded"}
STATUS_ORDER = {"likely eligible": 0, "possible": 1, "ineligible": 2, "not checked": 3}
MAX_QUESTION_CANDIDATES = 60
MAX_QUESTIONS = 3


class CriterionResult(BaseModel):
    criterion_id: str
    kind: str                 # inclusion | exclusion
    text: str
    label: str
    evidence: str = ""
    missing_info: str = ""
    note: str = ""            # why code changed the model's label, if it did


class TrialResult(BaseModel):
    trial: Trial
    status: str               # likely eligible | possible | ineligible | not checked
    summary: str = ""
    criteria: list[CriterionResult] = []
    open_count: int = 0
    reasons: list[str] = []   # the criteria that made it ineligible, short
    effort: str = ""          # reasoning effort the Matcher ran at, and why
    effort_reason: str = ""
    tokens: dict = {}         # this trial's Matcher usage: input, output, reasoning
    reviewed: int = 0         # failed criteria the Checker reviewed
    overturned: int = 0       # ... and overturned


def check_assessment(trial: Trial, assessment: TrialAssessment | None, profile_text: str) -> list[CriterionResult]:
    """Line the model's labels up with the trial's criteria and enforce the rules:
    right label set for the criterion's kind, every criterion covered, evidence quoted."""
    given = {v.criterion_id.strip().upper(): v for v in (assessment.verdicts if assessment else [])}
    out = []
    for cid, kind, text in trial.numbered_criteria():
        v: CriterionVerdict | None = given.get(cid)
        if v is None:
            out.append(CriterionResult(criterion_id=cid, kind=kind, text=text, label=UNKNOWN,
                                       missing_info="", note="not assessed"))
            continue
        label, note = v.label, ""
        allowed = INCLUSION_LABELS if kind == "inclusion" else EXCLUSION_LABELS
        if label not in allowed:
            label, note = UNKNOWN, f"label '{v.label}' is not valid for an {kind} criterion"
        elif label in DECISIVE and not evidence_found(v.evidence, profile_text):
            label, note = UNKNOWN, f"'{v.label}' was not backed by a quote from the profile"
        out.append(CriterionResult(criterion_id=cid, kind=kind, text=text, label=label,
                                   evidence=v.evidence,
                                   missing_info=v.missing_info or (text[:120] if label == UNKNOWN else ""),
                                   note=note))
    return out


def verdict(criteria: list[CriterionResult]) -> tuple[str, int, list[str]]:
    """(status, open criteria count, reasons for ineligible)."""
    reasons = [f"{c.criterion_id}: {c.text[:90]}" for c in criteria if c.label in NEGATIVE]
    open_count = sum(c.label == UNKNOWN for c in criteria)
    if reasons:
        return "ineligible", open_count, reasons
    return ("possible" if open_count else "likely eligible"), open_count, []


def failed(criteria: list[CriterionResult]) -> list[CriterionResult]:
    return [c for c in criteria if c.label in NEGATIVE]


def apply_review(criteria: list[CriterionResult], review: Review | None) -> tuple[int, int]:
    """Let the Checker overturn failed criteria, and nothing else: it can turn a fail into
    "not enough information" or "not applicable", never create a fail or a pass.
    Returns (reviewed, overturned)."""
    if review is None:
        return 0, 0
    fails = {c.criterion_id: c for c in failed(criteria)}
    reviewed = overturned = 0
    for r in review.reviews:
        c = fails.get(r.criterion_id.strip().upper())
        if c is None:
            continue
        reviewed += 1
        if not r.keep:
            new = r.new_label if r.new_label in (UNKNOWN, "not applicable") else UNKNOWN
            c.note = f"Checker overturned '{c.label}': {r.reason}".strip()
            c.label = new
            if new == UNKNOWN and not c.missing_info:
                c.missing_info = c.text[:120]
            overturned += 1
    return reviewed, overturned


def trial_result(trial: Trial, assessment: TrialAssessment | None, profile_text: str,
                 review: Review | None = None, criteria: list[CriterionResult] | None = None) -> TrialResult:
    if assessment is None:
        return TrialResult(trial=trial, status="not checked",
                           summary="This trial could not be checked in time.")
    criteria = criteria if criteria is not None else check_assessment(trial, assessment, profile_text)
    reviewed, overturned = apply_review(criteria, review)
    status, open_count, reasons = verdict(criteria)
    return TrialResult(trial=trial, status=status, summary=assessment.summary, criteria=criteria,
                       open_count=open_count, reasons=reasons, reviewed=reviewed, overturned=overturned)


def rank(results: list[TrialResult]) -> list[TrialResult]:
    return sorted(results, key=lambda r: (STATUS_ORDER.get(r.status, 9), r.open_count))


# ---------------------------------------------------------------------------
# Follow-up questions
# ---------------------------------------------------------------------------

def _key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def question_candidates(results: list[TrialResult]) -> list[dict]:
    """Every open criterion on a trial that is still in play, for the Question writer to merge.
    Grouping is the writer's job: Matchers phrase the same missing fact differently per trial,
    so exact-text grouping (the first version) left every question settling one trial only."""
    out = []
    for r in results:
        if r.status != "possible":
            continue
        for c in r.criteria:
            if c.label == UNKNOWN:
                out.append({"ref": f"{r.trial.nct_id}:{c.criterion_id}", "missing_info": c.missing_info or c.text[:120],
                            "criterion": c.text[:200]})
    return out[:MAX_QUESTION_CANDIDATES]


def clean_questions(questions: list[FollowUpQuestion], results: list[TrialResult],
                    asked: set[str] = frozenset()) -> list[FollowUpQuestion]:
    """Keep questions whose refs point at real open criteria, drop repeats, cap at MAX_QUESTIONS,
    and rewrite `why` from the refs so it is always true."""
    open_refs = {f"{r.trial.nct_id}:{c.criterion_id}" for r in results for c in r.criteria if c.label == UNKNOWN}
    out, seen = [], set(asked)
    for q in questions:
        refs = [ref.strip() for ref in q.criterion_refs if ref.strip() in open_refs]
        k = _key(q.question)
        if not refs or not k or k in seen:
            continue
        seen.add(k)
        trials = {ref.split(":")[0] for ref in refs}
        why = f"Decides {len(refs)} open criteri{'on' if len(refs) == 1 else 'a'} across {len(trials)} trial{'s' if len(trials) != 1 else ''}"
        out.append(FollowUpQuestion(question=q.question.strip(), why=why, criterion_refs=refs))
        if len(out) == MAX_QUESTIONS:
            break
    return out


def affected_trials(questions: list[FollowUpQuestion]) -> set[str]:
    return {ref.split(":")[0] for q in questions for ref in q.criterion_refs}
