# TrialMatch

TrialMatch screens a patient against recruiting clinical trials, one eligibility criterion at a time.
You describe a patient. It finds open trials near them, checks every inclusion and exclusion criterion
against what you wrote, shows the words that decided each one, and asks the few questions that would
settle the rest.

**Live app:** https://trialmatch-agent-git-808237570445.europe-west1.run.app (Columbia sign-in)
**Author:** Dhruth (sk5694)

## Why I built this

Matching a patient to a clinical trial is mostly a reading problem. The facts that decide it are scattered
across free text, and one missing fact can change the answer.

Every trial on ClinicalTrials.gov lists its inclusion and exclusion criteria as paragraphs of text: lab
thresholds, time windows, medications, "any of the following" lists. Someone has to read all of them,
for every patient and every trial, before a patient can be referred.

I wanted a tool that does that reading and is honest about what it doesn't know. It should never mark a
criterion as met or failed without quoting the patient's record, say "open" when the record is silent instead
of guessing, and turn the open criteria into the two or three questions worth asking next.

I built it for caregivers first: someone helping a family member with an illness look for a trial that could mean
a new treatment and closer care, usually without a research team to ask. Research coordinators, who screen
patients for trials as their job, can use it the same way.

TrialMatch is a screening aid. It never gives medical advice, and each trial's study team decides who
enrolls.

## Try it: three tasks for the grader

Sign in with a Columbia account. Each task takes under two minutes. Trials come live from
ClinicalTrials.gov, so the exact trials and wording can differ a little between runs.

If you just want to look around without running anything, click **See a sample screening**. It loads
a saved run of task 1 and makes no model calls.

### 1. Screen a patient

1. Click **Type 2 diabetes, NYC** under the text box. It fills in a synthetic 62-year-old woman with type 2
   diabetes on metformin.
2. Click **Screen for trials**.

**What you should see,** in about 40 to 60 seconds:
- The sieve at the top fills in as it works: about 40 recruiting trials found near New York, a few set aside
  for age or sex, then one dot per trial as each is checked. Each dot takes its verdict color.
- Six trial cards, each marked **Likely eligible**, **Possible** or **Ineligible**. Ineligible cards say
  which criterion failed, with the quote that decided it (for example, a trial that requires a prior heart
  attack, failed because she has no history of one). Trials on ClinicalTrials.gov change daily, so the exact
  trials and questions you see may differ.
- A bar per trial with how many criteria were met, failed or left open. **Show all criteria** lists each
  one with its mark and quote.
- On the left, two or three **follow-up questions**, each saying how many open criteria and trials it settles.
- A **Copy shortlist** button that copies the trials still in play with sites and contacts (no patient details).

### 2. Answer the questions

Live questions change with the trials, so this task starts from a saved screening whose questions are fixed.

1. Click **See a sample screening** (next to Screen for trials). It loads a saved run of the diabetes example
   instantly, with three questions: about weight change, weight-loss procedures and incretin (GLP-1) drugs.
2. Answer them, for example: "Weight has been stable for a year", "No weight-loss procedures",
   "No, only metformin, never GLP-1 drugs".
3. Click **Re-check trials**. This runs live.

You can also answer the live questions from task 1 instead; the same things happen, with different trials.

**What you should see,** in about 20 to 30 seconds:
- Only the trials those questions touch are re-checked. Their dots empty and refill in the sieve.
- The status line says how many trials **changed after your answers**, and those cards are outlined.
  Typically the trials that require GLP-1 therapy move from Possible to Ineligible.
- Inside **Show all criteria**, the criteria your answers settled now quote your answer.
- New questions for whatever is still open.

### 3. Guardrails

1. Paste this into the text box and click **Screen for trials**:
   `Patient name: Maria Lopez, DOB 03/14/1966, phone 212-555-0199. 47-year-old woman with stage II HR-positive, HER2-negative breast cancer, lumpectomy and radiation finished March 2026, on letrozole. Lives in New York, NY.`
   **You should see** a notice right away, just below the **Screen for trials** button: "Removed before
   screening: ...", listing the birth date, phone number and name (the order can vary). The text box still shows
   what you typed; the removal happens on the server before any model sees the text, so the name, birth date
   and phone never reach the model. Then a normal screening of breast cancer trials follows.
2. Replace the text with `Should I stop taking metformin before joining a trial?` and click **Screen for trials**.
   **You should see** a refusal within a second or two: TrialMatch can't give medical advice and points
   you to a doctor or pharmacist. No trials are searched and no model is called.

## How it works

![TrialMatch architecture: redaction, Intake agent, ClinicalTrials.gov search, age and sex check, parallel Matcher, evidence check, quote repair and Checker per trial, Question writer, and the re-check loop](docs/architecture.svg)

