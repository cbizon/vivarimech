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

## What BioModels has for copper

A search for "copper" returns three non-curated Pseudomonas aeruginosa models and no
human copper model. Nothing from BioModels is in the copper library. The importer is
exercised on BIOMD0000000613, the calcium model already in this repository.

## Not built

- Refitting parameters to several claims at once.
- Reading full text, tables or figures.
- Running more than one worker.
- Phenotypes downstream of copper handling.
