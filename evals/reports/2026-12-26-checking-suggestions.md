# Checking suggested files, 2026-12-26: the starting point

**Question:** the search lists files that a change may affect. How many of them really are, and what could asking a model about each one cost?
**No model was called.** This is what a model must beat, not a result about one.

**Data:** the synthetic projects of `evals/retrieval`, hidden among the source code of installed libraries, written and labeled by the AI agent
that builds SpecDiff. No person has reviewed the labels. For each change, the first 10 results of text search are looked at. A result is a piece
of a file of at most 40 lines, and counts as affected if it holds a labeled line.

## Without a model

| Set | Changes | Results | Really affected | Kept by "has the earlier amount" | Of these, really affected |
|---|---|---|---|---|---|
| dev | 30 | 216 | 52 (24%) | 41 of 52 | 41 of 124 (33%) |
| heldout-2 | 35 | 265 | 54 (20%) | 31 of 54 | 31 of 87 (36%) |
| LedgerLite | 4 | 40 | 5 (12%) | 5 of 5 | 5 of 26 (19%) |

So about four of five results are needless work for a person. The simple rule, keeping only results that contain the earlier amount, is not a
way out: on `heldout-2` it loses 23 of 54 affected results.

Affected places that the search did not list are not counted here. See the report about search by meaning for those.

## What would count as success

Written down before any model was asked. On `heldout-2`, in one run with the instructions as they are after work on `dev`:

- at least 49 of the 54 affected results are called "needs work" or "may need work", and
- at least 40% of the results that are called so are really affected, twice as many as without a model.

If either is missed, the report says so and the button stays an experiment.

## The most it could cost

An upper bound for `gpt-6-luna`: every byte counted as a token, and the longest allowed answer. Real costs should be much lower, but have not
been measured for this task.

| Set | Questions | At most |
|---|---|---|
| dev | 216 | $1.01 |
| heldout-2 | 265 | $1.24 |
| LedgerLite | 40 | $0.19 |

## Limits

- The instructions for the model explain with an example (60 minutes for a password link against 60 minutes for a session) that is close to
  LedgerLite, so LedgerLite cannot show how well they work on new cases.
- `heldout-2` has been used once, to decide about search by meaning. Its misses have not been read.

## How it was run

`python -m uv run --project backend python evals/run_impact.py dev`, and the same with `heldout-2` and `ledgerlite`. Raw results with file hashes
are in `evals/runs/` on the machine that ran them. The code was not committed yet, on top of `a8143c8`.