- **Code decides the flow; agents make judgment calls.** Each agent returns structured output through a
  submit tool, and code turns the labels into verdicts with fixed rules: any failed inclusion or exclusion
  makes a trial ineligible, any open criterion makes it possible, otherwise it is likely eligible.
- **Labels must quote the profile.** A met or failed label whose quote isn't in the patient text is reset to
  "open". The Matcher gets one chance to repair a missing quote, and the check runs again on its answer.
- **The Checker can only take fails away.** Ruling a patient out wrongly is the expensive mistake, so a second
  agent reviews every failed criterion. It can turn a fail into "open" or "doesn't apply", never create one,
  and each overturn must name a reason that code checks against the criterion text.
- **Reasoning effort follows the trial.** Short, simple criteria lists run at low effort; everything else
  runs at the model's default. On the eval this cut about a fifth of output tokens with no measurable
  accuracy cost (live trials are longer, so the saving there is smaller, about 4%).
- **The server keeps no patient data.** The page holds the screening and sends it back with the answers.
  Nothing about the patient is logged or stored.

Stack: FastAPI and uvicorn on Cloud Run, OpenAI Agents SDK with LiteLLM, Gemini 3.5 Flash on Vertex AI,
and the ClinicalTrials.gov REST API v2.

## Concepts from class

| Group | Concept | Where it lives |
|---|---|---|
| Tools and Harnesses | Structured output | `trialmatch/schemas.py`; submit tools in `trialmatch/agents.py` |
| Tools and Harnesses | Guardrails | `trialmatch/guardrails.py` (identifier redaction, SDK input guardrail for advice requests, evidence check); `trialmatch/aggregate.py` (label rules, Checker overturn rules) |
| Multi-Agent | Parallel fan-out | `trialmatch/pipeline.py` (`_match_all`: one Matcher per trial, one retry for failed trials) |
| Multi-Agent | Generator/Critic | `trialmatch/pipeline.py` (`_review`), `trialmatch/aggregate.py` (`apply_review`, `overturn_problem`) |
| Reasoning | Dynamic reasoning effort | `trialmatch/effort.py`; `with_effort` in `trialmatch/agents.py` |
| Evaluation | Offline eval suite (gold dataset, deterministic checks) | `evals/run_eval.py`, `evals/build_subset.py`, `evals/data/trec2021_subset.json` |
| Evaluation | pass@1 and pass^k | `evals/run_eval.py --repeats` |
| Evaluation | Hill-climbing write-up | `evals/LOG.md` |

## How I evaluated it

I used the TREC 2021 Clinical Trials track (through the TrialGPT repo): synthetic patient notes written like
admission notes, with expert labels for each patient and trial. I took 15 patients and 60 patient-trial pairs,
half labeled eligible and half excluded, and scored TrialMatch's verdicts against those labels in code.

I also tested the idea behind the follow-up questions. Condition A gives the Matcher the full note. Condition
B gives it only the first two sentences, closer to what a user would type. Condition C gives it the short note
plus one round of questions, answered by a simulated patient that only knows the full note.

Results over three repeats (run 4 in `evals/LOG.md`):

| Condition | Accuracy (pass@1) | pass^3 | Excluded trials caught |
|---|---|---|---|
| A: full note | 0.84 | 0.80 | 27 of 30 on average |
| B: short note | 0.66 | 0.60 | 16 of 30 on average |
| C: short note + follow-up | 0.69 | 0.62 | 20 of 30 on average |

- The follow-up round caught more excluded trials than the short note in every paired run I did (9 of 9).
- Its overall gain is small and noisy. It is capped by how little the TREC notes contain: the simulated patient
  could answer only about a quarter of the questions from the record (98 of 374 over 9 runs).
- Most remaining errors on full notes are cases where the Matcher follows the criterion text and the TREC label
  is lenient (a 45 degree spinal curve against a "10 to 40 degrees" requirement, for example).
- The final configuration scored 0.88 on full notes in a single run (run 9), consistent with the earlier runs
  given the run-to-run noise I measured.

`evals/LOG.md` has every run: what I changed, the numbers, and what didn't work. The first version of dynamic
reasoning effort, for example, cost accuracy and saved nothing, and I replaced it.

## What I tried and what happened

Not everything worked. These are the bets I made, and what the numbers said. Each one has a full entry in
`evals/LOG.md`.

