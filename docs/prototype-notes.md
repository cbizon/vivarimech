# Notes from the full prototype

Status: notes for discussion. Follows `first-slice-notes.md`.

## What was added

- **Range comparisons.** A test can compare the perturbed/healthy ratio or one arm's
  value against a range, for claims that give numbers.
- **Alternatives.** An alternative to a component is its own component record with
  `alternative_to` and `differs_by` (the assumptions it drops). Both models persist
  and either can be tested. The hepatic component has two: saturable ceruloplasmin
  loading and limited hepatocyte storage.
- **Proposals are lists.** Parameter values and component swaps in one proposal are
  applied together, so changes that are sound alone and incompatible together fail
  as one report.
- **Accepting a change.** Regress against the current head, write the new component
  version, move assumptions, re-run the tests that depended on the old version.
  Refused while any test is stale.
- **Work queue and state view.** Derived on demand in the design's five categories.
- **BioModels.** An entry becomes a component and claims about its reactions and
  parameters.
- **Worker.** Takes the top queue item and does it. Judgement comes from an LLM as
  structured decisions; everything that touches the library is deterministic code.
- **Literature ingest.** For an under-tested assumption the worker states the data
  needed, searches PubMed, and keeps claims whose quote is verbatim in the abstract.
  The request is recorded whether or not anything was found.

## Choices made, as proposals

1. **Concurrency.** Two things now bear on it. A proposal is a list evaluated
   jointly, and `accept` regresses against the head at the moment of accepting and
   refuses while tests are stale. So a change is never accepted on a report about an
   older base. That serializes acceptance; it does not let two workers accept at
   once. Parallel workers would each need to produce a proposal and have one place
   accept them in turn.
2. **Reconcile is re-running, not refitting.** After a change the stale tests are
   re-run. Jointly working out which parameters and assumptions best fit all the
   evidence is not built; the worker's proposals are the nearest thing.
3. **The worker applies changes without sign-off**, as the design says. The guard is
   that the deciding prompt is told to pass over a parameter change that hides a
   structural problem. That is a judgement in a prompt, not a rule in code.
4. **Not retrying unchanged work.** The queue is derived, so nothing marks an item
   done. Each `work` record keeps a fingerprint of the item including the counts that
   ranked it. The worker skips an item whose fingerprint it has already worked, and
   takes it again when those counts change.
5. **Which components make up "the model"** is given to the worker on the command
   line. The library has no record that says it.
6. **Literature claims borrow context.** A claim found for an assumption gets that
   assumption's cell-type, anatomy and gene terms, because nothing reads terms from
   the abstract. The claim's `strength` says so.
7. **Abstracts only.** Provenance depth is 0 when the quoted sentence has a number
   and unknown otherwise. Tables, supplements and figures are not reached.
8. **BioModels claims are assertions at depth -1** and share one bridging assumption
   per model: that the model is independent evidence.
9. **Context matching is exact identifier overlap** on cell type, anatomy and gene.
   BioModels uses BTO and UniProt where the copper components use UBERON, CL and
   HGNC, so they do not match. Most DisMech biochemical findings carry no terms at
   all and match nothing.
10. **Time is called `duration_days`** in a test context whatever the model's time
    unit. BIOMD0000000613 runs in hours.

## The live run

The worker was run on the copper library for 20 items, at a reported LLM cost of
about $3. Every step is a commit and a `work` record. No step ended in an error.

- **The ceruloplasmin conflict was resolved by a structural change.** The worker
  proposed three candidates (swap to saturable loading, swap to limited storage,
  leave the model and name the assumptions), regressed both swaps, and adopted
  saturable loading as `copper-hepatic-systemic@v2`. It passed over raising
  `k_release` by name, as hiding the problem. The other two candidates are on record.
- **All 17 DisMech claims now have an outcome**: 14 agree, 3 are uninformative. The
  worker wrote four mapping assumptions to run them, such as reading hepatocyte
  copper as biopsy hepatic copper.
