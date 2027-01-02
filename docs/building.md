# Building through pull requests

How a change to the model library goes in, now that more than one builder can work at once.

## The rule

- Every change to the library goes through a pull request. Nothing is committed to `main`.
- A pull request is checked automatically and reviewed by an agent that has not seen the builder's reasoning. A person merges.

## What a builder does

1. Branch from `main`. Run `uv run mech reconcile` once in a fresh clone.
2. Make the change: an alternative, a proposal, `mech regress`, then `mech accept`. Record citations and differences with `mech cite`.
3. Stay inside one partition (below). A change that must cross partitions says so in the pull request.
4. Open the pull request with the template. Say what it costs as well as what it gains.

## What adoption carries forward

- `mech accept` keeps the component's description and adds a section to it: a line `From vN. Changed by <proposal> on <date>. Model taken from <alternative>@vM.` and under it the alternative's own text. Nothing earlier versions said has to be restored with `mech amend` afterwards.
- So write an alternative's description as what it changes and why. Do not copy the base's text into it: it would be there twice.
- A parameter basis the alternative does not restate stays as the base has it now, also when it was corrected on the base after the alternative was written. A basis the alternative words itself is the alternative's.
- `mech amend` is still how a description is corrected or shortened; it replaces the whole text.

## Say what the model gives as a reading, not a sentence

