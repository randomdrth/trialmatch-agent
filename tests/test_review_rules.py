"""Code-side rules on the Checker's overturns (aggregate.overturn_problem)."""

from trialmatch.aggregate import CriterionResult, overturn_problem, quote_restates
from trialmatch.schemas import Trial

TRIAL = Trial(nct_id="NCT1", title="Endosonography for acute abdominal pain", conditions=["Abdominal Pain"])


def fail(text, evidence="x"):
    return CriterionResult(criterion_id="E1", kind="exclusion", text=text, label="excluded", evidence=evidence)


def test_reason_must_fit_the_criterion():
    assert overturn_problem(fail("Influenza vaccine within 14 days before the first dose"),
                            "timing cannot be checked", TRIAL) is None
    assert overturn_problem(fail("Pregnancy"), "timing cannot be checked", TRIAL) == "the criterion has no time window"
    assert overturn_problem(fail("Women of non-childbearing potential may be enrolled"), "permissive line", TRIAL) is None
    assert overturn_problem(fail("Pregnancy"), "permissive line", TRIAL) is not None
    assert overturn_problem(fail("Unwilling to sign informed consent"), "consent or procedure", TRIAL) is None
    assert overturn_problem(fail("acute abdominal disease"), "condition being studied", TRIAL) is None
    assert overturn_problem(fail("Malignancy"), "condition being studied", TRIAL) is not None
    assert overturn_problem(fail("Malignancy"), "", TRIAL) == "no allowed reason was given"


def test_quote_that_restates_the_criterion_cannot_be_overturned():
    assert quote_restates("Have any prior diagnosis of type 2 diabetes", "type 2 diabetes diagnosed 8 years ago")
    assert quote_restates("Pregnancy", "she is pregnant") is False          # different word form: allowed through
    assert not quote_restates("Have any of the following cardiovascular conditions: unstable angina; MI",
                              "62-year-old woman")
    assert overturn_problem(fail("Type 2 diabetes mellitus", "type 2 diabetes mellitus since 2018"),
                            "quote does not show it", TRIAL) == "the quote states the criterion's own fact"


def test_timing_overturn_refused_when_the_quote_has_a_date():
    # live run, 2026-12-08: ">5 years after prior radiotherapy" with radiation finished March 2026
    crit = fail(">5 years after completion of prior adjuvant whole or partial breast radiotherapy",
                "Lumpectomy and radiation finished in March 2026")
    assert overturn_problem(crit, "timing cannot be checked", TRIAL) == "the quote gives a date, so the timing can be checked"
    undated = fail("Influenza vaccine within 14 days before the first dose", "came to the clinic for her flu shot")
    assert overturn_problem(undated, "timing cannot be checked", TRIAL) is None
