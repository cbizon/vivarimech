# Data sources for a mechanistic model library

Status: draft. Companion to `mechanistic-model-library.md`.

What kinds of data a mechanistic model library consumes, where that data lives, how
findable it is, and what a knowledge layer would have to do to deliver it to an agent
on demand.

## Framing

A mechanistic model does not consume "data about Wilson's disease." It consumes
specific quantities in specific contexts: a rate constant for a transporter in a cell
type, a copper concentration in a biofluid, a time course after a tracer dose, a
phenotype frequency in a patient population.

That is the difference between a literature search and a data request. The model can
say what it needs, which means requests can be generated rather than guessed. It also
means the layer can return nothing, and that answer is informative.

## The paper is the unit of ingest

For the quantities these models need, the paper is usually the repository. Modelers
building flux and ODE models report pulling values from papers, not from data
archives, and the question of which archives they search can read as a category
error: for flux modeling there is often no archive that holds the relevant
measurements at all.

So the primary ingest path is not dataset-first. It is: a paper reports a quantity,
and behind that report is a provenance trail of variable depth.

| Depth | What is behind the number | Usability |
|---|---|---|
| 0 | A number in running text, no further source | Usable, unverifiable |
| 1 | A table in the paper | Usable, with the paper's own conditions |
| 2 | A supplementary file | Usually usable, often poorly described |
| 3 | An accession in a repository | Verifiable and reusable |
| 4 | Code and data in a personal or lab repository | Reusable if it still exists |
| -1 | A citation to an earlier paper | Follow it; the trail may be long |

Depth should be recorded on every claim, because it is both a quality signal and the
thing that tells an agent whether a value can be re-derived or only taken on trust.

### Inherited parameters and false independence

Depth -1 deserves separate attention. Model parameters are frequently inherited: a
published model takes a value from an earlier model, which took it from an earlier
one, which took it from a measurement made decades ago under conditions nobody
restates. Following the chain to its origin is real work, and often ends at a single
old experiment.

This matters for more than tidiness. If several models agree with the data because
they all drew the same number from the same ancestor, that is one measurement, not
several confirmations. Evidence that looks independent may not be. The ledger should
therefore record the originating measurement where it can be found, so that
corroboration can be discounted when sources turn out to be shared.

## What the models need, by model element

| Model element | Quantity needed | Where it lives | Findability | Gap |
|---|---|---|---|---|
| Structure: what connects to what | Transporters, compartments, directions | Pathway databases, knowledge graphs, review literature | Good | Usually underdetermined on direction and stoichiometry |
| Kinetic parameters | Km, Vmax, rate constants | Enzyme and reaction kinetics databases, tables in primary papers | Poor | Reported without the context needed to know when they transfer |
| Steady-state concentrations | Analyte levels by compartment and biofluid | Metabolite databases, clinical chemistry reference intervals | Moderate | Tissue compartments much weaker than plasma and urine |
| Dynamics | Time courses after a perturbation or tracer dose | Primary literature, pharmacokinetic studies | Very poor | Mostly trapped in figures; the best test data is the least machine-readable |
| Perturbation responses | Knockout, variant and drug effects | Model organism phenotyping, variant databases, trial results | Moderate | Phenotype often qualitative where the model predicts a quantity |
| Omics | Transcript, protein and metabolite abundance | Sequence and proteomics archives, metabolomics repositories | Good | Indirect: needs a bridge from abundance to mechanism |
| Clinical and phenotype | Phenotype frequencies, natural history, biomarker panels | Phenotype ontologies and annotations, registries, biobanks | Moderate | Cross-sectional where the model predicts trajectories |
| Physiological scaffolding | Organ volumes, blood flows, body composition | Pharmacokinetic modeling reference datasets | Good | Well standardized; a reusable substrate for normal biology |
| Published models | Executable models and their parameter sets | Model repositories in SBML and CellML | Good | Underused; both component source and claim source |

Two observations from the table.

**Findability is roughly inverse to mechanistic value.** Omics data is abundant and
well indexed but needs a bridging layer before it constrains an ODE. Time-course and
tracer data constrains such models directly and is the hardest to find, because it
sits in figures in older papers.

**Published models are a first-class source.** A model repository entry is an
executable component, a parameter set, and a set of claims about structure, all
machine-readable. The CKD prototype in this repository started from exactly that.
Model repositories deserve the same ingest treatment as data repositories.

## The real blocker is context metadata

Most of these sources contain usable numbers. What they usually lack is enough
context to know whether a number applies.

- **Missing conditions.** A dataset says the cells were HepG2 but not the copper
  concentration in the medium, the exposure time, or the passage. Without those, a
  comparison to the model cannot be set up, and the test has to be recorded as
  uninformative.
