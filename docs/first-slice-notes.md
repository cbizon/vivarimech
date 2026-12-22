# Notes from the first vertical slice (copper)

Status: notes for discussion. Companion to `mechanistic-model-library.md`.

What was built, what it showed, and where the design docs were ambiguous. Each
ambiguity has the choice the slice made, as a proposal.

## What ran

- 17 claims imported from DisMech's Wilson's and Menkes files, with 7 bridging
  assumptions written at import.
- 9 tests against the copper model: 7 agree, 1 disagrees, 1 is uninformative.
- 2 regression reports on the hepatocyte release rate `k_release`: raising it tenfold
  makes the one disagreeing test agree and breaks nothing; lowering it makes two
  agreeing tests disagree.

## What the model got wrong, visibly

- **Ceruloplasmin in Wilson's.** With 5% ATP7B, ceruloplasmin copper is 0.93 of
  healthy after ten years, where the claim says low. Loading is linear in hepatocyte
  copper, so the accumulated copper restores it. This is the one recorded
  disagreement, and it points at `assume-struct-cp-loading-linear`, which Menkes
  tests from the other side.
- **Biliary excretion depends on the run length.** At 180 days biliary flux is 0.43
  of healthy and the rat claim agrees. At ten years mass balance brings it back to
  0.93 and the same claim would disagree. The source says "capacity", which the model
  has no output for.
- **The agreeing Menkes tests could hardly have failed.** Every pool scales with
  absorbed copper. The test records say so in `could_have_disagreed`.
- **A parameter fix is available for a structural problem.** Raising `k_release`
  makes the ceruloplasmin test agree. That is the "structural failures can look like
  parameter problems" case from the design doc, and nothing in the regression report
  flags it. Only the standing of the structural assumption does.

## Ambiguities, and what the slice did

1. **Assumption `coverage` and `dependents` are listed as fields and also described
   as derived.** (`dependents` is in the field table twice.) The slice stores neither.
   An assumption stores `applies_to` (components); coverage and dependents are
   computed from claims and tests. Storing them would rewrite the assumption on every
   test run.
2. **The five outcomes mix what a comparison found with what was decided about it.**
   The runner can find agrees, disagrees and uninformative. "Constrains", "changes the
   model" and "disagrees, with an explaining assumption" are decisions. The slice
   writes `disagrees_unresolved` on the test and puts the decision in a separate
   `resolutions` record that points at one or more tests. A resolution is a
   `candidate` or `accepted`; several candidates can stand against one test, and a
   test is an open conflict until one is accepted. Tests are never rewritten to
   resolve them. No resolution has been written for the ceruloplasmin conflict.
3. **A prose claim cannot be run.** Something has to say which observable and which
   direction the sentence means. The slice puts that in the test's context
   (`comparison.reading`), not on the claim, so one claim can be read in more than
   one way and each reading is on record. The context is stored whole inside the test
   record; it is not a record kind of its own.
4. **Claim `strength`.** Written as prose from `evidence_source`, `directness` and
   the curator's explanation. Claim kind is assigned from `evidence_source` alone,
   which is crude: 6 of the 17 claims have no `evidence_source` and import as
   assertions. Nothing imports as a measurement, because a snippet is never the data.
5. **Provenance depth** (`data-sources.md`) cannot be read from DisMech. Every
   imported claim has `depth: unknown`.
6. **Granularity of generated bridging assumptions.** One per evidence source, disease
   and top-level DisMech node, so claims on the same mechanism share a bridge.
   DisMech does not structure the organism or cell system, so "mouse" and "rat" are
   the same bridge. `HUMAN_CLINICAL` always generates the population-to-mechanism
   bridge, which may be more than is wanted.
7. **"Could the data have disagreed?"** is prose written with the test. Nothing
   computes it.
8. **What a test depends on.** By wiring: the component that produces the observable,
   and everything upstream. Not by sensitivity. A change to any parameter of a
   component re-runs every test downstream of it. Assumptions invoked by a test are
   recorded but are not yet something a regression can be run against.
9. **Test identity.** The same claim, components, conditions and expected direction
   are the same test; running it again adds a version. Regression re-runs are not
   test versions. They live only in the regression report.
10. **"Git-backed".** The store writes files and refuses to overwrite. It does not
    commit. Whoever runs a unit of work commits it.
11. **Context matching.** Contexts hold ontology terms, but nothing compares them.
    How a source's context maps onto the simulation is the prose `mapping` field.

## Concurrency (unresolved)

The store creates each version file exclusively, so two writers of the same version
cannot both succeed. That is all it does. It does not address the real problem, two
changes that are each sound and incompatible together.

One thing the slice suggests: a regression report is computed against a specific set
of stored tests and component versions, and both are named in it. A report could be
treated as valid only for that base, and two proposals that touch components sharing
dependent tests could be re-checked together before either is accepted. The check
already takes a list of changes internally. This is a direction, not a design.

## Left for later, with the hook that exists

- **Accepting a change.** A regression report says what a change would do. Writing
  the new component version is not built.
- **Accepting `changes_model`.** A resolution can name new component versions, but
  nothing writes them or re-runs the tests against them.
- **Work queue.** `mech conflicts` lists open conflicts, and `mech assumptions` prints
  weight, attention and misfits explained per assumption. Those are the ranking
  inputs. Nothing consumes them.
- **Quantitative comparison.** Only direction against the healthy arm. `method.kind`
  is where others would go.
- **DisMech.** The importer needs nothing from DisMech beyond evidence blocks, so
  this is exchange, not schema extension. Two things would help upstream: the source
  organism or system on each evidence block, and one spelling for `presence`
  (`Decreased` in one file, `DECREASED` in the other).
