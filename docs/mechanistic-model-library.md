# A shared library of mechanistic models, tested against data

Status: draft for discussion

## Summary

Build a library of reusable, executable models of normal biology. Express each
disease as a perturbation of those models. Test the models continuously against
available datasets, and record a positive statement about how every dataset
interacted with them, including the assumptions needed to explain any misfit.

The assumptions are global. An assumption made while working on one disease applies
everywhere, so evidence from a second disease can break it and force a re-check of
everything that depended on it.

## Motivation

Knowledge graphs hold logical statements. Their edges can each be true without ever
having to work together. Mechanistic models have to produce behavior, so they can be
wrong in ways that data can show.

The target is a causal chain that runs across scales. In Wilson's disease, breaking
ATP7B should lead to copper accumulation, hepatocyte loss, liver dysfunction and
clinical phenotypes as consequences of the model, not as hand-written edges.

Knowledge graphs still matter here: they propose model structure, hold evidence, and
supply the identifiers that define context.

## Goals

- Components of normal biology that are reused across diseases.
- Diseases, drugs and diets expressed as perturbations, not separate models.
- A recorded outcome for every dataset examined.
- Assumptions stored as first-class, searchable, global objects.
- Automatic identification of what needs re-checking when something changes.

## Non-goals

- A complete digital person.
- One modeling formalism. ODEs, flux models and logical rules can coexist, each used
  where the data supports it.
- Full formalization of every assumption.

## Components

Each component is an executable model of a piece of normal biology. It declares:

- inputs, outputs and units
- the context where it is valid: species, cell type, condition, numeric ranges and
  timescale
- the evidence and assumptions it rests on
- its version

A component used by several diseases must be the same component in each. This is the
main guard against tuning a model to fit one disease. Resolution can vary: refine a
component when its predictions fail, not by default.

## Assumption ledger

| Kind | Example | If it fails |
|---|---|---|
| Data | This assay is reliable enough to use | Reweight or drop the dataset |
| Bridging | HepG2 handles copper like a hepatocyte | Narrow the context, reinterpret the data |
| Parameter | The copper uptake rate is about *k* | Refit |
| Structural | Copper uptake is linear | Change the model |

Structural failures can look like parameter problems. If each new dataset wants a
different value for a constant, it may not be a constant. A linear uptake rate, for
example, may only hold well below transporter saturation.

### Record format

Entries are semi-formal: a prose claim surrounded by structured fields.

| Field | Content |
|---|---|
| `id` | Stable identifier |
| `claim` | The assumption in plain language |
| `kind` | Data, bridging, parameter or structural |
| `context` | Ontology terms and numeric ranges where it should hold |
| `dependents` | Components and dataset outcomes that rely on it |
| `evidence` | Support for and against, with sources |
| `alternative` | Known competing claim, runnable where possible |
| `standing` | Prose assessment of how well it holds and where it is shaky |
| `coverage` | Which tests have borne on it, and in which contexts |
| `dependents` | What would need re-checking if it fell |

### Support is graded and context-indexed

An assumption is not tested or untested. Support comes in degrees, and it is always
support *somewhere*: copper uptake may be well constrained in hepatocytes at low
concentration and entirely unprobed above saturation. So the honest representation is
not a confidence score but an accumulating list of tests with the contexts they
covered, leaving the uncovered regions visible.

The assessment itself stays prose, and probably should. Judging that a body of
evidence is thinner than it looks is the scientific work, not a field to be filled
in. Structure only what the system must compute over:

- **Weight:** how much depends on this assumption. Derived from the provenance graph.
- **Attention:** how many tests have borne on it, and where. Derived from test
  records.
- **Standing:** how well it actually holds. Written, read and revised by hand or by a
  worker, and not reduced to a number.

Ranking for the work queue needs only weight and attention, both structural. Nothing
has to quantify belief for the system to notice that a great deal rests on something
almost nothing has looked at.

More structure may be worth adding later, once there is a real corpus of assumption
records to generalize from. Imposing it up front would mostly encode guesses about
what the gradations are.

Context needs the most rigor. If "hepatocyte" or "high copper" varies in meaning
between entries, conflicts cannot be detected. Shared identifiers also connect the
ledger to existing knowledge graphs and make it searchable.

### Populating it

Many assumptions can be read from a model mechanically: fixed parameters, rate laws
and compartments are all choices. Missing interactions are harder to see. Record the
obvious assumptions up front and add others when a conflict exposes them.

## Evidence loop

1. Extract a dataset and its context.
2. Find the components and assumptions it bears on.
3. Generate the model's prediction for that context.
4. Compare, accounting for the size and quality of the dataset.
5. Record an outcome.

