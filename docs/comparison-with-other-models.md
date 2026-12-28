# How this model compares with other models of the same biology

As of 2026-12-27.

## What was searched and what was read

- PubMed was searched with ten queries on models of copper metabolism (compartmental, kinetic, physiologically based, systems pharmacology, Wilson and Menkes disease, zinc, cell-level).
- **Read in full:** the 2026 mechanistic model built for a Wilson disease gene therapy (PMID 41251113) and the 2005 stable-isotope model (PMID 15817856).
- **Read as abstracts only:** the 1996 whole-body simulation (PMID 8811792), the 1991 rat model (PMID 1858867), the 2025 yeast model (PMID 40533061) and the 1994 zinc model (PMID 8048506).
- **Not found in PubMed:** the Scott and Turnlund compartmental model of copper in adult men, which the 2026 paper names as one of its starting points. It is not compared here.
- No whole-body copper model was found for Menkes disease, pregnancy, inflammation or cholestasis.

## The models

| Model | Species | What it is | Fitted to |
|---|---|---|---|
| **This library** | human | 12 coupled components, about 150 parameters, 18 named genes; disease as a change to normal biology | No single fit. 742 papers cited; 451 tests made from published claims |
| **Gene-therapy model, 2026** (PMID 41251113) | human | Minimal physiologically based kinetic model: gut, three liver pools, plasma copper on and off ceruloplasmin, tissue, urine, stool | Digitised radiocopper curves from 18 human studies since 1954, plus a pilot study in 6 people; mouse dose-response for the vector |
| **Stable-isotope model, 2005** (PMID 15817856) | human | 8 compartments with two delays | Plasma and stool label in 6 men after oral and intravenous doses |
| **Whole-body simulation, 1996** (PMID 8811792) | human | Non-steady-state compartments with storage; a simulation, not a fit | "Known, quantitative copper metabolism" |
| **Rat model, 1991** (PMID 1858867) | rat | 16 compartments | Radiocopper in plasma, liver, skin, muscle, bile and stool for 3 days |
| **Yeast model, 2025** (PMID 40533061) | yeast | 25 reactions, 10 components in the cytosol, with transcription factors | Published concentrations across a series of copper levels |
| **Zinc model, 1994** (PMID 8048506) | human | Compartmental model of zinc | Stable zinc isotopes in 5 men at three copper intakes |
| **Mouse iron model** (BioModels 736) | mouse | Whole-body iron distribution | Already imported and coupled to this model through ferroxidase |

## Approach

- **The others are fits; this is a record.** Each of the other human models is one structure fitted once to one kind of data, by one team, for one question. This library keeps every claim, test, assumption and change, and it has been changed 45 times, each change regressed against the tests before it was adopted.
- **The others are statistically proper where this is not.** The 2026 model reports uncertainty on every fitted parameter, variability between people, and a formal comparison between model variants. This library has point values, many of them labelled guesses, and judges a change by counting tests that turn.
- **This one is mechanistic where the others are kinetic.** The 2026 model writes zinc treatment as a 40% cut in absorption and a chelator as a 16.8-fold rise in urinary loss. Here zinc acts through a metallothionein pool with its own clock, and ATP7B moves between two sites as copper rises. The price is many more parameters than the data can pin down.
- **Disease.** The 2026 model sets ATP7B activity to 0 in patients and fits two separate factors for carriers. Here every condition is a setting on the same normal model, and one ATP7B function drives both of its jobs.
- **Independent convergence.** Both this model and the 2026 model ended with three liver pools, for the same reason: a single pool fits plasma, urine and stool but gives impossible liver copper.

## Coverage

| | This library | Gene therapy 2026 | Isotope 2005 | Rat 1991 |
|---|---|---|---|---|
| Absorption regulated by intake | yes | no (fixed rate) | no | not applicable |
| Excretion regulated by liver copper | yes | no (first order) | no | no |
| Ceruloplasmin as a protein, with and without copper | yes | copper only | copper only | copper only |
| Copper returning from bile and gut juices | no | yes (25% of bile; saliva) | yes | not stated |
| Tissue copper from ceruloplasmin | no | no | yes | yes, small |
| Variability between people | no | yes | 6 individual fits | no |
| Wilson disease, carriers | yes | yes | no | no |
| Menkes disease, aceruloplasminemia | yes | no | no | no |
| Zinc, chelators | yes, as mechanisms | yes, as factors | no | no |
| Gene therapy | no | yes | no | no |
| Inflammation, oestrogen, pregnancy, cholestasis | yes | no | no | no |
| Brain | yes | no | no | no |
| Iron coupling | partly | no | no | no |

