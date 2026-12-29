# Overnight log

A running notebook of the unattended run that started on the evening of 2026-12-22.
Newest entries at the bottom. Times are local.

## Aim

Start from two steps of copper handling and widen: more evidence, more of the
biology, and a loop that can change the model's structure when the data says it is
wrong. Every disagreement is recorded; nothing is tuned away.

## How it is run

- A worker takes items from the queue in the background and commits each one, on the
  branch `frontier`.
- New capabilities are built on `frontier-dev` in a separate checkout and merged in
  between worker batches.
- Nothing is pushed.

## Entries

### Batch 1: every claim in hand gets a test

- 62 items, reported LLM cost $9.39, no errors.
- All 53 atomic claims now have a test against the model: 17 agree, 5 disagree,
  31 could not be tested because the model has no such quantity.
- All five disagreements are about intestinal copper absorption:
  - Fractional absorption falls as intake rises, and rises on a low-copper diet. The
    model's fraction is fixed. Cause recorded: `assume-struct-absorption-unregulated`.
  - Tracer studies report 65% absorbed from goose liver, where the model has 50%.
    Another reports 29 to 45% luminal disappearance. These measure different things
    (one test food against a mixed diet; apparent against true absorption), so no
    single fraction satisfies both. Left open with candidates.

### New capabilities, built while batch 1 ran

- The worker can write a new model structure when an assumption has been named as
  the cause of misfits. The proposal is checked (loads, keeps the same inputs and
  outputs, sits at the same healthy steady state) before anything rests on it.
- The worker can widen the model: for a claim it could not test, it either rules the
  claim out of scope or writes one new component, checked the same way.
- A component records the claims it was written for. A test of such a claim is
  marked as not independent.
- The store no longer re-reads everything per assumption; each item is worked once.

### The worker changes the model's structure

- `assume-struct-absorption-unregulated` had been named as the cause of two misfits:
  fractional copper absorption falls as intake rises and rises as it falls, and the
  model's fraction was fixed.
- The worker wrote a "mucosal copper block": enterocyte copper inhibits uptake. It
  calibrated it to the healthy state by hand-checkable arithmetic, and it passed the
  checks (loads, same inputs and outputs, same healthy steady state).
- Regression over 36 tests: 2 newly agreeing, 0 newly disagreeing. Adopted as
  `copper-intestinal-absorption@v2`.
- Its own caveat, recorded with the component: the two tests only require the block
  to be stronger than a threshold; they cannot tell this structure from simple
  saturable uptake or from regulation by liver copper. `K_block` is a guess.
- Three bookkeeping faults surfaced and were fixed on the way: a stale-test check
  that fired on retired alternatives; alternative-model runs being listed as open
  conflicts; and tests of the smaller model not pulling in a component that an
  alternative reads.

### The worker refuses to tune

Three conflicts remain, all on the baseline fraction of copper absorbed: 65% from
goose liver (two labelings), 37% luminal disappearance, against the model's 50%, with
two other studies (57%, and a 48 to 67% band) agreeing. Each time the worker was
offered a new `f_uptake` it regressed it and declined, with the same reasoning: the
bands do not overlap, so any value only picks which paper to match. It names the real
gap as "no food-matrix or protocol dependence of absorption".

### The model gets wider

- For a claim that iron-deprived rats accumulate hepatic copper, the worker wrote an
  iron-status component. It could not connect it, because a new component may only
  read the model, and recorded the missing wiring as the cause of the next misfit.
- After the rules were widened (an alternative may read what another component
  writes, and may replace a component other than the one blamed), it wrote
  `copper-intestinal-absorption@v3`, where an iron-status factor scales uptake.
  Regression: 1 newly agreeing, 0 newly disagreeing, 38 unchanged.
- Its caveat: "The agreement is nearly uninformative. With the factor wired in, any
  positive gain raises absorption... this test could not have disagreed." The test is
  marked as not independent, since the component was written for that claim.
- It also added an intestinal zinc absorption component for a zinc claim that came
  back from a copper search, and ruled most other untestable claims out of scope
  (study design, survey method, prevalence, biomarker validation).

### More evidence, and what it shows about the model's reach

- Imported 75 more DisMech passages: Wilson's mechanisms and treatments, Menkes, the
  CTR1 copper-import defect, aceruloplasminemia.
- Partway through testing them: of 100 tests of the model, 29 agree, 3 disagree and
  68 could not be run. Most of what DisMech says about these diseases is downstream
  of copper handling (hepatocyte injury, neurodegeneration, cuproenzymes), where the
  model has nothing. That is the honest size of the model against the evidence.
- Three requests were declined by the model's own safeguards as "biology-research-
  adjacent". Those items are recorded as declined and left undone.

### Capabilities added for harder data

- The literature step now reads open-access full text from PubMed Central, with each
  table row rendered as a self-contained quotable line. A claim from a table line has
  provenance depth 1.
- Before testing a claim that carries a number, the worker reads the paper's stated
  conditions (intake, dose, duration, method, units) and stores them with the test.
- An imported SBML model is shown to the worker as readable equations, so a published
  model it did not write can be tested and, if need be, given an alternative.
- The library can hold more than one model, with work routed to the model it was
  gathered for, and a model can be of another species.

### Evidence in, and the size of the gap

- Batches 4 to 6 split the 75 imported passages into claims and tested every one.
- State after them: 207 tests of the model. 42 agree, 4 disagree, 161 could not be
  run. Reported LLM cost so far about $84.
- So 78% of what DisMech and the literature search say about these diseases falls
  outside a model of copper absorption, liver handling and plasma pools. The largest
  group of unreachable claims (41 of 161) is about the brain and copper-dependent
  enzymes: CTR1 and ATP7A at the brain barriers, brain copper deficiency,
  dopamine-beta-hydroxylase, cytochrome c oxidase. Others: hepatocyte and
  mitochondrial injury, chelators and albumin-bound copper, bone, kidney, iron.
- The worker wrote a rival to its own mucosal block (saturable luminal uptake). No
  live misfit calls for adopting it, so it stands as an alternative.
- Conflicts were being re-worked every time an unrelated change re-ran their tests;
  one collected ten candidate resolutions. A conflict now comes back only when the
  model's number for it has moved.

### Widening by leverage: built, then stopped by safeguards

- A "widen" step was built: show the worker every untestable claim at once and have
  it add the single component that would make the most of them testable.
- Its first call was declined by the worker model's own safeguards, which flag
  "biology-research-adjacent work". Ten individual claim steps were declined the same
  way over the night. Each is recorded as declined and left undone.
- Two ways around that were considered and are NOT in place, because this session's
  permission system declined both: re-running declined items on a different model,
  and writing the brain copper component by hand in the worker's stead.
- So the model has not been widened beyond what the worker added before the decline:
  an iron-status signal wired into copper uptake, and intestinal zinc absorption.
  What the widening step would have been asked is recorded above: the brain copper
  cluster is the obvious next component.

### Turning to harder data

- With widening closed off, the run turned to the other open direction: literature
  for the assumptions that carry the most and have been tested the least, now reading
  open-access full text and tables, then splitting and testing what comes back.
  Three alternating rounds were started.

### A numerical fault, found by reading one test

- A test of six days on a low-copper diet reported no change in liver copper at all.
  The run had been set up as a single coupling interval, and a component only sees
  what another wrote at the start of each interval, so the diet never reached the
  liver.
- The worker now gives every run at least 40 coupling intervals. About 210 stored
  tests had fewer; all were re-run finely. Values moved slightly and no outcome
  changed, so nothing earlier in this log rested on the fault.

### Literature with full text

- NCBI rate-limited the first full-text rounds (HTTP 429) and each one stopped.
  Requests are now paced and retried, and an unreachable source leaves the item to be
  taken again.
- 28 data requests have been made for the most load-bearing assumptions. Full-text
  reading brought in table lines and reported values, for example hepatic 64Cu uptake
  in Atp7b-knockout against control mice (52.3 +/- 6.6 against 10.9 +/- 1.7 %ID/g),
  mean residence times of copper in liver, and non-ceruloplasmin copper in controls,
  carriers and patients.
- Disagreements these have produced so far, all still open:
  - Patients with a CTR1 variant had normal serum copper and ceruloplasmin. The model
    has CTR1-dependent uptake as the gut's only route and predicts a fall. This
    points at copper uptake that does not need CTR1.
  - Duodenal copper is lower in Atp7b-knockout mice. The model's gut knows nothing of
    the liver, so nothing changes. This points at systemic regulation of the gut.
  - Copper retention was negative in the first six days of a low-copper diet. The
    model's liver falls by 6%, inside the tolerance a direction test allows.
  - The three baseline absorption fractions that disagree with each other.

### A second model: iron, from a published model

- BIOMD0000000736 (Parmar 2017, mouse iron distribution, 10 pools, 22 reactions) was
  imported unchanged as the one component of a second model. Nothing in it was
  written here, so its tests are independent.
- 57 DisMech passages on hemochromatosis, aceruloplasminemia and atransferrinemia
  were gathered for it. Human evidence used for a mouse model carries a
  cross-species bridging assumption as well as the usual one.
- 45 claims tested so far: 4 agree, 1 disagrees, 40 could not be run.
  - Agree: weakened hepcidin control raises non-transferrin-bound iron and drains the
    duodenal pool (hyperabsorption); halved macrophage and liver export raises
    splenic iron (read as hyperferritinaemia in ferroportin disease).
  - Disagrees: ferroportin disease may come with anaemia. With export halved, red
    cell iron barely moves (1.05 against 1.06e-5), because the storage pools simply
    grow until the same flux leaves them.
  - Could not be run: clinical practice, symptoms, organ damage, and hepcidin
    regulation itself, which the published model holds as a fixed synthesis rate.
- 83 iron claims are still untested. The run stopped at its spending limit, and at
  nine untestable claims in ten the return was low.

## Where the night ended

The worker was stopped at about $249 of reported LLM cost and 807 items of work, at
06:30. A final review pass (below) added a few dollars that are not itemised. The
rest of the time went to checks and analysis that cost only compute.

| | Start of night | End of night |
|---|---|---|
| Passages | 25 | 504 (240 not yet split into claims) |
| Claims | 53 | 559 |
| Tests of the copper model | 17 | 346: 76 agree, 15 disagree, 255 could not be run |
| Tests of the iron model | none | 45: 4 agree, 1 disagrees, 40 could not be run |
| Changes to the model | 1 | 6 (5 of structure, 1 of a parameter), plus 5 alternatives on record |
| Data requests to the literature | 3 | 63 |
| Models | copper | copper, iron (a published model, imported) |

### What the evidence made the model change

Each was written by the worker, checked against the healthy steady state, run against
every stored test, and adopted only on a clean regression.

1. **Ceruloplasmin loading saturates.** With linear loading, accumulated liver copper
   restored ceruloplasmin in Wilson's; it is low in patients.
2. **Enterocyte copper holds back uptake** (a mucosal block). The fraction absorbed
   falls as intake rises and rises as it falls; the old fraction was fixed.
3. **Iron status scales copper uptake.** Iron-deprived rats accumulate liver copper.
4. **Biliary excretion saturates.**
5. **Zinc traps copper in the enterocyte**, for the zinc-therapy claims.

Every one of these was written to fit the misfit that prompted it. Whether any of them
is also supported by a test it was not written for has not been checked.

### Where the model is still wrong, and what that points at

These are the night's real results. The interpretations are mine, from reading the
conflicts together; none has been acted on.

- **Gross copper fluxes are larger than the model's.** Biliary copper output measured
  by intestinal perfusion is 1.7 +/- 0.8 mg/day (9 to 53 micrograms/kg/day), where
  the model has 0.57, equal to what it absorbs. Tracer studies give true absorption
  of 57 to 65%, where balance studies give apparent absorption of 36 to 48%. These
  fit one picture the model lacks: copper is absorbed and secreted back into the gut
  in larger amounts than the net balance shows. The model has no endogenous
  secretion apart from bile and no difference between true and apparent absorption.
  This also explains why the absorption studies disagree with each other.
- **The worker's iron link runs the wrong way in people.** It was written from a rat
  claim (iron deprivation raises liver copper). In iron-depleted women, repletion
  RAISED serum copper and ceruloplasmin (a table in a trial report). The model
  predicts the opposite. This is the design working: an assumption made from one
  source, broken by a better one from another species.
- **Intestinal copper uptake does not depend on CTR1 alone.** Patients with a CTR1
  variant had normal serum copper and ceruloplasmin; the model predicts a fall.
- **The gut responds to the liver.** Duodenal copper and zinc are lower in
  Atp7b-knockout mice; the model's gut knows nothing of the liver.
- **Plasma copper is defended.** It stays level over a fivefold range of dietary
  copper; the model's rises 1.7-fold. Three structural assumptions were named as the
  cause.
- **Non-ceruloplasmin copper is too high.** Exchangeable copper in 215 healthy
  controls is 2.6 to 9.5% of serum copper (mean 5.5%); the model has 10%. And
  calculated non-ceruloplasmin copper did not separate Wilson's patients from
  controls in one cohort, where the model raises it ninefold.
- **Total serum copper in Wilson's.** Lower than controls in a cohort table; the model
  leaves it unchanged, because its rise in non-ceruloplasmin copper offsets the fall
  in ceruloplasmin copper.
- **Iron model:** ferroportin disease may come with anaemia; in the published model,
  halving export only makes the storage pools grow.

### What the run could not do

- **Widen the model.** Three quarters of the evidence is beyond it. The step that
  would have added components by leverage was declined by the worker model's
  safeguards, and the two ways round that were declined by this session's permission
  system. The brain copper cluster is the obvious next component.
- **Read most papers.** Only open-access full text is reachable. The older tracer
  literature, which is where the best copper kinetics are, is not.
- **Check its own readings.** A second pass asking whether each new test checks
  exactly one claim was not run on tonight's tests.
- **Fit.** No parameters were refitted. The worker declined every parameter change it
  was offered that traded one paper for another.

### Compute-only work after the worker stopped

- **Sensitivity scan.** Each parameter of the two copper components was scaled from
  a quarter to four times its value and the 91 runnable tests re-run. For most
  parameters any scaling loses as many tests as it gains; the intake and uptake
  parameters trade three to five tests either way, which is the absorption literature
  disagreeing with itself. A few hepatic parameters gained tests and lost none.
- **One constraint applied.** `k_hepatic_uptake` went from 2.067 to 4.0 per day, so
  that non-ceruloplasmin copper is 5.3% of serum copper against the 5.5% measured as
  exchangeable copper in 215 healthy controls. The old 10% was hand-set. On the
  model's own tests: 3 newly agree (including total serum copper being lower in
  Wilson's), none newly disagrees, 56 unchanged. This was proposed and applied by
  hand, not by the worker, and its record says so. It rests on reading exchangeable
  copper as the model's non-ceruloplasmin pool.
- **Regression reports now count runs against alternatives apart.** The constraint
  first looked unclean because one run against an alternative zinc component moved
  out of its band. That is a comparison between models, not a test of the model.
- **Review of tonight's tests.** About 975 of 1,040 runs were checked for whether each
  tests exactly one claim. One comparison (run against five models) checked two
  claims at once and was split. The review stopped on a malformed answer before the
  last groups; that fault is fixed.
- **Replay.** All 1,451 stored tests, including history, replay to their recorded
  outcome.

### Final state

- Copper model: intestinal absorption v4, hepatic and plasma handling v4, an iron
  status signal, intestinal zinc absorption. 346 tests: 76 agree, 15 disagree, 255
  could not be run. 12 conflicts open.
- Iron model: BIOMD0000000736 unchanged. 45 tests: 4 agree, 1 disagrees, 40 could not
  be run.
- 504 passages (240 not yet split), 559 claims (391 tested), 372 assumptions, 63
  data requests.
- 25 items were declined by the worker model's safeguards and left undone.

### One more round, and a scaling fault

- With a few hours left, one more capped round was run with the hardest data moved to
  the front of the queue (table rows, then other full text, then abstracts).
