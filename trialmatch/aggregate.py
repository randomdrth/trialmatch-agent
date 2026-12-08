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
    rejected: int = 0         # overturns code refused (reason did not fit the criterion)
    repaired: int = 0         # decisive labels saved by the one quote-repair round
    seconds: float = 0.0      # Matcher time for this trial (incl. repair and review)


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


_STOP = {"with", "have", "has", "that", "this", "from", "which", "their", "patients", "patient", "subjects",
         "subject", "participants", "history", "diagnosis", "known", "current", "currently", "prior", "other",
         "than", "more", "less", "must", "will", "been", "being", "any", "within", "following", "including"}
_TIMING = re.compile(r"\b(?:within|prior|before|after|since|preceding|following|past|last|recent|recently|"
                     r"days?|weeks?|months?|years?|hours?)\b", re.I)
_DATED = re.compile(r"\b(?:19|20)\d{2}\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b|"
                    r"\b\d+\s*(?:days?|weeks?|months?|years?)\s+ago\b|\b(?:last|this)\s+(?:week|month|year)\b", re.I)
_PERMISSIVE = re.compile(r"\b(?:may|allowed|permitted|can be|acceptable|is eligible|are eligible)\b", re.I)
_PROCEDURE = re.compile(r"\b(?:consent|willing|willingness|able to|ability to|comply|compliance|procedures?|"
                        r"follow-up|visits?|sign|signed|agree)\b", re.I)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 4 and w not in _STOP}


def quote_restates(criterion: str, quote: str) -> bool:
    """True when the quote carries the criterion's own key terms: a fail like 'Have type 2 diabetes'
    with the quote 'type 2 diabetes' is not something "the quote does not show"."""
    crit, q = _words(criterion), _words(quote)
    hits = crit & q
    return len(hits) >= 2 and len(hits) / max(len(crit), 1) >= 0.5 or (len(crit) == 1 and crit <= q)


def overturn_problem(c: CriterionResult, reason: str, trial: Trial | None) -> str | None:
    """Why code refuses the Checker's overturn, or None if the reason fits the criterion text."""
    if reason == "timing cannot be checked" and not _TIMING.search(c.text):
        return "the criterion has no time window"
    if reason == "timing cannot be checked" and _DATED.search(c.evidence):
        return "the quote gives a date, so the timing can be checked"
    if reason == "permissive line" and not _PERMISSIVE.search(c.text):
        return "the criterion does not permit anything"
    if reason == "consent or procedure" and not _PROCEDURE.search(c.text):
        return "the criterion is not about consent or study procedures"
    if reason == "condition being studied":
        studied = _words(" ".join((trial.conditions if trial else [])) + " " + (trial.title if trial else ""))
        if not (_words(c.text) & studied):
            return "the criterion shares nothing with the studied condition"
    if reason in ("quote does not show it", "polarity misread") and quote_restates(c.text, c.evidence):
        return "the quote states the criterion's own fact"
    if reason not in ("timing cannot be checked", "permissive line", "condition being studied",
                      "consent or procedure", "polarity misread", "quote does not show it"):
        return "no allowed reason was given"
    return None


def apply_review(criteria: list[CriterionResult], review: Review | None,
                 trial: Trial | None = None) -> tuple[int, int, int]:
    """Let the Checker overturn failed criteria, and nothing else: a fail can become "not enough
    information" or "not applicable"; it can never create a fail or a pass. Each overturn must name an
    allowed reason that fits the criterion's text, or code keeps the fail.
    Returns (reviewed, overturned, rejected)."""
    if review is None:
        return 0, 0, 0
    fails = {c.criterion_id: c for c in failed(criteria)}
    reviewed = overturned = rejected = 0
    for r in review.reviews:
        c = fails.get(r.criterion_id.strip().upper())
        if c is None:
            continue
        reviewed += 1
        if r.keep:
            continue
        problem = overturn_problem(c, r.reason_type, trial)
        if problem:
            c.note = f"Checker overturn refused by code ({r.reason_type or 'no reason'}: {problem})."
            rejected += 1
            continue
        new = r.new_label if r.new_label in (UNKNOWN, "not applicable") else UNKNOWN
        c.note = f"Checker overturned '{c.label}' ({r.reason_type}): {r.reason}".strip()
        c.label = new
        if new == UNKNOWN and not c.missing_info:
            c.missing_info = c.text[:120]
        overturned += 1
    return reviewed, overturned, rejected


def trial_result(trial: Trial, assessment: TrialAssessment | None, profile_text: str,
                 review: Review | None = None, criteria: list[CriterionResult] | None = None) -> TrialResult:
    if assessment is None:
        return TrialResult(trial=trial, status="not checked",
                           summary="This trial could not be checked in time.")
    criteria = criteria if criteria is not None else check_assessment(trial, assessment, profile_text)
    reviewed, overturned, rejected = apply_review(criteria, review, trial)
    status, open_count, reasons = verdict(criteria)
    return TrialResult(trial=trial, status=status, summary=assessment.summary, criteria=criteria,
                       open_count=open_count, reasons=reasons, reviewed=reviewed, overturned=overturned,
                       rejected=rejected)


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
