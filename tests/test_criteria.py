import json
from pathlib import Path

from trialmatch import criteria
from trialmatch.criteria import cap, parse_criteria, parse_trec

FIX = Path(__file__).parent / "fixtures"


def test_ctgov_bullets_and_sub_bullets():
    text = json.loads((FIX / "ctgov_study.json").read_text())["protocolSection"]["eligibilityModule"]["eligibilityCriteria"]
    inc, exc, dropped = parse_criteria(text)
    assert len(inc) == 4 and inc[0] == "Adults aged 40 to 75 years"
    assert exc[1] == "Any of the following:; eGFR below 45 mL/min/1.73m2; history of pancreatitis"
    assert len(exc) == 3 and dropped == 0


def test_headers_case_and_key_prefix():
    inc, exc, _ = parse_criteria("KEY INCLUSION CRITERIA\n- Age 18+\n- Signed consent\nExclusion criteria:\n- Pregnancy")
    assert inc == ["Age 18+", "Signed consent"] and exc == ["Pregnancy"]


def test_no_headers_is_all_inclusion():
    inc, exc, _ = parse_criteria("* Age 18 or older\n* Able to walk")
    assert inc == ["Age 18 or older", "Able to walk"] and exc == []


def test_wrapped_lines_join_their_item():
    inc, _, _ = parse_criteria("Inclusion Criteria:\n* Age 18 or older and\n  able to give consent\n* BMI over 30")
    assert inc == ["Age 18 or older and able to give consent", "BMI over 30"]


def test_trec_paragraphs():
    for t in json.loads((FIX / "trec_trials.json").read_text()):
        inc, exc, _ = parse_trec(t["inclusion_criteria"], t["exclusion_criteria"])
        assert inc and exc
        assert not any(i.lower().startswith("inclusion criteria") for i in inc)
        assert all(len(i) > 3 for i in inc + exc)


def test_cap_keeps_room_for_exclusions():
    inc, exc, dropped = cap([f"i{n}" for n in range(40)], [f"e{n}" for n in range(10)])
    assert len(inc) + len(exc) == criteria.MAX_ITEMS and len(exc) == 10 and dropped == 20
    inc, exc, _ = cap([f"i{n}" for n in range(40)], [f"e{n}" for n in range(40)])
    assert len(exc) == criteria.MAX_ITEMS // 2


def test_long_item_is_trimmed():
    inc, _, _ = parse_criteria("* " + "x" * 2000)
    assert len(inc[0]) <= criteria.MAX_ITEM_CHARS + 1


def test_every_bullet_indented_is_still_top_level():
    text = "Inclusion Criteria:\n\n  * • Consent given\n  * ECOG 0 or 1\n    * or ECOG 2 with approval\n\nExclusion Criteria:\n\n  * Metastatic disease"
    inc, exc, _ = parse_criteria(text)
    assert inc == ["Consent given", "ECOG 0 or 1; or ECOG 2 with approval"]
    assert exc == ["Metastatic disease"]


def test_markdown_escapes_removed():
    _, exc, _ = parse_criteria("Exclusion Criteria:\n* Adults \\> 60 years\n* BMI \\< 18")
    assert exc == ["Adults > 60 years", "BMI < 18"]


def test_trec_second_cohort_inclusion_inside_exclusion_text_is_dropped():
    exclusion = (": \n\n Unwilling to comply with procedures. \n\n Healthy Subjects \n\n inclusion criteria: \n\n "
                 "Adult males and females. \n\n Ages 18 and over. \n\n ")
    _, exc, _ = parse_trec("inclusion criteria: \n\n Acromegaly diagnosis. \n\n", exclusion)
    assert "Adult males and females." not in exc and "Ages 18 and over." not in exc
    assert exc[0] == "Unwilling to comply with procedures."
