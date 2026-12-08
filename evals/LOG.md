# Eval log

One entry per eval run: what changed, the numbers, what we learned. Numbers come from
`evals/results/eval-*.json` (run with `uv run python evals/run_eval.py`).

Conditions: A full TREC note, B first 2 sentences, C B plus one follow-up round answered by a
simulated patient that holds the full note. Correct = eligible pairs marked likely eligible or
possible, excluded pairs marked ineligible.

## Run 0: baseline (2026-12-07, 5 patients, 20 pairs)

File: `eval-20261207-184327.json`. 262 s, 53k input / 140k output tokens.

| Condition | Accuracy | Eligible right | Excluded right | Open rate | Downgraded |
|---|---|---|---|---|---|
| A full note | 0.75 | 7/10 | 8/10 | 0.378 | 2 |
| B short note | 0.50 | 8/10 | 2/10 | 0.663 | 4 |
| C short + follow-up | 0.55 | 7/10 | 4/10 | 0.622 | 3 |

C asked 15 questions; the simulated patient could answer 3 from the record.

What the live smoke run showed about the questions:
- Matchers name the same missing fact differently per trial, and candidates were grouped by
  exact text, so every question settled criteria in one trial only.
- Questions said "you", bundled two facts, and once asked what the profile already said.

Changes for run 1:
- Question writer gets the profile and every open criterion, merges the same fact across trials,
  asks in the third person, one fact per question, never something already stated.
