"""Data passed between the steps.

Model-facing schemas (PatientProfile, TrialAssessment, QuestionSet) are what agents submit
through their submit_* tools. They stay flat (strings, ints, enums, flat lists) because
Gemini's function-calling schema support is narrow.

Trial is internal: code builds it from the API or the TREC files, and the page carries it
between rounds, so it must round-trip through JSON.
"""

from typing import Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------


class Trial(BaseModel):
    nct_id: str
    title: str
    url: str = ""
    conditions: list[str] = []
    inclusion: list[str] = []
    exclusion: list[str] = []
    criteria_dropped: int = 0          # items cut by the per-trial cap
    min_age_years: float | None = None
    max_age_years: float | None = None
    sex: Literal["ALL", "FEMALE", "MALE"] = "ALL"
    healthy_volunteers: bool | None = None
    locations: list[str] = []          # "Facility, City, State", nearest to the patient first, max 3
    nearest_miles: float | None = None # distance to the nearest site, when the patient's location is known
    contact: str = ""                  # central contact name / phone / email
    source: Literal["live", "snapshot", "trec"] = "live"

    def numbered_criteria(self) -> list[tuple[str, str, str]]:
        """[(criterion_id, kind, text)] with ids I1.. and E1.., the form agents see."""
        return ([(f"I{i}", "inclusion", t) for i, t in enumerate(self.inclusion, 1)]
                + [(f"E{i}", "exclusion", t) for i, t in enumerate(self.exclusion, 1)])


# ---------------------------------------------------------------------------
# Agent outputs
# ---------------------------------------------------------------------------


class PatientProfile(BaseModel):
    age: int | None = Field(description="Age in years, or null if not stated.")
    sex: Literal["female", "male", "unknown"]
    location: str = Field(description="City and/or state as given, '' if none.")
    latitude: float | None = Field(default=None, description="Approximate latitude of that city, e.g. 40.71 for "
                                                             "New York City. null if no location.")
    longitude: float | None = Field(default=None, description="Approximate longitude of that city, e.g. -74.01. "
                                                              "null if no location.")
    conditions: list[str] = Field(description="Diagnoses, as stated.")
    medications: list[str] = Field(description="Current medications, as stated.")
    labs_and_vitals: list[str] = Field(description="Lab values and vitals with dates if given, "
                                                   "e.g. 'HbA1c 8.1% (Oct 2026)'.")
    other_facts: list[str] = Field(description="Anything else relevant to eligibility: history, "
                                               "procedures, pregnancy, smoking, prior trials.")
    search_terms: list[str] = Field(description="1-2 condition names to search trials for, most "
                                                "important first, e.g. ['type 2 diabetes'].")


InclusionLabel = Literal["included", "not included"]
ExclusionLabel = Literal["excluded", "not excluded"]
SharedLabel = Literal["not enough information", "not applicable"]
Label = Literal["included", "not included", "excluded", "not excluded",
                "not enough information", "not applicable"]

INCLUSION_LABELS = {"included", "not included", "not enough information", "not applicable"}
EXCLUSION_LABELS = {"excluded", "not excluded", "not enough information", "not applicable"}


class CriterionVerdict(BaseModel):
    criterion_id: str = Field(description="The id given, e.g. 'I3' or 'E7'.")
    label: Label = Field(description="Inclusion criteria: included / not included. Exclusion criteria: "
                                     "excluded / not excluded. Either: not enough information / not applicable.")
    evidence: str = Field(description="Exact words copied from the patient profile that decide the label. "
                                      "'' when the label is not enough information or not applicable.")
    missing_info: str = Field(description="When the label is not enough information: the one fact that would "
                                          "decide it, e.g. 'most recent HbA1c'. Otherwise ''.")


class TrialAssessment(BaseModel):
    nct_id: str
    verdicts: list[CriterionVerdict]
    summary: str = Field(description="One plain sentence on how the patient fits this trial.")


class FollowUpQuestion(BaseModel):
    question: str = Field(description="One plain-language question a caregiver could answer.")
    why: str = Field(description="Short reason, e.g. 'Decides 3 criteria across 2 trials'.")
    criterion_refs: list[str] = Field(description="Criteria it decides, as 'NCT01234567:E4'.")


class QuestionSet(BaseModel):
    questions: list[FollowUpQuestion] = Field(description="At most 3, most impactful first.")


OverturnReason = Literal["timing cannot be checked", "permissive line", "condition being studied",
                         "consent or procedure", "polarity misread", "quote does not show it", ""]


class CriterionReview(BaseModel):
    criterion_id: str = Field(description="The id of a failing criterion you were given.")
    keep: bool = Field(description="true if the quoted evidence clearly shows the patient fails this "
                                   "criterion; false to overturn.")
    reason_type: OverturnReason = Field(default="", description="When keep is false, which of the allowed reasons applies. "
                                                    "'' when keep is true.")
    new_label: Literal["not enough information", "not applicable", ""] = Field(
        description="When keep is false: 'not enough information' if the profile does not settle it, "
                    "'not applicable' if the criterion cannot apply. '' when keep is true.")
    reason: str = Field(description="One short sentence.")


class Review(BaseModel):
    nct_id: str
    reviews: list[CriterionReview] = Field(description="One per failing criterion you were given.")
