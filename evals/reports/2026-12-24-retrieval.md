# Finding what a changed requirement affects, 2026-12-24

**Question:** when a requirement changes, does SpecDiff find the code, tests, settings and documents that may now be wrong?
**Main metric:** share of the affected places that are in the first 10 results (recall@10, over all places). Target, set before measuring: 0.80.
**Method:** `clues-v1` and `search-v1` on snapshots of `repository-v1`. PostgreSQL text search and fixed rules, no model and no
embeddings.

**Read this first.** The four projects are small and synthetic. The AI agent that wrote the search also wrote and labeled them, before the
search existed, and no person has reviewed the labels. The results are **not** evidence of quality on real repositories.

## How it is measured

Each project has 23 to 39 files and a list of changes. Each change names the exact lines that it makes wrong. Finding something in so
few files is easy, so each project is stored together with the source code of six installed libraries: about 10,600 pieces, none of which any
case is about. A place counts as found if one of the results has its line.

Compared with two simpler methods: counting the words that a piece shares with the requirement, and PostgreSQL's own ranking of a plain
text search.

## Result on unseen projects

`heldout`: 2 projects, 32 changes, 69 affected places. 7 of the changes affect nothing.

| Method | In the first 10 | Changes that affect nothing, but got suggestions |
|---|---|---|
| Counting shared words | 43 of 69 (62.3%) | 7 of 7 |
| PostgreSQL text search | 34 of 69 (49.3%) | 7 of 7 |
| **SpecDiff** | **64 of 69 (92.8%)** | **7 of 7** |

SpecDiff also has 63 of 69 in the first 5, MRR 1.0 and MAP 0.894. Without the libraries (`--alone`) it finds the same 64.

**The weakness:** SpecDiff does not know when nothing is affected. Each of the 7 changes without effect got suggestions, 88 in all. Without
the libraries none did, so a large repository always has something that shares a few words. Ordinary changes also get more results than
affected places. A person must check each one, and the screen says so.

**What was missed:** two places that name the thing in other words ("slot" in a script and a staff guide), two keys in a
`.properties` file, and one test. Text search cannot find other words for the same thing. Embeddings may, and this set can measure it.

## Was the held-out set really unseen?

The method was fixed before the first run on `heldout`, and no change was made because of it. Later, small corrections were made for
other reasons: "one hour" for 60 minutes (a unit test), and three found on screen: forms of one word count as one clue, very common words are
not clues, and the title of the document is not one. The result was measured again and was the same: 64 of 69. The misses have now been read, so
**do not use `heldout` as unseen evidence for a next version**. Write new cases first.

## Development set

`dev`: 2 projects, 30 changes, 58 places, used to find causes of misses.

| Method | In the first 10 | Changes that affect nothing, but got suggestions |
|---|---|---|
| Counting shared words | 43 of 58 | not compared |
| PostgreSQL text search | 37 of 58 | not compared |
| **SpecDiff** | 52 of 58 (89.7%), MAP 0.862 | 5 of 7, 37 results |

Weights for paths, kinds of clue and rarity were tried and removed, because they hardly changed the result.

## Speed

A search among 10,600 pieces took about 50 ms on one laptop.

## Repeat it

PostgreSQL must be running. The library versions are fixed in `backend/uv.lock`; an update can change the numbers a little.

```powershell
python -m uv run --project backend python evals/run_retrieval.py dev --details
python -m uv run --project backend python evals/run_retrieval.py heldout
```

**Later:** on two newer projects the result was 54 of 74 (73%): [report](2026-12-24-new-projects.md).
