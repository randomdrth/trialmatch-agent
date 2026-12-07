"""Cheap checks in code before any model call: age and sex from the structured fields.

Unknown patient age or sex never excludes a trial; the Matchers handle what code can't.
"""

import re

from trialmatch.schemas import Trial

_UNITS = {"year": 1.0, "month": 1 / 12, "week": 1 / 52, "day": 1 / 365, "hour": 1 / 8760, "minute": 1 / 525600}


def parse_age(text: str | None) -> float | None:
    """'18 Years' -> 18.0, '6 Months' -> 0.5, 'N/A' or '' -> None."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([a-z]+)", text or "", re.I)
    if not m:
        return None
    unit = m.group(2).lower().rstrip("s")
    return float(m.group(1)) * _UNITS[unit] if unit in _UNITS else None


def demographic_mismatch(trial: Trial, age: int | None, sex: str) -> str | None:
    """Why the structured fields rule the patient out, or None if they don't."""
    if age is not None:
        if trial.min_age_years is not None and age < trial.min_age_years:
            return f"Minimum age is {trial.min_age_years:g}"
        if trial.max_age_years is not None and age > trial.max_age_years:
            return f"Maximum age is {trial.max_age_years:g}"
    if sex in ("female", "male") and trial.sex != "ALL" and trial.sex.lower() != sex:
        return f"Enrolls {trial.sex.lower()} participants only"
    return None
