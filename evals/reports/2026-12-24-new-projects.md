# Finding what a change affects: two new projects, 2026-12-24

**Question:** does text search find affected files as well on new projects as on the first ones? And is there room for search by meaning?
**Main metric:** share of the affected places in the first 10 results (recall@10, over all places). Target, set before measuring: 0.80.
**Method:** `clues-v1`, and `search-v1`, which gives the same results as `search-v2` without a model. No model was used.

**Read this first.** The projects are small and synthetic. The AI agent that wrote the search also wrote and labeled them, and no person has
reviewed the labels. The results are **not** evidence of quality on real repositories.

## Result

`heldout-2`: a theater and a bicycle rental, 65 files, 35 changes, 74 affected places. 6 changes affect nothing. As before, each project is hidden
among about 10,600 pieces of six installed libraries.

| Method | In the first 10 | MRR | MAP | Changes that affect nothing, but got suggestions |
|---|---|---|---|---|
| Counting shared words | 47 of 74 (63.5%) | 0.680 | 0.442 | 6 of 6 |
| PostgreSQL text search | 37 of 74 (50.0%) | 0.560 | 0.393 | 6 of 6 |
| **SpecDiff** | **54 of 74 (73.0%)** | 0.798 | 0.630 | 4 of 6 |

**SpecDiff misses the target here.** On the first held-out projects it found 64 of 69 (92.8%,
[report](2026-12-24-retrieval.md)). Two sets of two projects each differ this much, so neither number should be trusted alone. Together it is
118 of 143 (82.5%).

It has 52 of 74 in the first 5, and 54 in the first 20. So the missing 20 places are not further down the list: text search does not
find them at all, and a better order would not help.

## The set is still unseen

The labels were fixed before any code of Phase 3b. They were measured with totals only, and nobody has looked at which places were missed.
**Do not use `--details` on it.** Then it can still judge search by meaning once.

**Later:** search by meaning was measured on 2026-12-25 and found 67 of 74: [report](2026-12-25-search-by-meaning.md). The rest of this report
describes the state before that.

## Search by meaning is not measured

It is built, but no real model was used, because that sends texts to a service or needs a program that is not installed. The `simulated` model
counts words and knows nothing of meaning; it only shows that everything runs. No quality number exists, and none is claimed.

To measure it, choose the settings with `dev`, and then run `heldout-2` once:

```powershell
python -m uv run --project backend python evals/run_retrieval.py dev --embedder openai --max-usd 0.50
```

This sends the synthetic projects and the public code of the six libraries to OpenAI, and nothing of the user's. It needs the user's
permission. **Keep search by meaning only if** it finds more places in the first 10 than text search alone on both sets.

## Speed

With random vectors of the size of `text-embedding-3-small` (1,536 numbers) for about 10,400 pieces, a combined search took 64 ms on one laptop,
against 30 ms for text alone. The time that a service needs to answer comes on top.