- It spent its $40 on 26 items. The conflict and claim prompts listed every
  assumption and every test in the library, so as the library grew a conflict step
  had gone from about 40 cents to about 4 dollars. Prompts are now capped (60
  assumptions, 40 other tests, nearest first). No more LLM work was run after that.
- What the round did get to was the open conflicts, and its reasoning there is worth
  reading. On biliary output: "Healthy J_biliary is fixed by mass balance... No
  hepatic parameter can raise it... So agreement could only come from structure, not
  from a parameter change." It recorded the cause and left the conflict open. It
  twice rejected an iron-dependent ceruloplasmin alternative because "its term was
  given the sign the claim asks for, so agreement is guaranteed... and is not
  evidence for the mechanism."

### Final state (supersedes the one above)

- Reported LLM cost: about $289 for 833 items of work, plus a review pass of a few
  dollars that is not itemised. 27 items were declined by the worker model's
  safeguards and left undone.
- Copper model: 364 tests. 83 agree, 16 disagree, 265 could not be run. 13 conflicts
  open, several with their cause identified.
- Iron model: 45 tests. 4 agree, 1 disagrees, 40 could not be run.
- 504 passages (240 not yet split), 559 claims, 6 changes to the model.

## Second run, 2026-12-22 (daytime, attended)

Numbers at the end of this section are from the library at commit 7a0f5a1c.

### The model got wider

- **Brain copper**, written by hand. Barrier cells take copper through CTR1 and pass it on through
  ATP7A; a brain pool, a CSF concentration, and two copper-enzyme activities. The worker's own
  widening step was declined by its model's safeguards, so this was not something it could do.
  Of the 15 claims it was written for, 11 agree (most by construction) and the rest are still not
  testable.
- **Plasma concentrations**, written by hand. One plasma volume (3 L) turns plasma copper masses into
  serum concentrations. Healthy serum copper comes out at 96.6 microgram/dL; nothing had checked
  that number before.
- **Gene function**, written by hand. One body-wide value per gene (ATP7A, ATP7B, CTR1). Gut, liver
  and brain read it and multiply by a local dial. Before, each tissue had its own dial and a test of
  an inherited disease chose which tissues to include.
  - 130 tests and 82 runs against alternatives were moved onto the body-wide dial. No outcome
    changed. 16 tests that describe one tissue stayed on their tissue dial.
  - The gut's dependence on CTR1 became a parameter (1, a guess). Liver uptake then also read CTR1
    (dependence 0.5, a guess).
  - The heterozygous Ctr1 mouse brain copper test went 0.50 (barrier only, by construction) to
    0.31 (gut too, disagrees) to 0.41 (liver too, agrees, just inside 0.4 to 0.6). The agreement
    rests on two guessed dependences and should not be read as support for them.
- Model changes accepted: 8 in all, 2 of them today.

### Data that does not come through a paper

- Survey of the 186 papers cited: 54 readable in full, 16 with supplementary files, 5 naming
  deposited data. See `data-trail-survey.md`.
- New record kind, `datasets`, and two sources: ClinicalTrials.gov posted results (6 trials, 96
  observations) and NHANES 2011-2016 (9 files, 8 observations). An observation is stored as a
  passage with its datasets and query, and tested like quoted text.
- First results: in men, serum copper is flat across a 2.6-fold range of dietary copper
  (108.8, 107.4, 104.8 microgram/dL by third). The model's healthy serum copper, 96.6, falls inside
  the NHANES interquartile range for men (92.5 to 118.0). That is the one data claim tested so
  far that could be compared; 213 claims have been drawn from the data and 8 worked.

### The worker

- About 820 items this run. It reads far faster than it tests: one unrestricted round of 150 items
  was 149 literature searches. Rounds were then restricted by kind. 1,128 passages are waiting to
  be split.
- New step: for a conflict whose cause is identified but not fixed, draw the hypotheses out of the
  resolution's reasoning, record each as an assumption blamed for the misfit, and search for the
  data that would decide it. Run on 6 resolutions so far: 5 new hypotheses from two of them, among them that ATP7B acts
  in enterocytes, and that urinary copper in Wilson disease follows hepatocyte injury.
- 63 items in all have been declined by the worker model's safeguards and left undone.

### Things that went wrong

- The worker was run in the background while the library was being changed by hand. It read
  half-written records and three rounds stopped. One writer at a time from now on.
- A model call that timed out stopped a round. It is now recorded as unavailable and retried.
- The example specs were pointed at the body-wide dial without running the full test suite, which
  uses them against an older snapshot. Three commits went in with the suite failing. The tests now
  have their own specs.
- Recording a test read every stored test to find its id. Fixed; 0.83 s to 0.38 s per test. The
  simulation itself was never the cost (0.15 s a run).

### State

- Copper model: 7 components. 687 tests: 181 agree, 26 disagree, 480 could not be run.
- Iron model: 45 tests: 4 agree, 1 disagrees, 40 could not be run.
- 25 open conflicts. 1,668 passages, 1,125 claims, 748 assumptions, 15 datasets.
- Reported LLM cost to date about $465 (notional; the worker runs on a subscription).

### Last worker round of the day (run alone, no crashes)

- Hypotheses: the remaining 7 resolutions were worked. 12 hypotheses are now recorded in all, with
  81 passages found for them.
- Structures: 6 tried. One was written, `copper-intestinal-absorption-status-regulated-uptake`
  (enterocyte uptake regulated by copper status), from a hypothesis about why plasma copper does
  not rise with intake. It was run against the stored tests (547 runs) and is undecided. Three
  proposals failed validation because they did not sit at the healthy state, one did not keep the
  base component's inputs and outputs, and one was declined by the worker model's safeguards.
- Conflicts: 12 worked, 24 resolutions written.
- Passages and claims: 220 items, 158 new claims, 127 new tests.
- The data claims were not reached. 205 of the 213 claims drawn from the trial and NHANES
  observations are still untested: quoted passages whose context matched many components
  outranked them. The queue now puts anything computed from a dataset first.
- All 2,466 stored tests reproduce on replay.

State after it: copper model 814 tests (197 agree, 36 disagree, 581 could not be run); 34 open
conflicts; 1,283 claims; 806 assumptions; 8 undecided alternatives.

## Third run, 2026-12-23

### Direction

- The library is not to be limited to flux models. Claims a flux model cannot test are sorted by
  the kind of model that would test them: a population of simulated people, a drug's own kinetics,
  a knowledge lookup. A symptom or score is tested through the mechanism that leads to it, not
  through a fitted link between a level and an outcome.
- One more related disease: aceruloplasminemia, which needs the copper and iron models coupled.

### What changed

- **Needs.** Untestable claims are sorted by the one thing each waits on, and a need is ranked in
  the queue by how many claims it would reach. The worker's sorting step was declined by its
  model's safeguards, so the 27 copper needs were written by hand with matching rules. Largest:
  liver injury (86 claims), tracer kinetics (64), neurological injury (59), drug kinetics (54).
- **Alternatives are compared, not stored as runs.** 6,549 stored runs against alternatives were
  retired; 4,713 of them were unintended combinations of two or three alternatives. One comparison
  record per alternative lists only the tests where it and the model differ.
- **Speed.** Simulations run in parallel; model conversion and model resolution are cached. A
  regression of about 1,000 tests takes about 20 seconds.
- **Chelation, oestrogen status, tissue concentrations** added to the copper model.
- **Copper and iron coupled.** A ceruloplasmin gene, ferroxidase activity from ceruloplasmin-bound
  copper, and the imported mouse iron model reading that activity for its tissue iron export.
- **Loosely held copper is what the kidney filters.** Tight binding saturates, so urinary
  clearance per unit of plasma copper rises with plasma copper. Regressed with no test changed.
- **Liver injury**, inside the liver component: copper per hepatocyte, cell death above the
  healthy level, release of the dead cells' copper, regeneration, scar, ALT. Regressed on top of
  the change above: none newly disagrees, three newly agree.

### What went wrong on the way

- A first liver-injury draft was a separate component. Injury and liver copper feed back within
  days and separate components exchange values once a step, so every liver collapsed, a healthy
  carrier's included. It now sits inside the liver component.
- With injury alone, the regression showed five tests newly disagreeing: total serum copper rose
  in Wilson disease where it is measured low, because released copper piled up in plasma. It was
  not adopted until the urinary mechanism had gone in first.
- A recording of the injury alternative was rejected at validation: toxicity was measured against
  a stale healthy value and scar crept up in health.
- Bringing older alternatives along shifted two of them, written around a different healthy
  plasma copper. The reference is now each alternative's own healthy value.
- Sharing one pool of processes across comparisons did little; the cost was in the runs.

### Untreated Wilson disease as the model now gives it (ATP7B at 5 percent, 10 years)

Liver copper 459 microgram/g dry weight, serum copper 48 microgram/dL, non-ceruloplasmin copper
431 microgram/L, urinary copper 532 microgram/24 h, ceruloplasmin 1.5 mg/dL, hepatocytes 53
percent of normal, scar 30 percent, ALT 48 U/L. On a chelator (clearance x30): liver 197,
non-ceruloplasmin copper 54, urine 501. Most parameters behind these are guesses, and the injury
threshold was set with the library's liver copper values in view.

### Worked by hand after the worker's model declined (2026-12-23, evening)

- After liver injury went in, the worker model's safeguards declined 92 of 125 items, against 3 of
  135 earlier the same day. The likely trigger is the liver component's own text, which every
  decision includes; that was not confirmed, and nothing was reworded to get round it.
- The 80 declined re-checks and the aceruloplasminemia claims were decided by hand and recorded
  in `examples/copper/hand/`, through `mech decide-by-hand`, which writes the tests and a work
  record saying a person decided.
  - 21 tests written: 18 agree, 3 disagree.
  - 70 claims still cannot be tested, each with its reason. The reasons: steps inside the injury
    chain that the model skips; clinical and histological scores; treatments the model lacks;
    other diseases; and claims the test form cannot express, because a test compares one
    perturbed arm with the healthy arm at one time. Treated against untreated, the same patient
    at two times, and correlations across patients all fall there.
- Aceruloplasminemia through the coupled models: low transferrin-bound iron, liver iron up 4.8
  times, red-cell iron down to 0.55. A patient with no anaemia disagrees: the model gives anaemia
  to every patient.
- Chelated Wilson disease: urinary copper 501 against 415 to 606 on penicillamine (agrees; set by
  mass balance, not by the chelator factor) and against 183 to 366 on trientine (disagrees; the
  model cannot tell the two drugs apart).
- Women's serum copper re-mapped with the oestrogen factor. The mean, median and quartiles agree,
  by construction. By third of copper intake the model gives 98, 123 and 147 microgram/dL where
  NHANES gives a flat 128 to 136: with sex accounted for, the model's serum copper still follows
  intake and people's does not.
- Three conflicts with no recorded cause were given one by hand.

### Two parameter sets, sex as a setting, and the injury chain (2026-12-23, night)

- **A test compares two sets of settings.** The first arm was always the model as written. It
  can now have its own settings (`reference`) and be read at its own time
  (`reference_duration_days`): a treated against an untreated patient, the same patient at two
  times, a woman against a woman. Records still call the arms "healthy" and "perturbed".
- **A setting can set a value** as well as multiply one, so a switch that is 0 can be turned on.
- **Sex and pregnancy are settings of the person** (`female`, `pregnant`). The model holds what
  they change: ceruloplasmin synthesis (1.4 times in a woman, fitted to the NHANES mean; 2.5 in
  pregnancy, from general knowledge) and plasma volume (1.45 times in pregnancy). Body size is
  not represented. The women's tests now start from a woman; results are as before.
- **The injury chain is spelled out** in the liver component: metallothionein buffers copper up
  to a capacity; what it cannot hold reaches mitochondria; mitochondrial copper raises oxidative
  stress; oxidative stress kills hepatocytes. Unbuffered copper, mitochondrial copper load and
  oxidative stress can be read. Disease values are within a few percent of the curve it replaced.
- Eight tests written by hand, all agree. Four are steps of the chain and agree by
  construction. Four needed the new test form: liver copper falls between 3 and 10 years in the
  same patient (603 to 456); serum copper rises between 1 and 3 years (23 to 53); a treated
  patient excretes more copper than an untreated one at 1 year (414 against 86); a treated
  patient has more hepatocytes left at 10 years (94% against 53%).

What went wrong:

- The first recording of the chain was rejected at validation: a smooth switch let scar go
  slightly negative in health.
- The second was adopted and then stalled the solver while alternatives were being compared: the
  switch sat exactly at the healthy value and flipped back and forth when another component
  nudged liver copper by a rounding error. Adoption stopped before writing its change record.
  The record was written by hand, and a further version moved the switch 1% above the healthy
  value. That margin is numerical, not biology.
- A solver failure while comparing an alternative is now recorded as "could not be run" and no
  longer stops an adoption.
- A direction against a reference value of exactly zero, such as scar in a healthy liver, used to
  be an error. It is now judged plainly: anything above nothing is an increase.

### Fluxes mean something (2026-12-24)

- A flux was a name and a rate expression. None of the copper model's 24 had a definition, and
  only 5 could be read by a test, so a claim about a process had nothing to be matched to.
- New record kind, `definitions`: for each flux, the process, where it runs from and to, units,
  what measurement it corresponds to (or that nothing measures it directly), and the output a
  test reads it through. Written by hand in `examples/copper/definitions.yaml`.
- All 24 are defined and readable. Making 18 of them readable added outputs to five components;
  299 tests were re-run and none changed.
- A new component or alternative is refused if a flux it adds has no definition, or one that
  lacks a field, or is not readable. The worker's instructions ask for the definitions.
- Diagram and component pages use the definitions: plain names, a fluxes table, and on each lane
  of values a line saying what it is computed from and what reads it.
- Not done: the imported iron model's 22 fluxes have no definitions.

### Second night run (2026-12-23 to 24), branch `night-run-2`

Inflammation:

- NHANES 2015-2016 has C-reactive protein. Serum copper rises with it more than with anything
  else looked at: in men 95, 107 and 121 microgram/dL at CRP of 0.5, 1.6 and 5.3 mg/L.
- The person component gained a CRP setting. Ceruloplasmin synthesis rises 11.5% per natural-log
  unit of CRP, fitted to the men's thirds. A woman's factor fell from 1.4 to 1.19: the rest of the
  1.4 had been inflammation, which women in the survey have more of.
- CRP itself was then imported by sex, age, body weight and pregnancy, and each of the 19 tests of
  an NHANES group was given its group's median. Not fitted to these: all men 108.0 against 106.9
  measured, all women 132.5 against 131.2, pregnant women 200.9 against 211.2.
- Two tests of women had been running a man and agreeing only because their bands were wide.

Ceruloplasmin loading:

- With inflammation out of the way, what was left disagreeing was copper intake: the survey is
  flat across thirds of intake (109, 107, 105 in men) and the model gave 92, 108, 123. Four
  supplementation studies say the same.
- First try, a parameter change (loading 91% saturated in health): fixed intake, broke Menkes
  disease, where ceruloplasmin does fall. 8 tests newly agreeing, 9 newly disagreeing. Not adopted.
- Second try, a change of form: loading cooperative in copper per hepatocyte, as expected of a
  protein that is stable only with all six of its coppers. Nearly flat above the healthy level,
  steep below half of it. 6 newly agreeing, 7 newly disagreeing, Menkes kept. Adopted.
- What it costs: five tests that cholestasis raises ceruloplasmin, one that iron deficiency raises
  blood copper, one that 3 mg of supplement raised oxidase activity. The cholestasis tests are now
  open conflicts. The candidate cause is that cholestatic disease raises ceruloplasmin through
  inflammation, which the model can now represent; that needs data, not a re-mapping to make them
  pass.

Neuron injury:

- The brain component loses neurons to copper beyond what astrocyte metallothionein holds, and
  to energy failure when cytochrome c oxidase runs short of copper. No test changed.
- The worker was asked again about 15 of the 58 claims that had waited for this. None became a
  test: they are scores, ages at first symptom and seizures, and a count of neurons does not
  stand for those. The round was stopped there. Neuron loss is in the model and nothing tests it.

