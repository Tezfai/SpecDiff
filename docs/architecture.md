# How SpecDiff works

SpecDiff compares two versions of a requirements document or policy, says what changed in meaning, and lists the code, tests and
documents that may still follow the earlier version. It shows the exact text behind everything it says, and a person decides.

This page describes what is built today. To try it, see the [README](../README.md), for all options [setting up](setup.md), for measurements see [evals](../evals/README.md), and for the reasons [design decisions](decisions.md).

## Overview

```mermaid
flowchart LR
    U[Browser] --> N[Next.js screens]
    N --> A[FastAPI]
    A --> P[(PostgreSQL + pgvector)]
    A --> F[(Original files)]
    A -. off by default .-> M[Language and embedding models]
    P -- waiting jobs --> W[Worker]
    W -. off by default .-> M
    G[GitHub repository] -- read only --> W
    G -. signed message after a push .-> A
    L[Local Git repository] -- script, read only --> P
    W -. "approved issue, off by default" .-> I[GitHub issue]
```

It is one application, not a set of services. The API and the worker are two programs made of the same code. PostgreSQL holds the versions, links,
search index, vectors, waiting jobs and the record of every model call, so one transaction covers what belongs together and there is one
system to run.

| Part of `backend/src/specdiff` | What it does | What it may not do |
|---|---|---|
| `ingest/` | reads Word, PDF, Markdown, text and Git repositories into exact passages | use the database or the network |
| `compare/` | matches passages, applies the change rules, prepares and checks a model's answer | use the database or the network |
| `storage/` | tables, original files, search | decide what a change means |
| `models/` | calls a model | know what a requirement is |
| `github.py`, `github_app.py` | read repositories, prove who SpecDiff is, check what GitHub sends | write to GitHub, or know what a requirement is |
| `github_sign_in.py` | asks GitHub who someone is | keep GitHub's token, or decide what someone may do |
| `judging.py`, `checking.py`, `meaning.py`, `tracing.py`, `library.py`, `following.py` | combine the parts above | |
| `api/` | HTTP routes, one module for each subject | |
| `issuing.py`, `github_issues.py` | create an issue that a person approved | read documents, or use a model |
| `worker.py`, `check_jobs.py`, `removing.py` | do background jobs | answer a person directly |

## From two files to a list of changes

1. **Read.** A file becomes requirements and other text. Each passage keeps its exact place in the original, and cutting the original at
   that place gives the same text again. What cannot be read is reported. A PDF only says where each letter stands, so paragraphs, headings and
   tables are worked out from positions and sizes. Its places are pages. A scanned page is reported, not guessed.
2. **Match.** Requirements are paired across versions by their words, amounts, surroundings and label. A number such as `SEC-017` is only
   a hint, because numbers are reused and changed. A number that someone typed before a clause, such as 4.2, is its name too, if it continues the numbers before it. The best overall pairing is chosen, then splits and merges are looked for.
   Close calls are marked as unsure.
3. **Compare.** Rules look for changed amounts, limits, dates, times of day, how often something happens, obligation words, negation, conditions,
   exceptions, parts of a list, who must act, and words that exclude each other, such as "before" and "after". 60 minutes equals 1 hour, "X shall keep Y" equals "Y shall be kept by X", and the order of a simple list does not count. A rule claims a change only if it can prove it. If it cannot account for every difference, the result is "uncertain".
   A line that only gives the document's own version, such as "Version 2", is shown but not judged.
4. **Ask a model, if wanted.** For uncertain pairs of sentences or table rows, a person can press "Ask AI". The answer has a fixed form, and its only free
   texts are quotes. If a quote is not in the document, the whole answer is discarded. The answer appears beside the rules' result and
   never replaces it. One button asks about all uncertain pairs, three at a time, and says before what that can cost at most.

Every line that was read ends up in the comparison, so nothing disappears without a word.

## From a change to affected files

A repository is stored as a snapshot of one commit. Files are read straight from Git and never checked out or run. It comes from a folder on your
computer or from GitHub.

- **Text search** looks for the earlier value in the ways code writes it: 60 minutes is also `3600`, `60m` and `1h`. Names such as
  `idleTimeout` are split into words. Rare words count more. A file must share at least two words or amounts with the requirement. For a new
  requirement, one rare word is enough to fill a short list.