- **Alternatives were run against all seven dependent tests each.** Nothing
  separates them: every test agrees under all three hepatic models. The one test
  that did separate them was the ceruloplasmin test, before the swap.
- **Three assumptions were taken to the literature.** Each got a stated data need,
  two PubMed queries and four to six claims, 15 in all; every kept quote was verbatim.
  Three of the six queries matched nothing, and that is recorded.
- **Three of those literature claims were then tested, and two disagree.**
  - A copper-absorption tracer study gives 57% absorbed; the model's 50% is inside the
    band the worker read from it. Agrees.
  - A second study reports 65 +/- 4% from liver. The model's 0.6 mg/day is below that
    band. Left open with six candidates: raise `f_uptake`, split the change with
    `k_shed`, or treat a single test food as not comparable to a mixed diet.
  - A third reports that fractional absorption falls as intake rises. The model's
    fraction is fixed, so absorbed copper scales exactly with intake. The worker
    accepted "model unchanged", explained by `assume-struct-absorption-unregulated`,
    noting no parameter can produce the effect and there is no alternative to swap in.

Things the run showed:

- **The first literature disagreement is with an assumption written in the first
  slice as "unexamined".** `assume-struct-absorption-unregulated` now explains one
  misfit, and that count is visible in `mech assumptions`. The honest next step is a
  runnable alternative for the intestinal component, which does not exist.
- **Accepting "model unchanged" closes a conflict that arguably should stay
  visible.** The explanation is that the model is structurally wrong. The conflict
  leaves the open list, and only the assumption's "explains" count carries it.
  Whether that kind of resolution should close a conflict is worth deciding.
- **The adopted alternative is still listed as an alternative.** After the swap,
  `copper-hepatic-systemic-saturable-cp` is the same model as the base at v2, and
  the linear model survives only as base v1. Nothing names the linear model as the
  live alternative now.
- **A conflict left open was worked twice**, because adding candidates changed the
  item's fingerprint. Fixed: only assumptions are re-taken on changed counts; a
  conflict comes back when its test is re-run. The duplicate candidates remain.
- **One extraction call took 16 minutes** on the default model. It now uses a faster
  model at low effort (9 seconds for the same abstracts), and calls time out.
- **12 literature claims are still untested** and 54 assumption items are open. The
  run was stopped by item count, not because work ran out.

## What BioModels has for copper

A search for "copper" returns three non-curated Pseudomonas aeruginosa models and no
human copper model. Nothing from BioModels is in the copper library. The importer is
exercised on BIOMD0000000613, the calcium model already in this repository.

## Not built

- Refitting parameters to several claims at once.
- Reading full text, tables or figures.
- Running more than one worker.
- Phenotypes downstream of copper handling.

## The library browser

`mech site` writes `site/index.html`, one self-contained page with every record
version in it. It has a page per record with links between them, the model's time
courses under each perturbation the tests used, sources and data requests, the
trail, and the next steps.

- It leads with diagrams, with the tables underneath: the model as pools and fluxes
  drawn from the model files, coloured by a chosen perturbation; a map from sources
  through claims and tests to model observables; a grid of which observables were
  tested under which disease; assumptions plotted by weight against attention; each
  test as a number line with the expected band; open work as lanes; the trail as a
  timeline.
- The model diagram is generated, not drawn by hand. Two components are joined where
  one's input is the rate of the other's reaction. It reads Antimony only, so an
  imported SBML component has no diagram.
- It is derived and is not committed. Build it again after the library changes.
- "The model" is every component that is not a named alternative and not an
  unmodified import, since the library still has no record that says which
  components make up the model.
- The next-steps page shows what the worker would take next. An assumption comes
  back whenever its weight changes, and weight grows with every new test on its
  component, so the three assumptions already taken to the literature are pending
  again. That rule needs tightening before the worker runs unattended for long.
