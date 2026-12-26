# How SpecDiff works

SpecDiff compares two versions of a requirements document or policy, says what changed in meaning, and lists the code, tests and
documents that may still follow the earlier version. It shows the exact text behind everything it says, and a person decides.

This page describes what is built today. For setup see the [README](../README.md), for measurements see [evals](../evals/README.md).

## Overview

```mermaid
flowchart LR
    U[Browser] --> N[Next.js screens]
    N --> A[FastAPI]
    A --> P[(PostgreSQL + pgvector)]
    A --> F[(Original files)]
    A -. off by default .-> M[Language and embedding models]
    G[Local Git repository] -- script, read only --> P
```

It is one application, not a set of services. PostgreSQL holds the versions, links, search index, vectors and the record of every model
call, so one transaction covers what belongs together and there is one system to run.

| Part of `backend/src/specdiff` | What it does | What it may not do |
|---|---|---|
| `ingest/` | reads Word, Markdown, text and Git repositories into exact passages | use the database or the network |
| `compare/` | matches passages, applies the change rules, prepares and checks a model's answer | use the database or the network |
| `storage/` | tables, original files, search | decide what a change means |
| `models/` | calls a model | know what a requirement is |
| `judging.py`, `checking.py`, `meaning.py`, `tracing.py`, `library.py` | combine the parts above | |
| `api/` | HTTP routes, one module for each subject | |

## From two files to a list of changes

1. **Read.** A file becomes requirements and other text. Each passage keeps its exact place in the original, and cutting the original at
   that place gives the same text again. What cannot be read is reported.
2. **Match.** Requirements are paired across versions by their words, amounts, surroundings and label. A number such as `SEC-017` is only
   a hint, because numbers are reused and changed. The best overall pairing is chosen, then splits and merges are looked for.
   Close calls are marked as unsure.
3. **Compare.** Rules look for changed amounts, limits, dates, obligation words, negation, conditions and exceptions. 60 minutes equals
   1 hour. A rule claims a change only if it can prove it. If it cannot account for every difference, the result is "uncertain".
   A line that only gives the document's own version, such as "Version 2", is shown but not judged.
4. **Ask a model, if wanted.** For uncertain pairs, a person can press "Ask AI". The answer has a fixed form, and its only free
   texts are quotes. If a quote is not in the document, the whole answer is discarded. The answer appears beside the rules' result and
   never replaces it.

Every line that was read ends up in the comparison, so nothing disappears without a word.

## From a change to affected files

A repository is stored as a snapshot of one commit. Files are read straight from Git and never checked out or run.

- **Text search** looks for the earlier value in the ways code writes it: 60 minutes is also `3600`, `60m` and `1h`. Names such as
  `idleTimeout` are split into words. Rare words count more.
- **Search by meaning** can be added with an embedding model, from OpenAI or on your own computer. Both lists are combined by
  place (reciprocal rank fusion). If the model fails, text search answers alone and the screen says so.
- **Links** are decisions of a person: related or not related. They belong to one version of the requirement and one version of the
  file. When either changes, SpecDiff asks to check the link again.
- **Reviews** are decisions of a person about one place and one change: needs work or not affected. They belong to the exact words of the
  change and to one version of the file. If the file changes, the decision is shown as made before that. Nothing is overwritten: each new
  decision is a new row, with the model's answer that was there at that moment. The metrics page counts how often both agreed.
- **A model can check one suggestion,** if a person presses "Ask AI" beside it. It gets the change and that one piece of the file, at most
  40 lines, so a file with hidden instructions cannot influence what is said about another file. It chooses from fixed answers and points at
  lines. If the words are not in that line, the whole answer is discarded. An answer never hides, reorders or links a file. This is off by
  default and has its own setting, because it sends parts of files. On synthetic projects, 88 of the 91 results that a model pointed out really
  needed work, and it missed none ([report](../evals/reports/2026-12-26-checking-suggestions.md)).

Results are suggestions, not proof that a file must change.

## Data

- **Versions never change.** The database refuses updates to them. The same file twice in a row is one version. If a document goes back to an
  earlier text, that is a new version, because it is what became valid then.
- **The version of each method is recorded** beside its result, so an old result is never mistaken for a new one.
- **Every row belongs to a tenant.** Links between rows include the tenant, so the database itself refuses a link across tenants.

## Security

- **All documents and code are untrusted.** They are data, never instructions. Word files are read with limits on size and depth, and
  nothing inside them is opened.
- **Models get no tools and no credentials.** They cannot write anywhere, and their answers are checked before they are shown.
- **Models are off by default.** Each call is recorded with its highest possible cost before it is made, and stops at a monthly limit.
- **Files that seem to hold passwords or keys are never sent.** These are simple rules, not a complete scanner.
- **There is no sign-in yet.** The API runs only on your own computer and refuses requests from other websites. Do not put it on a server.

## Quality

The repository check also uses the finished screens in a real browser, from the first upload to a decision about a file. It fails if a step
does not work, if a page is wider than the window, or if an automatic accessibility check finds a problem.

Each method is measured against a simpler one on labeled examples, with separate sets for building it and for reporting it. The
repository check measures the published results again and fails if they no longer match the code. Results of paid models are recorded with
their date instead.

All examples so far are synthetic, and an AI agent wrote and labeled them. They show how the method works. They do not prove
quality on real documents.

## Not built yet

- Checking all suggested files at once. A person asks about one at a time, and the search often suggests something when nothing is affected.
- A record of who decided. Decisions are kept with their time, but without sign-in there is no person to name.
- The kind of a link, such as "implements" or "tests".
- PDF files, sign-in, background jobs, and hosted use.
- Creating GitHub issues. When this comes, nothing will be written without approval.

SpecDiff does not change source code and does not say whether something complies with a rule or law.