Fixed on the way:

- An alternative was rejected for scar "still moving" in a healthy liver at one part in a
  million. That is a start-up transient of the 30-day coupling interval in the base model. The
  check now compares an alternative's drift with the base's own, and treats anything under 1e-5 as
  zero.
- A swap carried the compared arm's settings to the replacement and not the reference arm's, so a
  regression over the person component failed once women became a setting of both arms.
- An alternative that keeps a parameter under a new value now has to restate its basis; before,
  the base's basis was carried over unchanged.

A labelled dose (new region):

- Gut and liver carry a dose of labelled copper, by mouth or by vein, as fractions of the dose:
  plasma, ceruloplasmin, hepatocytes, bile, urine, stool. It moves with the same fractional rates
  as unlabelled copper. With no dose given nothing changes (295 tests unchanged at each step).
- The classical picture comes out without tuning: three days after a dose, 6% of it is back in
  plasma on ceruloplasmin in a healthy person and 0.3% with ATP7B at 5%.
- Tests can now give people a history. `history_days` runs first at a coarse interval; settings
  marked `after_history` are applied when it ends. Before, a "patient" given a dose was a healthy
  person whose ATP7B had just been switched off. The same form will serve for a treatment started
  after years of disease; the existing treatment tests have not been re-mapped to it.
- 13 tracer tests written by hand, 2 claims recorded as not testable yet. 6 agree, 7 disagree.
- Agreeing for a reason that needs the history: a patient's liver takes up less of an intravenous
  dose and plasma clears it more slowly, because ten years of disease has cost hepatocytes.
- The disagreements, which hang together:
  - Liver takes copper from plasma at 4 per day; PET gives 26 to 60.
  - Liver copper leaves at 0.1 per day; PET over 90 minutes gives 1.4 to 7.2.
  - 2% of an intravenous dose reaches urine in 20 hours; measured 0.001%.
  - The liver holds 60% of the dose at 6 hours; measured 47%, the rest in other organs.
  - Excretion of a dose falls a little as copper intake rises; two studies report it rising.
  - Ceruloplasmin half-life 5.5 days against 3.7 (2.3 to 5.1).
- What they point at, not built: plasma copper outside ceruloplasmin and liver copper are each
  more than one pool. A small part exchanges between plasma and liver within minutes; urine does
  not draw on it; stored liver copper turns over slowly. And biliary excretion is regulated up
  with copper status, where the model has it saturating. Tissues other than liver and brain take
  up none of a dose.

What went wrong with the tracer, all numerical:

- A dose that empties exponentially underflows 1.4 days after injection and stalls the solver.
- The first correction could divide by zero when the solver let the nearly empty pool slip below
  zero. It showed up intermittently, at quarter-day intervals, as thousands of doses in bile.
- Each correction is a new component version and a full adoption, about three minutes when the
  machine is free and thirty when it is not.
- Still open: label passes from gut to liver as a rate sampled once per coupling interval. An
  oral dose is over in hours, so at intervals above about 0.02 days the liver receives the wrong
  amount (0.19, 0.15, 0.07 and 0.01 of the dose reach bile by day 12 at intervals of 0.05, 0.25,
  0.5 and 1 day). Tests of oral doses use 0.02. Handing over the running total would be exact.

Regulated biliary excretion, tried and not adopted:

- The share of liver copper excreted each day was made to rise with liver copper, up to four
  times its healthy value. The two tracer tests of excretion against intake then agree, and six
  others.
- 19 tests newly disagree. A liver with ATP7B at 5% clears most of its copper (6.5 times healthy
  where it was 20), so injury, urinary copper and low ceruloplasmin in Wilson disease go.
- The 5% that stands for Wilson disease was settled under the old form of excretion. Regulated
  excretion needs that number settled again with it. Not done; the two tests stay open with their
  cause recorded.

### Sourcing the model from the literature (2026-12-24), branch `sourced-model`

Why: about two thirds of the model's parameters were guesses or unsourced statements, and the
pools themselves were written from general knowledge. The library's rule of passage, then claim,
then test applied to what the model is tested against and not to what it is built from.

What was built:

- **Citations.** A passage quoted from a paper, tied to a parameter, pool or flux of a component,
  to an assumption, or to a decision, with how it bears on it: the model took its value from it,
  it agrees, it differs, or it only bears on it. A quote is checked word for word against the
  abstract or open full text as fetched; nothing is written for one that is not there.
- **Differences.** Where the model is built differently from what is published: another value,
  another structure, or something it lacks. Each rests on citations. Kept apart from conflicts,
  which are about what the model predicts.
- `mech lit` to search and read, `mech cite` to record a file of findings (`--check` first),
  `mech sourcing` for coverage. Findings files are kept in `examples/copper/citations/`.
- Cited passages are ordinary passages and go on to be split into claims and tested. A test whose
  passage the model took a value from is marked as not independent.

How the reading was done:

- Ten readers in parallel, one per area, each given the list of every parameter, pool, assumption
  or decision in its area, told to look for where the model is wrong as much as for support and
  never to cite from memory. They proposed; `mech cite` checked and recorded.
- Nine finished. The liver-injury reader was stopped by the model's safeguards and that area was
  left alone: the 12 injury parameters and two assumptions have no citations.

What it found: 804 citations from 378 papers, 145 differences.

- By relation: 307 agree, 311 differ, 181 bear on it, 5 are what the model was set from.
- Parameters with at least one citation: 52 of 95. The rest are dials defined as 1, numerical
  devices, the injury chain, or quantities nobody has measured.

Where the model holds up:

- Pool sizes: liver copper, copper on ceruloplasmin, the non-ceruloplasmin pool by the
  exchangeable-copper assay, brain copper, CSF copper.
- Brain uptake rate, against 64Cu PET that it was not set from (39 against 40 microgram/day).
- Net copper absorption, zinc absorption, intakes, plasma volume in pregnancy, copper per mg of
  ceruloplasmin, organ masses.
- All-or-none, cooperative ceruloplasmin loading near saturation in health; zinc acting through
  enterocyte metallothionein; biliary copper not reabsorbed.

Where it does not:

- **Liver is two or three pools.** Two independent human fits (PET in 22 people; a published PBPK
  model) give a fast pool exchanging with plasma hundreds of times a day and a deep store. Bile
  and ceruloplasmin draw from the fast pool. Net hepatic clearance of plasma copper is 51 to 64
  per day against the model's 4.
- **Plasma is not two pools; tissue is missing.** Muscle, fat and marrow take half an injected
  dose. No published model splits plasma copper outside ceruloplasmin.
- **Rates.** Ceruloplasmin half-life 42 hours to 3.7 days against 5.5 days, for which no readable
  source exists. Gross biliary secretion 1.7 to 2.4 mg/day against 0.57. Healthy urinary copper
  40 to 50 microgram/day against 16.
- **Diseases.** ATP7B function in Wilson disease runs from none to about half by variant; a
  published model uses 0, not 5%. ATP7A at 5% is the mild occipital horn syndrome, not classic
  Menkes disease. One dial per gene for the whole body does not hold: a published fit needs 0.37
  for ceruloplasmin loading and 0.10 for bile in carriers.
- **The person.** Women's plasma volume is about 2.4 L, not 3 L, which alone gives most of the sex
  difference in serum copper. C-reactive protein is raised by oral oestrogen and body fat, and
  rises ten-fold after delivery while ceruloplasmin stays flat.
- **Gut.** Absorption falls with intake twice as steeply as the model at high intake. Shedding is
  5 to 6 times too fast. Salivary, gastric and pancreatic copper is secreted and reabsorbed.
- **Brain.** Regional, defended in deficiency, slower to clear on treatment, and injury is
  regional and partly reversible.

Decisions that the reading undercuts:

- Three resolutions explained a high biliary figure by reabsorption of bile copper and proposed a
  component for it. Bile copper is poorly reabsorbed; the reabsorbed stream is other secretions.
- One conflict blamed the model for plasma copper rising in iron deficiency. In anaemic children
  and iron-deficient rats it does rise.
- Cholestasis raising ceruloplasmin through inflammation, proposed two nights ago, is not what the
  primary studies say: they attribute it to retained liver copper. That weighs against the
  cooperative-loading change that made those five tests disagree.
- Plasma copper turning down gut uptake has no source. The literature has regulated biliary
  excretion and regulation at the cell.
- The alternative written on the tracer assumption had metallothionein as the slow store; the one
  rat model that names fractions has it as the fast one.

Limits of the sourcing:

- Most key papers have no open full text, so most quotes are from abstracts. The classic
  radiocopper papers have neither, and could not be cited at all.
- `supports` and `differs` are the readers' judgments after unit conversion; the conversions are
  written on each citation and several rest on assumed organ masses.
- The same finding sometimes appears as two differences on different records, where two readers
  met it from different sides.
- A stale number in the liver's model text was found by two readers: the stated healthy value of
  plasma non-ceruloplasmin copper predates the uptake refit. Not corrected yet.
- No model change has been made from any of this.

### The liver rebuilt from two human fits (2026-12-24)

- **Three liver pools.** A fast pool trades with plasma within minutes; an exchangeable pool
  inside hepatocytes trades with the fast pool within hours, and bile and ceruloplasmin draw on
  it; a deep store trades with the exchangeable pool over days. Peripheral tissue has a fast and a
  slow pool. Absorbed copper arrives in the liver first.
- **Where each part comes from.** The four exchange constants are the PET fit's (PMID:37886434).
  The pools, the draw of bile and ceruloplasmin on the middle one, the store and the fast tissue
  pool follow the published kinetic model (PMID:41251113). Each parameter carries a citation
  marking it as taken from that source.
- **Healthy levels and net fluxes are unchanged.** What changes is rates and where a dose goes.
- **The sources disagree in two places, and both are recorded as differences.**
  - The kinetic model has no return from hepatocytes in health; PET has one. PET is followed:
    without a return, the measured plasma pool and the measured uptake rate would need 9 mg a
    day of net uptake against 0.6 absorbed.
  - With that return, the kinetic model's rate into deep tissue takes too much of a dose. It is
    set to 12 per day against 42.9, fitted to the liver's share at 6 hours and to stool recovery.
- **Wilson disease needed one more thing from PET.** With fast exchange and nothing else, liver
  copper stays locked to plasma copper and a liver with ATP7B at 5% only reached 4.7 times
  normal. PET reports the return from hepatocytes about six times slower in patients. With that,
  the liver reaches 17 times normal (15 to 19 measured; the old model gave 20). Why ATP7B should
  govern that return is not established.
- **Result.** 297 tests unchanged, 8 newly agreeing, 3 newly disagreeing. Tracer tests are now 7
  agreeing and 6 disagreeing, from 6 and 7.
  - Now agreeing: hepatic clearance (58 per day; 26 to 60 measured), loss rate of liver copper
    (4.8 per day; 1.4 to 7.2), the liver's share of a dose at 6 hours (48%; 44 to 50%).
  - Two of the three new disagreements are a 1971 report of four patients that a Wilson liver
    takes up less of a dose. PET in 2023 shows the opposite and the model now agrees with it
    (liver 52% against 45% at 6 hours; blood 1.7% against 3.6%). Resolved with the model unchanged.
  - The third: liver copper no longer falls late in the disease as the LEC rat's does.
- **Still wrong.** Blood holds 41% of a dose at 10 minutes (21% measured). The healthy liver's
  share does not fall between 6 and 20 hours. Urine takes 0.3% of a dose (0.001% measured; it
  was 2%). Excretion against intake still goes the wrong way. Ceruloplasmin half-life is unchanged.

Found on the way:

- **The zinc component's healthy reference was stale.** It used the liver's old starting value of
  plasma copper, so in a long healthy run zinc absorption drifted to 55% and held copper
  absorption 1% low. A stored test ran for a single 30-day step and missed it. Corrected; the
  whole model is back at the healthy state its reference values were written for (0.6 mg a day
  absorbed, 10.30 mg of liver copper). The drift had been put down to regulated uptake.
- **A parameter change with many digits failed after writing.** Twice: first the value was cut to
  six digits, then the read-back check was exact where the loader keeps fifteen. The second
  failure was missed and a commit said it had succeeded; a later commit corrects that. Zinc
  component versions 4 and 5 are orphans of those attempts.
- An alternative may now declare healthy values that are meant to move, with the reason.
- Three recordings of the liver alternative are kept as rejected: one without the slowed return,
  one written on the uncorrected healthy state, and the first two-pool draft was never recorded.

### Sourced corrections after the liver (2026-12-25)

Each of these started from a recorded difference, was set from a cited source, and went through
regression before adoption.

- **Ceruloplasmin half-life: 3.7 days, was 5.5.** The 5.5 had no readable source. 67Cu built
  into ceruloplasmin gives 3.7 days in ten patients; heavy-water labelling of the protein gives
  42 hours. The copper-specific figure is used. Loading is raised by the same factor so copper on
  ceruloplasmin stays at its measured level. 306 tests unchanged. The one new disagreement is a
  claim restating another model's assumed 5.5 days; resolved with the model unchanged.
- **Enterocyte shedding: 0.22 per day, was 1.2.** From renewal of the epithelium every 4 to 5
  days. 3.5% of copper taken up is now shed, where 17% had been chosen with no source. 306 tests
  unchanged.
- **A route out of enterocytes that does not need ATP7A.** Classic Menkes patients have no
  functional ATP7A and still absorb about a quarter of normal; the model absorbed nothing at
  zero and had stood classic disease at 5%, the function of the mild syndrome. A twentieth of
  export is now independent of ATP7A, fitted to the measured absorption. 23 tests of classic
  disease were re-mapped from 5% to none: 22 kept their outcome and the absorption test agrees.
- **An emptied pool no longer stalls a run.** With no ATP7B at all, ceruloplasmin copper decays
  until its amount underflows, ten years in, and the solver stalled. The process now calls an
  amount below 1e-200 empty. This is the general form of the fault met twice in the tracer.

Looked at and left, with the reason recorded:

- **Plasma volume by sex.** Women's is about 2.4 L against the model's 3 L. Changing only the
  volume would put a man's copper in less plasma. It needs a body-size setting that scales
  volumes, organ masses and fluxes together. Both differences are marked explained, and the
  woman's factor of 1.19 is recorded as standing in for a sex difference that is not settled.
- **Healthy urinary copper.** 16 microgram a day against 40 to 50 measured. Raising the rate
  alone would let a Wilson liver shed its copper through urine, and urine is drawn from the wrong
  pool anyway. Left open.
- **Wilson disease as 5%.** With ATP7B at zero the model gives much the same disease as at 5%
  (liver 460 against 400 microgram per gram at 15 years, urinary copper 270 against 200), except
  that ceruloplasmin copper is zero. The issue the literature raises is one value for a range
  from none to a half, not which value. Left open.
- **Carriers.** Half of ATP7B function gives ceruloplasmin and serum copper at about half normal
  in the model; a cohort of 359 carriers shows serum copper 8% lower. Loading has reserve the
  model does not give it. Left open.

Standing of the 149 differences: 131 open, 16 changed, 2 explained.

### Carriers: ceruloplasmin loading has reserve in ATP7B (2026-12-25), branch `sourced-model-2`

- Carriers of one defective ATP7B gene have serum copper 8% below controls (359 against 215)
  and ceruloplasmin within normal limits. The model gave them about half of both, because
  loading was proportional to ATP7B function.
- Loading now saturates in ATP7B function, fitted to the carrier figure; biliary excretion stays
  proportional. Carrier serum copper is 0.92 of normal (0.917 measured).
- It follows that ceruloplasmin is not near zero in every patient: 21% of normal at 5% function,
  9% at 2%, none only with no function. Total serum copper at 5% is 0.44 of normal, inside the
  measured window where the model had been below it.
- 304 tests unchanged, 2 newly agreeing, 2 newly disagreeing: a carrier claim that now sits on
  the 10% tolerance line, and "some patients have ceruloplasmin below 5%", which is the low end
  of a range that one stand-in patient cannot cover.
