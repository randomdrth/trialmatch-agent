"""Dynamic reasoning effort: code picks how hard the Matcher thinks, per trial.

Model reasoning is most of TrialMatch's output tokens (eval run 4: Matchers averaged 1.5k input and
3.0k output tokens). Short, categorical criteria lists ("Age 18 or older", "Pregnant") don't need it;
lab thresholds, time windows and long lists do. So effort follows the criteria:

  low       <= 10 criteria and at most 2 numeric or time-window criteria
  default   everything else: send nothing and let the model decide

Version 1 used three levels (low / medium / high). Eval runs 5 and 6 showed forcing "high" was worse
than the model's default: accuracy on long trials fell from 0.90 to 0.81 and ungrounded labels doubled
(evals/LOG.md). So heavy trials now get the model's own default.

Set TRIALMATCH_EFFORT to override for experiments: "dynamic" (default), "default" (send nothing:
the model's own default), or a fixed "low" / "medium" / "high".
"""

import os
import re

from trialmatch.schemas import Trial

LEVELS = ("low", "medium", "high")

_NUMERIC = re.compile(
    r"[<>≤≥]=?\s*\d|\d\s*(?:%|mg|g/dl|mmol|mL/min|kg|years?|months?|weeks?|days?|hours?|x\s*ULN|ULN|mm\s*Hg|cm)(?![a-z])"
    r"|\bwithin\s+\d|\b(?:at least|no more than|greater than|less than|more than|fewer than)\s+\d",
    re.I,
)


def numeric_criteria(trial: Trial) -> int:
    return sum(bool(_NUMERIC.search(text)) for _, _, text in trial.numbered_criteria())


def effort_for(trial: Trial) -> tuple[str | None, str]:
    """(effort to send, or None for the model default; a short reason shown on the page and in evals)."""
    mode = os.environ.get("TRIALMATCH_EFFORT", "dynamic").lower()
    if mode == "default":
        return None, "model default"
    if mode in LEVELS:
        return mode, f"fixed {mode}"
    n, numeric = len(trial.inclusion) + len(trial.exclusion), numeric_criteria(trial)
    why = f"{n} criteria, {numeric} with numbers or time windows"
    if n <= 10 and numeric <= 2:
        return "low", why
    return None, why


def fixed_effort(role: str) -> str | None:
    """Intake and the Question writer extract and phrase; they never need deep reasoning.
    The Checker re-reads a few decisive labels: medium. TRIALMATCH_EFFORT=default sends nothing."""
    if os.environ.get("TRIALMATCH_EFFORT", "dynamic").lower() == "default":
        return None
    return {"intake": "low", "questions": "low", "checker": "medium"}.get(role)
