"""Dynamic reasoning effort: code picks how hard the Matcher thinks, per trial.

Model reasoning is most of TrialMatch's output tokens (eval run 4: Matchers averaged 1.5k input and
3.0k output tokens). Short lists of plain, categorical criteria ("Pregnant", "Signed consent") don't
need it; numbers, scales, time windows and "any of the following" options do. So:

  low       <= 10 criteria and at most 2 "complex" ones
  default   everything else: send nothing and let the model decide

A criterion is complex if it has a number with a unit or comparison, a clinical scale or lab name,
a time window, a numeric range, or nested options. Version 1 used three levels (low / medium / high);
evals 5 and 6 showed forcing "high" cost accuracy and saved nothing, so heavy trials now get the model's
default. Version 2's first classifier missed many numeric criteria ("150 µmol/l", "NYHA 3-4", "prior to
visit 1"); this one is stricter, so fewer trials run at low effort (evals/LOG.md, run 9).

Set TRIALMATCH_EFFORT to override for experiments: "dynamic" (default), "default" (send nothing:
the model's own default), or a fixed "low" / "medium" / "high".
"""

import os
import re

from trialmatch.schemas import Trial

LEVELS = ("low", "medium", "high")
LOW_MAX_CRITERIA = 10
LOW_MAX_COMPLEX = 2

_UNITS = (r"%|mg|mcg|µg|ug|g/dl|g/l|mg/dl|mmol|µmol|umol|mol/l|ml/min|ml|kg/m2|kg|lbs?|pounds|cm|mm|mmhg|mm\s*hg|"
          r"bpm|iu|u/l|cells|/µl|/ul|/mm3|x\s*10|×\s*10|x\s*uln|uln|degrees?|°|years?|yrs?|months?|weeks?|days?|"
          r"hours?|minutes?")
_COMPLEX = re.compile(
    rf"[<>≤≥]=?\s*\d"                                              # comparisons
    rf"|\d\s*(?:{_UNITS})(?![a-z])"                                # numbers with units
    r"|\b\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+"                         # ranges: 10-40, 7.0 to 10.5, NYHA 3-4
    r"|\b(?:nyha|ecog|karnofsky|kps|stage|grade|class|score|bmi|hba1c|a1c|egfr|gfr|creatinine|bilirubin|"
    r"alt|ast|platelets?|hemoglobin|haemoglobin|lvef|ejection fraction|inr|anc|wbc|iqr|cobb)\b"
    r"|\b(?:within|prior to|before|after|since|preceding|following|in the (?:past|last))\b"
    r"|\b(?:any|one|all|at least one|either|none) of the following\b|; ",   # nested options ("; " joins sub-bullets)
    re.I,
)


def complex_criteria(trial: Trial) -> int:
    return sum(bool(_COMPLEX.search(text)) for _, _, text in trial.numbered_criteria())


numeric_criteria = complex_criteria  # name used by eval scripts and earlier log entries


def effort_for(trial: Trial) -> tuple[str | None, str]:
    """(effort to send, or None for the model default; a short reason shown on the page and in evals)."""
    mode = os.environ.get("TRIALMATCH_EFFORT", "dynamic").lower()
    if mode == "default":
        return None, "model default"
    if mode in LEVELS:
        return mode, f"fixed {mode}"
    n, hard = len(trial.inclusion) + len(trial.exclusion), complex_criteria(trial)
    why = f"{n} criteria, {hard} with numbers, scales, time windows or options"
    if n <= LOW_MAX_CRITERIA and hard <= LOW_MAX_COMPLEX:
        return "low", why
    return None, why


def fixed_effort(role: str) -> str | None:
    """Intake and the Question writer extract and phrase; the Checker re-reads a few decisive labels.
    These levels were chosen by judgment and are not separately evaluated (evals/LOG.md).
    TRIALMATCH_EFFORT=default sends nothing."""
    if os.environ.get("TRIALMATCH_EFFORT", "dynamic").lower() == "default":
        return None
    return {"intake": "low", "questions": "low", "checker": "medium"}.get(role)
