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

## Conditions and phenotype rules

A condition ties a setting of the model to a disease term. A phenotype rule ties a reading to a phenotype term. From the two, `mech phenotypes` says which annotated phenotypes of each disease the model shows.

```bash
uv run mech phenotype examples/copper/phenotypes/first-set.yaml   # record conditions, rules and their citations
uv run mech phenotypes --model copper                              # run every condition and compare
uv run mech phenotypes --model copper --condition condition-wilson-disease --markdown
```

- **A condition** has its MONDO term, the disease's ids in the annotation file (`xrefs`: OMIM, Orphanet; the file does not use MONDO ids), its `settings` as a perturbation list, the `run` that brings the model to it, and `chosen`: how the settings were picked. Use the settings the library's tests of the disease already use, and say so.
- **A condition the model cannot be set to yet** is still recorded: `settable: false`, no settings, and `needs` saying what would have to be settable and where (a flux or parameter of a component).
- **A rule** has its HP term, a `reading` of the run named `condition` (an observable, alone or over the healthy arm), `comparison` (`absolute`, in the reading's units, or `ratio_to_healthy`), `direction` (`above` or `below`), `threshold`, and `basis`.
- **Every condition and every rule needs a citation of relation `basis`** in the same file: the quote a setting or a threshold rests on. A reference range or a diagnostic cut-off from a paper or guideline; quote a table row with `mech lit tables --quotes`. Do not write a rule for a threshold you cannot quote. A rule without a source is not used.
- **A term with no rule** is recorded too, as `no_rule` with a reason: `needs_threshold` when the model writes something that would show it and no sourced threshold was found (name the `observable`), or `not_attempted` for a term left alone on purpose, which covers every term under it.
- **Nothing is stored about what a condition shows.** It is worked out from the records and the model as they are, like the result of a test. A new rule or a changed component never means rewriting a condition, and two branches never collide on it.
- **What the comparison calls each annotated term:** a hit (shown), a miss (a rule for that term exists and it is not shown), not attempted, readable with no sourced threshold, or nothing in the model could show it (listed by organ system: what to build next). A shown term the disease is not annotated with is a false alarm. A false alarm or a miss is a question, not a verdict: the annotation file has gaps and errors of its own.
- **Qualifiers.** A term annotated `NOT`, or with a frequency of none, is one the disease is said not to have: showing it is listed apart. A term seen in under 30% of patients on every row is not a miss when it is not shown. Onset is printed and not used. A term limited to one sex is listed apart and not compared.
- **A more specific term answers a more general one.** A rule for low serum copper shows an annotation of abnormal serum copper. A miss needs a rule for the annotated term itself.
- `--check` fails when a condition or rule has no source, a term or a disease id is not in the recorded HPO release, a term has two rules, or a rule is shown in the healthy arm. It is not yet part of the `checks` workflow: run it before opening a pull request that touches conditions, rules or a component.
- The HPO release is two dataset records (`dataset-hpo-annotations`, `dataset-hpo-ontology`). A newer release is recorded with `uv run mech import-hpo --release v2026-12-09`.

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
  basis: The lower end of the reference range for total serum copper, 70 to 155 microgram/dL.
- id: phenotype-not-attempted-iron
  hp: {id: "HP:0011031", label: Abnormality of iron homeostasis}
  no_rule: {reason: not_attempted, why: The iron-copper pathway is outside what this library builds.}
citations:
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
