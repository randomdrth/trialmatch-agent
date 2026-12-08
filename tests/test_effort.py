from trialmatch.effort import complex_criteria, effort_for
from trialmatch.schemas import Trial


def trial(inc, exc=()):
    return Trial(nct_id="NCT1", title="t", inclusion=list(inc), exclusion=list(exc))


def test_complex_detection_catches_what_v2_missed():
    hard = ["The patient's serum creatinine is higher than 150 µmol/l.", "Cobb angle 10-40 degrees",
            "Decompensated heart failure (define as NYHA 3-4)", "Pituitary radiation at any time prior to visit 1",
            "HbA1c between 7.0% and 10.5%", "eGFR ≥ 45", "Any of the following: stroke; MI",
            "ECOG performance status 0 or 1", "Within 3 months of screening"]
    for text in hard:
        assert complex_criteria(trial([text])) == 1, text


def test_plain_criteria_are_not_complex():
    plain = ["Signed informed consent", "Pregnant or breastfeeding", "Type 1 diabetes", "Able to walk unaided",
             "Ages 18 and over", "History of pancreatitis"]
    assert complex_criteria(trial(plain)) == 0


def test_policy(monkeypatch):
    monkeypatch.delenv("TRIALMATCH_EFFORT", raising=False)
    assert effort_for(trial(["Age 18 or older", "Type 2 diabetes"], ["Pregnant"]))[0] == "low"
    assert effort_for(trial(["Signed consent", "HbA1c 7-10%", "eGFR ≥ 45"], ["Within 90 days of insulin"]))[0] is None
    assert effort_for(trial([f"plain criterion {i}" for i in range(11)]))[0] is None    # too many criteria


def test_overrides(monkeypatch):
    monkeypatch.setenv("TRIALMATCH_EFFORT", "medium")
    assert effort_for(trial(["x"])) == ("medium", "fixed medium")
    monkeypatch.setenv("TRIALMATCH_EFFORT", "default")
    assert effort_for(trial(["x"]))[0] is None
