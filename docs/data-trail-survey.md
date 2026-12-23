# What the papers in the library link to

Survey run 2026-12-22 with `pubmed.data_trail` over every paper a passage cites.

## Where the library's numbers come from today

- Every observation is a sentence from an abstract, a sentence from open-access full text, or one
  row of a table in the paper. In the terms of `data-sources.md`, depth 0 or 1.
- Nothing follows a supplementary file, an accession or a registry entry. No individual-level data
  is used anywhere.
- Published models from BioModels are the one other input, as components and parameter sets.

## What is behind the 186 papers cited

| | Papers |
|---|---|
| Cited by a passage | 186 |
| In PubMed Central at all | 71 |
| Full text served (open access) | 54 |
| ...with at least one table | 43 (115 tables) |
| ...with figures | 192 figures in all |
| ...with a data-availability statement | 20 |
| ...with supplementary files | 16 (40 files: 16 pdf, 10 docx, 7 xlsx, 4 zip, 3 tif) |
| ...naming a deposited dataset | 5 |
| ...naming a registered trial | 6 (11 NCT numbers) |

What the 20 data-availability statements say:

- 9: available from the authors on request.
- 4: everything is in the article or its supplement.
- 4: not applicable, no new data.
- 3: deposited. One proteomics set (PRIDE), one sequence set, one dataset with a DOI at 4TU.
- 1 of the "on request" statements also points to NHANES as the public source it analysed.

The statements were sorted by keyword, so the counts are approximate. Two further papers name a
PRIDE or GEO accession in their text without a data-availability section.

## What this means

- **Following links from these papers reaches little.** Five papers in 186 name deposited data, and
  four of the five are omics, which need a bridge from abundance to flux before they constrain
  this kind of model.
- **Supplementary files are the nearest gain.** Sixteen papers have them and seven are spreadsheets.
  These are per-patient or per-animal tables that the abstract only summarizes as a mean.
- **Registered trials are structured and unused.** ClinicalTrials.gov posts results as arms,
  outcome measures, means and dispersions. Eleven NCT numbers are already in hand.
- **Two thirds of the papers cannot be read at all.** 132 of 186 give us only an abstract. The older
  tracer and balance studies, which constrain fluxes most directly, are mostly in this group.
- **Figures hold the time courses.** 192 figures against 115 tables. Nothing reads them.
- **The paper is not the only door.** One paper analysed NHANES. NHANES itself has serum copper,
  zinc, ceruloplasmin, ferritin and dietary intake per person, with no paper in between.

## Sources worth bringing in, in order of what they would give the model

| Source | What it holds | What it would test or set | Access |
|---|---|---|---|
| NHANES | Per-person serum copper, zinc, selenium, ceruloplasmin (some cycles), iron panel, diet recall | Distributions, not single means: healthy ranges, intake against serum level, copper against iron status | Open files |
| Supplementary spreadsheets of papers already cited | Per-subject rows behind reported means | Spread and outliers; several claims per row | PubMed Central, open-access subset |
| ClinicalTrials.gov results | Arms, outcomes, means, SDs, time points | Treatment claims (zinc, chelators, copper histidinate) | Open API |
| BioModels, more of it | Executable models with parameter sets | New components; inherited parameters to trace | Already connected |
| ICRP reference values, PK-Sim/Open Systems Pharmacology physiology tables | Organ masses, blood flows, volumes by age and sex | Turns masses into concentrations; makes infant and mouse bridging explicit | Published tables |
| SABIO-RK, BRENDA | Km, kcat with organism and conditions | Kinetic parameters that are now guesses | Open, with terms |
| Human Protein Atlas, GTEx | Transporter abundance by tissue and cell type | Which tissues a component should exist in; relative capacities | Open |
| IMPC, MGI | Knockout mouse phenotypes with measured values | Perturbation claims with numbers, for the mouse model | Open |
| HMDB, clinical reference intervals | Analyte concentrations by biofluid | Healthy steady states | Open |
| Europe PMC | Full text and supplementary files beyond the US open-access subset; text-mined accession links | Raises the 54 of 186 | Open API |
| Figure digitization | Time courses in figures | Dynamics, the weakest part of every test so far | Needs a reader for plots |

## What it would take in the library

- A `dataset` record kind: where it is, the version or date retrieved, a hash, and what each column
  means. A claim drawn from a dataset cites rows of it, the way a claim cites a span of a passage.
- Claims that are distributions. A test would compare a model output with a percentile range, or a
  model relationship with a fitted slope, not with one mean.
- Depth recorded on every claim, as `data-sources.md` already asks.
- The same counting rule as for tests: a paper's mean and the spreadsheet behind it are one
  measurement, not two.

## What is built so far (2026-12-22)

- `datasets` records: a retrieved file, its source, retrieval date and hash. Files are cached in
  `data-cache/`, outside Git; reading a file that no longer matches its hash fails.
- An observation computed from a dataset enters as a passage whose attachment names the datasets
  and the query. Claims drawn from it have depth 3 and go to the front of the worker's queue.
- `mech import-trial NCT...`: ClinicalTrials.gov posted results, one passage per baseline or
  outcome measure. Six trials are in: 96 observations.
- `mech import-nhanes`: NHANES 2011-2016 demographics, serum copper/zinc/selenium and first-day
  dietary recall, nine files. Eight summary observations are in; `nhanes.QUERIES` lists them and
  `nhanes.recompute` checks a stored observation against its files.

Not built yet:

- Tests that compare against a distribution. A dataset observation is still summarized to text
  and tested as a mean or a range.
- Survey weights for NHANES. Statistics are unweighted, and that is a recorded assumption.
- A plasma volume in the model, so a serum concentration can be compared with a model mass.
- Supplementary spreadsheets, Europe PMC, kinetics databases, expression atlases, mouse phenotypes.
