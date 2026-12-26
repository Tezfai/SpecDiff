# Checking suggested files, 2026-12-26

**Question:** the search lists files that a change may affect. How many of them really are, and what could asking a model about each one cost?
**Result:** asking `gpt-6-luna` about each one kept all 88 results that need work, and 88 of the 91 that it pointed out really did (97%), on two
synthetic sets. Without a model it is 88 of 438 (20%).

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

Written down before any model was asked, with the tables above. On `heldout-2`, in one run with the instructions as they are after work on `dev`:

- at least 49 of the 54 affected results are called "needs work" or "may need work", and
- at least 40% of the results that are called so are really affected, twice as many as without a model.

If either is missed, the report says so and the button stays an experiment.

## The most it could cost

An upper bound for `gpt-6-luna`: every byte counted as a token, and the longest allowed answer. The real cost of all runs
together was $0.17.

| Set | Questions | At most |
|---|---|---|
| dev | 216 | $1.01 |
| heldout-2 | 265 | $1.24 |
| LedgerLite | 40 | $0.19 |

## With a model

`gpt-6-luna`, low effort, one question for each result. "Pointed out" means "needs work" or "may need work".

| Set | Instructions | Affected results kept | Pointed out, really affected | Called unaffected by mistake | Left to a person |
|---|---|---|---|---|---|
| dev | first | 51 of 52 | 51 of 54 | 1 | 1 |
| LedgerLite | first | 4 of 5 | 4 of 4 | 1 | 0 |
| heldout-2 | first | 54 of 54 | 54 of 55 | 0 | 2 |
| heldout-3 | first | 32 of 34 | 32 of 34 | 2 | 1 |
| dev | second | 52 of 52 | 52 of 55 | 0 | 1 |
| LedgerLite | second | 5 of 5 | 5 of 5 | 0 | 0 |
| **heldout-3** | **second** | **34 of 34** | **34 of 36** | **0** | **2** |
| **heldout-2** | **second** | **54 of 54** | **54 of 55** | **0** | **1** |

- **Both conditions were met** at the first try on `heldout-2`.
- **What was improved:** the two misses on `dev` and LedgerLite were rules that had been removed, or had lost a part. The model called a document that
  still described them "still correct". The second instructions say that such a rule no longer applies.
- **A new set for that:** `heldout-3` was written before the instructions were changed, with 9 of 24 changes of that kind. The condition, set before
  any model saw it: at least 31 of 34 kept, and at least 40% right.
- **No answer was discarded** for a quote that is not in its line. Each right answer that quoted something pointed at a labeled line.
- **For changes that affect nothing,** it pointed out nothing on any set.
- One answer took about 1.0 s and cost about $0.0001.

The totals of the held-out sets were looked at, not the single answers.

## Limits

- **Most wrong results are easy to dismiss:** 163 of the 211 unaffected results of `heldout-2` are code of libraries about other subjects. Only 48 are
  files of the same project. A real project should be harder.
- Only the first 10 results of text search were checked. Results of search by meaning were not.
- New requirements, without an earlier version, are hardly tested: no labeled one affects anything. In the example, the model said "may need work" about
  a document that does not mention a new rule.
- Each final number is from one run. A model does not always answer the same.

- The instructions for the model explain with an example (60 minutes for a password link against 60 minutes for a session) that is close to
  LedgerLite, so LedgerLite cannot show how well they work on new cases.
- `heldout-2` had been used once before, to decide about search by meaning. Its misses have not been read.

## How it was run

`python -m uv run --project backend python evals/run_impact.py dev`, and the same with the other sets, with `--model gpt-6-luna` for the second
table. Raw results with file hashes
are in `evals/runs/` on the machine that ran them. The code was not committed yet, on top of `a8143c8` for the first table
and `d02c3c0` for the second.