| Outcome | What is recorded |
|---|---|
| Agrees | The match, any bridging assumptions, and whether the data could have disagreed |
| Constrains | The narrowed parameter or context |
| Changes the model | The new version and the reason |
| Disagrees, model unchanged | The explicit assumption that explains why |
| Uninformative | Why the data cannot test the model |

Two cautions:

- Agreement counts for little if any plausible model would have fit.
- Assumptions can become an escape hatch. Track how much rests on each one and how
  many misfits it explains. Heavily used, poorly tested assumptions are good targets
  for new experiments.

A conflict usually does not identify its own cause. The model, a parameter, an
assumption or the data may be wrong, so several explanations may need to stay open.

## Claims

Not every input is a measurement. A paper reporting that Wilson's disease is caused
by ATP7B variants is a derived result resting on data that may not be available. It
can still be tested against the model, but it should not carry the weight of a
measurement.

| Kind | Example | Weight |
|---|---|---|
| Measurement | Copper concentrations from a described assay | Highest; the data itself |
| Derived result | A paper's conclusion from its own analysis | Depends on the analysis and what was reported |
| Assertion | A review or textbook statement | Lowest; usually a pointer to earlier work |

Claim records carry an identifier, the statement, its kind, its source, its context in
the same vocabulary components use, the data behind it where known, and a strength
estimate.

Claims extract cheaply and at scale, so most early material will be claims rather
than reanalyzed data. Two claims can also conflict with each other, and a model that
agrees with one of them is a scientific result worth recording.

## Tests

A test is one comparison. The things compared may be a claim and a model, a model and
a model, or two claims.

Each test record holds:

| Field | Content |
|---|---|
| `id` | Stable identifier |
| `compares` | The two things, by identifier and version |
| `context` | The conditions simulated, and how the source's context was mapped onto them |
| `prediction` | What the model gave |
| `observed` | What the claim or other model gave |
| `method` | How they were compared, including tolerance |
| `outcome` | One of the evidence loop outcomes |
| `assumptions` | Assumptions invoked to run or interpret the test |
| `run` | Timestamp, code version, and inputs needed to repeat it |

Tests must be re-runnable. Pinning versions and storing inputs is what makes the
record replayable rather than a note about something that happened once.

### Regression checking

Stored tests are the memory of what the library already claims to agree with. Before
accepting a change to a parameter, component or assumption:

1. Find the stored tests that depend on what changed, using the provenance graph.
2. Re-run them against the proposed version.
3. Report the difference in outcomes: unchanged, newly disagreeing, or newly agreeing.

A change that fixes one misfit and breaks five earlier agreements should be visible
as such before it is accepted. Newly agreeing tests matter too, since a change that
resolves conflicts it was not aimed at is evidence in its favor.

## Dependency tracking

Three graphs need to be kept separate:

- **Provenance** records what was built from what. With versioned nodes it is a DAG.
- **Biology** records what affects what. It contains feedback loops, which live
  inside models.
- **Inference** records what changes belief in what. Shared parameters and
  assumptions let evidence from one disease affect another in both directions.

This gives two operations:

- **Invalidate:** walk down the provenance DAG and mark dependents as needing a
  recheck. They are not assumed false. This is cheap and mechanical.
- **Reconcile:** jointly work out what best fits the evidence across the flagged
  components, parameters and assumptions, then save the result as new versions. This
  is the expensive scientific step.

## Seeding from curated evidence

The starting material is not a hand-picked reading list. DisMech's disorder YAMLs
already attach structured evidence to individual statements. From the CKD-MBD file:

```yaml
evidence:
- reference: PMID:36821389
  reference_title: "Kidney glycolysis serves as a mammalian phosphate sensor..."
  supports: SUPPORT
  evidence_source: MODEL_ORGANISM
  snippet: phosphate increases kidney-specific glycolysis and synthesis of
    glycerol-3-phosphate (G-3-P), which then circulates to bone to trigger FGF23
  explanation: Identifies the molecular mechanism linking phosphate load to FGF23
    production via a kidney-bone metabolic feedback loop. Mouse and human data.
```

That is close to the claim record defined above. It carries a source, a quoted
statement, a direction and an evidence type, and it hangs off a specific mechanism
node that is already annotated with UBERON cell and tissue terms. One disorder file
holds on the order of a hundred such blocks.

Two consequences:

- **Import, don't curate from scratch.** Where DisMech covers a disease, its evidence
  blocks become the initial claim set. Where it does not, the same curatorial process
  produces them, and the records are compatible either way.