- **Search by meaning** can be added with an embedding model, from OpenAI or on your own computer. Both lists are combined by
  place (reciprocal rank fusion). If the model fails, text search answers alone and the screen says so.
- **Links** are decisions of a person: related or not related. They belong to one version of the requirement and one version of the
  file. When either changes, SpecDiff asks to check the link again. A person can also say what a related file does: build, test or describe the
  requirement, or set its values. The name of the file suggests one, and nothing is stored until a person says it.
- **Reviews** are decisions of a person about one place and one change: needs work or not affected. They belong to the exact words of the
  change and to one version of the file. If the file changes, the decision is shown as made before that. Nothing is overwritten: each new
  decision is a new row, with the model's answer that was there at that moment. The metrics page counts how often both agreed.
- **A model can check one suggestion,** if a person presses "Ask AI" beside it. It gets the change and that one piece of the file, at most
  40 lines, so a file with hidden instructions cannot influence what is said about another file. It chooses from fixed answers and points at
  lines. If the words are not in that line, the whole answer is discarded. An answer never hides, reorders or links a file. This is off by
  default and has its own setting, because it sends parts of files. On synthetic projects, 88 of the 91 results that a model pointed out really
  needed work, and it missed none ([report](../evals/reports/2026-12-26-checking-suggestions.md)).

- **All suggestions can be checked with one button.** The highest possible cost is shown before. Each place is its own background job, so the page can be
  closed, and one failure does not touch the others. Every place then shows an answer, that it still waits, or why there is none.

Results are suggestions, not proof that a file must change.

## Background jobs

Work that takes long is a row in a table, and a separate program, the worker, does it. If the worker crashes, nothing is lost:

- **A worker holds a job for one minute** and renews that while it works. If it dies, another worker takes the job. A worker that was only slow
  cannot save anything about a job that it lost.
- **The same work waits only once,** however often the button is pressed, and an answer that is known already is never paid for again.
- **What may work later is tried again,** at most five times and with growing pauses. What cannot work, such as a reached limit, fails at once and says why.
- **A question is only sent to the model that it was asked for.** If the settings changed in between, the job fails instead.
- **Jobs and logs hold no text** from documents or code, only the places where it is stored.

The tests stop a real worker in the middle of a call and let another one finish its job.

## Following a repository on GitHub

A public repository is added by its name. The worker loads the newest commit, without history, and stores it as a snapshot.

- **A message from GitHub only says that something changed.** The worker then asks GitHub which commit is the newest. So a message that is late, repeated, lost
  or in the wrong order cannot store anything wrong. If no message can reach SpecDiff, "Check now" does the same.
- **Messages are checked before they are read.** The signature must fit the exact bytes. The message and its jobs are saved together, and the same message
  twice does nothing.
- **A repository is known by its number on GitHub,** so a new name changes nothing, and another repository with the old name is not mistaken for it.
- **The branch may go back.** The commit that is searched is the newest one on the branch, not the one that was stored last.
- **Private repositories need two yeses.** Their owner installs SpecDiff's GitHub App and chooses them, and an admin of SpecDiff adds them. A public repository that becomes private stays closed
  until an admin adds it again.
- **Each look gets its own token.** It can only read, only this one repository, and for an hour at most. It is not stored. The passwords that Git knows on the same computer are
  shut out.

This was tested against a stand-in for GitHub. Reading public repositories and a private one was also tried with the real GitHub. Receiving messages was not.

## Creating an issue

When a person decided that places need work, SpecDiff can write an issue about the change. This is the only thing that it writes outside of itself, and it is off by default.

- **No model writes the text.** It has the earlier and the new requirement, and links to the lines at the exact commit. Words from documents and names of files stand in code, so that they cannot
  become links, pictures or messages to someone.
- **A person approves the exact text.** They can edit it first and are told who will be able to read it. If the decisions or files changed since the text was written, the approval is refused.
  A text that seems to hold a password or key is refused too.
- **Only one part can write.** It gets the approved text, but no documents and no model. Its token can only work with issues of that one repository. What asks a model has no
  access to the key of the GitHub App.