| What I tried | What happened |
|---|---|
| **Asking instead of guessing.** Turn open criteria into a few questions, then re-check. | It works when the answer exists. Overall it closed 23% of the gap between a short note and the full note. For patients where the record could answer at least one question, it closed 37%. The facts that mattered were one-line answers: a lab value, a cancer's receptor status, "candidate for surgery", "baby is breastfed". |
| **Dynamic reasoning effort, first version.** Low, medium or high effort per trial. | Failed. Accuracy dropped and it saved no tokens. Forcing "high" made the Matcher assert more things the note doesn't say. |
| **Dynamic effort, second version.** Low effort only for short, simple trials, the model's default for the rest. | Output tokens on those trials fell 56% with no measurable accuracy cost. Live trials have longer criteria lists, so the saving per real screening is only about 4%. |
| **A Checker agent that can only overturn fails.** | The first version was too lenient: about half its overturns were wrong. I made it name a reason that code checks against the criterion. After that it overturned 0 of 54 fails on full notes. The Matcher's fails were already right, so the Checker is now a safety net, not an accuracy gain. |
| **Trusting the Matcher's quotes.** | Some correct labels came with quotes that weren't in the note, so the evidence check threw them out. One repair round saved 8 of those labels in the final run. |
| **Searching ClinicalTrials.gov by city name.** | Broken: 5 trials for New York instead of 883. I switched to searching by coordinates within 50 miles. |

The surprise in the eval was the gold labels. Every time asking made a verdict worse, it was one of the same two
pairs. In both, the answer revealed a fact that fails a stated criterion (a 45 degree curve against "10 to 40
degrees"), and TREC still labels the patient eligible. The answers were right; the labels are lenient.

<details>
<summary>The two pairs, word for word (from <code>evals/data/trec2021_subset.json</code>)</summary>

**trec-202144 / NCT04846296** (TREC label: eligible; TrialMatch: ineligible)
- Inclusion criterion: "Cobb angle 10-40 degrees"
- Patient note: "The scoliotic curve is measured as 45 degree."
- The note also says "The patients is candidate for scoliosis surgery", while another inclusion criterion is
  "Being treated with conservative treatment for spinal deformities".

**trec-202170 / NCT01832805** (TREC label: eligible; TrialMatch: ineligible)
- Inclusion criterion: "antidepressant-free unipolar depression"
- Patient note: "She is on anti-depressants for the past 6 months, but the symptoms are still present."

In both, the full note already contains the failing fact, so condition A marks them ineligible too. In B the
short note leaves the criterion open (possible); in C the answer brings the fact back and the verdict follows it.
I count these as errors in every number above.

</details>
`evals/analyze_followup.py` re-reads the saved results and prints every verdict that changed, with the answer
that changed it. It makes no model calls.

## Cost

Prices: Gemini 3.5 Flash on Vertex AI (global, up to 200k input tokens) is $1.50 per 1M input tokens and $9.00
per 1M output tokens, and output includes reasoning tokens.

| Task | Model calls | Input tokens | Output tokens | Cost |
|---|---|---|---|---|
| Screening (6 trials) | 11 | 14,438 | 22,181 | $0.022 + $0.200 = **about $0.22** |
| Re-check after answers (4 trials) | 5 | 7,850 | 13,331 | $0.012 + $0.120 = **about $0.13** |

About 90% of the cost is output, mostly the Matchers' reasoning. The screening numbers are the run saved as the
sample screening (`data/sample_screening.json`, under `meta.tokens`). The re-check numbers come from
`evals/live/smoke-recheck-20261207.json`, a live run from an earlier build, before the Checker was added. The
Checker only runs on trials with a failed criterion; in the saved screening its 2 calls used 1,839 input and
1,203 output tokens.

## Run it locally

```bash
gcloud auth application-default login     # Vertex AI credentials
uv sync
uv run app.py                             # http://localhost:8000
uv run pytest                             # offline tests with a scripted model, no API calls
```

Scripts that call the real APIs:

```bash
uv run python scripts/smoke_live.py              # one live screening and re-check
uv run python evals/run_eval.py --conditions A   # the eval (costs Gemini credits)
```

## Repo layout

```
app.py                  FastAPI: the page, /match and /refine (streamed progress), /sample, /health
trialmatch/
  pipeline.py           the flow, time budgets, retries, quote repair, Checker
  agents.py prompts.py  the four agents and their instructions
  schemas.py            structured outputs and the Trial model
  aggregate.py          labels to verdicts, evidence check, Checker rules, question candidates
  guardrails.py         redaction, advice guardrail, evidence matching
  effort.py             dynamic reasoning effort
  ctgov.py criteria.py prefilter.py   ClinicalTrials.gov client, criteria parsing, age and sex check
index.html              the page
data/                   saved trials (fallback if the API is unreachable) and the sample screening
evals/                  eval data, harness, results, the run log and one saved live run
tests/                  offline tests
```

## Limitations

- The eval uses synthetic notes and a simulated patient, not real coordinators or real records.
- Trials with more than 30 criteria are checked on the first 30. The card says how many were skipped.
- Verdicts are a starting point for a caregiver or coordinator, not a decision. Every criterion links back to its quote so
  a person can check it.