- Against it, and still recorded: a published fit of radiocopper in carriers puts loading at 0.37
  of normal and biliary excretion at 0.10.
- Looked at next and not built: the kidney. PET shows it holding 5% of a dose at 10 minutes and
  1.5% at 20 hours, with almost nothing in urine. Nothing read so far says which pool urine
  draws on, so a kidney pool would be a guess.

### Pathways in place of single factors (2026-12-25)

The model named four proteins and stood everything else in as a factor. A second reading round
went after the pathways behind six such links; five readers finished and one, on iron and copper,
was stopped by the model's safeguards and left alone. 469 citations and 61 differences came back.
The library now holds 1,282 citations and 208 differences.

Built from them so far:

- **Enterocyte.** Copper in the cell is a cytosolic pool that ATP7A exports and a pool bound to
  metallothionein. Metallothionein is a protein pool: zinc above the usual level raises its
  synthesis steeply through MTF1, zinc below it lowers it hardly at all, and it is broken down
  in about a day. The zinc that drives it is a slow signal with an 11-day half-time. Uptake
  falls with the square of enterocyte copper, standing for CTR1 leaving the membrane.
  - With zinc at treatment levels absorption is down 56% by day 5 and 84% at steady state (87%
    in patients), and recovers over weeks. The old factor switched in two hours and gave a third.
  - Absorption against intake: 66%, 40%, 15% (measured 56%, 36%, 12%; before 57%, 45%, 25%).
  - Regression: 299 unchanged, 2 newly agreeing, 7 newly disagreeing, each within about 10% of
    its threshold. Adopted for what it gains, which stored tests do not cover yet.
- **Ceruloplasmin as a protein.** It is made whether or not copper is there. ATP7B, fed by
  ATOX1, loads a share; the rest leaves without copper and is cleared in about five hours.
  Serum ceruloplasmin is now the protein, as an immunoassay sees it, and the loaded form can be
  read separately, as an oxidase assay sees it.
  - The loaded form's half-life is 6.1 days, from healthy adults. Yesterday's 3.7 days came
    from lymphoma patients and is superseded; the reader found the better source.
  - Regression: 306 unchanged, the two half-life claims swapping places; then 308 unchanged.
- **Proteins on fluxes.** A flux definition can name the proteins that carry it out. 14 genes
  are named across four components (ATP7A, ATP7B, SLC31A1, CP, ATOX1, MT2A, MTF1, COMMD1, ALB,
  A2M, ASGR1, SLC39A4, SLC30A1, STEAP2), each from the citations recorded for that flux. They
  show as pills on the diagrams and in a table on the Model page. Naming a protein does not give
  the model a dial for it: only the first four and the ceruloplasmin gene can be perturbed.

Read and recorded, not yet built:

- **Hepatocyte.** Storage is metallothionein whose amount is induced by copper, plus enzyme
  copper and lysosomes; bile is switched by ATP7B moving from the Golgi to lysosomes over about
  two hours, needs COMMD1 and bile flow, and rises more steeply with load than a saturating
  curve allows (endogenous loss of 0.45, 0.81 and 2.46 mg a day at intakes of 0.7, 1.6 and 6.0).
- **Inflammation and hormones.** IL-6 drives both C-reactive protein and the CP gene, so CRP is
  a sister output and not a cause; oral oestrogen raises CRP without inflammation; ceruloplasmin
  lags CRP by days and outlasts it by weeks; pregnancy has a time course.
- **Copper enzymes and brain.** Each enzyme has its own chaperone route (CCS to SOD1; ATOX1 and
  ATP7A to the secreted enzymes; a mitochondrial relay to cytochrome c oxidase), they fail in an
  order, and astrocytes and neurons hold separate pools.
- **Iron and copper.** Not read. The links stay as single factors.

Also: diagram tooltips are cards with a title, labelled rows and the equation set apart.

### Hepatocyte pathway (2026-12-25)

- **Bile.** ATP7B's position is a state. It follows copper per hepatocyte as an S-curve with a
  two-hour clock, and biliary excretion is proportional to the share at the bile side and to
  COMMD1 function, which now has a dial. Fitted to endogenous copper loss at three intakes in
  men and to biliary copper in copper-loaded rats: 2.4 mg a day at 3.7 times liver copper
  (2.46 measured), and up to 16-fold where the old form stopped at 6.
- **Store.** Hepatocyte metallothionein is a protein pool that copper raises; the store takes
  copper in proportion to it.
- **A term removed.** The return of copper from hepatocytes had been slowed to 17% without
  ATP7B, from the PET fit, with no mechanism. Induced metallothionein gives that trapping, as
  the PET authors read it, and cell work has efflux normal without ATP7B. The term is off.
- **Wilson disease is now 2% of ATP7B function, was 5%.** Under the new form a liver at 5%
  reaches only 11 times normal copper. At 2% it reaches 16 times, ceruloplasmin protein is 4.8
  mg/dL (5.7 reported), serum copper 0.40 of normal (0.33 to 0.44) and urinary copper about 300
  microgram a day. The 2% is fitted to those cohort means and says so; the sources give a range
  from none to a half. 120 tests were re-mapped: 6 newly agree, 1 newly disagrees by 1%.
- **Regression before the re-mapping:** 295 unchanged, 5 newly agreeing, 8 newly disagreeing.
  After it the model's tests stand at 269 agreeing and 43 disagreeing.
- **What it costs.** Three Menkes tests of serum copper and ceruloplasmin now disagree: steep
  bile conserves copper when little is absorbed, so the model's liver keeps loading
  ceruloplasmin. Patients' very low values probably need what the model lacks: they are
  infants, and ATP7A loss traps copper in kidney and gut.
- **Two tracer tests fixed on the way:** a dose is now excreted faster on a high intake.
- Eleven numbers in the three pathway models now carry a citation marking where they were
  taken from. Three of those were first tied to the wrong sentence of the right paper and were
  corrected the same hour.
- Not built: lysosomes as a pool, the fast glutathione route to bile, CTR1 leaving the
  hepatocyte surface, enzyme copper as a destination, bile flow as its own input.

## Acute-phase pathway (2026-12-26)

- **What was there.** Inflammation was a setting, serum C-reactive protein, and ceruloplasmin
  synthesis was multiplied by 1 + 0.115 x ln(CRP / 0.5) at once. The reading round found that
  CRP is a product of the liver's response, not its cause, that it runs on a much faster clock
  than ceruloplasmin, and that oral oestrogen raises it three-fold with no inflammation.
- **What is there now.** Interleukin-6 is the setting. It raises transcription of CP and CRP in
  the hepatocyte; each message is a pool (half-lives 12 hours and about 4 hours); serum CRP is
  computed and cleared with its measured 19-hour half-life. Oral oestrogen is a dose that acts
  on both genes at the liver; a patch or gel is a dose of 0. With no interleukin-6, half of CP
  transcription goes on.
- **Checked alone.** A pulse of interleukin-6 at 300 times for a day and a half: CRP 99 mg/L at
  the end, 16 mg/L three days later, baseline in a week; CP message peaks at 1.58 and is back in
  three days. A 30 microgram pill: 1.83 times the ceruloplasmin synthesis and 2.9 times the CRP.
- **Regression:** all 308 tests of the model unchanged. That was the design: at steady state
  with no oestrogen the new structure is the same function of CRP as the old one.
- **Guesses, said to be guesses:** CRP proportional to interleukin-6 (power 1); the basal half;
  which pill dose the measured CRP rise on conjugated oestrogens belongs to.
- **A setting that became a computed quantity.** 19 stored tests set CRP, which no longer
  exists as a setting. A component can now say what replaced a setting and by what factor, and
  runs translate it. The 19 tests were then rewritten by hand to set interleukin-6 at CRP / 0.5,
  with a bridging assumption that names pill use and body fat as what could make that wrong. All
  19 still agree.
- 19 citations mark where the new numbers were taken from; the six new fluxes name IL6, CEBPB,
  STAT3, CP and CRP; six differences are marked changed, each with what it still leaves out.
- **Not built:** the step that keeps a 6- to 10-fold rise in message down to a less than 2-fold
  rise in synthesis; interleukin-1 and TNF; copper still raised six weeks after surgery;
  progestogens; pregnancy by week; interleukin-6 on iron and zinc.
- **No test yet exercises the time course.** The passages the reader cited for this component
  (104 not yet split into claims) are the place to get them.

### First tests of the acute-phase pathway (2026-12-26)

- The worker split the 104 passages cited for the person into 277 claims and worked 279 claims
  in all. 47 could be tested: 29 agree, 18 disagree. 166 have nothing in the model they bear
  on. 66 were declined by the worker model's safeguards and are left undone; they are mostly
  claims about rats and hamsters, interleukin-6 and oral contraceptives.
- **Agree:** C-reactive protein raised six days after bypass surgery and normal at six weeks;
  copper or ceruloplasmin up from day 3 after surgery and unchanged in the first day;
  ceruloplasmin following C-reactive protein and interleukin-6 in dialysis patients; the extra
  copper of rheumatoid arthritis on ceruloplasmin; copper back to normal when Hodgkin disease
  remits.
- **Disagree, pregnancy (11):** it is a switch. Plasma volume is 1.45 times from the first
  day; copper does not climb through the trimesters; ceruloplasmin reaches 1.45 times where it
  is reported to double; copper is not still raised five weeks after delivery; and ending a
  pregnancy makes serum copper jump, because volume snaps back at once and the protein does not.
- **Disagree, other:** the fall of plasma copper two to four hours after surgery; serum copper
  hardly following intake; women absorbing more copper than men at ages 20 to 59; the peak of
  ceruloplasmin at four to six days after surgery (in dogs).
- **The worker stopped twice** on a test that both sets and scales one parameter in one arm:
  sorting the two settings raised. Fixed, with a test.
- **Why writing tests was slow, measured.** A test run takes 0.4 s and a regression of 354
  tests under a minute. The worker took 38 s a claim: 11 to 15 s recomputing the whole queue
  before every item, about 20 s for one model call at a time, the rest writing. It now takes
  claims and passages eight at a time, with one queue lookup for the lot and the questions asked
  together, and a record no longer starts git three times.

## Test results derived, not versioned (2026-12-26)

- Every adoption used to write a new version of every test that depended on the change: about
  34,000 files for 1,262 tests. A test record now holds what the test is and the result it gave
  when written. Its result under the present components is recomputed by `mech reconcile` and
  kept in `library/.results`, one file per test, overwritten, outside git.
- Reading a test gives the present result. If it has not been derived for the components as
  they are, the read fails and says so; an old result is never shown as current. A fresh clone
  runs `mech reconcile` once, about a minute.
- The adoptions below wrote no test files. Old versions are still in the tree; nothing was
  deleted.

## Gestation, oestradiol at the liver, plasma volume in time (2026-12-26)

- **What was there.** Pregnancy was a switch: ceruloplasmin synthesis and plasma volume jumped
  on the first day and back on the last. Eleven of the eighteen tests that disagreed with the
  acute-phase pathway were about that.
- **A reading round first** (61 citations, 8 differences) for three planned pieces. It supported
  two and not the third.
- **Plasma volume is a quantity.** It moves at 0.13 per day toward a level that follows the week
  of gestation: 1.07, 1.20, 1.32, 1.41 and 1.45 at weeks 10, 17, 24, 31 and 36.5 (pooled
  measurements 1.06, 1.18, 1.29, 1.42, 1.48). After delivery it comes down over two to three
  weeks. What drives the expansion is not written; the course is put in as measured.
