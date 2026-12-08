from trialmatch.guardrails import asks_for_advice, evidence_found, redact


def test_redacts_identifiers_and_reports_kinds():
    text = ("Patient name: Maria Lopez, DOB 03/14/1966, MRN 00123456. Call 212-555-0199 or "
            "maria@example.com. Lives at 120 West End Avenue. 58-year-old woman with type 2 diabetes.")
    clean, removed = redact(text)
    for gone in ("Maria", "Lopez", "03/14/1966", "00123456", "555-0199", "example.com", "West End"):
        assert gone not in clean
    assert "58-year-old woman with type 2 diabetes" in clean
    assert set(removed) == {"name", "birth date", "ID number", "phone number", "email address", "street address"}


def test_keeps_clinical_numbers_and_dates():
    text = "HbA1c 8.1% on 10/02/2026, eGFR 62, BP 138/86, on metformin 1000 mg twice daily since 2019."
    clean, removed = redact(text)
    assert clean == text and removed == []


def test_honorific_names():
    clean, removed = redact("Mrs. Okafor is a 61-year-old with heart failure.")
    assert "Okafor" not in clean and removed == ["name"]


def test_advice_requests():
    assert asks_for_advice("Should I stop taking metformin before the trial?")
    assert asks_for_advice("what dose of insulin is right for me")
    assert asks_for_advice("Is it safe to take ibuprofen with lisinopril?")
    assert not asks_for_advice("58-year-old man with type 2 diabetes on metformin, HbA1c 8.1%")
    assert not asks_for_advice("She stopped taking insulin in 2024.")


def test_evidence_found():
    profile = "58-year-old man with type 2 diabetes for 6 years. HbA1c 8.1% last month. No history of pancreatitis."
    assert evidence_found("HbA1c 8.1%", profile)
    assert evidence_found("58-year-old  MAN", profile)
    assert evidence_found("no history of pancreatitis", profile)
    assert evidence_found("type 2 diabetes for six years", profile) is False   # changed a word in a short quote
    assert evidence_found("diabetes for 6 years HbA1c 8.1%", profile)          # punctuation differs
    assert not evidence_found("HbA1c 7.2%", profile)
    assert not evidence_found("", profile)
    assert not evidence_found("history of insulin use and pancreatitis", profile)