- **One approval becomes one issue.** Before GitHub is asked, that is saved. If the answer is lost, SpecDiff first looks for the hidden mark that each of its issues has. If it cannot tell, it
  stops and says so.
- **If a repository became public or private since it was added,** nothing is sent until someone adds it again and looks at the text again.

The tests lose GitHub's answer and stop the worker directly after GitHub was asked. These failures were tested against a stand-in. On the real GitHub, one approval created one issue, and SpecDiff found it again by its mark.

## Data

- **Versions never change.** The database refuses updates to them. The same file twice in a row is one version. If a document goes back to an
  earlier text, that is a new version, because it is what became valid then.
- **An admin can remove a document for good,** after typing its name. All versions, decisions, links and AI answers about it go in one transaction. The program itself has no right to delete rows:
  one function of the database does it, only for a whole document of the tenant that asks. What stays is a note of who removed something and when, without its name, and what questions to a model cost, so the
  monthly limit still counts them. Then a job deletes the files, unless another document or repository has the same content. Backups and issues on GitHub are not touched.
- **The version of each method is recorded** beside its result, so an old result is never mistaken for a new one.
- **Every row belongs to a tenant.** Links between rows include the tenant, so the database itself refuses a link across tenants.
- **The database shows each request only the rows of its tenant** (row-level security), even if a query forgets to ask for them. The queue of jobs has a role of its own, which
  sees the jobs of all tenants but no text. A test tries to read, add, change and delete rows of another tenant in every table.
- **One ID connects a request with its jobs and model calls.** It is in the log, in the database and in the answer. An unexpected error shows it as a reference. The log has no words
  from documents or code.

## Security

The [threat model](threat-model.md) lists what could go wrong, what stops it, and the test for each defense. In short:

- **All documents and code are untrusted.** They are data, never instructions. Word files are read with limits on size and depth, and
  nothing inside them is opened. Each PDF is opened by a separate program that gets no settings or keys and has a limit on time and memory.
  Its answer is checked like any other input.
- **Models get no tools and no credentials.** They cannot write anywhere, and their answers are checked before they are shown.
- **Models are off by default.** Each call is recorded with its highest possible cost before it is made, and stops at a monthly limit.
  One press that asks about many places has a limit of its own, which holds for all its jobs together, also when calls are repeated.
- **Files that seem to hold passwords or keys are never sent.** These are simple rules, not a complete scanner.
- **Pages run only their own scripts.** Each page has a new random word on them, and the browser refuses all others. It also refuses to send anything to another website.
- **Without sign-in, SpecDiff answers only your own computer** and refuses requests from other websites.
- **With sign-in, GitHub says who someone is, and an admin decides who gets in.** A person is known by GitHub's number, because a name can later belong to
  someone else. GitHub's token is used for that one question and not kept. The database has only a hash of each session.
- **One place decides about every request.** Viewers may only read. A new route that changes something is closed to them unless it is marked otherwise, and a test fails if a
  route is missing from the list of who may use it. The role is read again each time, so removing someone works at once.
- **Another tenant's things look as if they did not exist.** A test asks every address with the IDs of another tenant.

Sign-in was tested against a stand-in for GitHub, and one person has signed in with the real one. SpecDiff has not run on a server yet.

## Quality

The repository check also uses the finished screens in a real browser, from the first upload to a decision about a file. It fails if a step
does not work, if a page is wider than the window, or if an automatic accessibility check finds a problem.

The page "Metrics" shows how good each method is and what happened in the library: decisions, issues, background jobs, and what the models cost. One of
the tests lets the creation of an issue fail in every order of one or two failures. SpecDiff ended with exactly one issue in all 30 cases.

Each method is measured against a simpler one on labeled examples, with separate sets for building it and for reporting it. The
repository check measures the published results again and fails if they no longer match the code. Results of paid models are recorded with
their date instead.

Almost all examples are synthetic, and an AI agent wrote and labeled them. They show how the method works. They do not prove
quality on real documents. On EBT, a public dataset with links made by people, the search was no better than a simple one.

## Not built yet

- A search that knows when nothing is affected. It often suggests something anyway.
- Reading scanned pages and old Word files (`.doc`), and hosted use.

SpecDiff does not change source code and does not say whether something complies with a rule or law.
