from trialmatch.effort import effort_for, numeric_criteria
from trialmatch.schemas import Trial


def trial(inc, exc=()):
    return Trial(nct_id="NCT1", title="t", inclusion=list(inc), exclusion=list(exc))


def test_numeric_detection():
    t = trial(["HbA1c between 7.0% and 10.5%", "Age 18 or older", "eGFR ≥ 45", "within 3 months of screening",
               "Signed consent", "BMI 30 kg/m2 or more"])
    assert numeric_criteria(t) == 4      # %, ≥ 45, within 3, kg; "Age 18 or older" has no unit


def test_policy(monkeypatch):
    monkeypatch.delenv("TRIALMATCH_EFFORT", raising=False)
    assert effort_for(trial(["Age 18 or older", "Type 2 diabetes"], ["Pregnant"]))[0] == "low"
    assert effort_for(trial([f"criterion {i}" for i in range(15)]))[0] is None      # model default
    labs = [f"value {i} ≥ {i}0 mg" for i in range(3)]
    assert effort_for(trial(labs))[0] is None


def test_overrides(monkeypatch):
    monkeypatch.setenv("TRIALMATCH_EFFORT", "medium")
    assert effort_for(trial(["x"])) == ("medium", "fixed medium")
    monkeypatch.setenv("TRIALMATCH_EFFORT", "default")
    assert effort_for(trial(["x"]))[0] is None
