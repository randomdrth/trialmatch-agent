"""The agents and their model plumbing (patterns from GridQueue's roles.py).

Each agent ends by calling its submit_* tool: tool_choice="required" makes the model call a
tool every turn, and stop_at_tool_names ends the run at the submit call with that tool's JSON
as the final output. That is the structured output path.

Models come from environment variables, so any agent can be swapped without code changes:
  TRIALMATCH_MODEL                 default for all agents (vertex_ai/gemini-3.5-flash)
  TRIALMATCH_MODEL_INTAKE, _MATCHER, _QUESTIONS, _CHECKER   per-agent overrides
Reasoning effort: the Matcher's is chosen per trial (effort.py); the others are fixed there.
"""

import asyncio
import os
from collections.abc import Callable

import litellm
from agents import Agent, ModelSettings, function_tool, set_tracing_disabled
from openai.types.shared import Reasoning
from agents.extensions.models.litellm_model import LitellmModel
from agents.models.interface import Model
from agents.retry import ModelRetryBackoffSettings, ModelRetrySettings, retry_policies

from trialmatch import prompts
from trialmatch.guardrails import advice_guardrail
from trialmatch.effort import fixed_effort
from trialmatch.schemas import PatientProfile, QuestionSet, Review, TrialAssessment

set_tracing_disabled(True)          # traces default to OpenAI's backend; we're on Vertex
litellm.suppress_debug_info = True

DEFAULT_MODEL = "vertex_ai/gemini-3.5-flash"

# Vertex's shared Gemini capacity answers 429 under bursts: back off and retry, and cap how many
# calls one process has in flight (the Matchers fan out).
MAX_CONCURRENT_MODEL_CALLS = int(os.environ.get("MAX_CONCURRENT_MODEL_CALLS", 4))
MODEL_CALL_TIMEOUT_S = float(os.environ.get("TRIALMATCH_CALL_TIMEOUT_S", 60))
RETRY_STATUSES = (408, 429, 500, 502, 503, 504)


def model_name(role: str) -> str:
    return (os.environ.get(f"TRIALMATCH_MODEL_{role.upper()}") or os.environ.get("TRIALMATCH_MODEL")
            or DEFAULT_MODEL)


def retry_settings() -> ModelRetrySettings:
    return ModelRetrySettings(
        max_retries=4,
        backoff=ModelRetryBackoffSettings(initial_delay=2.0, max_delay=16.0, multiplier=2.0, jitter=True),
        policy=retry_policies.any(retry_policies.http_status(RETRY_STATUSES), retry_policies.network_error(),
                                  retry_policies.retry_after()),
    )


_semaphores: dict[int, asyncio.Semaphore] = {}


def _slot() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()   # one per event loop: tests run several
    return _semaphores.setdefault(id(loop), asyncio.Semaphore(MAX_CONCURRENT_MODEL_CALLS))


class ConcurrencyLimitedModel(Model):
    def __init__(self, inner: Model):
        self.inner = inner

    async def get_response(self, *args, **kwargs):
        async with _slot():
            return await self.inner.get_response(*args, **kwargs)

    def stream_response(self, *args, **kwargs):
        return self.inner.stream_response(*args, **kwargs)


def litellm_model(role: str) -> Model:
    """Vertex (vertex_ai/...) authenticates with gcloud credentials or the Cloud Run service account, so
    no key. Google AI Studio (gemini/...) uses GEMINI_API_KEY: a fallback when Vertex billing is off."""
    name = model_name(role)
    key = os.environ.get("GEMINI_API_KEY") if name.startswith("gemini/") else None
    return ConcurrencyLimitedModel(LitellmModel(model=name, api_key=key or "unused"))


def _extra_args() -> dict:
    args = {"num_retries": 0, "timeout": MODEL_CALL_TIMEOUT_S}   # retries are the SDK's job
    if model_name("matcher").startswith("vertex_ai/"):
        args["vertex_location"] = os.environ.get("VERTEX_LOCATION", "global")  # Gemini 3.5: global only
    return args


def with_effort(settings: ModelSettings, effort: str | None) -> ModelSettings:
    """The same settings with a reasoning effort (LiteLLM maps it to Gemini's thinkingLevel)."""
    return settings if effort is None else settings.resolve(ModelSettings(reasoning=Reasoning(effort=effort)))


def _settings(role: str | None = None) -> ModelSettings:
    return with_effort(ModelSettings(
        tool_choice="required",
        retry=retry_settings(),
        extra_args=_extra_args(),
    ), fixed_effort(role) if role else None)


# ---------------------------------------------------------------------------
# Submit tools: each agent's structured output
# ---------------------------------------------------------------------------

@function_tool
def submit_profile(profile: PatientProfile) -> str:
    """Submit the structured patient profile. Call exactly once."""
    return profile.model_dump_json()


@function_tool
def submit_assessment(assessment: TrialAssessment) -> str:
    """Submit one verdict per criterion id for this trial. Call exactly once."""
    return assessment.model_dump_json()


@function_tool
def submit_questions(questions: QuestionSet) -> str:
    """Submit at most 3 follow-up questions. Call exactly once."""
    return questions.model_dump_json()


@function_tool
def submit_review(review: Review) -> str:
    """Submit one review per failing criterion. Call exactly once."""
    return review.model_dump_json()


SUBMIT_TOOL = {"intake": "submit_profile", "matcher": "submit_assessment", "questions": "submit_questions",
               "checker": "submit_review"}


def build_agents(model_for: Callable[[str], Model] = litellm_model) -> dict[str, Agent]:
    """Tests pass a fake model_for; production uses LiteLLM -> Gemini on Vertex."""
    def agent(role: str, name: str, instructions: str, tool, **extra) -> Agent:
        return Agent(name=name, instructions=instructions, model=model_for(role), model_settings=_settings(role),
                     tools=[tool], tool_use_behavior={"stop_at_tool_names": [SUBMIT_TOOL[role]]},
                     reset_tool_choice=False, **extra)

    return {
        "intake": agent("intake", "Intake", prompts.INTAKE, submit_profile, input_guardrails=[advice_guardrail]),
        "matcher": agent("matcher", "Matcher", prompts.MATCHER, submit_assessment),
        "questions": agent("questions", "Question writer", prompts.QUESTION_WRITER, submit_questions),
        "checker": agent("checker", "Checker", prompts.CHECKER, submit_review),
    }
