# The copper model: what it is and what biology it holds

As of 2026-12-27. The model is the `copper` record in `library/`; this is a summary for a reader who has not opened it.

## What it is

- A model of how an adult human handles copper, written as twelve small components that exchange quantities with each other.
- Each component is a set of ordinary differential equations (Antimony, run with libRoadRunner) describing normal biology. A disease is never a separate model: it is the normal model with something changed (a gene's function, bile flow, intake, a drug).
- Every run has two arms, so a result is always a comparison: this person against that one.
- It carries 1,765 checked citations to 742 papers, 368 tests that agree with a published claim and 83 that disagree, and 230 recorded places where it is known to differ from the literature.

## The healthy state

A man eating 1.2 mg of copper a day:

| Quantity | Model |
|---|---|
| Absorbed | 0.6 mg/day (half of intake) |
| Liver copper | 10.3 mg |
| Lost in bile | 0.58 mg/day |
| Lost in urine | 16 microgram/day |
| Plasma copper on ceruloplasmin | 2.72 mg (94% of plasma copper) |
| Plasma copper off ceruloplasmin | 0.16 mg |
| Serum copper | 96 microgram/dL |
| Serum ceruloplasmin | 30 mg/dL |

## The biology, by component

**Gut (`copper-intestinal-absorption`, with a zinc companion).**
- Dietary copper is taken up by CTR1, held in the enterocyte cytosol or on metallothionein, and exported to portal blood by ATP7A. What is still in the cell when it is shed is lost.
- Uptake falls as enterocyte copper rises (the mucosal block). Zinc raises metallothionein over days through a slow zinc signal, which traps copper in cells that are then shed.
- Export without ATP7A is 7% of normal, which gives the 11 to 13% absorption measured in Menkes disease.

**Liver and plasma (`copper-hepatic-systemic`).** The largest component.
- Three liver pools: one exchanging with plasma within minutes, an exchangeable hepatocyte pool, and a store. Two peripheral tissue pools.
- Plasma copper outside ceruloplasmin in two forms: 0.009 mg that an injected dose joins and the liver and tissues clear within minutes, and 0.150 mg that the hepatocyte supplies and urine and the brain draw down over days. The hepatocyte's export rises with its copper, and a chelator raises it.
- ATP7B does two jobs. At the trans-Golgi it loads copper onto ceruloplasmin, which needs all six coppers and so is steeply cooperative and nearly saturated in health. As hepatocyte copper rises, ATP7B moves to the bile side and excretion rises with the cube of liver copper, up to a ceiling.
- Ceruloplasmin is a protein pool. What ATP7B does not load is secreted without copper and cleared within hours, so an immunoassay and an oxidase assay can differ.
- Bile flow is its own setting; when it falls, bile acids back up into the blood.
- Copper is regulated mainly here, by excretion, not by gut uptake.

**The person (`copper-oestrogen-status`).** Everything about who the person is that changes ceruloplasmin.
- Inflammation enters as interleukin-6, which drives message pools for CP and CRP in the hepatocyte. Serum C-reactive protein is computed.
- Oestrogen acts on the liver on one scale: an oral dose, plus the body's own oestradiol.
- Pregnancy is a count of weeks. Oestradiol and plasma volume follow the week.
- Body weight, height and age are settings. Plasma volume, liver volume and brain mass follow from them; ceruloplasmin transcription is low at birth and adult by about five months. Body size alone changes no concentration: the gut and liver do not read it yet.
- A woman's ceruloplasmin synthesis is 1.19 times a man's. Her oestradiol explains 0.02 of that; the rest has no mechanism and is labelled so.
- In cholestasis, bile acids raise interleukin-6 and oestradiol.

**Brain (`copper-brain-copper`).** Copper crosses the barrier by CTR1 and ATP7A, loads two enzymes (dopamine beta-hydroxylase, cytochrome c oxidase), and neuron injury follows energy failure.

**Small components.** Body-wide gene function (ATP7A, ATP7B, CTR1), the ceruloplasmin gene, ferroxidase activity, an iron status signal, chelation, and conversions to serum and tissue concentrations. A mouse iron model from BioModels is coupled through ferroxidase.

Eighteen genes are named on fluxes: ATP7A, ATP7B, SLC31A1 (CTR1), ATOX1, COMMD1, CP, MT2A, MTF1, STEAP2, ALB, A2M, ASGR1, SLC39A4, SLC30A1, IL6, CEBPB, STAT3, CRP.

## Connection to disease

Each disease is a setting on the normal model.

| Condition | How it is written | Tests agree / disagree |
|---|---|---|
| Wilson disease | ATP7B function at 2% body-wide | 135 / 20 |
| Menkes disease | ATP7A function at 0 | 22 / 4 |
| Aceruloplasminemia | CP gene function reduced | 11 / 1 |
| Cholestasis | bile flow lowered | 16 / 2 |
| Inflammation | interleukin-6 raised | 48 / 13 |
| Pregnancy | pregnancy on, weeks counted | 16 / 4 |
| Oral oestrogen | daily dose | 11 / 4 |
| Zinc treatment or excess | zinc intake raised | 11 / 4 |
| Chelation | chelator clearance | 11 / 2 |
| Copper intake, high or low | intake changed | 30 / 14 |

What the model reproduces:
- **Wilson disease:** liver copper 13 times normal, ceruloplasmin 5.7 mg/dL (5.7 reported), serum copper 0.41 of normal, urinary copper about 300 microgram a day. Carriers at half function have nearly normal ceruloplasmin, because loading has a reserve.
- **Menkes disease:** absorption of 11 to 13% of intake.
- **Intake:** serum copper and ceruloplasmin stay nearly flat from 0.4 to 8 mg a day while excretion carries the difference.
- **Pregnancy:** ceruloplasmin 1.28, 1.62 and 1.82 times non-pregnant at weeks 10, 22 and 36 (measured 1.37, 1.79, 1.85).
- **Inflammation:** C-reactive protein up within a day and back in a week; ceruloplasmin rising from day 3.

## What it gets wrong or leaves out

- **Tracer kinetics in carriers and patients.** In healthy people blood and liver label by PET are now within about a fifth of measured from 90 minutes to 20 hours, and label in urine and brain is close. Blood at 10 minutes is still high (0.31 of the dose against 0.21). The ratio of plasma label at 48 hours to 2 hours is 0.14 in Wilson disease (0.12 reported) but 1.02 in carriers (0.63 reported): carriers load ceruloplasmin almost normally here. The patients' liver holds 0.51 of a dose at 20 hours against 0.65.
- **Copper staying raised for weeks** after surgery and delivery.
- **Very high liver copper** in fulminant Wilson disease and in rodent models (the model stops near 470 microgram/g dry weight).
- **Copper deficiency from zinc supplements:** the fall in serum copper is far too small.
- **Kidney and urine** as pools; **body size and age in the gut and liver** (the person has them, the organs do not read them); **the liver store's identity**.
- **Liver injury from copper** and the **iron-copper pathway** are unsourced: the readers assigned to them were stopped by the models' safeguards.
- **Numbers that are guesses** are labelled in the component records. The main ones: the conversion between serum oestradiol and an oral oestrogen dose, the bile flow of each patient group, and the cut in gut uptake by plasma copper, which has no evidence behind it.
