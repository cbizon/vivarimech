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