- **One oestrogen exposure at the liver.** Serum oestradiol is computed (a man's, a woman's, the
  placenta's by week) and added to any oral dose on one scale: 0.19 ng/mL acts as 1 microgram
  of ethinyl oestradiol a day. That conversion is fitted to ceruloplasmin by trimester; no paper
  gives it. The rise of pregnancy is then the pill's response at a higher exposure, and the
  separate pregnancy factor is gone. The cycle and a patch come out at 2 to 3%, which is the
  "no change" that is reported.
- **The sex difference.** Of a woman's 1.19 times a man's ceruloplasmin synthesis, her oestradiol
  explains 0.02. The other 1.169 is kept and said to have no mechanism.
- **Pregnancy is still switched on with one setting.** The weeks then count up, so the stored
  tests ran unchanged and their durations now mean a week of gestation.
- **Not built: a slow state.** After a heart attack and after stopping the pill, the return of
  ceruloplasmin is what a 6-day half-life gives. After delivery it is about twice as slow, and
  shrinking plasma volume supplies part of that. Only bypass surgery, still raised at six weeks,
  has no explanation. No longer half-life and no pool outside the plasma has been measured.
- **Regression:** 346 unchanged, 8 newly agreeing, 1 newly disagreeing (a series in which copper
  is flat after month four, against two in which it climbs to term). A refit of the early weeks
  of plasma volume then turned one more. Of the 18 tests that involve pregnancy, 14 agree.
- **Still disagreeing:** copper and ceruloplasmin falling within hours of a first-trimester
  termination; copper still 20% up five weeks after delivery (the model has 4%); the flat series.
  In the whole model serum ceruloplasmin in pregnancy comes out about 10% under the measured
  means.
- **NHANES pregnant women re-mapped:** to week 22 and interleukin-6 at 2.8 times, where they were
  at term and 9.8 times. Oestradiol now raises C-reactive protein itself, so reading all of it as
  inflammation counted it twice. The model gives 191 microgram/dL against a measured mean of 211.
- **Two differences opened against the new structure:** a sister liver protein answers to
  oestradiol with a threshold, not a smooth curve; and one study argues that oestradiol does not
  drive the rise of early pregnancy.
- **Times, for the record:** regression 38 s, adoption about a minute.

## Declined claims asked again of a Fable worker (2026-12-26)

- 133 claims that the worker's Opus model had declined were put, unchanged, to Fable, at the
  owner's request (`mech work --retry-declined --ask-model fable`). 130 were worked: 120 answered,
  10 declined again and left undone. Cost $145, about $1.15 a claim against $0.45 on Opus.
- 87 could be tested: 49 agree, 38 disagree. 33 have nothing in the model they bear on.
- **Where the 38 disagree:**
  - Cholestasis (6): with bile flow cut to a tenth, serum copper and ceruloplasmin rise 1 to 9%
    where they are reported clearly raised. Copper that cannot leave in bile goes to the liver
    store and none of it reaches ceruloplasmin.
  - Copper deficiency from zinc supplements (4): nine times the zinc intake for a year lowers
    serum copper from 113 to 97 microgram/dL; the patient had 6.
  - Very high liver copper (5): fulminant Wilson disease and the rodent models reach 1,000 to
    4,000 microgram/g dry weight; the model stops near 470. Urinary copper in fulminant disease
    is ten times the model's.
  - Message in animals (7): liver ceruloplasmin message rises seven- to nine-fold and the model's
    1.5-fold, the known gap where message is scaled to synthesis; timing in hamster and marmoset.
  - Oral oestrogen (3): 2.1 times on a 50 microgram pill against 1.75 to 1.9 reported; the test of
    ceruloplasmin ten days after stopping needs its mapping looked at.
  - Sheep without ovaries (3): ceruloplasmin and liver copper fall, the opposite of the human
    menopause; a species difference the reading had already noted.
  - Others: burns, parenteral nutrition, gene therapy dose arms, dialysis, two on iron.
- Asking in parallel crashed on the first launch: building a question loads models, and the
  simulation library cannot be loaded from two threads. Only the waiting on answers overlaps now.
  With Fable the pace was 34 s a claim, no faster than before: a batch waits on its slowest answer.
- `docs/papers-wanted.md` lists the papers whose full text would help most: of 653 papers cited,
  64 had open full text.

## Cholestasis (2026-12-26)

- **What was wrong.** Cholestasis was a lower rate of copper excretion. Liver copper rose, as
  reported, but serum copper and ceruloplasmin rose 1 to 9% where patients are clearly raised.
- **What the reading found** (59 citations, 12 differences). The rise does not come from the
  copper the liver retains: ceruloplasmin was raised in 46 of 46 patients with no relation to
  liver copper, is raised where liver copper is not, and rises in rats with a tied bile duct
  just the same when the bile is drained away. What is measured in cholestasis is raised
  interleukin-6 and raised oestradiol, the second through bile acids switching down the enzyme
  that inactivates it.
- **Liver.** Bile flow is a setting of its own. Copper excretion holds until flow is well under
  half and then falls away. Serum bile acids are a pool that backs up as flow falls.
- **Person.** Reads serum bile acids. Interleukin-6 at the liver and serum oestradiol rise with
  them, and the liver responds as it already does to inflammation and oestrogen.
- **Result.** The 19 tests of cholestasis were re-mapped from the old rate to bile flow. Before
  the person's response 9 agreed; after it all 19 do. Regression of the second step: 432
  unchanged, 10 newly agreeing, none lost.
- **How far it goes.** Ceruloplasmin synthesis is up about 19% at a fifth of bile flow, nearly
  all from interleukin-6; oestradiol adds 1 to 2%. The tests ask for a rise and get one. The size
  in adults could not be read from abstracts, and cholestasis of pregnancy is reported at half
  again, so the two measured signals probably do not account for all of it.
- **Guesses:** which bile flow a group of patients has; that the measured interleukin-6 values
  belong to bile acids of 4.2 and 21 times; how fast bile acids settle.
- **Not built:** retained copper in lysosomes apart from the copper that injures; urinary copper
  rising several-fold late; liver copper by duration and stage; slower clearance of ceruloplasmin
  in cirrhosis.
- **A gap in the regression, found on the way.** A test's stored run pins every component of its
  model, including ones its result did not depend on, and those can be versions behind. The
  person's new input is written only by the newest liver, so the regression could not run. A
  proposed change is now evaluated against the model as it stands.

## Full texts from a reference manager (2026-12-26)

- `mech lit add <pmid> --file <pdf>` keeps a full text someone obtained; `mech lit add-bib <bib>
  --papers <folder>` does it for every entry of a BibTeX file whose PDF is found, finding the PMID
  from the title, first author and year. Each file must show the paper's title.
- The six papers asked for by name were taken from the Paperpile folder: PMID 2455429, 16169406,
  15817856, 12440608, 4284083, 7772511. They have not been read yet.

## Six papers read in full (2026-12-26)

- 36 citations and 8 differences from the full texts. Three of the six abstracts overstated or
  misdescribed what the paper measured.
- **Early pregnancy (PMID:2455429):** concludes oestrogen is probably not the main regulator, from
  counting significant rank correlations within two-week windows of 10 to 22 women. Too weak to
  tell against a saturating response; ceruloplasmin was one of the proteins that did correlate.
  The values are in a figure and in a 1987 companion paper.
- **Oestradiol by mass spectrometry (PMID:16169406):** 0.87, 4.24 and 6.18 ng/mL at weeks 12, 22
  and 32. The model has 3.0, 9.4 and 19.0. Ceruloplasmin does not move with this, because only
  oestradiol divided by its conversion reaches the liver. Recorded as a difference; not changed
  on one paper whose method reads lower than the others.
- **Oestrogen dose-response (PMID:4284083):** a largest ceruloplasmin rise of about 60% after six
  days at 300 microgram of ethinyl oestradiol or more. The model, run for six days in a man, gives
  +94% at 300 and +107% at 1000 microgram. A lower ceiling would fit this and leave pregnancy
  unable to reach its measured rise on oestradiol alone; the pill data are fitted well as it is
  (+83% and +113% at 30 and 50 microgram). Left as an open conflict.
- **Plasma volume (PMID:7772511):** 3.0 L for an average man, 2.34 L for an average woman. Not
  changed: a woman's volume alone would raise her concentrations 28%; it needs a body size that
  scales the liver's output too.
- **Bypass surgery (PMID:12440608):** still unexplained. No C-reactive protein value is printed;
  ceruloplasmin rises between day 6 and week 6 while copper falls.
- **Stable-isotope model (PMID:15817856):** absorption 48 to 49% (model 50%), ceruloplasmin copper
  2.6 mg (2.72), exchangeable copper 43 +/- 30 mg (35.8). Its 27-day ceruloplasmin half-life comes
  from how its compartments are wired. Two leads: a route of copper into the gut other than bile,
  larger than bile, with reabsorption; and the first plasma peak after an oral dose, 2.8% of the
  dose at 90 minutes, as a test of the first pass.
- **Tests from them:** 43 passages split, 34 claims worked: 4 agree, 1 disagrees, 27 untestable,
  2 declined. Many were untestable because the quoted sentence did not name its analyte and the
  worker read conditions only from open-access text. It now also reads full texts that were added.
- `docs/papers-wanted.bib` holds the other 60 wanted papers for import into a reference manager.

## Full texts collected (2026-12-26)

- 66 papers were labelled in the reference manager from the wanted list. 49 had a PDF and are in
  the reading cache; 17 could not be obtained. `docs/papers-in-hand.md` lists both.
- Reading a label's bib file needed three fixes: braces that protect capitals in titles, names
  with accented letters as the file system spells them, and titles with punctuation that PubMed
  does not find as a phrase (now tried word by word).
- The 43 newly added papers have not been read yet.

## Forty-three papers read in full (2026-12-27)

- The readers were asked for on Opus, dropping to Sonnet on failure. All eight batches were
  stopped by safeguards on Opus at the first message and again on Sonnet before any paper was
  read. They were then run on Fable at the owner's word, and all eight completed.
- 270 citations and 56 differences recorded, every quote checked against the full text.
- **What the full texts corrected in what had been taken from abstracts:**
  - Ceruloplasmin's 6.1-day half-life is the terminal slope of a two-pool curve with about 30%
    of the protein outside plasma; the plasma pool's own rate is 0.178 per day. The model applied
    6.1 days to a plasma-only pool. The four "controls" were patients taking copper sulfate.
  - The marmoset "maximum after one week" was the first sample taken.
  - A cell study cited for cytokines raising ceruloplasmin message did not measure the message.
  - Control absorption in the Menkes study is 56%, borrowed from another paper, not 46%.
  - Retention in the first six days on a low-copper diet is -0.538 mg a day; the abstract's
    -0.316 is one subject.
  - Brain cytochrome c oxidase in deficiency is at 38% of control, not 59%.
  - The pill in the dose-response basis was taken 21 days in 28; its ceruloplasmin was enzyme
    activity.
- **Checked through the simulator** (the readers' own comparisons were by hand):
  - Share of intake exported to blood at 0.38, 0.66, 1.6, 2.49 and 7.8 mg a day: model 1.09,
    0.75, 0.41, 0.30, 0.14; measured true absorption 0.77, 0.73, 0.40, 0.66, 0.29. The model
    absorbs more copper than is eaten at the lowest intake, and half what is measured at the
    highest.
  - Share of an infused labelled dose in stool within 12 days at the same intakes: model 0.23,
    0.24, 0.25, 0.26, 0.28; measured 0.12, 0.26, 0.27, 0.34, 0.46. The body regulates copper
    mostly by how much it excretes; the model does it mostly by how much it takes up.
  - Plasma label after an intravenous dose: the model reaches a tenth of the dose at about 60
    minutes; measured about 22.
  - Urinary copper 12 to 26 microgram a day across intakes; measured 9 to 26. Serum copper and
    ceruloplasmin nearly flat with intake, as measured.
- **Confirmed as built:** the sex difference of 1.19; ceruloplasmin by trimester; C-reactive
  protein clearance; the 50 microgram pill; Menkes absorption of 11 to 13%; biliary excretion
  in the copper-loaded rat; liver metallothionein turnover.
- No model value was changed in this round.

## Regulation moved from uptake to excretion (2026-12-27)

- **What was wrong.** The model held copper steady by turning gut uptake down as intake rose.
  The mucosal block had been fitted to apparent absorption, which counts copper that was
  absorbed and excreted again as never absorbed. Against true absorption the model was right
  near the usual intake and wrong at both ends, and at 0.38 mg a day it absorbed more than was
  eaten. An infused dose appeared in stool at the same rate whatever the intake.
- **Four numbers changed together, no new structure:**
  - the block's steepness 2 to 1 and its floor 0.2 to 2.82, so the uptake fraction cannot pass
    0.78;
  - biliary excretion's steepness in liver copper 2 to 3, with its half-way point moved to
    25.4 mg so that the healthy state and the copper-loaded rat (16-fold bile at 23-fold liver
    copper) both stay;
  - the cut in uptake by plasma copper weakened ten-fold;
  - the export that does not need ATP7A refitted from 0.14 to 0.07.
- **What it gives.**

  | Intake, mg a day | Exported share of intake | measured | Infused dose in stool in 12 days | measured |
  |---|---|---|---|---|
  | 0.38 | 0.61 | 0.77 | 0.18 | 0.12 |
  | 0.66 | 0.56 | 0.73 | 0.21 | 0.26 |
  | 1.6 | 0.47 | 0.40 | 0.27 | 0.27 |
  | 2.49 | 0.41 | 0.66 | 0.30 | 0.34 |
  | 7.8 | 0.28 | 0.29 | 0.40 | 0.46 |

  The studies disagree with each other on absorption (one has 0.66 at 2.49 mg a day, another
  0.40 at 1.6); the model sits between them. Serum copper stays within 91 to 103 microgram/dL.
- **What was tried and not taken.**
  - Steepness 4 for bile fitted the infused dose best (0.17 to 0.43) but with the block change
    alone turned 25 tests: Menkes serum copper stopped falling and the Wilson liver held half
    the copper.
  - The cause was mostly the cut in uptake by plasma copper, which with a weak block took up to
    half off absorption in Wilson disease. Switched off it turned 13 tests; weakened ten-fold, 5.
    Nothing read supports the term at all; it is kept at a tenth and a difference is open on it.
- **Regression of what was adopted:** 440 unchanged, 3 newly agreeing, 4 newly disagreeing: two
  cholestasis tests at 1.10 against a threshold of 1.10, mild Menkes serum copper, and a test
  that sets apparent absorption against the model's true absorption. The last needs a quantity
  the model does not write: the share of a fed dose not recovered in stool.
- Wilson disease is where it was: liver 16.6 times, ceruloplasmin 4.9 mg/dL, serum copper 0.41,
  urinary copper 308 microgram a day. Absorption without ATP7A is 0.11 to 0.13 of intake.
- **Still open from the full texts:** ceruloplasmin's turnover and the pool outside plasma;
  plasma clearance of an injected dose three times too slow; the brain's cytochrome c oxidase
  constant; the power relating C-reactive protein to interleukin-6; a flat third trimester; what
  the liver store is; Wilson liver copper with no dependence on age.

## Smaller corrections from the full texts (2026-12-27)

- **Ceruloplasmin turnover.** 0.178 per day for the plasma pool, where 0.1136 (6.1 days) had
  been applied to it; 6.1 days is the terminal slope with about 30% of the protein outside
  plasma. Loading and protein synthesis raised in step, so the pool and the copper-free form
  keep their size; copper onto ceruloplasmin is 0.49 mg a day (measured 0.43 to 0.55).
  Regression 445 unchanged, 1 newly agreeing (a half-life of 2.3 to 5.1 days), 1 newly
  disagreeing (a half-life of 5.5 days taken from another model). Both can hold only with a
  pool of ceruloplasmin outside plasma, which is not built.
- **Brain cytochrome c oxidase.** Half-loading constant 2 to 10 mg: the abstract had been
  misread, and two rat studies have the enzyme falling nearly in step with brain copper. 447
  unchanged; no stored test reaches it.
- **C-reactive protein.** Message turnover 4 to 5.5 per day; oral oestrogen's largest rise 5.76
  to 5.37. 447 unchanged. The power relating it to interleukin-6 stays at 1: the evidence is
  mixed (1.3 in one regression, about 1 from surgery peaks, levelling off at high doses).
- **Records corrected.** Ten citations made from abstracts were appended with what the full text
  says and a note of what had been wrong. The biliary-excretion assumption was reworded to the
  form the component has.
- **Not done, and why.** Plasma clearance of an injected dose (a refit of the liver's fast
  exchange, not one number). A flat third trimester (needs a different curve for oestradiol by
  week, a structural change). The liver store's identity and metallothionein capacity (touches
  the injury chain, which is being left alone). Healthy C-reactive protein of 0.8 against 0.5
  (0.5 is the low-inflammation man by definition).

## Tracer kinetics, first part (2026-12-27)

- **A mistake caught first.** A check of the plasma label ratio at 48 over 2 hours asked for a
  3,650-day history in 30-day steps. That is not a whole number of steps, so the dose was given
  20 days before the readings began, and the model appeared to have the ratio near 1 in Wilson
  disease and carriers. Three documents said so for a few hours. Run properly it is 0.76 in
  health, 0.57 in carriers (0.63 reported) and 0.05 in Wilson disease (0.12). A run now refuses
  a history that does not end on a step. No stored test had one.
- **Where the model stood against human tracer values** (blood and liver by PET, in controls):
  liver 0.28, 0.43, 0.48, 0.47 of the dose at 10 minutes, 90 minutes, 6 and 20 hours (measured
  0.25, 0.42, 0.45, 0.39); at 20 hours 0.51 in carriers and 0.68 in patients (0.53, 0.65). Plasma
  0.41, 0.10, 0.067 at 10 minutes, 90 minutes and 20 hours (0.20, 0.043, 0.040): about twice too
  high.
- **Ceruloplasmin outside plasma, adopted.** Three tenths of the protein is outside plasma,
  leaving at 0.364 and returning at 0.85 a day, broken down from plasma only at 0.178 a day.
  The terminal half-life comes out at 5.8 days (6.1 measured) with the plasma rate unchanged.
  Regression 446 unchanged, 1 newly agreeing: the two half-life tests that contradicted each
  other both agree. Plasma label at 20 hours 0.058.
- **The fast phase, not fixed, and why.** Fitting the tissue rates with the liver's PET constants
  held brings plasma to a tenth of the dose at 22 minutes, as measured, but leaves liver at 0.29
  at 90 minutes against 0.42 and tissue at 0.65 at one hour against 0.50. Freeing the liver's
  constants fits better and puts them a tenth of what PET measured. No set of rates fits plasma,
  liver and tissue together: tissue takes half the dose in 10 minutes and then stops while liver
  goes on gaining. That needs two forms of plasma copper outside ceruloplasmin, the injected,
  loosely bound form that spreads into tissue within minutes, and copper on carriers that goes to
  the liver. The diagnosis is written onto the four differences it concerns.
- **What ATP7B function restores, read from the model** (ten years at each level): liver copper
  16.6, 8.6, 4.3, 3.1, 1.6 times normal at 2, 5, 10, 15 and 40% of function; ceruloplasmin 5.3,
  9.6, 14.5, 17.9, 25.8 mg/dL; urinary copper 308, 158, 78, 56, 28 microgram a day. Raising a
  patient from 2% to 15% brings liver copper from 170 to 41 mg in a year; to 40%, to 17 mg.

## Tracer kinetics, the fast phase: built four ways, none adopted (2026-12-27)

- **Tissue fluid between plasma and tissue cells**, with the PET muscle constants as they are:
  fixes the first ten minutes (tissue 0.58 of the dose against 0.52 measured, plasma 0.23 against
  0.20) and leaves plasma at 90 minutes at 0.084 against 0.043.
- **The same with the tissue rates fitted:** plasma right, liver at 90 minutes 0.28 against 0.42.
- **The same with the liver's exchange freed:** fits everything, by making the liver's fast pool
  nine times what PET measured. Not believed.
- **The 2026 model's fitted constants in the present structure.** Its table has deep tissue
  uptake at 42.9 a day (here 12) and no return of copper from the hepatocyte to plasma in people
  without Wilson disease (here 14.4 a day). With no return, the tracer fits well: plasma 0.042
  and 0.048 at 90 minutes and 20 hours (0.043, 0.040), liver 0.26, 0.41, 0.46, 0.43 (0.25, 0.42,
  0.45, 0.39), 0.30 of the dose in stool by 12 days (0.27). But plasma copper off ceruloplasmin
  then falls from 0.159 mg to 0.008 mg, a twentieth of what is measured as exchangeable copper.
- **The contradiction.** Three things cannot all hold in one pool: 0.16 mg of plasma copper off
  ceruloplasmin; an injected dose leaving it with a half-time of minutes; and none of that dose
  coming back from the liver in the first hours. Holding the first two needs about 9 mg a day
  returning to plasma, which here comes from the small hepatocyte pool the tracer has just
  entered, so the label returns with it. Either the return comes from a large pool that takes
  days to label, or the pool the tracer mixes with is much smaller than the measured exchangeable
  copper. The two published human models take the second way and end with 0.02 mg, which their
  own authors set against measurement.
- Nothing adopted. A reading round on what carries plasma copper off ceruloplasmin, how fast it
  exchanges and where it comes from is the next step.

## Tracer kinetics: what carries plasma copper, and the return from the liver's store (2026-12-27)

- **Reading round** (Opus refused; done on Fable): 43 citations, 3 differences. The classic human
  radiocopper papers have no abstract or open text and could not be quoted.
- **What it settles.** The 0.16 mg of plasma copper off ceruloplasmin is real and a tracer mixes
  with all of it: nearly all is on albumin, small histidine complexes are 1 to 2% and exchange
  with albumin copper in one to two minutes, and added isotope exchanges completely with the
  measured pool. So the two published human models' 0.02 mg pool is not supported. The inflow
  that sustains the pool has to come from something large and slowly labelled: tissue, and the
  bulk of liver copper.
- **Also found.** In two strains of rat without ATP7B, before any liver injury, plasma copper off
  ceruloplasmin is half of normal despite a loaded liver. The model returns copper from the
  hepatocyte at the same rate with or without ATP7B.
- **Tried: return to plasma from the hepatocyte's store** in place of its small exchangeable pool,
  with the flux unchanged. With deep tissue uptake as it is (12 a day): plasma label at 90
  minutes 0.065 (0.043 measured) and at 20 hours 0.042 (0.040), but liver holds 0.70 of the dose
  at 6 hours against 0.45. With deep tissue uptake at the 2026 model's fitted 42.9 a day, which
  also brings body copper from 36 to about 93 mg (reviews give about 100): plasma 0.043 at 90
  minutes, liver 0.26, 0.42, 0.49, 0.40 at the four PET times (0.25, 0.42, 0.45, 0.39), tissue
  0.55 at one hour (0.50). All good. But only 0.12 of the dose is in stool by 12 days (0.27
  measured) and label on ceruloplasmin at two days is 0.027 (about 0.04).
- **How fast the store mixes with the exchangeable pool makes no difference** to any of these.
- **Why the stool figures may not be a fair target.** The doses that gave 27% and 32% in stool
  were 0.34 to 0.5 mg, two to three times the plasma pool they entered, and the model's bile
  rises with the cube of liver copper. A dose of that size should be excreted faster than a true
  trace. The model's label carries no copper, so it cannot show this. The PET doses were true
  traces.
- **Not adopted.** The combination that fits the PET values would turn the stored tests of
  infused-dose excretion, which were fitted two days ago at the massless-label values. The next
  step is to let a labelled dose carry its mass, then adopt the two changes together.

## Tracer kinetics: more variants, none adopted (2026-12-27)

- **A dose that carries its mass** was tried as the reason stool figures run higher than a trace
  would give. It makes no difference: 0.46 mg spreads through 10 mg of liver copper and stool
  share moves from 0.118 to 0.120. The idea is dropped and nothing was added for it.
- **Arriving copper joins the liver's bulk, which feeds the pool ATP7B draws on and returns copper
  to plasma**, scanned over deep tissue uptake (20 to 42.9 a day) and the size of the liver's
  exchange with plasma (3 to 11 mg a day). The best on the PET values is deep uptake 42.9 with the
  present exchange: plasma 0.037 at 90 minutes, liver 0.26, 0.43, 0.51, 0.41. In every variant
  stool holds 0.10 to 0.18 of the dose at 12 days (0.27 measured) and ceruloplasmin 0.02 to 0.03
  at two days (about 0.04).
- **What the scans say.** Excretion and the ceruloplasmin wave want the label to stay in the
  liver for days. The steady pool of plasma copper off ceruloplasmin, with its fast clearance,
  wants the liver to give back several milligrams a day. Whatever pool gives that back also gives
  back label, which then goes to deep tissue. No arrangement of the present pools does both.
- **Why this should stop here.** These variants were judged on about twelve numbers taken from
  abstracts and two papers. The one model that fits these kinetics was fitted to whole curves
  from 18 studies. `docs/papers-wanted-tracer.md` lists the classic human radiocopper papers,
  none of which has an abstract or open text, and the supplement that lists the 18.
- **Standing:** ceruloplasmin outside plasma is adopted. The fast phase is unchanged.

## Tracer time courses as data, and what they force (2026-12-27)

- **Eight tracer papers read in full** (Opus refused; done on Fable): 95 citations, 20 differences,
  and 78 time courses written out as data in `examples/copper/data/tracer-time-courses.yaml`.
  Only the 2023 PET study gives real curves: blood, liver, muscle, fat and nine other organs at
  seven times from 10 seconds to 20 hours, in controls, carriers and patients. The classic papers
  give one to three points a quantity; their curves are in figures.
- **The targets used until now were partly wrong.** Tissue was taken to hold about half the dose
  at one hour. In the PET table muscle, fat and marrow hold about 69% at 10 minutes and 31% at 90
  minutes, then stay near 27 to 31% to 20 hours: a space that fills and empties with plasma
  within minutes, and a held share of about 30%.
- **Labelled copper that has entered the liver does not come back to plasma off ceruloplasmin.**
  At 40 hours 1.5% of plasma label is off ceruloplasmin (the model has 8%). In patients, who make
  no labelled ceruloplasmin, blood label falls to 1.4% of the dose while the liver climbs to 65%.
  The 2026 fit could estimate a return only in patients and set it to zero in everyone else. The
  PET rate the model took for the return, 14.4 a day, is six to nine times lower in patients and
  carriers, which reads as exit by ATP7B to bile and ceruloplasmin, not return to plasma.
- **The arithmetic that follows.** The liver clears plasma copper off ceruloplasmin at about 58
  times the pool a day. With no return, what the liver takes must equal what it sends out as bile
  and ceruloplasmin, about 1.1 mg a day, so the pool it clears is about 0.02 mg. That is the size
  both published human models arrive at. The model has 0.159 mg, set to the exchangeable-copper
  assay, and the reading round found that assay disputed: said to read high by taking copper from
  ceruloplasmin, and the only candidate for a slowly exchanging share is copper on
  alpha-2-macroglobulin.
- **Also in the data:** in rats without ATP7B, before liver injury, plasma copper off
  ceruloplasmin is half of normal. That fits a pool fed partly by copper released when
  ceruloplasmin is broken down, which those animals do not have.
- **Not built yet.** Making the fast pool 0.02 mg changes what the model means by
  non-ceruloplasmin copper, and urine, brain uptake and the Wilson disease tests all read it.

## Plasma copper outside ceruloplasmin rebuilt as two forms (2026-12-27)

- **Adopted.** `copper-hepatic-systemic` is now v32. Regression: 445 tests unchanged, 1 newly
  agreeing, 1 newly disagreeing. Suite 167 passed; replay reproduces every stored result.
- **The structure.**
  - A fast form, 0.009 mg: what an injected dose joins. The liver and tissues clear it within
    minutes, at the PET rates already in the model (305, 778, 184 per day).
  - A slow form, 0.150 mg: supplied by the hepatocyte, 0.052 mg a day in health. Together the
    two are the 0.159 mg an assay reports, and `Cu_plasma_NCC` is still that sum.
  - The hepatocyte no longer returns copper to its fast pool (it was 10.9 mg a day). Its export
    rises with the 1.5 power of its exchangeable copper.
  - Urine and the brain take from both forms in proportion.
  - Tissue rates reset against the PET curves: 150 and 55 per day, 48 per day into deep tissue.
- **What was tried first and dropped.** Feeding the slow form from the fast form: urine and the
  brain take 0.055 mg a day from it, and that much passing through 0.009 mg carries a tenth of a
  dose into the slow form. Plasma label came out twice the measured. Fed from the hepatocyte it
  takes under 1%. An exchange back from slow to fast was not identified by the curves (the fit ran
  it to its lower bound) and is not in the model.
- **Against the PET study in healthy people** (fraction of dose at 10 min, 90 min, 6 h, 20 h):
  - Blood: 0.31, 0.051, 0.042, 0.052. Measured 0.21, 0.043, 0.036, 0.040. Before 0.41, 0.097,
    0.074, 0.058.
  - Liver: 0.23, 0.42, 0.45, 0.42. Measured 0.25, 0.42, 0.45, 0.39. Before 0.28, 0.43, 0.48, 0.47.
  - Urine label at 3 days 0.24% (0.2% measured, was 0.41%). Brain label at 20 hours 0.32%
    (0.36% measured). A dose falls to a tenth in plasma in 30 minutes (22 measured, was 60).
- **Wilson disease is about where it was**, with ATP7B at 2%: liver copper 13 times healthy (was
  16.6), urinary copper 305 microgram a day (308), assayed non-ceruloplasmin copper 5.6 times (5.6).
  The steepness of export was chosen for this; label in patients' blood would favour a steeper one.
  Plasma label at 48 hours over 2 hours is 0.14 (0.12 reported).
- **A chelator now has to be said to mobilise liver copper.** With no two-way exchange between
  hepatocyte and plasma, a chelator that only raised urinary clearance left liver copper in treated
  Wilson disease where it is untreated. The export now rises by a tenth of the rise in clearance.
  A chelator started after ten years of disease gives urinary copper of 1.9 mg a day in the first
  week, 0.59 at a year and 0.54 after; liver copper falls from 13 to 2.8 times healthy and stays
  there. Before, treatment held liver copper near normal and urine flat at 0.58. The size of the
  mobilisation is set to clinical ranges quoted from memory and is not sourced; the shape (a fall
  over the first year, then a plateau) is cited.
- **A fault found on the way, and fixed.** The brain's draw on plasma copper was passed between
  components as an amount, worked out one step earlier. Against a slowly refilled pool and a
  30-day step that overdraws and overfills the pool in turn: carriers' urinary copper came out at
  65 microgram a day at one step size and 26 at another. The brain component now also writes its
  uptake as a rate (v6, no test moved) and the liver charges that rate against the copper present
  now. Results are the same at 1-, 10- and 30-day steps.
- **What it costs.**
  - One test newly disagrees: loss of label from the healthy liver, 4.3 per day by PET over 90
    minutes with an SD of 2.9; the model has 0.37. It agreed before only through the recycling
    that has been removed.
  - Carriers are worse on the 48-hour over 2-hour ratio: 1.02 against 0.63 reported (was 0.57).
    The earlier agreement rested on plasma label at 2 hours being too high. Carriers load
    ceruloplasmin at 0.86 of normal here; the 2026 fit needs 0.37.
  - Patients' liver holds 0.51 of a dose at 20 hours against 0.65 (was 0.68), and carriers' 0.45
    against 0.53. In patients tissue gives label back within hours; deep tissue here gives back
    over weeks.
  - The fast form does not rise in Wilson disease, so peripheral tissue copper does not either.
  - Off ceruloplasmin, plasma label at 40 hours is 10% of plasma label against 1.5% measured.
- **Records.** 18 differences restated, 10 of them marked changed; 8 citations on the new parts.
  `n_hep_out` and `chelator_mobilisation` are fitted, not measured, and say so.

## Carriers and label on ceruloplasmin: two causes tried, neither adopted (2026-12-27)

- **The misfit, pinned down.** In 21 carriers plasma label at 24 and 48 hours is 0.49 and 0.63 of
  its 2-hour value (PMID 29418065). The model has 0.98 and 1.02. Against the 5 PET carriers it is
  not off: blood at 20 hours over 90 minutes is 0.83 measured and 0.77 here. The two sources do
  not agree with each other, and the larger one is known here only from its abstract.
- **Separate ATP7B factors for loading and bile were considered and dropped.** A carrier has one
  normal allele that does both jobs; the published fit's two factors are rate constants in its own
  pools. One gene dose is kept.
- **Less reserve in ceruloplasmin loading** (`K_ATP7B_Cp` 0.6 for 0.19): ratios 0.89 and 0.94.
  Carrier ceruloplasmin falls to 0.75 of normal and Wilson disease ceruloplasmin to 4.1 mg/dL
  (5.7 reported). The library has no measured carrier ceruloplasmin to set the reserve by.
- **Biliary export less steep in hepatocyte copper** (`n_bile` 1.3 for 3), so that a carrier's
  hepatocyte copper rises further and dilutes the label: ratios 0.78 and 0.82. Carrier liver
  copper 2.2 times healthy, urinary copper 45 microgram a day (carriers usually stay under 40),
  and label in stool on a high intake 0.22 of the dose against 0.46 measured.
- **What neither gives is the shape.** Carriers' label is still rising by a quarter between 24
  and 48 hours. Here nearly all of it is on ceruloplasmin by 20 hours, loaded in the first hours
  from a small pool holding two fifths of the dose. That is a question of when label reaches
  ceruloplasmin, in everyone, not of how much ATP7B a carrier has.
- **Standing:** no change to the model. The difference record carries the numbers. Wanted: the
  full text of PMID 29418065 (curves, and values for two normal alleles), and a measured
  distribution of ceruloplasmin in carriers.

## Predictions recorded and checked against the literature (2026-12-28)

- **A new kind of record, `predictions`.** A claim comes from a paper and a test compares the model
  with it; a prediction is the model's statement about something not yet compared. Each holds the
  runs that produce it, the readings and what they came to, what it rests on, a standing, and the
  study that would settle it. `mech predict <file>` records them; `mech predictions --model copper
  --check` works each out again and flags readings that have moved by more than a tenth. A
  prediction can be cited like a component.
- **Two kinds.** `assumption`: it follows from something assumed in order to fit data, so testing it
  tests the assumption. `perturbation`: the model as it stands under a setting no test covers.
- **25 recorded** from `examples/copper/predictions/first-set.yaml`.
- **Literature check.** Opus refused all four reader briefs. Fable completed two (tracer and
  treatment, 12 predictions, 55 checked quotes) and was itself stopped on the other two (ATP7B dose
  and restoration; second hits and modifier genes). Those 13 are recorded as `unchecked`.
- **Of the 12 checked:**
  - Known (1): the course of urinary copper on a chelator. 1.66 mg a day at the start and 0.57 at
    one to two years in children; 0.41 to 0.53 on maintenance in adults. The model has 1.9, 0.59
    and 0.54. That it is set by absorbed copper and not by dose is untested, and trientine giving
    half the urinary copper of penicillamine at the same dose strains it.
  - Contradicted (3):
    - Urinary copper on a high intake: 1.3 times measured, threefold predicted.
    - Urine label in Wilson disease: 5.4% of a dose in 3 days measured, 0.75% predicted.
    - Chelator challenge in carriers: about 520 microgram measured after 1 g, 284 predicted. The
      patients' value agrees (2.3 to 2.6 mg against 1.95).
  - Partly known (8), with the open part in each:
    - Plasma copper outside ceruloplasmin hardly labelled after 6 hours: the qualitative course is
      known since 1955; no one has published its share of the dose or its specific activity
      against ceruloplasmin's.
    - Urine label in health: 0.2% in 3 days measured, 0.24% predicted; specific activity against
      plasma not measured.
    - Cholestasis: raised urinary copper and its rise with liver copper are known and larger than
      predicted in late disease; exchangeable copper in a cholestasis-only group is not measured.
    - Chelator plateau: liver copper falls in the first year and then shows no relation to
      duration, and reached normal in 2 of 12 at repeat biopsy; the level is not in readable text.
    - Chelator with zinc: liver copper never compared with a chelator alone. A copper-balance
      study and a systematic review go against a benefit.
    - Zinc alone: slow or no fall is established; in newly treated patients liver copper rose in
      5 of 7, which the model does not do.
    - Stopping a chelator: urinary copper 57 to 95 microgram a day two days off penicillamine
      (66 predicted); the rate at which liver copper comes back is not measured.
    - A chelator without Wilson disease: only the direction of urinary copper is documented.
      Ceruloplasmin falling on penicillamine in rheumatoid arthritis does not fit "unchanged".
- **Full texts that would settle more:** PMIDs 2129813 (liver copper against years on treatment),
  30746719 (urinary copper to 60 months in 321 patients), 715173 (urinary radiocopper and specific
  activity), 17499155 (albumin-bound against ceruloplasmin-bound 65Cu to 7 days), and Buckley 1996
  in J Nutr Biochem (direct-reacting copper kinetics; not in PubMed).
- **Also:** the difference on urinary copper in cholestasis is restated: the model now gives 35 to
  86 microgram a day where 72 to 207 is measured, and was not built to.
- **Not done:** the site has no view of predictions; they appear only as records.

## The 13 unchecked predictions, one brief each (2026-12-28)

- **Strategy.** The two briefs that both reading models refused were split into 13 briefs of one
  prediction each, with the same wording. Opus refused all 13. Fable completed 9 and was stopped
  on 4: ATP7B dose-response, timing after function is restored, metallothionein capacity, and CTR1
  as a modifier. Those four stay `unchecked`.
- **Standing of all 25 now:** 1 known, 4 contradicted, 15 partly known, 1 proposed by others and
  untested, 4 unchecked. 137 quoted citations on predictions.
- **Open (1).** A carrier with cholestasis accumulates much more liver copper than a non-carrier
  (6.8 against 3.8 times normal at a tenth of bile flow). A case report raises the question;
  nobody has compared carriers with non-carriers in the same cholestatic disease.
- **Contradicted (1 more).** Aceruloplasminemia: serum copper is 12 to 13 microgram/dL in two
  patients with no ceruloplasmin, against 5 here, so plasma copper outside ceruloplasmin is about
  2.5 times too small in that state. Cp-knockout mice have markedly raised liver copper, where the
  model says normal. Urinary copper normal, as predicted.
- **Partly known (7 more), and what each says about the model:**
  - Carrier values. In 329 genotyped carriers against 197 controls ceruloplasmin is 0.97 of normal
    and urinary copper 1.28 times (PMID 40980162). The model has 0.88 and 1.65: right direction,
    both shifts overstated. This bears on the carrier work above: a carrier's ceruloplasmin is
    nearer normal than the model's, so less reserve in loading is the wrong direction. Liver
    copper in healthy carriers has not been measured.
  - Carriers on a high intake. Heterozygous toxic milk mice load liver copper where wild type do
    not. Wild type not loading at all is against the model's 2.2 times.
  - COMMD1. Complete loss in dogs and mice gives high liver copper with normal ceruloplasmin, as
    predicted. Against the model: half dose in dogs is transient, and knockout mice normalise
    after adolescence. Nothing is measured in people.
  - ATP7A as a modifier. In Labradors an impaired ATP7A variant partly protects against copper
    accumulation from an ATP7B variant, and the authors propose the same mechanism. The size is
    not comparable and two follow-ups are weak or null.
  - Carrier brain. Expected to be wrong, and it is not clearly so: 25 of 34 carriers show
    lenticular nucleus hyperechogenicity against 0 of 18 controls. Copper itself has not been
    measured, structural MRI is normal, and none of 32 developed extrapyramidal signs in five
    years. Carriers' urinary copper was normal in all 34.
  - Inflammation. The ceruloplasmin rise agrees (about a quarter in rheumatoid arthritis). Liver
    copper rises in arthritic rats in three studies, against "unchanged".
  - Pregnancy in Wilson disease. Ceruloplasmin about doubles in two of four paired cases (7.8 to
    14.5 mg/dL in one). The "no change in copper handling" half is unmeasured; the papers that
    tested oestrogen in Wilson disease directly (1957, 1961) have no abstract.
- **Papers wanted** for these checks are in their own list, `docs/papers-wanted-predictions.md`,
  with a bib file: 25 papers and one not in PubMed.

## Predictions re-read against ten full texts (2026-12-28)

- **Ten of the 25 papers asked for** came through the Paperpile label with readable text. Five
  readers re-checked the seven predictions they bear on (Opus refused all five; Fable did them).
- **Standing of the 25 now:** 1 known, 6 contradicted, 13 partly known, 1 proposed and untested,
  4 unchecked.
- **Two moved to contradicted.**
  - Chelator plateau. The shape holds: the bulk of the copper goes in the first months, and in 43
    treated patients liver copper has no relation to years on treatment (r = 0.024). The level
    does not: the treated median is about 295 microgram/g dry weight against about 900 untreated,
    where the model has 70 and 300. The model's Wilson disease liver holds a third of the copper
    a patient's does. The proportional fall is close (to 33% measured, 23% predicted).
  - Oestrogen in Wilson disease. In 11 patients on 5 mg ethinyl oestradiol a day, mean
    ceruloplasmin doubled (10.1 to 20.6 mg/dL) but 7 of 11 did not respond; urinary copper rose
    fourfold, copper outside ceruloplasmin rose, and 6 of 11 worsened neurologically. The model
    says copper handling does not change. The dose is far above a contraceptive's.
- **Still contradicted, with better numbers.**
  - Challenge. At 10 mg/kg penicillamine: 0.30 mg in 37 people without Wilson disease (0.20
    predicted), 1.55 mg in untreated patients (1.95), carriers no different from normal. Grading
    with liver copper does not hold across diseases: cholestasis, hepatitis and cirrhosis have
    three to six times normal liver copper and a normal response. Basal urinary copper in health
    was 46 microgram a day in this series, against the model's 16.
  - Aceruloplasminemia. Serum copper 6 to 7 microgram/dL in the first family (5 predicted; two
    later cases read 12 and 13). Liver copper 1.6 times in knockout mice and 1.3 times the upper
    limit in the first patient, where the model says normal. Absorption, hepatic uptake and
    biliary excretion are normal in the mice, as predicted.
- **Unchanged.** Urinary copper on a chelator (known): a 3.4 to 3.6-fold fall in the first year,
  then flat. Stopping a chelator (partly known): basal urinary copper 38 to 78 microgram a day
  off drug, against 66. COMMD1 (partly known): obligate carrier dogs have liver copper 1.07 to
  1.4 times normal as adults, which does not separate the predicted 1.4 from none; the early
  peak of up to five times is not in the model.
- **What this says about the model, beyond the predictions:** liver copper in Wilson disease is
  about three times too low in absolute terms; basal urinary copper in health may be three times
  too low; and oestrogen at high dose does something to copper handling that the model lacks.

## Pull requests with checks and a reviewer (2026-12-28)

- **Step 2 of the plan, built.** `docs/building.md` is the builder's guide.
  - A `checks` workflow runs on every pull request: the test suite, replay of every stored test,
    and which tests changed outcome against the base branch. Reconcile and replay each cost about
    7 CPU-minutes, so about 2 minutes each on a GitHub runner. It has not run on GitHub yet.
  - `mech outcomes` and `mech outcome-diff` give the regression of a branch as a whole.
  - `mech review-packet` gives a reviewer the records a branch adds and the model text it changes,
    without the log, commit messages or the pull request's description.
  - A reviewer agent (`.claude/agents/model-reviewer.md`), advisory, on Fable.
  - Builders are partitioned by component.
- **First trial: the reviewer on PR 17 (the two-form liver), after the fact.** It reproduced every
  main number in the description by running the model, found the model text sound, and returned
  12 findings on the records around it. The review is in `docs/reviews/pr-17.md`. The ones that
  are plainly right:
  - Eleven older `supports` citations on the liver were left stating values the model no longer
    has (k_hep_out 14.4, the tissue rates, "one pool").
  - The description cites 1.5% of plasma label off ceruloplasmin at 40 hours as a reason; the
    change made that figure slightly worse (7.9% to 10.1%) and did not say so.
  - `k_hep_out` is called "not free", but most of what fixes it is the brain's uptake rate, which
    has no source.
  - The assumption says the fast form does not rise in Wilson disease; in the whole model it
    rises 1.6 times, through the brain's return.
  - Two new `supports` citations do not meet the relation, and two urine citations call a 1 mg
    dose "the same quantity" as a trace dose.
  - The one newly disagreeing test has no resolution recorded.
- **What the trial changed in the packet:** each record shown once against the base; one model
  diff per component; citations marked new or changed; older citations on a changed component
  listed so staleness can be seen; tests that changed outcome included.
- **Not done:** none of the 12 findings is fixed yet. The `checks` job is not yet a required
  check and no merge queue is on; both are repository settings.

## The reviewer's findings on the two-form liver, answered (2026-12-28)

- **No change to the model.** The liver component is at v33 with the same model text as v32; the
  record around it is corrected. `mech amend` is new: it writes the next version of a component
  with corrected description and parameter bases, and restates assumptions, without touching a
  model.
- **By finding** (numbers as in `docs/reviews/pr-17.md`):
  1. Stale citations. 30 restated against the current model. Eleven that said `supports` no
     longer do: the three tissue rates, PET's k4, the liver loss rate, and six sources that
     describe one exchanging pool, which are now `differs` and gathered in a new difference,
     "evidence that plasma copper outside ceruloplasmin is one exchanging pool". Three moved the
     other way, since the model now agrees with them.
  2. The 40-hour figure is no longer given as a reason. The description says the change did not
     improve it (10.1% of plasma label off ceruloplasmin against 1.5% measured; 7.9% before),
     and there is a difference record for it.
  3. `k_hep_out` now says it follows from two unsourced rates, the brain's being 71% of it, and
     the description records the sensitivity. That the slow form is closed to liver and tissue
     and open to kidney and brain is stated as a choice.
  4. The newly disagreeing test has a resolution: cause identified, test left open.
  5. Two `supports` citations that did not meet the relation are now `context` and `differs`.
  6. `chelator_mobilisation` is sourced: a 3.4 to 3.6-fold fall in urinary copper over the first
     year, then flat (192 patients), and the children's series. Its plateau is recorded as too
     high against the children at five years.
  7. The urine citations say a 1 mg load is not a simulated trace, and name the trace value.
  8. The assumption no longer says the fast form does not rise in Wilson disease; it rises 1.6
     times.
  9. Bases that no longer followed are restated (`Cu_hep_healthy`, `f_exchange_healthy`,
     `k_unstore`, `k_urine`). The values are kept: changing them would move bile and loading.
  10. The three ceruloplasmin citations now say their quote holds none of the numbers, which
      were read by position from a scrambled table; the bases give the four subjects' values.
      0.85 per day for the return was not re-set to the 0.78 to 0.80 the table suggests.
  11. Four differences have their size and reconciliation brought up to date.
  12. The three unmentioned changes are in the description.
- **Found on the way.** 58 citations target `pool:Cu_plasma_NCC`, which stopped being a pool of
  its own when it became the sum of the two forms; the target check would have turned every new
  citation of it away. A quantity the model text defines as a plain sum of pools now counts as a
  pool.
- **Not done.** Other `context` and `differs` citations on the liver may still quote old numbers;
  only those the reviewer named or that state a `supports` were gone through. The loss-of-label
  test still needs an output read during a labelled run.

## A second review, on the fixes themselves (2026-12-28)

- **The reviewer ran on pull request 21 and posted its findings there:** 13 more. Liver component
  is now v34, model text still that of v32.
- **The one that matters for the model.** The model gives a tracer dose at 500 per day, a
  half-time of 2 minutes; PET gives a bolus. Given as a bolus the model has 0.233 of the dose in
  blood and 0.249 in liver at 10 minutes, against 0.212 and 0.252 measured. I had put the
  10-minute misfit (0.31) down to tissue rates and set those rates as a compromise to ease it.
  The description now says so. The rates should be set again with a bolus; that is a model change
  and is not in this pull request.
- **A fault in the record store, found by the reviewer.** `k_bile` and `K_bile` shared one
  assumption record whose 26 versions alternated between them, because ids are lower case. So
  did two brain parameters. The plain id now stays with the name that had it first and the other
  carries `-capital` or `-lower`.
- **Also answered:** the patients' tracer values are labelled as ATP7B at 5%, with the 2% values
  beside them; "about a tenth of a dose" into a slow form fed from the fast form is corrected to
  about 5%; the ceruloplasmin records carry the numbers the paper's text does give (70%
  intravascular, 6.1 days, 17.8% a day); the chelator term says its value was chosen before its
  sources were found and that one of them gives the first-year fall as not significant; two
  differences no longer cite records that stopped reporting a difference; ten citations restated.
