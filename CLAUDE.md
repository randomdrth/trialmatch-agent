# CLAUDE.md: TrialMatch

Working rules for Claude on this repo. The full build plan is the project doc `claude/BUILD_PLAN.md` (claude.ai project "agentic ai - final project"). Read it before starting a phase.

## What this is

TrialMatch screens a short patient profile against recruiting trials on ClinicalTrials.gov. One Matcher agent per trial labels every inclusion and exclusion criterion in parallel. Code aggregates the labels into likely eligible / possible / ineligible, then asks the 2 or 3 follow-up questions that would change the most verdicts. `/refine` re-checks only the trials the answers touch.

Agentic AI class final project. Solo: Dhruth (UNI sk5694). Due Wed 12/9 11:59pm ET. Graders wait at most 5 minutes per task.

## Stack (copied from GridQueue, github.com/randomdrth/GridQueue)

- Python 3.13, uv (`pyproject.toml` + `uv.lock`), FastAPI, uvicorn
- OpenAI Agents SDK + LiteLLM -> `vertex_ai/gemini-3.5-flash`, `vertex_location=global`, `api_key="unused"`
- httpx for the ClinicalTrials.gov API v2
- Cloud Run buildpack, continuous deploy from GitHub, europe-west1. Vertex auth via the service account. No keys anywhere.

## Concepts we will name (and where they must live)

| Concept | File |
|---|---|
| Structured output | `trialmatch/schemas.py`, submit tools in `trialmatch/agents.py` |
| Guardrails | `trialmatch/guardrails.py` (PHI redaction, SDK input guardrail, evidence check) |
| Parallel fan-out | `trialmatch/pipeline.py` (one Matcher per trial) |
| Offline eval suite | `evals/` (TREC 2021 subset from TrialGPT) |
| Generator/Critic | Checker agent: `trialmatch/agents.py`, `pipeline._review`, `aggregate.apply_review` + `overturn_problem` (can only overturn fails, with a reason code verifies) |
| Dynamic reasoning effort | `trialmatch/effort.py` (per-trial Matcher effort), `agents.with_effort` |
| pass@1 / pass^k | `evals/run_eval.py --repeats` |
| Stretch: hill-climbing write-up | `evals/LOG.md` |

Do not list a concept in the README until it is built and tested.

## Environment limits (Claude's shell)

- Claude's shell reaches GitHub and PyPI only. It cannot reach clinicaltrials.gov or Vertex.
- Claude's venv lives outside the repo: `export UV_CACHE_DIR=$HOME/.uvcache UV_PROJECT_ENVIRONMENT=$HOME/.venv-tm` before any uv command. Never create `.venv` in the repo (it would be Linux binaries in Dhruth's Mac folder).
- So Claude runs offline work only: `uv sync`, `uv run pytest`, scripts on local fixtures.
- Anything live (smoke tests, snapshot pulls, evals) is run by Dhruth in his terminal. Write those scripts so they print a short summary and save JSON under `runs/` or `evals/results/` that Claude can read back.
- Claude does not commit or push. Dhruth does, from his terminal. End each phase with the exact commands to run.

## Commands

```bash
uv sync
uv run pytest                                   # offline, fake model, no network
uv run uvicorn app:app --port 8000              # local server (needs gcloud ADC)
uv run python scripts/smoke_live.py             # Dhruth: live end to end
uv run python scripts/snapshot_trials.py        # Dhruth: refresh data/trials_snapshot.json
uv run python evals/run_eval.py --patients 15   # Dhruth: offline eval vs TREC labels
```

## Design rules

1. Code decides the flow. Agents make judgment calls only. Every agent ends by calling its submit tool (`tool_choice="required"`, `stop_at_tool_names`).
2. Keep schemas flat: strings, ints, enums, flat lists. Gemini's schema support is narrow.
3. Inclusion labels: `included`, `not included`. Exclusion labels: `excluded`, `not excluded`. Shared: `not enough information`, `not applicable`. A label from the wrong set becomes `not enough information`.
4. A decisive label whose evidence is not in the profile text is downgraded to `not enough information`.
5. Every model call has a timeout, SDK retries with backoff, and a process-wide concurrency cap (default 4).
6. Every stage has a time budget inside a 150 s request deadline. A failed or late step degrades (trial marked "not checked") instead of failing the request.
7. The server is stateless. Round-1 state goes to the page and comes back with `/refine`.
8. ClinicalTrials.gov: max 3 requests/s, 10 s timeout, cache, fall back to `data/trials_snapshot.json` and label it `snapshot`.

## Safety rules (non-negotiable)

- Redact PHI (emails, phones, IDs, birth dates, names) in code before any model call.
- Never give treatment advice. Advice requests trip the input guardrail.
- Never log or store patient text. Tests and evals use TREC synthetic notes only.
- Every results view says: screening aid only, eligibility is decided by the trial team.

## Code style

- Small modules, plain functions first, `function_tool` wrappers at the bottom.
- Tools return JSON strings. Errors come back as `{"error": ...}`, not exceptions.
- Tests for every deterministic piece: criteria splitter, prefilter, aggregation, evidence check, redaction, pipeline flow with `FakeModel`.
- Short docstrings that say why, not what.

## Writing rules (README and anything user-facing)

- Direct, specific, short sentences. No em dashes. No filler.
- Never write DESIGN.md prose. It must be Dhruth's own writing (Pangram check, max 1,000 words by `wc -w`). Claude may supply a fact sheet of numbers, a diagram, and section reminders.
- Claims in the README must be backed by a test, a run file, or an eval result.

## Experiment switches

`TRIALMATCH_EFFORT` = dynamic (default) | default | low | medium | high. `TRIALMATCH_CHECKER` = on (default) | off.
`TRIALMATCH_REPAIR` = on (default) | off (the one quote-repair round for ungrounded decisive labels).
Eval reports record both under `config`.

## Cut order if behind

1. Eval down to 8 patients. 2. Drop the Checker. 3. Drop pass^k. Never cut the follow-up round.
