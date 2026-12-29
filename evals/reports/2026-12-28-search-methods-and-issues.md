# Search methods side by side, and creating an issue only once, 2026-12-28

Both results are on the metrics screen. Nothing was sent to a model or to GitHub for them.

## Search methods

The same run as in [search by meaning](2026-12-25-search-by-meaning.md), on `heldout-2`: 74 affected places of 29 changes. It was repeated from the saved
vectors to add the time and the share of useful results. Every other number was the same as on 2026-12-25.

| Method | In the first 5 | In the first 10 | In the first 20 | Affected among the first 10 listed | MRR | Time for one change |
|---|---|---|---|---|---|---|
| Counting shared words | 39 | 47 | 51 | 47 of 283 (17%) | 0.680 | 0.01 s |
| PostgreSQL text search | 33 | 37 | 46 | 37 of 290 (13%) | 0.560 | 0.03 s |
| SpecDiff, text only | 52 | 54 | 54 | 54 of 232 (23%) | 0.798 | 0.04 s |
| Meaning only | 63 | 68 | 72 | 68 of 290 (23%) | 0.952 | 0.37 s |
| SpecDiff, text and meaning | 63 | 67 | 71 | 67 of 290 (23%) | 0.895 | 0.37 s |

- **Meaning only did a little better than both together,** by one place, which is too little to choose by. SpecDiff still combines them, because text search shows
  the exact words and works without the model.
- **About three of four results are not affected,** with every method. That is why each result can be checked, by a person or a model.
- The time is the median on one computer. For the two methods with a model, it includes 0.28 s for its answer, measured on 2026-12-25. One question
  cost less than $0.00001.

## Creating an issue only once

An attempt to create an issue can fail in five ways:

1. The program stops before GitHub is asked.
2. It stops while GitHub is asked, and the request never arrives.
3. GitHub creates the issue, but the answer is lost.
4. GitHub creates the issue, and the program stops before saving that.
5. GitHub is out of order.

`run_issues.py` tries every order of one or two failures, 30 cases, and then lets the work finish.

| Method | Exactly one issue | Too many | Missing |
|---|---|---|---|
| Trying again after a failure | 12 of 30 | 22 | 0 |
| SpecDiff | 30 of 30 | 0 | 0 |

**What this does not show:** GitHub was a stand-in on the same computer, written by the same AI agent as the code. An hour was made to pass between attempts.
If a computer sleeps for over a minute exactly while it sends an issue, a second one is still possible.

## Repeat it

```powershell
python -m uv run --project backend python evals/run_issues.py
```
