# Proposed next steps

As of 2026-12-27. There are two directions to grow in: the biology the model holds, and the process that builds it. The big candidates in each are below, with what each would buy and what it would cost, and a suggested order at the end.

## Direction 1: the biology

### 1. Get tracer kinetics right

- **Done since this was written (2026-12-27):** a ceruloplasmin pool outside plasma; plasma copper outside ceruloplasmin split into a fast form an injected dose joins and a slow form the hepatocyte supplies; a first pass of absorbed copper through the liver was already there. Plasma label at 90 minutes is 0.051 of the dose (0.043 measured), a dose falls to a tenth in plasma in 30 minutes (22 measured), and the 48-hour over 2-hour ratio is 0.14 in Wilson disease (0.12 reported).
- **Still open:** carriers (ratio 1.02 against 0.63: they load ceruloplasmin almost normally here), the patients' liver share at 20 hours (0.51 against 0.65: tissue gives label back within hours in patients, over weeks here), and the route into the gut other than bile. The list below is as first written.

- **Why first.** It has the best human data, it is the measurement clinicians and the one comparable modern model actually use, and the model has never been fitted to it.
- **What is wrong now.**
  - An injected dose falls to a tenth in plasma in about 60 minutes; measured about 22.
  - Plasma label is about twice the measured value from 20 minutes to 2 hours (0.10 of the dose at 90 minutes against 0.043).
  - The plasma label ratio at 48 hours over 2 hours is close but not fitted: 0.57 in carriers (0.63 reported) and 0.05 in Wilson disease (0.12 reported).
  - Two stored half-life tests for ceruloplasmin (2.3 to 5.1 days, and 5.5 days) cannot both agree.
- **What it needs.**
  - A ceruloplasmin pool outside plasma (measured: about 30% of the total).
  - A refit of the liver's fast exchange.
  - A route of copper into the gut other than bile, with part reabsorbed (two independent sources put it larger than bile).
  - A first pass of absorbed copper through the liver.
- **Cost.** One structural change to the liver and a refit against five or six human tracer studies already cited. Days, not weeks.

### 2. A population, not one person

- **Why.** 982 of 1,433 tests cannot be made. A large share are claims about spread or association across patients ("correlates with", "in 46 of 46", cut-offs, frequencies). The model is one deterministic adult.
- **What it needs.** Named sources of variation (ATP7B function by variant, intake, inflammation, body size, age) sampled to give a virtual cohort, and tests that read a correlation or a proportion.
- **What it buys.** Possibly hundreds of tests from claims already in the library, and a way to say what a cohort mean stands for. It is also the first step away from a pure flux model, which was a stated aim.
- **Cost.** A new kind of test and a new kind of run. The largest item on this list.

### 3. The person's body

- Done in part (2027-01-01): body weight, height and age are settings of the person. Plasma volume, liver volume and brain mass follow from them, and ceruloplasmin transcription is low at birth and adult by about five months.
- Still to do: the gut and liver hold the 70 kg man's intake, pools and rates. The concentration components bring the pools to the person's size where they read them (`pools_of_reference_adult`), so body size changes no concentration. The liver should read `liver_mass_factor` and the gut the person's intake; then that switch goes to 0.
- Still to do for infancy: the newborn's liver copper store and the start of biliary excretion (the liver's), and age that counts up during a run. Menkes disease run in an infant still does not show low serum copper.
- Done (2027-01-01): a rule's threshold by the patient's age (`by_age`), for serum copper, ceruloplasmin and zinc. Still to do: the healthy arm of a condition is the adult man, not a healthy child; limits that differ by sex; urinary copper of healthy children, for which no value was found.
- Still to do: measured plasma volumes in five groups are a fifth above the relation the person uses, and plasma volume is not set from lean body mass. Both are open differences.
- Kidney and urine as pools. Urinary copper matches across intakes but comes from the wrong pool.

### 4. Where copper is used

- Copper enzymes as destinations: superoxide dismutase, cytochrome c oxidase, lysyl oxidase, and the tissues that depend on them (connective tissue, bone, blood cells).
- 120 untestable claims wait on this, and it is what links the model to symptoms.

### 5. Treatment

- Drug pharmacokinetics for chelators and zinc, gene therapy as restored ATP7B function, and trial outcomes. About 140 claims wait on these.
- This is where the model would start to be useful to someone, and where it can be compared directly with the published gene-therapy model.

### 6. Two areas that are blocked

- **Liver injury from copper** (86 claims waiting) and **the iron-copper pathway** (41 claims) are unsourced. The readers assigned to them were stopped by the models' safeguards, and the work was left alone.
- These need a decision from you, not more effort from the process. See "which model does the work" below.

### 7. A second system

- The aim was never the best copper model. A second, unrelated piece of biology built the same way would show what in the process is general and what was fitted to copper.
- Iron is the natural neighbour and is partly there (an imported mouse model), but it is in the blocked area. Zinc or calcium-phosphate are alternatives.

## Direction 2: the process

### A. Parallel builders through pull requests

- The blocker is gone: test results are derived, so two branches that both change the model no longer collide.
- A proposal becomes a pull request; the regression and replay become required checks (they take one to two minutes); a merge queue is the single writer.
- Partition builders by component, not by disease.

### B. A reviewer that does not see the builder's reasoning

- The errors of the last week were all catchable by review: a number fitted to the wrong quantity, a half-life applied to the wrong pool, citations resting on a misread abstract, a commit message that said an adoption had succeeded when it had not.
- Give the reviewer the proposal and the sources only.

### C. Full text by default, and tables and figures

- Seven of the first 43 full texts corrected something taken from an abstract.
- Tables come out of PDFs scrambled and numbers in figures are lost. Proper table extraction and figure digitising would recover most of what the readers reported as unusable.

### D. Which model does the work

- Opus and Sonnet refused every batch of literature reading on this material; Fable completed all of it, at two to three times the cost per item where the two could be compared.
- Options: accept Fable for reading; apply to Anthropic's Life Sciences Verification Program (I have not checked what it would change for these classifiers); or route reading through a person for the two blocked areas.

### E. Richer tests

- A test reads one quantity after one change. The balance studies are sequences of diets; apparent absorption needs two quantities combined. Protocols with several periods and derived quantities would make dozens of existing claims testable.

### F. Cheaper triage

- About 70% of claims come back untestable after a full-price call. A cheap first pass would cut most of that cost.

### G. Housekeeping

- About 34,000 old test version files are still in the tree; the site is a single 400 MB page. Neither blocks anything; both will.

## Suggested order

1. **Tracer kinetics** (biology 1). The clearest error, the best data, and the basis for comparing with the other model.
2. **Pull requests with a reviewer** (process A and B). Everything after this goes faster and is checked.
3. **Decide the model question** (process D), because it gates the two blocked areas and the cost of all reading.
4. **A population** (biology 2). The biggest gain in what can be tested.
5. **Treatment** (biology 5), then enzymes and tissues (biology 4).
6. **A second system** (biology 7), once the process has run with more than one builder.
