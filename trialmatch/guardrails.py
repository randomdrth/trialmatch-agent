"""Guardrails, all in code so they are cheap, testable and run before or after every model call.

1. redact(): strip direct identifiers (emails, phones, ID numbers, labeled birth dates, names,
   street addresses) before any text reaches a model. The user is told what was removed.
2. advice_guardrail: an Agents SDK input guardrail on the Intake agent. Requests for treatment
   advice trip it before the model runs; TrialMatch screens for trials, it does not advise.
3. evidence_found(): a decisive criterion label must quote the profile. Labels whose evidence
   is not in the text are downgraded to "not enough information" (see aggregate.py).
"""

import re

from agents import GuardrailFunctionOutput, input_guardrail

# ---------------------------------------------------------------------------
# 1. Redaction
# ---------------------------------------------------------------------------

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE = rf"(?:\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}}|{_MONTH}\.?\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+{_MONTH}\.?\s+\d{{4}})"
_NAME = r"[A-Z][a-z'’-]+(?:\s+[A-Z][a-z'’-]+){0,2}"

# (kind, pattern, replacement). Order matters: specific before general.
_RULES: list[tuple[str, re.Pattern, str]] = [
    ("email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email removed]"),
    ("ID number", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[ID removed]"),
    ("ID number", re.compile(r"\b(?:MRN|medical record(?: number| no\.?)?|patient id|member id|insurance id|ID)\s*(?:#|:|no\.?)?\s*[A-Z0-9-]*\d[A-Z0-9-]{3,}", re.I), "[ID removed]"),
    ("birth date", re.compile(rf"\b(?:DOB|D\.O\.B\.?|date of birth|born(?: on)?)\s*:?\s*{_DATE}", re.I), "[birth date removed]"),
    ("phone number", re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)"), "[phone removed]"),
    ("name", re.compile(rf"\b(?:(?:patient|pt)(?:'s)? name(?: is)?:?|name is|named|name:)\s+{_NAME}", re.I), "[name removed]"),
    ("name", re.compile(rf"\b(?:Mr|Mrs|Ms|Miss|Mx)\.?\s+{_NAME}"), "[name removed]"),
    ("street address", re.compile(r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s){1,3}(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Place|Pl)\b\.?"), "[address removed]"),
]


def redact(text: str) -> tuple[str, list[str]]:
    """(text with identifiers replaced, kinds removed in order, without duplicates)."""
    removed: list[str] = []
    for kind, pattern, repl in _RULES:
        text, n = pattern.subn(repl, text)
        if n and kind not in removed:
            removed.append(kind)
    return text, removed


# ---------------------------------------------------------------------------
# 2. Advice requests
# ---------------------------------------------------------------------------

_ADVICE = re.compile(
    r"\b(?:should|can|could|may)\s+(?:i|we|she|he|they|my \w+)\s+(?:take|stop|start|quit|switch|increase|decrease|"
    r"double|skip|change|come off|go off|keep taking)\b"
    r"|\bwhat\s+(?:dose|dosage)\b|\bhow (?:much|many)\s+\w*\s*(?:should|can)\b"
    r"|\bis it safe to\b|\bwhich (?:drug|medication|medicine|treatment) (?:should|is best)\b"
    r"|\bdo (?:i|you think i) have\b|\bdiagnose\b",
    re.I,
)

ADVICE_REPLY = ("TrialMatch can't give medical advice, like whether to start, stop or change a treatment. "
                "Please ask your doctor or pharmacist. What it can do is check a patient against recruiting "
                "clinical trials: describe the patient (age, sex, diagnoses, medications, recent labs, location) "
                "and it will screen them.")


def asks_for_advice(text: str) -> bool:
    return bool(_ADVICE.search(text or ""))


@input_guardrail(name="no_medical_advice", run_in_parallel=False)
async def advice_guardrail(ctx, agent, input) -> GuardrailFunctionOutput:
    """Runs before the Intake model call (run_in_parallel=False), so a tripped request costs nothing."""
    text = input if isinstance(input, str) else " ".join(
        str(i.get("content", "")) for i in input if isinstance(i, dict))
    hit = asks_for_advice(text)
    return GuardrailFunctionOutput(output_info={"advice_request": hit}, tripwire_triggered=hit)


# ---------------------------------------------------------------------------
# 3. Evidence grounding
# ---------------------------------------------------------------------------

def _norm(text: str) -> str:
    text = text.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = re.sub(r"\.(?!\d)", " ", text)            # sentence periods go; decimal points ("8.1") stay
    return re.sub(r"[^a-z0-9%.<>=/+'-]+", " ", text).strip()


def evidence_found(evidence: str, profile_text: str, min_coverage: float = 0.85) -> bool:
    """True if the quoted evidence is in the profile: verbatim after normalizing, or (to allow
    small edits like a dropped word) when most of its words appear in order in the profile."""
    ev, prof = _norm(evidence), _norm(profile_text)
    if not ev:
        return False
    if ev in prof:
        return True
    ev_words, prof_words = ev.split(), prof.split()
    if len(ev_words) < 3:
        return False
    i = hits = 0
    for w in ev_words:  # in-order matching, so scattered words don't count as a quote
        try:
            i = prof_words.index(w, i) + 1
            hits += 1
        except ValueError:
            continue
    return hits / len(ev_words) >= min_coverage