- Matcher: evidence is required and must be copied exactly; bundled criteria are split in reasoning;
  the summary no longer states a verdict (it contradicted the code's verdict once).
- Eval rows now record the failing criteria with evidence, and the questions and answers in C.

## Run 1: question writer and matcher prompt fixes (2026-12-07, 5 patients, 20 pairs)

File: `eval-20261207-185517.json`. 170 s, 65k input / 141k output tokens.

| Condition | Accuracy | Eligible right | Excluded right | Open rate | Downgraded |
|---|---|---|---|---|---|
| A full note | 0.75 | 7/10 | 8/10 | 0.439 | 24 |
| B short note | 0.55 | 9/10 | 2/10 | 0.667 | 5 |
| C short + follow-up | 0.60 | 7/10 | 5/10 | 0.622 | 9 |

C asked 15 questions; 5 answerable from the record (was 3). Live smoke: every round-1 question now
settles criteria in 2 or 3 trials (was 1), and answering them flipped 2 trials to ineligible, both
correctly (they require current GLP-1 therapy; the patient takes only metformin).

What the failure reasons showed:
- 21 of the 24 downgrades in A are one trial (trec-202133 / NCT00745901): the Matcher claimed
  "not excluded" for many criteria with quotes that are not in the note. The evidence check
  caught them and left the criteria open, which is the intended behavior.
- Parser bug: some TREC trials have two cohorts, and the second cohort's "inclusion criteria"
  sit inside the exclusion text. "Adult males and females" was read as an exclusion, so a 41-year-old
  man was "excluded" in B and C. Fixed in `parse_trec`; re-parsed the same 60 pairs (`--reparse`), 1 changed.
- Of the 3 eligible pairs marked ineligible in A, two look like gold-label leniency, not Matcher errors:
  Cobb angle 45 degrees vs a 10-40 requirement (trec-202144 / NCT04846296), and a patient "on
  anti-depressants for the past 6 months" vs "antidepressant-free" (trec-202170 / NCT01832805).
  The third is a real Matcher error: a flu shot "in early October" read as within 30 days of a
  future trial vaccination date the note does not give (trec-202133 / NCT01444001).

## Run 2: full set, same code as run 1 plus the parser fix (2026-12-07, 15 patients, 60 pairs)

File: `eval-20261207-191248.json`. 544 s, 194k input / 402k output tokens (C's re-checks not counted;
fixed for run 3).

| Condition | Accuracy | Eligible right | Excluded right | Excluded precision | Open rate |
|---|---|---|---|---|---|
| A full note | 0.850 | 23/30 | 28/30 | 0.80 | 0.471 |
| B short note | 0.683 | 25/30 | 16/30 | 0.76 | 0.667 |
| C short + follow-up | 0.733 | 22/30 | 22/30 | 0.73 | 0.609 |

The follow-up round recovered 6 of the 12 excluded trials that the short note missed (16 -> 22 of 30,
with 28 the full-note ceiling). Overall it closed 0.05 of the 0.167 gap between B and A.
Pair by pair from B to C: 6 fixed, 3 broken, 38 stayed right, 13 stayed wrong.

Why C did not close more of the gap:
- The simulated patient could answer only 14 of 45 questions from the record; 7 of 15 patients got
  no answerable question at all. TREC notes are short (median 121 words) and even the full note
  leaves 47% of criteria open, so most missing facts are not in the record to recover. A real
  coordinator with chart access could answer more; the simulation is a lower bound.
- All 3 pairs that C broke were "eligible" in gold. In two, the answer revealed a fact that fails a
  stated criterion (Cobb angle 45 vs 10-40; on antidepressants vs "antidepressant-free"): the Matcher
  is right on the record and the TREC label is lenient. One was a Matcher error (below).

A's 9 errors, read one by one:
- Lenient gold labels (Matcher follows the text): Cobb angle; antidepressants; prior allogeneic
  transplant vs "previously received an allogenic stem cell transplant"; systemic amyloidosis vs an
  amyloidosis exclusion (two trials). 5 of 7 "eligible marked ineligible" are this kind.
- Matcher errors: "acute disease" exclusion applied to the appendicitis an abdominal-pain study
  enrolls for; "patients not in state of emergency" read strictly for an ED patient.
- Excluded marked possible (2): criteria left open, no decisive evidence in the note.
- One pair (trec-202133 / NCT00745901, 26 criteria) again drew 21 ungrounded "not excluded" quotes in B;
  the evidence check left them open.

Changes for run 3 (Matcher prompt): exclusions never apply to the condition the trial enrolls for;
permissive lines ("may be enrolled", "are allowed") can never make a patient fail. Eval now counts
the tokens of C's re-checks.

Cost signal: the Matcher averages about 1.4k input and 3.0k output tokens per trial (output is mostly
model reasoning). A live round-1 screening is about 11k input / 21k output tokens.

## Run 3: Matcher rules for the studied condition and permissive lines (2026-12-07, 15 patients, 60 pairs)

File: `eval-20261207-192849.json`. 532 s, 244k input / 467k output tokens (now including C's re-checks).

| Condition | Accuracy | Eligible right | Excluded right | Excluded precision | Open rate |
|---|---|---|---|---|---|
| A full note | 0.850 | 24/30 | 27/30 | 0.82 | 0.508 |
| B short note | 0.633 | 23/30 | 15/30 | 0.68 | 0.663 |
| C short + follow-up | 0.683 | 21/30 | 20/30 | 0.69 | 0.631 |

The targeted errors: the appendicitis "acute disease" pair is no longer ineligible on the full note, and
the "may be enrolled" line no longer fails anyone. But the headline moved within noise, and B and C went
down: comparing run 2 and run 3 pair by pair, 7 of 60 A verdicts changed status (3 got better, 3 worse),
5 in B and 7 in C. Most flips are on pairs whose prompts did not change in a relevant way.

Lesson: one run per condition cannot tell a prompt change apart from run-to-run variance at 60 pairs.
Differences of 0.05 between runs are within what the same code produces twice. Next step is to measure
the variance directly (repeats, pass@1 and pass^k) before more prompt edits.

Still the same story across runs 2 and 3: the follow-up round recovers part of the excluded trials the
short note misses (16 -> 22 and 15 -> 20), bounded by how few answers the record holds (14/45 and 9/42).

## Run 4: three repeats of every condition, same code as run 3 (2026-12-07, 15 patients, 60 pairs x 3)

File: `eval-20261207-200200.json`. 1,474 s, 739k input / 1,415k output tokens.

| Condition | Accuracy per run | Mean (pass@1) | pass^3 | Excluded right per run |
|---|---|---|---|---|
| A full note | 0.833, 0.867, 0.833 | 0.844 | 0.800 | 27, 28, 26 of 30 |
| B short note | 0.633, 0.667, 0.667 | 0.656 | 0.600 | 15, 16, 16 of 30 |
| C short + follow-up | 0.700, 0.700, 0.667 | 0.689 | 0.617 | 21, 20, 18 of 30 |

pass^3 = share of pairs judged correctly in all three runs.

Consistency: on the full note, 48 of 60 pairs are right in every run, 7 are wrong in every run, and
5 (8%) flip between runs. Short notes are a little less stable (7 flaky in B, 8 in C).

The follow-up round, paired within each run (C re-checks that run's B):
- Excluded trials recovered: 6, 4 and 2 (12 over 3 runs). C beat B on excluded trials in every run.
- Pairs broken: 2 in every run, and they are the same two pairs every time: Cobb angle 45 degrees
  vs a 10-40 requirement (trec-202144 / NCT04846296), and "on anti-depressants for the past 6 months"
  vs "antidepressant-free" (trec-202170 / NCT01832805). In both, the answer revealed a fact that fails
  a stated criterion and the TREC label says eligible. No pair was broken by a Matcher mistake.
- Net accuracy: +0.067, +0.033, 0.000 (mean +0.033). With those two lenient-label pairs set aside,
  the follow-up round never made a verdict worse in any run.

What this settles:
- The full-note Matcher is about 0.84 accurate and stable (pass^3 0.80).
- The follow-up round reliably recovers missed exclusions; the size of the gain varies run to run
  (2 to 6 of the 14-15 missed), bounded by how many answers the record holds (12 of 42 in run 1).
- Single runs differ by up to 0.034 in accuracy with identical code, so any future change needs
  repeats before it counts as an improvement.

Cost: Matcher calls average 1.5k input / 3.0k output tokens (415 calls); Question writer 1.7k / 2.5k.

## Runs 5 and 6: dynamic reasoning effort and the Checker (2026-12-07, 15 patients, 60 pairs x 3 each)

Files: run 6 `eval-20261207-214427.json` (dynamic effort, Checker off), run 5 `eval-20261207-215112.json`
(dynamic effort, Checker on). Baseline is run 4 (model-default effort, Checker off). Both ran at the same
time, so wall-clock times are inflated by shared rate limits.

Mean over 3 runs (accuracy, eligible right of 30, excluded right of 30):

| Condition | Run 4 default, no Checker | Run 6 dynamic, no Checker | Run 5 dynamic + Checker |
|---|---|---|---|
| A full note | 0.844 / 23.7 / 27.0 | 0.806 / 22.3 / 26.0 | 0.822 / 25.7 / 23.7 |
| B short note | 0.656 / 23.7 / 15.7 | 0.683 / 25.3 / 15.7 | 0.700 / 27.0 / 15.0 |
| C short + follow-up | 0.689 / 21.7 / 19.7 | 0.722 / 23.3 / 20.0 | 0.728 / 25.0 / 18.7 |

Tokens: Matcher output 1,251k (run 4) vs 1,346k (run 6): dynamic effort did not save tokens (+8%).
The Checker added 147 calls, 122k input / 186k output tokens (+13% total output).

Dynamic effort, as first designed (low / medium / high by criteria), did not work:
- No token saving, and A accuracy fell 0.038 with more spread between runs (sd 0.039 vs 0.016).
- Accuracy on full notes by effort bucket (pairs x runs): high-effort trials 0.90 at model default vs
  0.81 at explicit "high"; low-effort trials 0.88 vs 0.81 (0.85 in run 5); medium 0.75 vs 0.79.
- The evidence check explains part of it: on high-effort trials, ungrounded decisive labels doubled
  (64 of 1,296 criterion labels at model default vs 141 and 156 at explicit "high"). Forcing "high"
  made the Matcher assert more things the note does not say. Low-effort trials stayed clean (2-6 of 474).
- The setting itself is applied (verified: LiteLLM sends thinkingLevel low/medium/high to Gemini).
Change for run 7: two levels only. Short, simple trials run at "low"; everything else at the model's
own default, which was more accurate than forcing "high". Per-trial token usage is now recorded so the
saving can be measured directly rather than inferred from totals.

The Checker (run 5 vs run 6) does what it was built for, at a price:
- Fewer eligible patients ruled out: eligible right +3.4 (A), +1.7 (B), +1.7 (C).
- Some true exclusions lost: excluded right -2.3 (A), -0.7 (B), -1.3 (C).
- Net accuracy +0.016, +0.017, +0.006: within noise. It shifts errors from "wrongly ruled out" to
  "left as possible". For screening that is the safer error: a wrong exclusion costs the patient a trial,
  a wrong "possible" costs a coordinator a look at the trial.
- Overturns read one by one: about half moved a pair toward the gold label (eligible pairs that were
  ruled out on a time window or a permissive line) and about half away (excluded pairs whose fail was
  right). One trial (trec-20211 / NCT03843814, 20 criteria) had all 8 fails overturned in two runs:
  the Checker can be too lenient on long exclusion lists.

The follow-up round holds in every configuration: C recovers excluded trials over B in all 9 paired runs
(runs 4, 5, 6 x 3): +4.0, +4.3 and +3.7 on average.

## Runs 7 and 8: dynamic effort v2 vs model default, both with the Checker (2026-12-07, A only, 60 pairs x 3)

Files: run 7 `eval-20261207-221855.json` (dynamic v2: "low" for short simple trials, model default for the
rest), run 8 `eval-20261207-221816.json` (model default for every trial). Run side by side.

Infrastructure note first: the third repeat of both runs lost 10 to 11 trials to failed model calls
("not checked"), while both evals ran at once. The pipeline degraded as designed (no crash, trial marked
not checked), but it means accuracy below is computed on checked pairs only. The printed summary showed
not_checked=0 because it reports the first repeat.

Accuracy on checked pairs (all 3 repeats):

| Trials | Dynamic v2 | Model default |
|---|---|---|
| Short, simple (25 trials; "low" in v2) | 0.845 (71 pairs) | 0.884 (69 pairs) |
| Everything else (35 trials; model default in both) | 0.837 (98 pairs) | 0.772 (101 pairs) |
| All | 0.840 | 0.818 |

The second row is the same setting in both runs, and it still differs by 0.065: that is the noise floor
for a bucket this size. The 0.039 gap on the short trials is inside it.

Tokens per Matcher call on the short, simple trials:

| | Input | Output | of which reasoning |
|---|---|---|---|
| Model default | 1,360 | 2,156 | 1,857 |
| Low effort | 1,353 | 944 | 646 |

Low effort cut output by 56% and reasoning by 65% on those trials, with 0 ungrounded labels caught by the
evidence check (6 at model default). Over the whole run, Matcher output fell 17% (594k to 490k) and total
output 19% (674k to 546k).

Verdict: v2 keeps accuracy within noise and cuts a fifth of output tokens. It stays on. What v1 to v2
taught: the cost lever is lowering effort where the task is simple, not raising it where the task is hard.

## Changes for run 9 (2026-12-07)

Four fixes, each aimed at an error type the runs above exposed:

1. Retry failed trials. Runs 7 and 8 lost 10-11 trials per repeat to failed model calls under load. A trial
   whose Matcher fails (an API error after the SDK's own retries, or no usable answer) is now retried once if
   at least 25 s of the match budget is left. The eval now goes through the app's own `_match_all`, so it
   measures the same retry path users get, and reports "not checked" for every repeat.
2. Tighten the Checker. About half its overturns in run 5 moved pairs away from the gold label, and it
   overturned all 8 fails of one long trial. Every overturn must now name one of six reasons, and code checks
   the reason against the criterion text: "timing cannot be checked" needs a time window in the criterion,
   "permissive line" needs permissive wording, "consent or procedure" needs consent or procedure wording,
   "condition being studied" needs a word shared with the trial's conditions, and "quote does not show it" or
   "polarity misread" is refused when the quote carries the criterion's own key terms. The prompt now says
   most fails are correct.
3. Repair missing quotes. The Matcher sometimes makes a correct decisive call with an empty or altered quote
   (the type 2 diabetes exclusion was lost twice this way). Those labels now get one repair round: keep the
   label with an exact quote, or downgrade it. The evidence check runs again on the answers, so a repair
   cannot sneak in an invented quote.
4. Stricter "simple trial" test for low effort. The v2 regex missed 587 numeric or time-bound criteria
   ("150 µmol/l", "NYHA 3-4", "prior to visit 1"). It now also counts scales and lab names, ranges, timing
   words and nested options. Low effort now covers 37% of eval trials (was 42%) and 14% of live trials
   (was 17%). Per-trial time is recorded next to tokens.

Projected live saving from dynamic effort: about 14% of live trials run at low effort. At run 7's per-call
numbers (2,156 vs 944 output tokens on low trials, about 4,400 on the rest), live Matcher output falls by
roughly 4-5%, not the 17-19% measured on TREC, because live trials have much longer criteria lists.

## Run 9: the four fixes, final configuration (2026-12-07, A only, 60 pairs, 1 repeat)

File: `eval-20261207-233042.json`. 245 s, 132k input / 223k output tokens. Single run to conserve credits,
so read it against the noise floor above (identical code varies by up to about 0.03-0.07).

| Metric | Run 9 | Run 7 (same policy, before fixes), mean of checked pairs |
|---|---|---|
| Accuracy | 0.883 | 0.840 |
| Eligible right | 25/30 | |
| Excluded right | 28/30 | |
| Not checked | 0 | 11 of 60 in its third repeat |

- Quote repair saved 8 decisive labels across 5 trials. 4 of those 5 pairs ended correct.
- Checker: reviewed 54 fails and overturned none; code refused 1 attempted overturn. After tightening it
  acts as a confirmation step on full notes. Its overturning role showed up on short notes in run 5 and
  was not re-measured here.
- Dynamic effort: low-effort trials averaged 896 output tokens and 25 s; model-default trials 4,212 tokens
  and 38 s (times include waiting on the shared concurrency cap).

The 7 errors, read one by one:
- 4 are the lenient-label pairs seen in every run (Cobb angle 45 vs 10-40; on antidepressants vs
  "antidepressant-free"; systemic amyloidosis vs an amyloidosis exclusion; prior allogeneic transplant vs
  "previously received an allogenic stem cell transplant"). The Matcher follows the criterion text.
- 1 Matcher error: "candidate for ... TURP" read as failing "operated for prostate cancer or BPH"
  (trec-202160 / NCT01177436).
- 2 excluded trials left "possible": no decisive evidence in the note.

Live smoke run after the fixes (same synthetic diabetes profile): 37 s for round 1, 11 model calls. The
trial that excludes anyone with type 2 diabetes is now ruled out with a quote ("laboratory value suggestive
of diabetes": HbA1c 8.4%), and the Checker kept that fail. One quote was repaired.

This is the configuration that ships: dynamic effort v2 (stricter classifier), Checker with code-checked
reasons, one quote-repair round, one retry for failed trials.

## Live check on Cloud Run (2026-12-08)

All three README grader tasks passed on the deployed app (diabetes screening 57 s; refine 24 s with 2 verdicts
changed; advice request refused; identifiers removed, then a breast cancer screening in 46 s). ClinicalTrials.gov
was reachable from Cloud Run, so the snapshot fallback was not needed.

One Checker error surfaced: it overturned a fail on ">5 years after prior radiotherapy" as "timing cannot be
checked", although the Matcher's quote gave the date ("radiation finished in March 2026"). Code now refuses a
timing overturn when the quote itself contains a date (`aggregate.overturn_problem`, test added).

## Follow-up analysis: where asking helps (2026-12-08, no new runs)

Script: `evals/analyze_followup.py` (reads the saved results of runs 4, 5 and 6, makes no model calls).
That is 9 paired B/C runs, 540 pairs, 135 patient-runs.

| Pairs | A full note | B short note | C short + follow-up | Share of the A-B gap that C closes |
|---|---|---|---|---|
| All 540 | 0.824 | 0.680 | 0.713 | 23% |
| 288 where at least one question was answerable | 0.840 | 0.670 | 0.733 | 37% |

- The bottleneck is the record, not the questions. Only 98 of 374 questions (26%) could be answered from the
  full TREC note, and 63 of 135 patient-runs got no answer at all. Those patients cannot improve, so the
  all-pairs number is diluted. Where an answer existed, C closed 37% of the gap, and 37 of the 72 patient-runs
  with an answer changed at least one verdict.
- 55 verdicts changed from B to C. 36 moved toward the gold label (possible -> ineligible on excluded trials),
  1 more moved to likely eligible on an eligible trial, and 18 moved away. All 18 are the same two
  lenient-label pairs, 9 of 9 runs each: Cobb angle 45 vs "10-40 degrees" (trec-202144 / NCT04846296) and
  "on anti-depressants for the past 6 months" vs "antidepressant-free" (trec-202170 / NCT01832805). No answer
  ever broke a pair through a Matcher mistake.
- The same answer often did both jobs. "Cobb angle 45, candidate for surgery" correctly excluded trec-202144
  from a trial that excludes planned surgery (8 of 9 runs) and failed the 10-40 degree trial that TREC labels
  eligible. The answer is right; the label is lenient.
- The 8 excluded trials that asking recovered, by the kind of fact that decided them:
  - 4 measured values cut from the short note: IGF-1 4.5 ULN, PSA 3.5 ng/mL, Hoehn-Yahr stage I,
    HER2-positive / ER-PR-negative.
  - 3 status facts: candidate for surgery, irregular menstrual cycle, baby is breastfed.
  - 1 current medication: antidepressants for 6 months.
  These are the facts a patient or coordinator can answer in one line. Questions about facts the note never
  mentions (prior pituitary radiation, for example) went unanswered.

What this means for the product: the question loop works when the person answering has the facts. A coordinator
with chart access should answer far more than 26% of questions, so the simulated patient is a lower bound.
Asking which questions are answerable before writing them (measured values and current status first) is the
next thing to try; it was not built.
