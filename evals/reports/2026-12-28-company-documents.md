# Whole company documents, 2026-12-28

Question: does SpecDiff still help with documents like those that companies keep, from the Word file to the rows on the screen? Earlier tests used single sentences and
short Markdown texts.

**Everything here is synthetic.** An AI agent, the same that wrote the program, wrote six documents of a company that does not exist, in two versions each, with an answer for
every passage. The answers were written before SpecDiff read a document. No person has checked them. The files are in [`examples/company`](../../examples/company), saved
by Word, and the answers in [`company`](../company).

- `dev`: information security policy, supplier agreement. 86 passages, 28 real changes, 11 harmless edits. Used to find and fix mistakes.
- `heldout`: retention standard, travel policy, hosting agreement, incident procedure. 175 passages, 59 real changes, 22 harmless edits. Only the totals were looked at.

A real change alters what someone must do, or is new or gone. This table is without a model. The next day a model was asked about what was left open: see below.

## Result on `heldout`

| | Any difference in the text | SpecDiff, before the fix | SpecDiff |
|---|---|---|---|
| Real changes named as changes | 59 of 59 | 43 | 42 |
| Real changes shown as a question | 0 | 16 | 17 |
| Real changes hidden | 0 | 0 | **0** |
| Harmless edits kept quiet | 0 of 22 | 11 | 11 |
| Harmless edits called changes | 22 | 1 | **0** |
| Unchanged passages raised | 12 of 94 | 9 | **0** |
| Really changed among all that was raised | 59 of 93 (63%) | 59 of 79 (75%) | **59 of 70 (84%)** |

The new file was recognized as the next version of the right document in 4 of 4 cases, and 2 of 2 in `dev`. All passages were read: the script fails if a Word file and its
source differ by one word.

## What the first run found

**Typed clause numbers were read as part of the clause.** After a new section, 3.1 becomes 4.1, and SpecDiff said that the meaning of every clause below had changed. In `dev` this raised 16
of 47 unchanged passages. Now such a number is the name of its clause. A number counts only if it continues the ones before it, so that "3.5 GB shall be free" keeps its amount.
One real change is now a question and not a claim. In `dev` this happened twice: the rules had called them changes only because of the number.

## Asking a model about the open questions, 2026-12-29

Question, set before the run: how many of the 17 real changes does a model name, does it call any of them harmless, and how many of the 11 harmless edits does it recognize?

`gpt-6-luna` with low effort, the prompt that the app uses, on `heldout`, three times. It got only the two texts of each question. 26 of the 28 could be asked. The other two are a clause that
became two, and a pair that SpecDiff was not sure belongs together.

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Real changes named, of 17 (16 asked) | 16 | 15 | 15 |
| Real changes left uncertain | 0 | 0 | 1 |
| **Real changes called harmless** | 0 | **1** | 0 |
| Harmless edits recognized, of 11 (10 asked) | 9 | 9 | 10 |
| Harmless edits called changes | 1 | 0 | 0 |
| Harmless edits left uncertain | 0 | 1 | 0 |

- **With the rules, 57 of 59 real changes are named in the worst run,** against 42 without a model.
- **It is not safe to hide what a model calls harmless.** In one of three runs a real change was called harmless. SpecDiff shows the answer beside the change and never hides the row.
- **The screen offered "Ask AI" for only 8 of the 28** at the time of these runs, only for sentences with a word such as "shall". 18 of the open questions are ordinary sentences and
  rows of tables. The script asked about those too. Because of this result, the screen now offers it for all 26. On the 8, all 5 real changes were named in every run, and 2 or 3 of the 3 harmless edits were recognized.
- 78 calls, no invalid answer, $0.0097 in all, 1.5 to 1.9 seconds for a typical answer. Only totals were read, not which answers were wrong.

These are 26 cases by one author. One different answer moves the result by 4 points.

**Newer rules prove more:** see [2026-12-30](2026-12-30-better-rules.md). This report is about the rules of its day.

## What is still open

- **17 of 59 real changes are questions.** In `dev`, where the cases were read, the rules could not prove changes that are only in words, such as
  "contractors" becoming "contractors and suppliers", or in times of day, such as 15:00 becoming 13:00.
  A model is made for these: see the next part.
- **11 of 22 harmless edits are questions too.** In `dev` these were edits such as "shall be borne by" becoming "shall bear", or one clause that became two.
- The first page raises about two rows for each document, for its new date and its new line in the revision history.
- Six documents by one author say little about real ones. They have no footnotes, tracked changes, long schedules or scanned pages.

Repeat it with `python evals/run_company.py heldout`. The run took less than a second. With `--model gpt-6-luna --max-total-usd LIMIT` it also asks the model, which costs money.
