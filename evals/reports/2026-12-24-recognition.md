# Recognizing which stored document a new file replaces, 2026-12-24

**Question:** can SpecDiff tell which stored document an uploaded file replaces, without suggesting a wrong one?
**Main metric:** wrong suggestions, which means that the wrong document is preselected. A person confirms every suggestion, but a
wrong one that is confirmed by habit puts a file into the history of another document.
**Method:** `recognition-v2`, rules only, no model.

**Read this first.** All documents are short and synthetic. The AI agent that wrote the method also wrote and labeled them, and no
person has reviewed the labels. The sets are small. The results show that the method works on such cases. They are **not** evidence
of quality on real policies or contracts.

## Result on unseen documents

`heldout-2`: 14 files against 8 stored documents. The 8 files that replace something are tried a second time without their old document.
That makes 22 cases: 8 where a document should be suggested and 14 where none should. Written after the last change of the method, which
was not changed again after the result was known. The published number on the metrics screen comes from this set only.

| Method | Right one suggested | **Wrong one suggested** | Missed | Asked, right one first | New files that led to a question |
|---|---|---|---|---|---|
| Same file name | 3 of 8 | 1 of 22 | 5 of 8 | 0 | 0 of 14 |
| Same title | 6 of 8 | 0 of 22 | 2 of 8 | 0 | 0 of 14 |
| **SpecDiff** | 7 of 8 | 0 of 22 | 0 of 8 | 1 | 5 of 14 |

The price for missing none is five needless questions. They are about documents made from the same template, such as two leases,
where only a person knows whether a file is a new version or another document.

## The first version failed

`recognition-v1` was measured on `heldout` and gave **3 wrong suggestions in 24 cases**. It took documents of one template for versions
of each other, such as the lease of apartment 15 for that of apartment 7, because their names shared most words.

`recognition-v2` fixes this: if one name has a word or number that the other has replaced by another one, they are different
documents. `heldout` was read to find this, so its new result is no evidence. That is why `heldout-2` was written.

| Set | Use | Right one suggested | Wrong | Missed | Asked, right one first | Needless questions |
|---|---|---|---|---|---|---|
| `dev` | to choose the limits | 7 of 9 | 0 of 23 | 0 of 9 | 2 | 5 of 14 |
| `heldout` | read after the failure of v1 | 6 of 9 | 0 of 24 | 1 of 9 | 2 | 4 of 15 |

The missed document in `heldout` was rewritten completely and got a new title, so it shares almost no words with the old one.

## Speed

With 300 stored documents of 14 KB, the first recognition after a start took 8.0 s, because every stored file is read. The next one
took 1.4 s. One run on one laptop.

## Repeat it

```powershell
python -m uv run --project backend python evals/run_library.py heldout-2
```

**Next:** real documents with labels from a person. Write new cases before changing the method again.
