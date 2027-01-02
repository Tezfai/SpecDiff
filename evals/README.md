# Evaluations

Measured quality, separate from the pass or fail tests in `backend/tests/`.

```text
alignment/dev/        labeled documents for choosing weights and thresholds
alignment/heldout/    labeled documents used only to report a result; never tune on them
changes/dev/          labeled sentence pairs for improving the change rules
changes/heldout/      labeled sentence pairs used only to report a result; read, so do not use it for a new claim
changes/heldout-2/    new pairs for the model, chosen because rules alone should not decide them. Published
changes/heldout-3/    pairs like those in company documents, written before the rules of 2026-12-30. Published. Do not read its misses
changes/dev-2/        pairs for the rules of 2026-12-31
changes/heldout-4/    written before those rules. Published. Do not read its misses
changes/hostile/      pairs with hidden instructions; the verdict is what the requirement itself says
changes/hostile-2/    harder ones
company/              synthetic company documents with the effect of every edit; `company_documents.py` explains the format, and `make.ps1` lets
                      Word save them to `examples/company`. Do not read the misses of `heldout` and `heldout-2`. Both are published, so write
                      new documents before judging a next version
company/pdf/          the same documents as PDF in three layouts: `word` saved by Word (`make.ps1` with `-Pdf`), `book` and `columns` printed by
                      Chrome (`company_pages.py`)
library/dev.txt       stored documents and uploads, for choosing the limits of recognition
library/heldout.txt   read after the first version failed on it, so do not use it for a new claim
library/heldout-2.txt written after the last change; the only one that is published
retrieval/dev/        small projects (`.txt`) and what each change affects (`.json`), for improving the search
retrieval/heldout/    its misses have been read, so do not use it for a new claim
retrieval/heldout-2/  the published result, also with search by meaning. Its misses have not been read, and must not be, but it has
                      been used for a decision: write new cases before judging a next version
retrieval/heldout-3/  written for the check of suggested files, with many removed rules. Its answers have not been read, and must not be
                      `ledgerlite` is not a folder here: it uses `examples/ledgerlite` and its answer key
retrieval/short-dev/  short requirements without an earlier version, for improving the search
retrieval/short-heldout/  the same, published. Its misses have not been read, and must not be. Used for one decision, so write new cases next time
model-results.json    recorded results of the real model, for the metrics screen
search-results.json   the same for search by meaning
impact-results.json   the same for the check of suggested files
company-results.json  the same for whole company documents
ebt-results.json      recorded totals on the public dataset EBT
datasets/             texts of public datasets (git-ignored)
run_alignment.py      matching of requirements across versions
run_changes.py        telling real changes from rewording, rules only
run_company.py        comparing whole Word documents, from the file to the rows on the screen. `--model` also asks a real model about
                      the open questions; it costs money and needs the user's permission
run_pdf.py            reading PDF files: every passage must come back exactly, and the comparison must equal that of the Word files.
                      `heldout-2` is published. Both held-out sets were measured, so write new documents next time. Do not read their misses
run_library.py        recognizing which stored document a file replaces
run_retrieval.py      finding the code, tests and documents that a change affects; needs PostgreSQL. `--embedder` adds
                      search by meaning; with `openai` it costs money and needs the user's permission
run_impact.py         telling which suggested files are really affected; needs PostgreSQL. Without `--model` it measures two simpler
                      methods and prints the highest cost of asking; with it, it costs money and needs the user's permission
run_ebt.py            the search on EBT, a public dataset with links made by people; needs PostgreSQL. `--download` fetches it. Do not
                      read which links are missed
run_issues.py         whether an approved issue is created exactly once when attempts fail; needs PostgreSQL. GitHub is a stand-in
publish.py            measures again and writes what the metrics screen shows; `--check` only compares
run_model.py          the same as run_changes.py with a real model; costs money and needs the user's permission. `--open` asks only
                      what the rules leave open, as the product does
reports/              summaries of results
runs/                 raw results (git-ignored)
```

```powershell
python -m uv run --project backend python evals/run_alignment.py dev
python -m uv run --project backend python evals/run_changes.py dev
python -m uv run --project backend python evals/run_company.py dev
python -m uv run --project backend python evals/run_pdf.py dev
python -m uv run --project backend python evals/run_library.py dev
python -m uv run --project backend python evals/run_retrieval.py dev
python -m uv run --project backend python evals/run_impact.py dev
python -m uv run --project backend python evals/run_issues.py
python -m uv run --project backend python evals/publish.py
```

Runs of `run_company.py --model` on `heldout` and `heldout-2` go to `publish.py --company-runs`.
After new runs of the real model, give their files to `publish.py --model-runs`. It keeps the worst of several runs of one set.
After a change of only the rules, `run_model.py SPLIT MODEL --saved 1` (and 2) uses the saved answers again, for free.
A run of `run_retrieval.py heldout-2 --embedder openai` goes to `publish.py --search-run`. Its vectors are kept in `runs/vectors.sqlite`,
so the same texts are paid for only once. If a newer run sent nothing, name the run that paid as a second file: its cost and waiting time are shown. Runs of `run_impact.py --model` on `heldout-2` and `heldout-3` go to `publish.py --impact-runs`.

Runs of `run_ebt.py`, one without and one with `--libraries`, go to `publish.py --ebt-runs`.

All documents here and in LedgerLite are synthetic. An AI agent wrote and labeled them, the same agent that wrote the
matching code, and no person has reviewed the labels yet. Results show how the code behaves on these cases. They are
not evidence of quality on real specifications.

In `expected.json`, each entry of `groups` lists the old and new requirements that belong together: one to one is the
same requirement, one to many is a split, many to one is a merge. Anything not listed was removed or added. Names are
labels, or `L<line>` if the document has none.

In `retrieval/`, a `.txt` file holds all files of a project, each under a line `=== path`. The `.json` file lists for each change the exact
lines that it makes wrong. An empty list means that nothing is affected.

In `changes/`, each pair has a `verdict` (`material`, `non_material` or `uncertain`) and the `types` of change in the words of
the table in `run_changes.py`. `alignment/heldout` and `changes/heldout` have been read
by the agent that wrote the code. `heldout-2` and `hostile` were written by it before the model code, and `heldout-3`
before the rules of 2026-12-30, and `heldout-4` before those of 2026-12-31. All have been measured now, so write new pairs before judging the next version.