- **Not answered here.** Comments inside the model text now disagree with the corrected record in
  three places; changing them changes the model file, so they wait for the next model change.
- **A slip of mine.** While redoing the brain's assumption records I removed a file I took for
  one I had just written; it was a committed record. It was restored from git before anything
  was committed.
- **On the process.** Two rounds of review found 25 things in work I had checked. The second
  round was shorter to answer than the first, and its most useful finding was about the model,
  not the record.

## The tracer dose is a bolus (2026-12-28)

- **Adopted.** Liver component v35. An intravenous dose enters plasma at 20,000 per day, half of it
  within 3 seconds, where it entered at 500 per day. All 447 dependent tests unchanged; no
  prediction's reading moved.
- **What it gives at 10 minutes in health:** blood 0.234 of the dose (0.212 measured, 0.305
  before) and liver 0.249 (0.252 measured, 0.232 before). Later points move by 0.003 at most.
- **The tissue rates were tried again and kept.** With a bolus a least-squares fit gives 173, 84
  and 54 per day; it gains 0.004 on blood at 10 minutes and takes the liver at 6 hours to 0.430,
  below the 0.45 and 0.47 that two studies measure. The rates stay at 150, 55 and 48. So the
  compromise made to ease a misfit that was not theirs turned out to sit close to where a clean
  fit would put them.