- **`evidence_source` generates bridging assumptions.** Evidence tagged
  `MODEL_ORGANISM` applied to a human model carries the assumption that the mechanism
  transfers across species. That assumption can be created at import rather than
  waiting for a conflict to expose it. `HUMAN_CLINICAL` evidence used for a cell-level
  component implies a different bridge, from a population observation to a mechanism.

A `supports` value other than `SUPPORT` is a curated disagreement, and those are the
first tests worth running.

## Operating model

The library runs as a work queue, not on a schedule. There is no nightly batch and no
idle loop: it takes the highest-value open work, does it, records the result, and
takes the next. When rate or budget limits are reached it stops and resumes where it
left off. Clock time is not a unit of work.

Work is ordered by how much it could change the library:

1. Open conflicts, which are the places where something has to give.
2. Assumptions carrying much weight with little attention, in a named context region.
3. Components with a live alternative and no data that separates them.
4. Claims already in hand that bear on shared components.
5. Claims already in hand that bear on a single component.

Finding new sources is not a separate item at the bottom of the list. It is what
items 2 and 3 ask for: an assumption that much depends on and little has probed names
the data that would probe it, and that specification is the search. "Dose-response
data for hepatocyte copper uptake above the saturation range" is a query; "read more
Wilson's papers" is not.

What those searches can actually reach, and where a knowledge layer would have to
supply the index, is covered in `data-sources.md`.

This answers why search continues while the model is fitting well. A model that
reproduces everything it has been shown may simply never have been pushed anywhere
that could embarrass it. Fit is a property of the regions that have been tested; the
uncovered regions are visible in the coverage records and generate their own work.
Disease perturbations matter here because they push the normal model into exactly
those regions.

When the first three run dry for the current scope, that is the signal to widen
scope. This is the depth-versus-breadth question answered operationally: breadth
happens when depth stops paying.

### Trail, not digest

Review is asynchronous and need not be regular. The system leaves durable artifacts
rather than periodic summaries, because a digest that is not read becomes a backlog.

| Artifact | Purpose |
|---|---|
| Commit history | Every record is a commit, so the trail is replayable at any granularity |
| Open conflicts | Persistent records that stay open until resolved; the main thing worth attention |
| Current state | A single always-current view of components, load-bearing assumptions and open work |
| Change reports | For each accepted change, the regression diff it produced |

The unit of attention is the conflict, not the day. Nothing expires, so dipping in
after a week costs the same as dipping in after a night.

### Acting without approval gates

Changes are applied rather than queued for sign-off, including changes to shared
components and assumptions. What makes that acceptable is not restraint but
reversibility: records are append-only and versioned, every change carries its
regression diff, and any state can be reconstructed and reverted. Review happens
after the fact, on the trail.

The protection against assumptions being used as an escape hatch is ranking, not a
limit. Each assumption carries its weight and its attention, both computed. An
assumption that explains away many misfits while little has probed it rises to the
top of the work queue as a target, which is the behavior wanted anyway.

## What the existing prototype shows

This repository ports DisMech's CKD-MBD model to a process-bigraph composite.

- Coupled models with healthy and perturbed arms work as a composite.
- All 11 scenarios reproduce the original phenotypes and severities, with observables
  within 0.44%.

It does not show that components are reusable, because only one disease uses them. It
also does not independently validate the biology, because the reference was DisMech's
own output.

## Proposed first test: Wilson's and Menkes diseases

The diseases involve related copper transporters, ATP7B and ATP7A, and share much of
the upstream copper handling. They push in roughly opposite directions: hepatic copper
overload and systemic copper deficiency.

One normal copper model should account for both under different perturbations. This
gives an assumption made for one disease a real chance of being broken by the other.

The test succeeds if:

- both diseases use the same versions of the shared components
- every dataset examined has a recorded outcome
- at least one shared assumption is tested by evidence from both diseases
- changing a shared assumption correctly identifies its dependents

## Open questions

- **Concurrency:** when several workers run at once, two changes can each be sound
  alone and incompatible together. Textual merges will not catch that, so changes
  touching shared components need to be evaluated jointly.
- **Unresolvable conflicts:** when the evidence cannot separate two explanations,
  both should persist as named alternatives with the data that would decide between
  them, rather than one being merged away.
- **Context matching:** when are two contexts close enough to share evidence?
- **Model comparison:** how should added parameters and assumptions be weighed
  against improved fit?
- **Storage:** what belongs in Git, and what belongs in a knowledge graph?
- **DisMech:** should this extend its schema or only exchange data with it?
