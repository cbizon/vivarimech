# Overnight log

A running notebook of the unattended run that started on the evening of 2026-12-22.
Newest entries at the bottom. Times are local.

## Aim

Start from two steps of copper handling and widen: more evidence, more of the
biology, and a loop that can change the model's structure when the data says it is
wrong. Every disagreement is recorded; nothing is tuned away.

## How it is run

- A worker takes items from the queue in the background and commits each one, on the
  branch `frontier`.
- New capabilities are built on `frontier-dev` in a separate checkout and merged in
  between worker batches.
- Nothing is pushed.

## Entries

### Batch 1: every claim in hand gets a test

- 62 items, reported LLM cost $9.39, no errors.
- All 53 atomic claims now have a test against the model: 17 agree, 5 disagree,
  31 could not be tested because the model has no such quantity.
- All five disagreements are about intestinal copper absorption:
  - Fractional absorption falls as intake rises, and rises on a low-copper diet. The
    model's fraction is fixed. Cause recorded: `assume-struct-absorption-unregulated`.
  - Tracer studies report 65% absorbed from goose liver, where the model has 50%.
    Another reports 29 to 45% luminal disappearance. These measure different things
    (one test food against a mixed diet; apparent against true absorption), so no
    single fraction satisfies both. Left open with candidates.

### New capabilities, built while batch 1 ran

- The worker can write a new model structure when an assumption has been named as
  the cause of misfits. The proposal is checked (loads, keeps the same inputs and
  outputs, sits at the same healthy steady state) before anything rests on it.
- The worker can widen the model: for a claim it could not test, it either rules the
  claim out of scope or writes one new component, checked the same way.
- A component records the claims it was written for. A test of such a claim is
  marked as not independent.
- The store no longer re-reads everything per assumption; each item is worked once.