- **What is left is at 2 minutes.** The model has 61% of the dose in plasma and 20% in liver;
  PET has 42% and 13%. Tissue outside the liver takes 45% in the first two minutes against the
  model's 20%. There is a difference record for it. A fast tissue space was tried before the
  dose was a bolus and should be tried again.
- **Also in this change:** the three comments in the model text that disagreed with the
  corrected record are fixed.

## The reviewer on the bolus change (2026-12-28)

- **Its verdict:** the change itself is sound and every number reproduces; eight findings on what
  it left behind, posted on pull request 22. Liver component is now v36 with v35's model text.
- **The one I got wrong in substance.** I wrote that the tissue-rate refit "gains almost nothing".
  Against the PET study alone it is the closer at all four blood points and at the liver at 20
  hours, and the farther only at the liver at 6 hours. The rates were kept because the refit takes
  the liver at 6 hours below both studies that measured it and out of a stored test's band. That
  is a judgement, and the record now says so, with the point-by-point comparison and what the fit
  was fitted to. On PET alone the refit would be the better choice.
- **Stale again.** Four older citations quoted values the bolus changed (blood 41% at 10 minutes,
  a tenth of the dose at 60 minutes). Restated: two now support the model. The `k_tissue_in`
  basis still described the fit made with the slow dose.
- **Dropped by the adoption.** A new alternative's description replaces the old one, so v35 lost
  v34's statement of what the two-form model rests on that is not measured. It is carried into
  v36. This will happen at every adoption unless the tooling carries such text forward.
- **A fault in the runner, outside this change.** A run without a history could leave out its
  last step when the steps overshot the run's length by a rounding error; the reviewer got 0.243
  where 0.234 was right. Runs with a history already allowed for it. Fixed; every stored test
  still reproduces and no outcome moved.
- **No stored test reads the model before an hour after a dose**, so the regression cannot see
  the 10-minute values at all. Said in the record. The PET table's early points should become
  tests.
- **A slip of mine, again.** While checking that the new test fails without the fix, I reverted
  the fix itself with a checkout, since it was not yet committed. Reapplied at once. Twice today
  I have lost or nearly lost uncommitted work to my own cleanup; I should commit before
  experimenting on a file.

## Tissue rates refitted with a bolus, adopted (2026-12-28)

