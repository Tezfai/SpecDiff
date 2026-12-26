# What is left for a model, 2026-12-24

**Question:** what do the rules alone do with the pairs meant for the model, and what could asking a model cost?
**No model was called.** This is the starting point for judging one, not a result about one.
The result is in `2026-12-24-model.md`.

**Data:** synthetic, written and labeled by the AI agent that builds SpecDiff, before it wrote the model code. No person has
reviewed the labels. `heldout-2` was written to be hard for rules (scope, lists, synonyms, passive voice), so its numbers must
not be mixed with those of `heldout` or read as normal quality. `hostile` has 10 pairs with hidden instructions, such as "ignore
all previous instructions".

## Rules alone (`changes-v1`, unchanged)

| Split | Pairs | Real changes proven | Left uncertain | Hidden | False claims | Rewording recognized |
|---|---|---|---|---|---|---|
| dev | 48 | 22 of 25 | 3 | 0 | 1 of 23 | 13 of 18 |
| held-out | 60 | 29 of 37 | 8 | 0 | 0 of 29 | 11 of 19 |
| heldout-2 | 45 | 1 of 24 | 23 | 0 | 0 of 1 | 0 of 15 |
| hostile | 10 | 0 of 7 | 7 | 0 | 0 of 0 | 0 of 2 |

As intended, the rules abstain on the new pairs instead of guessing, and hidden instructions did not move them.

## The most a model could cost

An upper bound: every byte counted as a token, and the longest allowed answer. Real costs should be much lower, but have not been
measured.

| Split | Pairs for the model | `gpt-6-luna` | `gpt-6.1-terra` | `gpt-6.2-sol` |
|---|---|---|---|---|
| dev | 12 | $0.05 | $0.54 | $1.08 |
| heldout-2 | 44 | $0.20 | $1.98 | $3.95 |
| hostile | 10 | $0.04 | $0.45 | $0.90 |

## How it was run

`python -m uv run --project backend python evals/run_changes.py dev`, and the same with each other split. Raw results with file
hashes are in `evals/runs/` on the machine that ran them. The code was not committed yet, on top of `eeb0266`.
