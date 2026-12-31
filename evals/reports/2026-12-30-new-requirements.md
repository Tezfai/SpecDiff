# Searching for new, short requirements, 2026-12-30

**Question:** can the search find more for a requirement that has no earlier version and only a few telling words?
**Main metric:** share of the labeled places in the first 10 results, on projects nobody tuned on. Target: 0.80.
**Must not get worse:** ordinary changes. No model was used.

## Why

On the [public dataset EBT](2026-12-30-public-dataset.md) SpecDiff was no better than simple search. EBT was not used to find out why, and nothing was tuned on it. Instead, four small projects were written with 73 short requirements such as "The manager shall see the occupancy of each month."
All of them were written before the first measurement: two for practice (`short-dev`) and two unseen (`short-heldout`).

**The practice projects showed one clear cause.** SpecDiff dropped every piece that shares only one word with the requirement. For a change that is right. But a short, new requirement often has one telling word, and then nothing was left.

## What changed (`search-v3`)

If a requirement is new, pieces with one of its words may fill the list up to 10 results. They come after all others, and only if at most 10 pieces have the word, so that all of them would fit. Of six limits tried on `short-dev`, those from 10 upwards
found about the same. 10 was taken because it has a reason and adds the least. **Ordinary changes are searched as before:** there the same rule found nothing more on `dev` and only suggested more files for changes that affect nothing. With search by meaning it is off too.

## Result on the unseen projects

69 places of 34 requirements, in a school program (Python) and a farm program (C#). 2 more requirements concern nothing, and among library code every method suggested something for both.

| Method | In the first 10 | Hidden among library code | Right among the first 10 listed |
|---|---|---|---|
| Counting shared words | 64 of 69 (93%) | 48 (70%) | 64 of 270 |
| PostgreSQL text search | 62 (90%) | 33 (48%) | 62 of 259 |
| SpecDiff before | 56 (81%) | 51 (74%) | 56 of 97 |
| **SpecDiff now** | **66 (96%)** | **55 (80%)** | 66 of 272 |

- **Better than before:** for 9 requirements more was found and for none less (sign test, p = 0.004). Among library code it is 3 and none (p = 0.25), and 55 of 69 is 79.7%, just below the target.
- **Against counting shared words** the lead is small in a small project (2 better, none worse) and larger among other code (8 better, 2 worse, p = 0.11).
- **The price is a longer list.** In a small project it has 8 results on average instead of 3, so about 1 of 4 is right instead of more than 1 of 2.

## What did not change

- **EBT: still 44 of 51,** and 41 among library code. The rule hardly matters there, and why SpecDiff is behind there is still unknown.
- **Ordinary changes:** exactly as many places found on `dev` (52 of 58), `heldout` (64 of 69) and `heldout-2` (54 of 74).
- **The recorded answers of the real models** still fit. They were read again from the saved answers, and nothing was spent.

## What this does not show

The projects are small and synthetic. The AI agent that wrote the search wrote and labeled them too, right after it had seen the result on EBT, and no person has reviewed the labels. The misses of `short-heldout` were not read.

## How to repeat it

`python evals/run_retrieval.py short-heldout`, and again with `--alone`. "Before" is `search-v2`, run on the same files.
