# Better rules for telling real changes from rewording, 2026-12-30

**Question:** can rules prove more of the real changes in company documents, without one wrong claim?
**Main metric:** real changes proven by rules alone in `company/heldout`. **Must stay at zero:** real changes hidden, and harmless edits called changes.

## What is new in `changes-v2`

Found in the misses of `company/dev`, `changes/dev` and `changes/heldout`, which had been read before:

- **Times of day:** 15:00 to 13:00, and 4 pm is 16:00.
- **How often:** monthly to quarterly, "twice a year" to "4 times a year". Close ones stay a question: "monthly" and "every 30 days".
- **A part of a list, added or removed:** "cards and cash" to "cards, cash and vouchers". Commas and "and" must show that it is a part of its own.
- **"Only with ...", and "without" a permission,** as conditions.
- **The same in the active and passive voice,** if every other word is equal. And an added abbreviation, such as "(CISO)".

## Whole company documents, rules only

| | Real changes proven | Left as a question | **Hidden** | Harmless edits quiet | Harmless edits called changes | Unchanged passages raised |
|---|---|---|---|---|---|---|
| `dev`, before | 22 of 28 | 6 | 0 | 6 of 11 | 0 | 0 of 47 |
| `dev`, now | 27 of 28 | 1 | 0 | 8 of 11 | 0 | 0 of 47 |
| **`heldout`, before** | 42 of 59 | 17 | 0 | 11 of 22 | 0 | 0 of 94 |
| **`heldout`, now** | **48 of 59** | **11** | **0** | 11 of 22 | **0** | 0 of 94 |

The rules were finished before `heldout` was measured, and not changed after. Only its totals were read. The gain there is smaller than on `dev`, and no more harmless edits were recognized.

## Sentence pairs, rules only

| Set | Before | Now | Hidden | False claims |
|---|---|---|---|---|
| `heldout-3`, 35 real changes among 60 pairs, new | 5 | 25 | 0 | 0 of 25 |
| `heldout-2`, 24 among 45, chosen to be hard for rules | 1 | 11 | 0 | 0 of 11 |

**Read `heldout-3` with care.** It was written before the rules, but by the same agent, who already knew which kinds of change they should cover. So it has more of these than chance would give. `company/heldout` is the better evidence, because it was written
before these rules were planned.

## With a real model

`gpt-6-luna`, low effort, two runs on each set of pairs. The worst run counts. The model answers only what the rules leave open.

| | Real changes named | Hidden | False alarms | Rewording recognized |
|---|---|---|---|---|
| `heldout-2` and `heldout-3` together | 59 of 59 | 0 | 5 | 32 of 35 |

- **All 5 false alarms come from the model, 4 of them on `heldout-3`.** Which pairs they are was not read. The rules alone made none.
- **`company/heldout`:** the model named all 10 real changes it was asked about, so 58 of 59 are named together. It called 1 harmless edit a change and recognized 9 of 10. This is no new run: the model gave all 20 answers the day before, and they were used again.
- A third run on `heldout-3` was stopped by the spending limit. Its answers are not counted. All of this cost $0.024.

## What this does not show

- All texts are synthetic, and written and labeled by an AI agent. No person has reviewed the labels.
- No false claim in 84 (48, 25 and 11) does not mean that there are none: the true rate could still be about 4%.
- The published page now shows `heldout-2` and `heldout-3`. It showed `heldout` before, whose misses helped to choose these rules. So its numbers cannot be compared with those from before.

## How to repeat it

`python evals/run_company.py heldout`, `python evals/run_changes.py heldout-3`, and `python evals/run_model.py heldout-3 gpt-6-luna LIMIT`, which costs money. The numbers "before" come from `changes-v1`, run on the same files.
