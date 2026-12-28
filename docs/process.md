# The process: how the model is built and kept honest

As of 2026-12-27. One page on how the library works, for someone who will use or extend it.

## The idea

The model is not written once and defended. It is a set of records that grows by comparing itself with the literature and with data, and changes when a comparison says it should. Everything is append-only: nothing is overwritten, so any earlier state can be rebuilt and re-run.

## The records

- **Components:** small executable pieces of normal biology, versioned.
- **Assumptions:** what each component takes for granted, including one per parameter value. Each says what the alternative would be.
- **Passages and claims:** a passage is a quote from a paper, checked word for word against its text. A claim is one proposition drawn from a passage.
- **Tests:** a claim turned into a run. A test states what is simulated, which quantity is read, and what the claim expects. It agrees, disagrees, or cannot be made because the model has nothing the claim bears on.
- **Citations and differences:** where a number or structure came from, and where the model is known to differ from what is published.
- **Proposals, regressions, changes:** a proposed change is run against every test that depends on it before it is adopted, and the report is kept.

## The loop

1. **Read.** A reader is given one question and a part of the model. It searches, reads, and returns quotes with what each says about the model. Quotes that do not match the paper's text are turned away.
2. **Draw claims and tests.** A worker splits passages into claims and decides, for each, whether the model can be tested against it and how.
3. **Look at what disagrees.** Disagreements cluster. A cluster usually points at one missing mechanism or one wrong number.
4. **Change the model.** A new structure is written as an alternative to a component, checked to leave the healthy state where it was, and regressed. A number is changed by a proposal.
5. **Adopt or not.** The regression says how many tests newly agree and newly disagree. Changes that cost more than they gain are not adopted, and are kept as rejected with the reason.
6. **Record what it rests on.** New numbers get citations. Differences the change resolves are marked changed, with what it still leaves out.

## Rules that have earned their place

- **Evidence is counted once.** One claim, one test. A number the model was fitted to is not then counted as a test of it.
- **Disease is a perturbation.** No disease-specific model; women are not written as a variation on men.
- **Guesses are labelled.** A parameter with no source says so in its record.
- **Predictions are records too.** What the model says about something nobody has compared it with is stored with the runs that produce it, what it rests on, and whether the literature has measured it. `mech predictions --model copper --check` works each out again, so a prediction a later change has moved is found.
- **Mechanism over curve.** A fitted factor is replaced by the pathway behind it when the reading supports one, and not otherwise. A planned "slow state" for ceruloplasmin was dropped because the reading did not support it.
- **A result from an old model is never shown as current.** Test results are derived from the present components; a stale one fails loudly.
- **Full text beats abstracts.** Of the first 43 papers read in full, seven had been cited for something the abstract got wrong or left out.

## What it costs and how fast it goes

- A test run takes about 0.4 seconds; a regression over 450 tests about a minute; an adoption one to two minutes.
- The slow steps are the language-model calls: about 35 seconds and half a dollar to a dollar per claim. About 3,900 worker items have cost roughly $1,000.
- Readers and workers on some models are stopped by safety classifiers on this biology. Which model does the reading is a practical constraint, not a detail.

## Where a person is needed

- Choosing what to build next, and when a mechanism is supported well enough to write.
- Obtaining papers that are not open access.
- Judging a change that fits one data set and breaks another.
- Deciding what to do when a model declines the work.