- Building takes about 30 seconds, mostly from recomputing each assumption's view
  by re-reading the library.

## Passages and atomic claims

The first import stored each quoted sentence as a claim. That was wrong in two ways.
A sentence often says several things, and a test bears on one of them, so "this claim
agrees" was really "one part of this sentence passed one test". And the same sentence
cited from six DisMech nodes became six claims, so one sentence from one review
counted as six pieces of evidence.

- **A passage** is the quoted text and its source, stored once. Each place it was
  cited from is an attachment on it.
- **A claim** is one proposition drawn from a passage, with the exact words it rests
  on (`span`, checked to be verbatim). A passage has as many claims as it makes.
- **A test** bears on one claim. A claim is tested or untested; agreeing and
  disagreeing belong to its tests. A passage's status is a roll-up, such as
  "6 claims, 1 tested".
- **Splitting is the worker's step** for every source, since it takes judgement.
  Importers and the literature search write passages; a `passage` item in the queue
  gets split before its claims can be tested.

The copper library was migrated: 32 whole-quote claims became 25 passages and 53
atomic claims. All 34 live tests were re-run against the claim each one tested. 16
claims are tested and 37 are not. Three passages assert nothing testable (they
describe a study's design) and have no claims. The old claims and their tests are
kept as superseded history and left out of every current view.

Still open:

- Two claims from different sources that say the same thing are two claims, as the
  design intends, but nothing groups them. Corroboration and false independence
  across sources are not yet visible.
- Where a passage lists results "respectively", each claim's span is the whole
  sentence, because no shorter run of words carries one result.
- A claim's wording is the splitter's. The span is checked; the paraphrase is not.

## What counts as one test

A test is one deterministic comparison. Its identity is what determines the result:
the claim, the components, what was simulated, and how it was compared, with numbers
compared as numbers. Prose and the assumptions named are not part of it.

- The same comparison written twice is one test. Four pairs in the copper library
  differed only in wording and in `3650` against `3650.0`; each pair is now one test.
- A run against a named alternative is not a test of the model. It exists to find a
  claim on which the alternatives differ, and the browser counts and shows it apart.

With both applied, the copper library has 16 tests of the model (11 agree, 2
disagree, 3 uninformative) and 14 runs against alternatives. The earlier headline of
34 tests, 29 agreeing, counted each of those more than once.

The saturable-loading alternative is the same model text as the base component at v2,
so its runs repeat the base tests exactly. They are kept apart, not folded, because
they are recorded against a different component.

## A test checks one claim, and a known cause is not a settlement

Three things found by reading one test page.

- **A carried test still checked two claims.** The high-copper-intake test compared
  absorbed copper to a band of 1 to 4.8 times healthy. The lower bound was one claim
  (the amount absorbed was higher) and the upper bound another (fractional absorption
  was lower), but it was filed under the first. `mech review-tests` has each live
  test checked against its claim and replaces one that checks several with one test
  per claim. Of the 30 live tests, this was the only one.
- **Rounding decided a comparison.** Split out, "absorbed copper rose by less than
  intake" passed on 4.874999999998 against a bound of 4.875, when the model's
  fraction is exactly constant. A value within the solver's precision of a bound now
  counts as on it and does not agree.
- **"Model unchanged" was closing conflicts it should not.** The worker had accepted
  it for this test with the reason that the model is structurally wrong and nothing
  can fix it. That is a cause, not a settlement. `cause_identified` now records the
  assumptions at fault and leaves the conflict open; `model_unchanged` means only
  that the model is right to stand and the comparison is off.

The copper library now has 17 tests of the model: 12 agree, 2 disagree, 3 are
uninformative. Both disagreements are about intestinal absorption, and both are open.
One has its cause identified (`assume-struct-absorption-unregulated`) and no
alternative component to change to.

A test page now states the test first: what is done to the model, what is measured,
what the claim expects, what the model gave.