- **Unspecified measurement semantics.** "Copper" may mean total, exchangeable, or
  free; serum or plasma; by one method or another. These are different quantities and
  not interchangeable. A measured quantity needs analyte, matrix, method and units
  together.
- **Values in figures.** Dynamics in particular are published as plots. Extraction is
  possible but lossy, and the uncertainty introduced should be recorded with the
  claim.
- **No index from model element to data.** Nothing today links "the uptake parameter
  in this component" to "datasets that could constrain it." This is the gap the
  knowledge layer fills.
- **Modality silos.** A question spanning concentration, expression and phenotype
  takes several searches in several vocabularies with no shared context model.

## What the knowledge layer has to do

Four capabilities, in rough order of difficulty.

1. **Resolve a quantity request.** Given analyte, matrix, context and range, return
   candidate datasets with enough metadata to judge comparability. Not keyword
   search: the request comes from a model, in the model's terms, and has to be
   translated.
2. **Carry context well enough to judge comparability.** Species, cell type, tissue,
   condition, dose, timescale and method, in shared vocabularies. This determines
   whether a returned dataset can be used at all, and which bridging assumption its
   use would invoke.
3. **Answer absence.** Report when nothing matching exists. An agent that can
   distinguish "no data" from "I did not find it" turns model gaps into a prioritized
   list of experiments worth doing.
4. **Bridge modalities.** Relate abundance measurements to mechanistic quantities
   well enough to use omics as evidence, with the bridge recorded as an assumption.

Capability 3 is the one with no current equivalent and the clearest value. Capability
2 is where most of the ingest effort goes.

## Why this improves with use

The agents are not only consumers. Every test record says which dataset was used, in
which context, and whether it constrained anything. That produces feedback the
repositories themselves do not have:

- **Which datasets actually constrain models**, as against being merely downloadable.
- **Which metadata fields were missing** when a comparison failed, which is a
  concrete, evidence-based specification for what ingest should capture.
- **Which quantities are repeatedly requested and never found**, which is a
  data-generation agenda ranked by how much modeling work it would unblock.

The third turns the knowledge layer from a lookup service into something that states
what the field is missing, and says so in terms of what it would let people compute.

### The discovered source index

Because ingest is paper-mediated, the map of where data for this domain actually
lives cannot be assembled up front. It accumulates: each followed provenance trail
ends somewhere, and that endpoint is worth recording whether it is a known
repository, a journal's supplementary material, a lab server or a personal code
repository.

Maintained deliberately, that becomes an index of real sources for mechanistic
quantities, built from demonstrated use rather than from a survey. It is a side
effect of the modeling work, but a durable one, and in a domain where no such
registry exists it may outlast the models that produced it.

Worth recording per endpoint: what kind of host it is, what quantities were obtained
there, whether retrieval was automatable, and whether it resolved at all. Dead links
are findings too, and the rate at which they appear is an argument for mirroring
anything retrieved.

## Worked example: copper, Wilson's and Menkes

A minimal copper model needs, roughly:

| Need | Likely source type | Expected difficulty |
|---|---|---|
| Intestinal copper absorption fraction | Human balance and tracer studies | Old literature, figures |
| Plasma copper and ceruloplasmin levels | Clinical chemistry, metabolite databases | Easy for normal ranges |
| Hepatic copper content | Liver biopsy series, Wilson's diagnostic literature | Moderate; strong in disease, weak in health |
| Transporter kinetics for ATP7A and ATP7B | Enzyme kinetics databases, cell biology papers | Hard; often in non-human or overexpression systems |
| Biliary excretion rate | Tracer studies, animal models | Hard; bridging assumption from animal to human |
| Response to chelation | Trial and case series data | Moderate; good perturbation test |
| Variant to function mapping | Variant databases, functional assays | Moderate; mostly qualitative |
| Phenotype frequencies | Phenotype annotations, registries | Good |

The pattern to expect: health is worse covered than disease, human mechanism worse
than animal mechanism, and dynamics worse than steady state. A library of *normal*
biology therefore runs into gaps that a disease-focused effort would not notice, and
has to lean on cross-species and cross-system bridging assumptions whose weight the
ledger makes visible.

## To verify

Written from general knowledge and not yet checked. Before this is used in a
proposal:

- Coverage of copper analytes in metabolite and clinical chemistry resources.
- Whether systematic mouse phenotyping covers the relevant transporter lines, and in
  what detail.
- What copper tracer kinetic data exists in reusable form rather than in figures.
- Which model repository entries are relevant to copper or hepatic metabolism.
- Current state of kinetics databases for mammalian transporters specifically, which
  are historically much weaker than for soluble enzymes.
- How deep provenance trails actually run in this literature, sampled from a handful
  of parameters in an existing published copper or hepatic model.
- Whether widely reused parameters in such models trace back to shared origins, which
  would confirm the false-independence problem as more than a theoretical worry.
