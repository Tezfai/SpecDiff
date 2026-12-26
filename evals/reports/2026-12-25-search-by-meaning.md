# Finding what a change affects, with search by meaning, 2026-12-25

**Question:** does search by meaning find more affected files than text search alone?
**Decision, fixed before the run:** keep it only if text and meaning together find more places in the first 10 results than text alone,
on `dev` and on the unseen `heldout-2`. **Result: yes on both, so it is kept.** It stays off until the user chooses a model.
**Method:** `text-embedding-3-small` from OpenAI, `clues-v1`, `search-v2`, `text-v1`, `secrets-v1`. The user allowed this test.

**Read this first.** The projects are small and synthetic. The AI agent that wrote the search also wrote and labeled them, and no person has
reviewed the labels. The results are **not** evidence of quality on real repositories.

## Result on unseen projects

`heldout-2`: 2 projects, 29 changes with 74 affected places, and 6 changes that affect nothing. Each project is hidden among about 10,600
pieces of six libraries.

| Method | In the first 10 | MRR | MAP | Changes that affect nothing, but got suggestions |
|---|---|---|---|---|
| Counting shared words | 47 of 74 (63.5%) | 0.680 | 0.442 | 6 of 6 |
| PostgreSQL text search | 37 of 74 (50.0%) | 0.560 | 0.393 | 6 of 6 |
| SpecDiff, text only | 54 of 74 (73.0%) | 0.798 | 0.630 | 4 of 6, 53 results |
| SpecDiff, meaning only | 68 of 74 (91.9%) | 0.952 | 0.859 | 6 of 6, 120 results |
| **SpecDiff, text and meaning** | **67 of 74 (90.5%)** | 0.895 | 0.814 | 6 of 6, 120 results |

The target of 80% is met. Against text alone, 9 of the 29 changes got better and none got worse. Drawing the changes again at random (20,000 times)
gives a gain between 8 and 29 points, and a result between 83% and 97%, in 95% of draws. Changes of one project resemble each other, so the
real uncertainty is larger.

## The other sets

| Set | Text only | Meaning only | Text and meaning |
|---|---|---|---|
| `dev`, 58 places | 52 | 56 | 56 |
| `heldout`, 69 places, no longer unseen | 64 | 66 | 67 |
| `heldout-2`, 74 places | 54 | 68 | 67 |
| `dev` without the libraries | 55 | 56 | 55 |
| `heldout-2` without the libraries | 54 | 69 | 70 |

The canonical example, LedgerLite, was added afterwards and is too small to compare methods: 2 changes with 8 affected places. Hidden among the
libraries, SpecDiff found 8 of 8 with text only, with meaning only and with both; the two simpler methods found 7. Its 2 changes without
effect got suggestions every time.

Nothing was changed because of `dev`, so nothing was tuned. `heldout-2` was run once in each form, with totals only. Nobody has looked at what
was missed.

## What this does not show

- **Meaning alone is as good as both together here.** The combination is kept for other reasons: text search shows the exact words and lines, and it
  still answers when the service does not. Choosing between them because of `heldout-2` would be tuning on it.
- **It never says "nothing is affected".** Something is always the closest, so every change now gets 20 results for 2 or 3 affected places.
  Text alone listed 13 on average. This is the price of finding more, and judging each result is the next step.
- **The libraries are an easy background.** They are about web servers and databases, while the projects are about theaters and bicycles. In a large
  real project, everything is about one subject, so search by meaning may do worse.
- Not tried: `text-embedding-3-large`, a local model, reranking, pieces that follow functions, languages other than English.

## Cost and time

All runs together sent 2.81 million tokens in 146 calls, for **$0.056** (computed from tokens and the price, not from an invoice). The highest
possible cost shown before sending is about 4.5 times too high, because it counts a token for every byte. Preparing one repository of 10,400
pieces took less than 4 minutes. One question took 0.3 s (median; longest 0.5 s) and costs far less than a cent.

## Repeat it

PostgreSQL must be running, and the key and a monthly limit must be environment variables. This costs money and needs the user's permission. Vectors
are kept in `evals/runs/vectors.sqlite` (ignored by Git), so a second run on the same computer is free.

```powershell
python -m uv run --project backend python evals/run_retrieval.py heldout-2 --embedder openai --max-usd 0.25
```

`publish.py --search-run FILE` records the result for the metrics screen in `evals/search-results.json`. It is refused later if the search, the
texts or the libraries changed.

**`heldout-2` has now been used for this decision.** Write new cases before judging a next version.