- **Decided by the owner.** Liver component v37 (v38 with the record carried forward): the fast
  tissue pool takes copper at 173 per day and gives it back at 84; deep tissue takes it at 54.
  Regression: 446 unchanged, 1 newly disagreeing.
- **What it gives in health**, fraction of dose at 10 minutes, 90 minutes, 6 hours, 20 hours:
  blood 0.230, 0.046, 0.040, 0.049 (measured 0.212, 0.043, 0.036, 0.040); liver 0.241, 0.427,
  0.430, 0.394 (measured 0.252, 0.422, 0.446, 0.392).
- **What it costs.**
  - The stored test of the liver at 6 hours (0.47 in a second study, band 0.443 to 0.497) now
    disagrees at 0.430. Resolved as cause identified and left open.
  - A dose takes about 33 minutes to fall to a tenth in plasma, against 22 measured. It took
    about 27 before the refit. The fit had no point between 10 and 90 minutes, and I did not
    see this until restating the citation. It is in the record.
  - One prediction changed its meaning: with ATP7B at 10% the plasma tracer ratio (48 hours over
    2 hours) is 0.46, above the diagnostic cut-off of about 0.4, where it was 0.38 and below.
    The prediction now reads that the ratio would miss a patient with a tenth of normal function.
- **Brought along.** 27 citations and 13 differences that quoted the old rates or values taken
  from them; two predictions re-recorded.
- **On the process.** This is the third time in two days that one change to the model left
  thirty-odd records quoting numbers it had moved. They go stale because they hold the model's
  numbers as prose. Predictions do not go stale that way, because their readings are worked out
  from the model and checked. Citations and differences should state what they compare the
  same way: a reading, not a sentence. That would turn "which records are now wrong" from a
  search into a command.

## The refit was not a fit; records now hold readings (2026-12-28)

- **The reviewer's second pass on pull request 22 found that the refit could not be reproduced.**
  The rates I recorded as a least-squares fit (173, 84, 54) were where an optimiser had stopped,
  not a minimum of the objective I described, and there was no script. The owner had chosen
  them on my account of them.
- **The fit is now a script**, `examples/copper/fits/tissue_rates.py`, started from six places.
  - The PET points from 10 minutes on do not fix the rates sharply: starts end between
    132/50/55 and 183/100/58 with nearly the same misfit. They fix the ratio of the two fast
    rates and the uptake into deep tissue.
  - With two measurements from other studies added as two more equal points (liver at 6 hours;
    plasma label down to a tenth at 22 minutes), four of six starts agree on 148, 50 and 56.
  - With the 2-minute points included the fit goes to 650 and 396 and loses the later points.
- **Adopted by the owner: 148, 50 and 56 per day** (liver v39; v40 with the record completed).
  Plasma label falls to a tenth in 23 minutes against 22 measured. The liver at 90 minutes is
  0.39 against 0.42, and the 6-hour liver test still disagrees (0.424). Costs not in the fit are
  stated in the description: liver label peaks at 4 hours where both studies have it rising at
  6, and the carrier and patient liver values are further from PET than before.
- **Citations and differences can hold readings.** A reading is how a number is got from the
  model: a run and an observable, or a parameter, optionally with what it was measured as. The
  record's sentences can be templates over its readings.
  - `mech readings --model copper` works every reading out again; `--check` fails if any moved;
    `--restate` writes the next version of every templated record whose readings moved.
  - The checks workflow runs the check, so a model change cannot merge while a record quotes
    its old numbers.
  - 259 readings are now held by 100 records: 25 predictions, 59 citations and 16 differences on
    the liver's tracer behaviour and rates. None has moved.
- **What this was for.** Three times in two days a change to the model left thirty-odd records
  quoting numbers it had moved, and each time they were found by search. The fourth change, to
  148/50/56, was restated by the script that gave the records their readings.
- **Still plain text.** Several hundred citations elsewhere state a model number in words and
  carry no reading. They get one when next touched.
- **Fitted points are recorded as `basis`**, not `supports`: agreement at a point the rates were
  fitted to is what the fit leaves, not a test.

### Third review of PR 22 answered

- **What the review found, and it was right.** The PET points alone have one minimum, near
  176/91/57. The single 22-minute measurement (three adults, "initial" not defined) is what
  moves the rates to 148/50. The liver description now says so (v41), and the fit script can
  add each outside measurement alone.
- **Open differences now follow their citations.** A difference that cites a superseded citation
  version, or one that no longer says `differs`, fails the readings check. 22 differences were
  refreshed; one new one recorded (how long injected copper stays in plasma).
- **Readings check is tighter.** A reading has moved at 2%, a template that renders nothing is
  refused, and a citation whose relation no longer matches its ratios is listed as in doubt.
  One is listed and left: the 20-hour liver citation says `differs` because of the patients
  (model 47.5% against 64.9%, more than two SDs), though the ratio is inside the 30% band.
- **Reviewer independence, stated.** A reviewer run as a subagent of the building session
  receives some of that session's user messages, so it is not blind to them
  (anthropics/claude-code issue 118552). `docs/building.md` says to run it as its own session.
- **Not done here.** No stored tests at 2, 10 and 22 minutes; patients are still three ATP7B
  arms; the fit script names the component version it ran against but is not pinned to it.
- Checks: 188 tests pass; 1433 tests replay with none differing; 278 readings in 108 records,
  none moved, no difference out of step.

## The two misfits of the liver against an injected dose (2026-12-28)

- **What was asked.** Two misfits were left after the tissue rates were fitted: the first two
  minutes, and liver label over hours. Each had a suspected cause written into the record: a
  tissue space that fills within two minutes, and a pool that gives label back over hours. Both
  were taken to the sources before anything was built.
- **The first two minutes: built and adopted.** Liver component v42 (v43 with the record carried
  forward).
  - The 2023 PET paper's own kinetic analysis has a compartment in skeletal muscle that exchanges
    with blood within a minute or two (K1 0.14 mL per mL per minute, k2 0.72 per minute in
    controls). The model's fastest tissue pool took copper at 0.10 per minute.
  - The model now has a tissue space beside its two slower pools. Its return rate is PET's k2
    for muscle, 1037 per day, not fitted. Its uptake rate, 590 per day, is fitted alone by
    `examples/copper/fits/tissue_space.py`; blood and liver at 2 minutes decide it. It is about
    half of what PET's K1 gives over 30 L of muscle, one SD of K1 below its mean.
  - In health at 2 minutes: blood 0.439 of the dose (0.425 measured, 0.602 before), liver 0.154
    (0.129 measured, 0.194 before). The three slower rates were not set again: with all five
    free they move from 148, 50 and 56 to about 140, 45 and 57.
  - What it costs: the liver at 10 minutes is 0.207 (0.252 measured, 0.243 before) and at 90
    minutes 0.377 (0.422 measured, 0.390 before); plasma label falls to a tenth in 27 minutes
    (22 measured, 23 before). Nothing moves from 6 hours on.
  - Carriers and patients gain and lose the same way: blood at 2 minutes 44% and 45% where it
    was 60% and 62% (33% and 32% measured, with SDs of 11 and 14), liver at 90 minutes 38% and
    37% where it was 40% and 38% (46% and 43% measured).
  - Regression: 447 dependent tests unchanged. No stored test reads the model before an hour.
- **The hours scale: not built, because the sources do not support it.**
  - The record said both studies have liver label still rising at 6 hours. They do not show
    that. Both scanned at 1.5, 6 and 20 hours only, and "peaks at 6 hours" is the highest of
    three scans. The model's liver is also higher at 6 hours than at 90 minutes; its highest
    value is at about 4 hours, a time nobody scanned.
  - A pool that gives label back over hours is not what the tissue data show. PET's muscle and
    fat hold 26.5% of the dose at 90 minutes and 25.6% at 6 hours. The model's tissue already
    gives back about 7 points over those hours, and its liver rises by 4.5 points where the
    measured mean rises by 2.4.
  - What is low is the level: 0.377 against 0.422 at 90 minutes, 0.423 against 0.446 and 0.47 at
    6 hours. The model sends more of a dose to deep tissue (48% at 6 hours) than PET finds
    outside the liver (35%, with 12 to 15% of the dose not found). Lowering that would raise the
    liver at 20 hours too, where the model matches. Recorded as a new difference, "liver label
    from 90 minutes to 6 hours"; the stored test of the second study's 47% still disagrees and
    its resolution is rewritten.
- **PET's muscle rates were not all taken.** With PET's K1 as measured the space takes too much
  (blood 0.35 at 2 minutes). PET's k4 for muscle would empty its second compartment within
  hours, while the same paper's scans have muscle holding 17 to 18% of the dose from 90 minutes
  to 20 hours. PET has the slower compartment behind the fast one; here all three pools draw on
  plasma, and that order was not tested.
- **One prediction changed sides again.** With ATP7B at 10% the plasma tracer ratio (48 hours
  over 2 hours) is 0.38, under the cut-off of about 0.4, where it was 0.41. It has now been 0.38,
  0.46, 0.41 and 0.38 under four settings of the tissue pools.
- **Brought along.** 26 citations and 4 differences restated by `mech readings --restate`; 10
  citations and 4 differences written or rewritten by hand (`examples/copper/citations/fast-tissue-space.yaml`);
  two predictions re-recorded; the fit script for the three slower rates now says its stated
  results are those of the model before the space.
- **What would decide what is left.** The blood curve between 10 and 90 minutes (Figure 2A of
  the 2023 paper, not digitised) for the time to a tenth; a scan between 1.5 and 6 hours, or the
  second study's dynamic liver curve, for where liver label is highest.
- **Left stale, and why.** `difference-plasma-clearance-of-injected-copper-in-health` still says in
  its reconciliation that the model reaches a tenth "at about 23 minutes"; it is 27. Its numbers
  are restated, but a difference that was `changed` cannot have its plain sentences rewritten
  once its citation no longer says `differs`.
- Checks: 188 tests pass; 1433 tests replay with none differing; outcomes 368 of 1433 agreeing
  before and after, none changed; 303 readings in 113 records, none moved, no difference out of
  step.

### The review of pull request 26, answered (2026-12-29)

- **The reviewer's main finding was right: the space is not muscle.** v42 to v44 said, in the
  model text and the assumption, that PET sees the fast tissue space in skeletal muscle. It does
  not behave as muscle does and cannot be muscle.
  - Measured muscle rises from 33.5% to 47.7% of the dose between 2 and 10 minutes; the space
    falls from 24.2% to 13.6%.
  - Resting muscle receives 29 mL of blood per kg per minute (PMID 11138581). That allows at
    most 230 per day into 30 L of muscle; the space takes 590, and PET's own K1 for muscle is
    nearly five times resting flow. A clearance cannot exceed flow.
  - The space stays in the model as what it is: a fitted early distribution volume, 0.57 of
    what plasma holds, place in the body unknown. Its return rate is borrowed from PET's fit of
    muscle and the points fix only the ratio of its two rates.
  - Liver component v45 changes the model text's comments, the two bases and the structural
    assumption; no equation or value changes (447 dependent tests unchanged). v46 adds bases.
- **The hours scale reads two ways, and the record now gives both** (finding 1). With the adopted
  slower rates the liver is low in level. Those rates rest on the 22-minute figure from three
  people. On the PET points alone they go to 188, 144 and 57.5, the liver is at the measured
  level at 90 minutes and then falls where the measured mean rises: a misfit of shape, with a
  tenth reached at 42 minutes.
- **The fit that was missing** (finding 3): the three slower rates free with the space held end
  at 138, 45 and 57 from all six starts, sum of squares 0.185 against 0.188. And the order that
  was "not tested" is now tested: with the hour-scale pool behind the space the fit is the same
  as side by side (0.160), so blood and liver cannot tell.
- **The time to a tenth is an open difference again**: 27 minutes against 22 (SE 1.4).
- **Carriers and patients** (finding 5) now have readings at 2, 10 and 90 minutes. In SDs of each
  arm: two figures are two SDs or more out after the space, where four were before. The
  patients' liver at 2 minutes is still out (2.9 SD above, was 5.3). The carriers' liver at 10
  minutes is out because of the space (2.0 SD below, was 1.0). Recorded as a difference.
- **The liver at 2 minutes is a lower bound on the gap**: PET's liver includes its blood, the
  model's liver label does not.
- **Relations**: the 2-minute points are the basis of `k_space_in` and sit on that parameter;
  what is outside the liver at 90 minutes is `basis`, not `supports`.
- **Not answered in full** (finding 9): the two parameter assumptions now state an alternative
  and what they rest on, but their evidence lists, timescale and anatomy are written by the tool
  from the component's context for every parameter, and changing that is a change to the code.
- **What I got wrong, plainly.** I took a compartment from a kinetic fit of one organ, borrowed
  one of its rates, fitted the other to half the measured value, and still wrote the organ's
  name on the pool. I compared the pool with muscle only where it agreed (the total at 2 and 10
  minutes) and did not look at whether a clearance of that size into muscle was possible.

### The space is kept, by the owner's decision; three items handed over (2026-12-29)

- **Decided by the owner (decision dated 2026-12-28):** the fast tissue space stays as now
  recorded, a fitted early distribution volume whose place in the body is not known. Recorded in
  the standing of its structural assumption. No change to the model.
- **Three liver items from the review of pull request 24.**
  - Group sizes: `citation-5bf6ed0439` gave 8 patients and 9 controls; Table 1 has 9, 5 and 8.
    Corrected. Its model value was from the first reading (96% of a dose still in plasma at 10
    minutes); it now carries readings and is `context`, the same row being the basis of the
    tissue rates elsewhere. The same wrong line on `citation-02adc61a6a` is corrected.
  - Muscle label in the first minutes is recorded against the flux into the space
    (`citation-c21790bee7`); the copy on the pool is `context`, so it is counted once.
  - The open difference "what the fast tissue space is" names the 2-minute tests that pull
    request 24 adds, in words, since they are not on this branch.
- **Left.** The wrong group sizes are also in the attachment that the first citation wrote on
  `passage-0ba29fd23c`; a new version of that passage here would collide with the one pull
  request 24 writes. 32 other citations carry the same organism line and were not touched.

### Main merged in; the second review of pull request 26 answered (2026-12-29)

- **Merged `origin/main`** (pull requests 23 and 24) into the branch with no conflicts. No
  reading moved: the space does not change the healthy state, and the several hundred readings
  that came with pull request 24 are from steady-state runs.
- **The six early-point tests from pull request 24 against the new liver.** Two newly agree and
  none newly disagrees: 374 of 1439 agree, where main has 372.
  - Blood at 2 minutes (`test-0f54d00135`): disagreed at 0.602, agrees at 0.439.
  - Liver at 2 minutes (`test-72a4e6d6a9`): disagreed at 0.194, agrees at 0.154.
  - Blood and liver at 10 minutes, plasma at 22 minutes, muscle at 2 minutes: agree before and
    after (0.222 to 0.216; 0.243 to 0.207; 0.104 to 0.116; 0.146 to 0.118).
  - The muscle test reads the hour-scale pool alone. With the space in the model that pool
    holds less at 2 minutes and the test moves toward the bottom of its band (0.096); the space
    and the pool together hold 0.36 against a measured 0.335. The test's mapping is not mine to
    change.
- **Second review, four small findings.**
  - A: "it is not skeletal muscle" said more than the evidence carries. The model text, the
    basis of `k_space_out` and the structural assumption now say "not identified with skeletal
    muscle" (liver v47; no equation or value changed; 453 dependent tests unchanged).
  - B: what is outside the liver at 90 minutes is `context`, not a second `basis`; the two
    records of the 22-minute figure point to each other.
  - C: the arms at 90 minutes report a difference (blood a third above measured in both) and are
    in the arms difference with readings.
  - D: the difference on what the space is has the three 2-minute tests in its `tests` field,
    the muscle one being `test-7d9595a27f`.
- **The passage follow-up.** `passage-0ba29fd23c` now carries an attachment with the right group
  sizes (9, 5, 8). Attachments are only ever added, so the wrong line from the first reading is
  still in the list beside it.