- A citation or a difference that states a number the model produces carries a reading beside the words: the run and the observable, or the parameter. `mech cite` works the value out and stores it.
- `uv run mech readings --model copper` works every reading out again and lists those that moved. The `checks` workflow fails while any has: a change to the model goes in together with the records it makes wrong.
- A record that has only the sentence still goes stale silently. Give it a reading when you touch it.
- Write the sentence as a template over the readings (`templates`, with `{v[0]:.3g}` for the first reading's value, `{m[0]}` for what it was measured as and `{r[0]:.2f}` for their ratio). After a change to the model, `uv run mech readings --model copper --restate` writes the next version of every such record with its values and sentences brought up to date. Records with readings and plain sentences are listed for a person.
- A fit is a script under `examples/<model>/fits/`, started from several places, that says what it is fitted to and with what weights. A value recorded as fitted has to come out of the script.

```yaml
- key: liver-at-six-hours
  target: {kind: components, id: copper-hepatic-systemic, part: "flux:hepatic_uptake"}
  passage: passage-1a2b3c4d5e
  says: Six hours after the dose the liver held 45% of it.
  relation: supports
  evidence_source: HUMAN_CLINICAL
  templates:
    model_value: "liver label {v[0]:.3g}% of the dose at 6 h"
    comparable: "Model over measured {r[0]:.2f}. Whole liver by PET."
  runs:
  - {name: 6 h, duration_days: 0.25, interval_days: 0.0125, history_days: 3650, history_interval_days: 10,
     perturbation: [{component: copper-hepatic-systemic, parameter: tracer_iv, value: 1.0, after_history: true}]}
  readings:
  - {name: liver label at 6 h, units: "% of dose", run: 6 h, observable: label_hepatocyte, scale: 100, measured: 44.58}
```

## A protocol with more than one change is stated as periods

- A test, or a run under a citation, difference or prediction, may state `periods` in place of `duration_days` and `interval_days`: an ordered list, each with its length, its coupling interval and the settings in force during it. Use it for a dose, a washout and a second dose, or a treatment started and later stopped.
- Settings at the top hold through every period. A period's own settings are applied when it starts and taken off when it ends. In a period, a value replaces what the top set for that parameter and a factor multiplies it.
- A period's setting may name a pool. Its amount is set (or multiplied) once, when the period starts, and is not put back: that is how a second dose is given.
- Times are days from the start of the first period, and have to fall at the end of a coupling interval. A test reads its second arm at `read_at_days` (by default the end) and its first at `reference_read_at_days` (by default when the second is read). A reading under a record takes `at_days`, so one run serves readings at several times.
- A history is the first period. `history_days` and `after_history` still work and mean what they did; they cannot be mixed with `periods` in one run.
- A test in periods whose observable depends on more than one component needs at least 40 coupling intervals before it is read, and is refused otherwise. `mech refine-coupling` does not touch such tests.

```yaml
conditions:
  perturbation: [{component: copper-hepatic-systemic, parameter: ATP7B_activity, factor: 0.05}]
  reference: [{component: copper-hepatic-systemic, parameter: ATP7B_activity, factor: 0.05}]
  periods:
  - {days: 3650, interval_days: 10}                                   # the disease alone
  - days: 365                                                         # a year of treatment
    interval_days: 5
    perturbation: [{component: copper-chelation, parameter: chelator_clearance, factor: 30}]
  - {days: 90, interval_days: 5}                                      # treatment stopped
  read_at_days: 4105            # the treated patient three months after stopping
  reference_read_at_days: 3650  # against the same patient before treatment

# under a citation: one run, read twice
runs:
- name: two doses
  periods:
  - {days: 1, interval_days: 0.0125, perturbation: [{component: copper-hepatic-systemic, parameter: tracer_iv, value: 1.0}]}
  - {days: 13, interval_days: 0.25}
  - days: 1
    interval_days: 0.0125
    perturbation: [{component: copper-hepatic-systemic, parameter: tracer_iv, value: 1.0},
                   {component: copper-hepatic-systemic, parameter: label_iv_dose, value: 1.0}]
readings:
- {name: liver label a day after the first dose, units: "% of dose", run: two doses, at_days: 1, observable: label_hepatocyte, scale: 100}
- {name: liver label a day after the second, units: "% of dose", run: two doses, observable: label_hepatocyte, scale: 100}
```

## Conditions, phenotype rules and expectations

A condition ties a setting of the model to a disease term. A phenotype rule ties a reading to a phenotype term. An expectation says a finding is established for a condition. From the three, `mech phenotypes` says what each condition shows in the model and how that stands against what is expected of the disease.

```bash
uv run mech phenotype examples/copper/phenotypes/first-set.yaml   # record conditions, rules, expectations and their citations
uv run mech phenotypes --model copper                              # run every condition and compare
uv run mech phenotypes --model copper --condition condition-wilson-disease --markdown
```

What is recorded:

- **A condition** has its MONDO term, the disease's ids in the annotation file (`xrefs`: OMIM, Orphanet; the file does not use MONDO ids), its `settings` as a perturbation list, the `run` that brings the model to it, and `chosen`: how the settings were picked. Use the settings the library's tests of the disease already use, and say so. `patients` (`infants`, `children`) says who has the disease when it is not the model's adult.
- **The person a condition is run in** goes in its `settings` too: `age_years`, `body_weight` (kg) and `height` (cm) of `copper-oestrogen-status`, as values, from a reported patient, with a citation on the condition. Age does not count up during the run. The healthy arm stays the model's adult man, so a ratio to healthy would compare a sick child with a well adult; no rule is a ratio yet.
- **A threshold may differ by the patient's age.** A rule keeps one `threshold`, and may add `by_age`: bands of `{from_years, to_years, threshold, population, basis}` in order of age that do not overlap, each resting on a quote cited on the rule with relation `basis`. A condition that sets `age_years` is read against the band that holds that age (from `from_years` up to, not including, `to_years`), and the output says which. The rule's own threshold is used for a condition with no stated age, for an age no band covers (then flagged as another population's range, as before), and for the healthy arm. Only an absolute rule can have bands. Two rules for one term are still a fault.
- **A person's urinary copper is `Cu_urine_24h`,** which follows body surface area, not `J_urinary` times 1000. The two are equal for anyone of the written size, and differ once a body size is set.
- **A condition the model cannot be set to yet** is still recorded: `settable: false`, no settings, and `needs` saying what would have to be settable and where (a flux or parameter of a component).
- **A rule** has its HP term, a `reading` of the run named `condition` (an observable, alone or over the healthy arm), `comparison` (`absolute`, in the reading's units, or `ratio_to_healthy`), `direction` (`above` or `below`), `threshold`, and `basis`. `population` says whose reference range the threshold is (`adults`, `children`, `infants`, or `not_stated` when the source does not say). Say in `basis` what kind of source it is, and in `note` anything about the range a reader should know.
- **A term with no rule** is recorded too, as `no_rule` with a reason: `needs_threshold` when the model writes something that would show it and no sourced threshold was found (name the `observable`), or `not_attempted` for a term left alone on purpose, which covers every term under it.
- **An expectation** says a finding is established for a condition whatever the annotation file has: `condition`, the HP term, and `annotation_file`, a sentence saying what the file has for it (nothing; the term from one patient; the opposite term). Record one when the model shows something the file lacks and the literature has it, when the file's only support is a case or two, or when the condition has no disease id in the file at all. Read the file's rows for the disease before writing it.
- **Every condition, rule and expectation needs a citation of relation `basis`** in the same file: the quote a setting, a threshold or a finding rests on. Quote a table row with `mech lit tables --quotes`. Do not write a rule for a threshold you cannot quote. One without a source is not used.
- **Nothing is written unless every citation checks.** The quotes are looked for in their papers first. If one is turned away, the command says which and writes nothing: correct the file and run it again.
- **Nothing is stored about what a condition shows.** It is worked out from the records and the model as they are, like the result of a test. A new rule or a changed component never means rewriting a condition.
- **A condition that does not reach the state it names** gets a difference record on the condition (`mech cite`, target `{kind: conditions, id: ...}`), with a reading of the value reached so that `mech readings --check` keeps the number current. The comparison prints it under the condition.

What is expected of a condition, and how strongly:

- From the annotation file, for the condition's `xrefs`, and from the library's expectations. Each entry in the output says which. Where both speak of a term the expectation decides and what the file has is printed beside it.
- **Expected:** the file lists the term with no frequency, or with a frequency of 30% or more.
- **Reported:** the file lists it, and nothing says it is frequent: a rate under 30%, or a count among fewer than 5 patients. `1/1` or `2/2` says the finding was seen in the patients of one report, not how often it is.
- **Counts are pooled first.** The patients with the term and the patients examined are summed over the papers that give a count for it, and the rule is applied to the sums: `3/3` and `4/4` from two papers are 7 of 7. A paper is counted once for a term, though it is often listed under both the OMIM and the Orphanet id; of several counts from one reference the one among the most patients is taken.
- **Five is a convention with no source** (`FEW_EXAMINED`). So a standing that a count near it decides (from 3 to 9 patients examined, and nothing else in the file for the term) is marked where it is printed, and a miss that rests on one is named under the summary table. Do not leave a miss there: look the finding up and record an expectation, so that it rests on a source.
- **Not seen:** every row is a count of none, as `0/2`: looked for in two patients and not found. That is an observation about two patients.
- **Excluded:** the file denies the term (`NOT`, or the frequency term Excluded).
- Only rows of aspect `P` are used. Onset is printed and not used. A term limited to one sex is not compared.

What the comparison calls each rule. Every rule of the library is in exactly one group for each condition, with its value:

| Group | Meaning |
|---|---|
| Shown, as expected | The model shows it and the disease is expected or reported to have it. |
| Not shown, though expected: a miss | The term, or a narrower one, is expected and the model does not show it. A shortfall of the model or of the condition's settings. |
| Shown, not annotated | The model shows it and neither the file nor an expectation has it. A question, not a false alarm: look it up, and record an expectation if the literature has it. |
| Shown, though annotated as excluded | The file denies the term. |
| Shown, though not seen in the patients examined | The file has it as none of n patients. |
| Shown, and only a narrower term is expected | The rule's term is general; the disease has a specific kind of it. |
| Not shown; reported in a minority or in too few patients for a rate | No miss: one typical patient need not have it. |
| Not shown; only a broader term is expected | No miss: another kind of the broad term could answer it. |
| Not shown, as annotated (excluded) / Not shown, and not seen in the patients examined | The model agrees with the file. |
| Limited to one sex, not compared | |
| Not shown and not annotated | Nothing to say. |
| Rule not read | The model does not write the reading, or the rule has no source. |

- **A more specific term answers a more general one.** A rule for low serum copper shows an annotation of abnormal serum copper. The term that decides a rule's group is the expected term for the rule's own term, or failing that the nearest one above it.
- **Every expected term** is either named under a rule or in one of four groups that say why no rule speaks to it: the model writes what would show it and no threshold is sourced, not attempted, excluded or not seen with no rule, or no rule reads it (listed by organ system: what to build next).
- **The groups add up**, and `--check` fails if they do not: the rule groups hold each rule once, and the expected terms are those under a rule plus those in the four groups.
- **A reading marked "still moving"** changed by more than 2% over the last fifth of the condition's run: the run length is a convention and did not bring it to rest.
- **A reading marked with a range used for other patients** is an adult (or unstated) reference range applied to a disease of infants or children.
- `--check` fails when a condition, rule or expectation has no source, a term or a disease id is not in the recorded HPO release, a condition's MONDO term does not carry the label or exactly the OMIM and Orphanet ids the record gives, a term has two rules, a rule reads what no component writes or in other units than it is written in, a rule is shown in the healthy arm, or the groups do not add up. The `checks` workflow runs it for copper and zinc before the test suite.
- Not checked by the code: the units of a rule whose reading is scaled, and the label of a MONDO term that has no exact OMIM or Orphanet match. Check both by hand.
- The HPO release is two dataset records (`dataset-hpo-annotations`, `dataset-hpo-ontology`). A newer release is recorded with `uv run mech import-hpo --release v2026-12-09`.
- MONDO's exact matches to OMIM and Orphanet are two dataset records (`dataset-mondo-omim`, `dataset-mondo-orphanet`), about 1.5 MB each, recorded with `uv run mech import-mondo --release v2026-12-01`. The whole ontology is not kept.
- The tests of the stored conditions skip, with a line saying they did not check, when these files are not in the data cache; in CI a missing file fails them.

```yaml
model: copper
conditions:
- id: condition-wilson-disease
  name: Wilson disease
  mondo: {id: "MONDO:0010200", label: Wilson disease}
  xrefs: ["OMIM:277900", "ORPHA:905"]
  settable: true
  settings: [{component: copper-gene-function, parameter: ATP7B_germline, factor: 0.02}]
  run: {duration_days: 3650.0, interval_days: 30.0}
  chosen: Body-wide ATP7B function at 2% for ten years, as the library's tests of the disease use.
phenotypes:
- id: phenotype-low-serum-copper
  hp: {id: "HP:0011967", label: Decreased circulating copper concentration}
  reading: {name: serum copper, units: microgram/dL, run: condition, observable: Cu_serum}
  comparison: absolute
  direction: below
  threshold: 70
  population: not_stated
  basis: The lower end of the reference range for total serum copper, 70 to 155 microgram/dL, from a review's table.
- id: phenotype-not-attempted-iron
  hp: {id: "HP:0011031", label: Abnormality of iron homeostasis}
  no_rule: {reason: not_attempted, why: The iron-copper pathway is outside what this library builds.}
expectations:
- id: expectation-wilson-disease-low-serum-copper
  condition: condition-wilson-disease
  hp: {id: "HP:0011967", label: Decreased circulating copper concentration}
  annotation_file: No row for this term. The only serum copper row is Elevated circulating copper concentration, 1/1.
citations:
- target: {kind: expectations, id: expectation-wilson-disease-low-serum-copper}
  pmid: "..."
  where: abstract
  quote: "..."
  says: Serum copper is usually low in Wilson disease.
  relation: basis
  evidence_source: HUMAN_CLINICAL
- target: {kind: phenotypes, id: phenotype-low-serum-copper}
  pmid: "37296680"
  where: fulltext
  quote: "Table 1 (...) :: Serum total copper :: Measurement = ...; Reference Range = 70–155 μg/dL"
  says: The reference range of total serum copper is 70 to 155 microgram/dL.
  relation: basis
  evidence_source: HUMAN_CLINICAL
```

## Numbers from a paper's tables

```bash
uv run mech lit tables 37886434 --table "Table 2" --quotes
```

- Prints each table of a kept full text under its caption, in rows and columns. Read a table this way, not from `mech lit read --full`, before taking a number from it.
- What it can do depends on how the paper was kept. Nothing new is fetched.
- **Open full text (PubMed Central).** The table is rebuilt from the row lines of the kept text. Limits come from that text: a column is named by the last line of its heading, a heading with no name is `column N`, and empty cells were dropped. Where column names repeat (Mean, SD, Mean, SD) and a row has cells missing, the row is printed as `NOT IN COLUMNS` with its cells named; it is not guessed into place.
- **Added from a PDF.** The table is the lines after its caption on the page as printed, columns as the page sets them. On a page of two columns, text of the other column can run through the table. `--lines` shows more or fewer lines.
- A PDF added before this was built has only its running text, and the command says so. Add it again to get its tables: `uv run mech lit add <PMID> --file <pdf>`, or the whole collection with `mech lit add-bib`. The running text does not change, so quotes already recorded still check.
- **Quoting a cell.** `--quotes` prints, under each row, the text to give as the `quote` of a citation.
  - Open full text: the row's line, from its start through the cell you need. It is a line of the paper's text and is checked like any quote.
  - PDF: the row as printed with single spaces, alone or together with the lines just above it in the same table (a group heading and the row under it). It is checked against the page as printed, within that table only. Prose is still quoted from the running text.
- A row of bare numbers says little by itself. Quote enough of the table to show what the numbers are, and say the column in `says`.

## Partitions

Builders are divided by component, not by disease, because two changes to one component's model text cannot be merged.

| Partition | Components |
|---|---|
| Gut | `copper-intestinal-absorption`, `copper-intestinal-zinc-absorption`, `copper-iron-status-signal` |
| Liver and plasma | `copper-hepatic-systemic`, `copper-plasma-concentrations`, `copper-tissue-concentrations`, `copper-ferroxidase-activity` |
| Zinc | `zinc-systemic`, `zinc-plasma-and-balance`; the gut zinc component is shared with copper and stays in Gut |
| Brain | `copper-brain-copper` |
| Person | `copper-oestrogen-status` |
| Genes and treatment | `copper-gene-function`, `copper-ceruloplasmin-gene`, `copper-chelation` |
| Records only | citations, differences, predictions, conditions, phenotype rules, claims and tests that change no component; any number of these can run at once |

The library browser shows the same division as modules, from `library/modules.yaml` (below). A new component is added to both.

Two pull requests in different partitions can be open together. Their test results do not collide, because results are derived from the records and not stored in them.

## Modules in the library browser

`uv run mech site` draws the coupled system as modules. Which module a component belongs to is declared once, in `library/modules.yaml`:

```yaml
modules:
- {id: gut, name: Gut, at: [0, 1], rows: 2, components: [copper-intestinal-absorption, ...]}
rail:
- {id: genes, name: Genes, components: [copper-gene-function, copper-ceruloplasmin-gene]}
genes:
  ATP7B: [ATP7B_function, ATP7B_activity]
```

- **Every component of the system is in exactly one module or in the rail.** The build stops and names the component otherwise, so a new component needs a line here. An alternative goes with the component it is an alternative to and is not listed.
- **`at` is the module's place,** column then row, from the top left. Material enters on the left and leaves on the right.
- **The rail** is for components that only set factors other modules read.
- **`genes`** says which quantities in the equations stand for each gene. A flux whose equation reads one shows the gene as a dial. A gene that is only named on a flux (`carried_out_by`) is marked "named, not modelled".
- It is a file of its own and not a field of a record because two model records share components, and because a new version of a component would make its tests' results out of date. It changes what is shown, never what is computed.
- **Which modules are in front** comes from the model record: those that hold a component it lists. `--model zinc` builds the same page with zinc in front, and the page can switch.
- The rest is worked out from the models and the flux definitions, not declared: what crosses between modules, what each pool holds (from `leaves_body`), and where everything is drawn.
- A model that only reads from the system, such as the mouse iron model, is not part of it. `--model iron` shows it with the system it reads from.

The page keeps the current version of each record. Superseded versions are in a folder beside it (`site/copper-history/` for `site/copper.html`) and are loaded when one is opened. Copy the folder with the page; without it everything else still works.

## Conditions and phenotype terms in the library browser

The page shows a disease as an input and names what the model then shows. None of it is recorded for the page: it is read from the condition, phenotype and expectation records and from the comparison `mech phenotypes` makes.

- **A condition is chosen beside the scenario.** The selector lists every condition by its MONDO label, under its model, those that can be set first. One that cannot be set is listed, cannot be chosen, and the line under the selector says what it needs. Choosing a condition puts the scenario back to healthy, and the other way round.
- **The time course is the condition's own run.** At build time each settable condition is run with its settings, its run length and its coupling interval (`composite.trajectory` with `interval`), so the last point of the time course is the value the comparison read. A test holds the two equal. The run is made with every component of the system, so the zinc modules have values under a copper condition too.
- **Only a run of one period is drawn.** A condition whose run has a history or periods stops the build with a message saying so.
- **Above the diagram** the page names the disease, its MONDO id, the settings with the values they move from and to, how they were chosen (the record's `chosen`) and the sources cited on the condition.
- **Under the diagram** every rule the model shows is named by its HP label and id, with the reading, its value and units, the threshold, and whose reference range the threshold is (`population`). Rules the disease is expected to show and the model does not are listed after them.
- **On the diagram** what a shown rule reads has a heavy outline and a badge with the HP label; the tooltip gives the value and the threshold. A pool or flux that is only tinted differs from healthy and no rule reads it. On the system diagram the badge is on the module (the term if it fits, otherwise how many) and on a route out of the body.
- **Where a rule is drawn is worked out, not declared** (`modules.read_at`): the reading's observable is followed through the rules that define it to the pools it is computed from, or to the fluxes that carry it. Serum copper is at the three plasma copper pools; urinary copper in a day is at the two fluxes into urine.
- **A reading still moving at the end of the run** says so in the table, the badge and the tooltip.
- **From a gene or an intake to a disease.** A scenario whose settings are a condition's own names the condition in the selector and above the diagram, with a link that shows it. One that changes what a condition sets, at another value or with more besides, says which condition and what its settings are. The genes table lists the conditions that set each gene.
- **The Conditions page** has one row per condition: what it shows and misses by name, then the two tables of counts that `mech phenotypes --markdown` prints, column for column.
- **A condition's page** has its settings, its sources with the differences recorded against it, the system diagram under it, every rule under the library's name for its group with value, threshold and flags, and the expected terms no rule speaks to, by why. Opening the page chooses the condition, and it stays chosen on the module pages.
- **Flags** are the library's: a reference range of other patients than the condition's (`limit`), a standing that rests on a count near the line of five patients (`near_line`), an expectation that rests on the literature and not on the annotation file (`basis`), and still moving.
- **"What would have to be built"** is the group of expected terms nothing in the model could show. Terms the annotation calls expected come first, by the highest frequency any row gives, then those only reported.
- **A phenotype rule's page** has its reading, threshold, source and where it is read, and how it stands under each condition. **An expectation's page** has its quote, its source, what the annotation file has, and what the model gives.
- **Module and component pages** list the rules that read what they write or hold.

Where the numbers come from:

- `site.conditions_view` puts what `phenotypes.comparison` and `phenotypes.summary` return into the page's data unchanged. `summary` is the counts of `as_markdown` as data; `as_markdown` is written from it. The page puts no rule in a group and adds nothing up.
- `tests/test_library.py` holds the page's data equal to those functions for every condition of the library, group by group and to the last digit, and the page's count tables equal to the rows of `mech phenotypes --markdown`.
- The build stops if the groups of any condition do not add up (`phenotypes.adds_up`).
- The build reads the recorded HPO release, as `mech phenotypes` does. A library with no conditions builds without it.

## The checks

The `checks` workflow runs on every pull request, in about ten minutes:

- the code's test suite;
- every stored test reproduces from its own stored inputs;
- which tests changed outcome against the base branch, written to the run's summary.

The comparison runs the pull request's code on the base branch's library, so it shows what the records change. A change to the code that alters results shows in the test suite, not there.

## The review

```bash
uv run mech review-packet --base origin/main --out /tmp/packet.md
```

- The packet holds the records the branch adds and the model text it changes, with the quotes they cite. It leaves out the log, commit messages and the pull request's description.
- The reviewer (`.claude/agents/model-reviewer.md`) is started fresh with the packet and the pull request's number. It checks numbers against their sources, redoes arithmetic, reads the model diff, reproduces stated results, and posts its findings as one comment.
- The review advises. A person decides whether a finding is answered.
- **How independent it is.** The packet leaves the builder's account out. A reviewer started as a subagent of the builder's session is still handed the user's recent messages to that session, question dialogs included, by Claude Code itself (anthropics/claude-code issue 118552); the builder cannot see or prevent this. The reviews of pull requests 17, 21 and 22 were run that way and were not blind to what the user had said. For a review that sees only the packet, start the reviewer as its own session.
- It runs on Fable: Opus has declined every reading task on this material.

## Merging

- One merge at a time. After a merge, open pull requests that touch the same partition rebase and rerun their adoption.
- Making the `checks` job required, and turning on a merge queue, are repository settings for the owner to switch on once the workflow has run cleanly a few times.
