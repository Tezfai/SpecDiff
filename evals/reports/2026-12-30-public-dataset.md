# The search on a public dataset, 2026-12-30

**Question:** does the search also find the right files when somebody else wrote the project and made the links?
**Main metric:** share of the links from a requirement to its tests that are among the first 10 files (recall@10). Target: 0.80, the same as for the other sets.
**Method:** `clues-v1` and `search-v2`, without a model. Nothing was changed for this dataset, before or after. The metric was chosen before the first run.

## The dataset

EBT holds the requirements, tests and Java code of a system for event-based traceability: J. Cleland-Huang, C. K. Chang, M. Christensen,
"Event-Based Traceability for Managing Evolutionary Change", IEEE Transactions on Software Engineering 29(9), 2003, [doi 10.1109/TSE.2003.1232285](https://doi.org/10.1109/TSE.2003.1232285).

- **Copy used:** [thearod5/ebt](https://huggingface.co/datasets/thearod5/ebt) on Hugging Face, version `caa5f57`, marked MIT. The [original page](http://sarec.nd.edu/coest/datasets.html) names no license and asks for
  a citation of the paper. The texts are therefore not in this repository. `run_ebt.py --download` fetches them and checks their hashes.
- **Size:** 41 requirements, 25 tests, 50 pieces of code. 51 links from tests to 39 requirements, and 93 from code to tests.
- **This copy has no direct links from requirements to code.** Code can only be reached through a test. That gives 188 pairs that nobody has confirmed, so it is only a second result.
- In this copy the code is cut into fragments, and names in it are partly split into words.

## Result: tests of a requirement

| Method | In the first 5 | **In the first 10** | In the first 20 | MRR | MAP | In the first 10, hidden among libraries |
|---|---|---|---|---|---|---|
| Counting shared words | 40 of 51 | 45 (88%) | 48 | 0.674 | 0.677 | 42 (82%) |
| PostgreSQL text search | 40 | **47 (92%)** | 49 | 0.704 | 0.707 | 42 (82%) |
| SpecDiff | 40 | 44 (86%) | 48 | 0.668 | 0.660 | 41 (80%) |

**SpecDiff reaches the target, but it is not better than simple search here.** Against PostgreSQL's own search it was worse for 3 requirements and better for none. So few cases can be chance (sign test, p = 0.25). The 95% interval for
SpecDiff is 74% to 96%, drawn from whole requirements, so it could also be below the target.

On our own synthetic projects SpecDiff was clearly better than both: 54 of 74, against 47 and 37. That lead did not repeat here. One likely reason, not tested: SpecDiff gives weight to amounts, limits and what changed, and
these requirements are short sentences without an earlier version.

## Second result: code through a test

| Method | In the first 10, of 188 | Hidden among libraries |
|---|---|---|
| Counting shared words | 60 (32%) | 22 (12%) |
| PostgreSQL text search | 40 (21%) | 8 (4%) |
| SpecDiff | 58 (31%) | 35 (19%) |

**All methods find little of this code.** At most 183 could be in the first 10. Among a lot of other code, SpecDiff finds more than the simple methods, but still only a fifth.

**Later the same day** the search was improved for short, new requirements ([report](2026-12-30-new-requirements.md)). The numbers on EBT did not change with it.

## What this does not show

- It is one small, old system. With 75 files, 10 random files would already hold about 13% of the links.
- Each requirement was searched alone, as if it were new. EBT has no second version, so this says nothing about finding changes, matching versions or Word documents.
- "Hidden among libraries" adds the Python code of 6 libraries, about 10,600 pieces. Other Java code may be harder.
- Search by meaning was not measured, because it would send the texts to a company.
- Which links were missed was not read, so the dataset can be used again. A few links were looked at before the run, to see that they make sense.

## How to repeat it

`python evals/run_ebt.py --download`, then again with `--libraries`. It is free and needs PostgreSQL. `publish.py --ebt-runs FILE FILE` records the totals in `evals/ebt-results.json`.
