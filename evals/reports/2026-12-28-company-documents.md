# Whole company documents, 2026-12-28

Question: does SpecDiff still help with documents like those that companies keep, from the Word file to the rows on the screen? Earlier tests used single sentences and
short Markdown texts.

**Everything here is synthetic.** An AI agent, the same that wrote the program, wrote six documents of a company that does not exist, in two versions each, with an answer for
every passage. The answers were written before SpecDiff read a document. No person has checked them. The files are in [`examples/company`](../../examples/company), saved
by Word, and the answers in [`company`](../company).

- `dev`: information security policy, supplier agreement. 86 passages, 28 real changes, 11 harmless edits. Used to find and fix mistakes.
- `heldout`: retention standard, travel policy, hosting agreement, incident procedure. 175 passages, 59 real changes, 22 harmless edits. Only the totals were looked at.

A real change alters what someone must do, or is new or gone. No model was asked.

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

## What is still open

- **17 of 59 real changes are questions.** In `dev`, where the cases were read, the rules could not prove changes that are only in words, such as
  "contractors" becoming "contractors and suppliers", or in times of day, such as 15:00 becoming 13:00.
  A model is made for these. It was not measured here.
- **11 of 22 harmless edits are questions too.** In `dev` these were edits such as "shall be borne by" becoming "shall bear", or one clause that became two.
- The first page raises about two rows for each document, for its new date and its new line in the revision history.
- Six documents by one author say little about real ones. They have no footnotes, tracked changes, long schedules or scanned pages.

Repeat it with `python evals/run_company.py heldout`. The run took less than a second.