## Results side by side

Where the same quantity can be read from two models.

| Quantity | This library | Other model | Measured |
|---|---|---|---|
| Fraction of intake absorbed | 0.50 at 1.2 mg/day | 2005: 0.48 to 0.49 | 0.40 to 0.48 at 1.6 mg/day |
| Plasma copper on ceruloplasmin | 2.72 mg, 94% of plasma copper | 2005: 2.6 mg, 99%; 2026 states more than 95% | 94 to 97% |
| Exchangeable body copper | 36 mg | 2005: 43 ± 30 mg | reviews give about 100 mg in the body |
| Ceruloplasmin copper half-life | 3.9 days (plasma pool) | 2005: 27 days; 2026: 5.5 days | 6.1 days terminal; 3.9 for the plasma pool |
| Plasma to liver | 305 per day | 2026: 459 per day | to a tenth in about 22 minutes; this model takes 30 |
| Liver back to plasma | 778 per day | 2026: 1,339 per day | |
| Urinary loss from plasma copper off ceruloplasmin | 0.1 per day | 2026: 0.411 per day | 16 to 26 microgram a day; this model gives 12 to 26 |
| Carriers | one function at 0.5, with a reserve in loading | 2026: 0.37 for loading and 0.10 for bile | |
| Plasma label, 48 hours over 2 hours | healthy 1.28, carrier 1.02, Wilson 0.14 | 2026: built to reproduce this ratio and qualified against an independent set | carriers about 0.63, patients about 0.12 |
| Share of an injected dose in liver at 20 hours | healthy 0.42, carrier 0.45, Wilson 0.51 | | 0.39, 0.53, 0.65 |
| Share of an injected dose in plasma at 90 minutes | 0.051 | | 0.043 |
| Hepatocyte copper returned to plasma in health | none to the liver's fast space; 0.05 mg a day exported to slowly exchanging plasma copper | 2026: none in health, 4.9 per day in Wilson disease | |
| Plasma copper outside ceruloplasmin that an injected dose joins | 0.009 mg of 0.159 mg | 2026 and 2005: about 0.02 mg | |
| Wilson disease, urinary copper | about 300 microgram a day | 2026: consistent with reference ranges | about 300 in the cohort means this model was set against |
| Liver pools | three | 2026: three | |

**Reading the table.**
- On steady-state quantities the models agree with each other and with measurement: absorption, how much plasma copper is on ceruloplasmin, urinary copper.
- **On tracer kinetics this model is now set against the PET curves in healthy people, and not yet right in carriers.** The 48-hour over 2-hour ratio is the biomarker the 2026 model exists to predict. This model has it at 0.14 in patients (0.12 reported) and 1.02 in carriers (0.63 reported): its carriers load ceruloplasmin at 0.86 of normal where the 2026 fit needs 0.37. In healthy people plasma label is 0.051 of the dose at 90 minutes (0.043 measured) and the liver's share is within 0.03 of measured from 90 minutes to 20 hours. In patients the liver's share at 20 hours is 0.51 against 0.65. The 2026 model was fitted to 19 studies at once; this one was set against one PET study and checked against a handful of others.
- The 2005 model's 27-day ceruloplasmin half-life and 99% on ceruloplasmin come from how its compartments are wired, and its own authors say its parameters are not uniquely identified.
- The 2005 and 2026 models both return secreted copper from the gut; this one does not, and two independent sources say that flux is larger than bile.

## What each does that the others cannot

- **The 2026 model** answers a clinical question with stated confidence: how much ATP7B function a gene therapy must restore, and which measurement shows it. Nothing here can do that yet.
- **The 2005 model** rests on data from the same six men throughout.
- **The rat model** has measured tissue pools that no human model has.
- **This library** can be asked about a pregnant woman with cholestasis on zinc, shows which published claims each answer agrees and disagrees with, and says which of its numbers are guesses. It can also be wrong in a way the others cannot: with about 150 parameters and no joint fit, a change that fixes one thing can quietly break another, which is what the regression is for.

## What this suggests

- Fit this model's liver and plasma kinetics to the same radiocopper curves the 2026 model used. The data are published and partly cited here already.
- Adopt from the other models what they have and this lacks: reabsorbed gut copper, a ceruloplasmin pool outside plasma, variability between people.
- Use the 2026 model as an external check on Wilson disease and carriers, and this model's wider reach for the conditions it does not cover.
