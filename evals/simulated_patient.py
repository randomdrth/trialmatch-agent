"""A stand-in for the user in the eval: answers follow-up questions from the full TREC note only.

It only knows what the full note says, so condition C measures how much the follow-up round
recovers of what the short note left out. It never invents facts: anything the note doesn't say
is answered "Not stated in the record."
"""

from agents import Agent, Runner, function_tool
from pydantic import BaseModel, Field

from trialmatch.agents import _settings, litellm_model
from trialmatch.pipeline import Answer

NOT_STATED = "Not stated in the record."

INSTRUCTIONS = f"""\
Your role: Simulated patient.

You answer follow-up questions about a patient using ONLY the patient record you are given.
Answer each question in one short sentence with the exact facts and numbers from the record.
If the record does not say, answer exactly: "{NOT_STATED}"
Never guess, infer, or add facts. Then call submit_answers once, with one answer per question,
copying each question exactly."""


class PatientAnswers(BaseModel):
    answers: list[Answer] = Field(description="One per question, in order.")


@function_tool
def submit_answers(answers: PatientAnswers) -> str:
    """Submit one answer per question. Call exactly once."""
    return answers.model_dump_json()


def build_patient(model_for=litellm_model) -> Agent:
    return Agent(name="Simulated patient", instructions=INSTRUCTIONS, model=model_for("patient"),
                 model_settings=_settings(), tools=[submit_answers],
                 tool_use_behavior={"stop_at_tool_names": ["submit_answers"]}, reset_tool_choice=False)


async def answer(agent: Agent, full_note: str, questions: list[str]) -> list[Answer]:
    prompt = f"Patient record:\n\"\"\"\n{full_note}\n\"\"\"\n\nQuestions:\n" + "\n".join(f"- {q}" for q in questions)
    result = await Runner.run(agent, prompt, max_turns=3)
    try:
        got = PatientAnswers.model_validate_json(result.final_output).answers
    except Exception:  # noqa: BLE001
        return []
    asked = set(questions)
    return [a for a in got if a.question in asked and a.answer.strip() and a.answer.strip() != NOT_STATED]
