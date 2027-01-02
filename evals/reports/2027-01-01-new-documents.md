# Six new documents, as Word and PDF, with and without AI, 2027-01-01

**Question:** do the earlier results hold on documents that SpecDiff has never seen? Nothing in the product was changed between writing these documents and measuring them.

**All of them are synthetic.** The same AI agent wrote the documents, the labels and SpecDiff. No person has reviewed the labels.

## The documents

`company/heldout-2` has two versions of each: an annual leave policy, a contract for cleaning, requirements for an appointment system, a safety code for laboratories, a guideline for customer data, and a continuity plan of a
bank. Six made-up organizations, 285 passages: 120 real changes, 55 harmless edits and 110 unchanged. Word itself saved them.

## Comparing the Word files

One run each. "Both" adds the four documents of `company/heldout`, which were measured before.

| | New, rules only | New, with AI | Both, rules only | Both, with AI |
|---|---|---|---|---|
| Real changes named | 83 of 120 (69%) | 117 of 120 (98%) | 131 of 179 (73%) | **175 of 179 (98%)** |
| Left as a question | 37 | 2 | 48 | 3 |
| **Real changes called harmless** | **0** | **1** | **0** | **1** |
| Harmless edits recognized | 19 of 55 | 54 of 55 | 30 of 77 | 74 of 77 |
| Harmless edits called a change | 0 | 1 | 0 | 2 |
| Unchanged passages raised | 0 of 110 | 0 | 0 | 0 |

- **The rules are weaker here than on the older documents,** where they named 48 of 59 (81%). They still made no wrong claim: what they cannot prove became a question.
- **The AI answers nearly everything that the rules leave open, but it is not perfect.** It called one real change harmless. So the screen shows its answer beside the changed words and never hides a row because of it.
- All passages were matched correctly, and each of the 6 new files was recognized as the next version of the right document.
- With 179 changes, the true share with AI on documents like these is between 94% and 99% (95% Wilson interval). That says nothing about other kinds of documents.

The model was `gpt-6-luna`. 71 questions cost $0.0078 together, and half of the answers took less than 1.4 seconds.

## The same documents as PDF

36 files: saved by Word, printed by a browser with justified text, and printed with two columns.

| | Passages read with exactly their words | Fragments too many |
|---|---|---|
| Line by line | 1,195 of 1,662 (72%) | |
| **SpecDiff, first try** | **1,662 of 1,662** | **0** |

Comparing the PDF files gives the same result as comparing the Word files, in each layout. A file took 0.9 to 1.7 seconds. The older documents had given 1,009 of 1,011 on the first try, and the reader was improved after that.

## Single sentences with AI

`changes/heldout-4` had been measured with rules only. Two runs with the model gave the same totals: 41 of 41 real changes, none hidden, 21 of 23 rewordings recognized, and 4 false alarms. With `heldout-2` and `heldout-3`:

| 177 sentence pairs | Real changes found | Called harmless | False alarms |
|---|---|---|---|
| Comparing numbers | 17 of 100 | 83 | 4 |
| SpecDiff, rules only | 61 of 100 | 0 | 0 |
| SpecDiff, rules and AI (worst run of each set) | 100 of 100 | 0 | 9 |

## What this does not show

- **How well it works on real documents.** Whoever writes both the edits and the program knows what edits look like to it.
- How much the answers about whole documents vary. They come from one run.
- PDF files from programs other than Word and a browser.

Repeat it with `evals/run_company.py heldout-2` and `evals/run_pdf.py heldout-2`, which are free. With `--model`, the first costs money. Do not read what it misses, or the documents cannot be used again.
