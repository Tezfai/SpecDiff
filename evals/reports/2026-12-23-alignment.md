# Matching requirements across versions, 2026-12-23

**Question:** does scored matching (`alignment-v1`) find the same requirement across versions better than equal text and
equal labels? **Main metric:** F1 over old-new links. A split or merge counts one link per part, and an `uncertain`
result counts as missed.

**Data:** synthetic. An AI agent, the same one that wrote the matching code, wrote and labeled the documents. No person
has reviewed the labels.

| Split | Documents | Expected links | Splits and merges |
|---|---|---|---|
| dev, used to choose limits | 4, including LedgerLite | 39 | 5 |
| held-out | 3 | 30 | 5 |

## Result

| Split | System | Precision | Recall | F1 | Splits and merges |
|---|---|---|---|---|---|
| dev | same label | 0.538 | 0.359 | 0.431 | 0 of 5 |
| dev | same wording, then label (Phase 1) | 0.600 | 0.385 | 0.469 | 0 of 5 |
| dev | alignment | 0.974 | 0.974 | 0.974 | 5 of 5 |
| held-out | same label | 0.556 | 0.167 | 0.256 | 0 of 5 |
| held-out | same wording, then label (Phase 1) | 0.556 | 0.167 | 0.256 | 0 of 5 |
| held-out | **alignment** | **0.966** | **0.933** | **0.949** | **4 of 5** |

On held-out data that is 28 links right, 1 wrong and 2 missed. The result is encouraging and too small to claim the 0.90
target on real specifications: one link changes recall by 3 points, the documents share one writing style, and most
labels change on purpose, which makes label matching look worse than it would on many real documents.

## Errors

| Case | What happened |
|---|---|
| clinic APT-2, "prevent two patients from booking the same time slot" became "Double bookings must be impossible" | missed: no words in common. An embedding model may help. |
| portal, one answer time split into urgent and other messages | found one part only |
| portal, "delete their own messages" was removed and "see when support has read a message" added | wrongly matched, at a score just above the limit |
| dev TEL-03, oil pressure removed and tire pressure added | wrongly matched: only one word differs |
| dev PAY-5, a paraphrase | missed: the shown candidate is wrong, but marked `uncertain` |

## How it was run

- `python -m uv run --project backend python evals/run_alignment.py dev`, and the same with `heldout`. Raw results are in
  `evals/runs/` on the machine that ran them, with document hashes. The code was not committed yet, on top of `7eff6a6`.
- **Limits** came from a random search of 7,585 settings on dev only. 914 of them were about equally good, so the values
  are not finely tuned. The weights were set before measuring, and words also carry the share that embeddings could have.
- **Held-out use:** the settings were fixed before the first held-out run. It was run again after a speed change and
  after two fixes found by other tests (requirements that differ only in numbers, and time units counted as words). The
  counts were the same every time, and no setting was changed because of it.
- The held-out errors have now been read. Write new held-out documents before judging the next version.
