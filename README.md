# SpecDiff

[![CI](https://github.com/Tezfai/SpecDiff/actions/workflows/ci.yml/badge.svg)](https://github.com/Tezfai/SpecDiff/actions/workflows/ci.yml)

**Evidence-backed change intelligence for policies, contracts and software requirements.** SpecDiff shows what changed in meaning between two versions of a document, and which
code, tests and documents may still follow the old one. Every finding points to exact lines, and a person decides.

![The demo: a requirement changes from 60 to 15 minutes, SpecDiff finds the code, test and document that still say 60, a person decides, and one issue is created.](docs/images/demo.gif)

*The demo with a made-up product. GitHub and the model are simulated in it.*

## The problem

When a requirement changes from "sessions should expire after 60 minutes" to "sessions shall expire after 15 minutes", someone must find every constant, test, setting
and document that still says 60. Text diffs show changed words, not changed obligations. Manual links go stale, and renumbered requirements look like deletions.

## What it does

1. **Upload the new file.** SpecDiff finds the document it replaces. It reads Word (`.docx`), PDF, Markdown and plain text.
2. **See what changed in meaning,** also if text was moved or renumbered. Rules show changes such as 60 to 15 minutes, and say when they cannot tell.
3. **Find what may be affected** in a Git repository, with the lines that still follow the earlier version.
4. **Decide.** Nothing counts as affected until a person says so. SpecDiff asks again when the requirement or the file changes.
5. **Approve an issue.** SpecDiff writes the text from your decisions, and creates it on GitHub only after you approve it, once.

![Two versions of a requirement side by side. SEC-017 became SEC-031: 60 minutes became 15 minutes, "should" became "shall", and a rule was added.](docs/images/change.png)

*The requirement moved, got a new number and changed in three ways. SpecDiff still knows that it is the same one.*

![The places that a change may affect: session.py still sets 3600 seconds, and the documentation still says 60 minutes.](docs/images/places.png)

![One issue was created after Ada approved its text.](docs/images/issue.png)

## Measured results

| Question | Simple method | SpecDiff |
|---|---|---|
| Real changes named in 10 Word documents, of 179 | | 73% with rules, 98% with rules and AI |
| Renumbered, moved, split or merged requirements matched, F1 | 0.256 | 0.949 |
| Affected code, tests and documents in the first 10 results, of 74 | 64% | 73%, and 91% with search by meaning |
| Suggested files pointed out that really need work | 20% | 97% with AI (88 of 91) |
| Approved issues created exactly once, of 30 cases with failures | 12 | 30, with a stand-in for GitHub |
| Tests that belong to a requirement in the first 10 files, on the public dataset EBT, of 51 | 92% | 86%, so **no better than simple search here** |

**Except for EBT, these sets are synthetic, and an AI agent labeled them. All are small.** They show how the method works. They are not evidence about real documents.

<details>
<summary><b>All results, with targets and reports</b></summary>

| Question | Simple method | SpecDiff | Target |
|---|---|---|---|
| Changes of meaning found, of 100 among 177 sentence pairs ([report](evals/reports/2027-01-01-new-documents.md)) | 17, comparing numbers | 61 with rules, 100 with rules and AI, which also gave 9 false alarms | 95% |
| Real changes named in 10 Word documents, of 179 ([report](evals/reports/2027-01-01-new-documents.md)) | | 131 (73%) with rules, and the rest became questions. 175 (98%) with rules and AI, which called 1 harmless | none set |
| Matching renumbered, moved, split or merged requirements, F1 ([report](evals/reports/2026-12-23-alignment.md)) | 0.256, same label | 0.949 | 0.90 |
| Replaced document suggested, of 8 ([report](evals/reports/2026-12-24-recognition.md)) | 6, same title | 7, and 0 wrong in 22 | none set |
| Affected code, tests and documents in the first 10 results, of 74 ([report](evals/reports/2026-12-24-new-projects.md)) | 47, counting shared words | 54 (73%), and 67 (91%) with [search by meaning](evals/reports/2026-12-25-search-by-meaning.md), which is off by default. It often suggests something when nothing is affected | 80% |
| Places that belong to a new, short requirement in the first 10 results, of 69 ([report](evals/reports/2026-12-30-new-requirements.md)) | 48, counting shared words | 55 (80%) | 80% |
| Tests that belong to a requirement in the first 10 files, of 51 links in the public dataset EBT ([report](evals/reports/2026-12-30-public-dataset.md)) | 47, PostgreSQL text search | 44 (86%), so **no better than simple search here** | 80% |
| Suggested files pointed out that really need work ([report](evals/reports/2026-12-26-checking-suggestions.md)) | 20%, trusting the whole list | 97% (88 of 91) with AI, off by default; none of 88 missed | 40% |
| Approved issues created exactly once, of 30 cases with failures ([report](evals/reports/2026-12-28-search-methods-and-issues.md)) | 12, trying again | 30, with a stand-in for GitHub | 100% |
| Passages raised for a reader that really changed, in the same 10 documents | 67%, any difference | 79% with rules, 98% with rules and AI | none set |
| Clauses, headings and rows read exactly from 36 new PDF files, of 1,662 ([report](evals/reports/2027-01-01-new-documents.md)) | 1,195, line by line | 1,662 on the first try. Earlier files had 1,009 of 1,011 | none set |
| Quotes found again at their exact place, of 171 | | 171 | 100% |

Five ways to search for affected places, on 74 places of 29 changes, hidden among the code of 6 real libraries:

| Method | In the first 5 | In the first 10 | In the first 20 | Time for one change |
|---|---|---|---|---|
| Counting shared words | 53% | 64% | 69% | 0.01 s |
| PostgreSQL text search | 45% | 50% | 62% | 0.03 s |
| SpecDiff, without a model | 70% | 73% | 73% | 0.04 s |
| Search by meaning alone | 85% | 92% | 97% | 0.37 s |
| SpecDiff with search by meaning | 85% | 91% | 96% | 0.37 s |

Search by meaning alone found one place more than both together, which is too little to choose by. SpecDiff combines them, because text search shows the exact words and
works without a model. The page "Metrics" shows all of this in the app, and [evals](evals/README.md) says how to repeat it.

</details>

## How it is built

- **Code handles what can be computed:** hashes, units, numbers, obligations, permissions. **Models handle meaning,** are off by default, and their answers are checked.
- **Trust comes from evidence:** the server checks every quote, and facts stay apart from conclusions. If the evidence is weak, SpecDiff says that it cannot tell.
- **Failures are planned for:** jobs in PostgreSQL with leases and retries, limits for what models may cost, and one ID from a request to its model calls.
- **Tenants are kept apart twice,** by the queries and by PostgreSQL. What reads documents can never write to GitHub.
- **Python and FastAPI, PostgreSQL with pgvector, Next.js.** One application, no other services.

Read [how it works](docs/architecture.md), the [design decisions](docs/decisions.md) with what each one costs, and the [threat model](docs/threat-model.md), which names a test for each defense.

SpecDiff does not edit code or certify compliance.

## Try it

Requires Python 3.13, Node.js 22.18 or newer, Git, [uv](https://docs.astral.sh/uv/) and Docker (for PostgreSQL). Commands are for PowerShell, from the repository root.

```powershell
python -m pip install --user uv
```

```powershell
python -m uv sync --project backend
```

```powershell
npm ci --prefix frontend
```

Start everything (Docker Desktop if it is closed, database, migrations, API, worker and screens), then open http://127.0.0.1:3000. Ctrl+C stops all but Docker and the
database:

```powershell
python -m uv run --project backend python scripts/dev.py
```

Upload `examples/ledgerlite/specs/security-v1.md`, save it, and then upload `security-v2.md`. For Word files that look like those of a
real company, use the [synthetic documents](examples/company/README.md) in `examples/company`. To go back to an earlier version, upload that file again.

To find affected code, open "Repositories", add a public repository on GitHub by its name, and press "Find affected code" beside a change.

No account, key or payment is needed. [Setting up](docs/setup.md) explains private repositories, models, search by meaning, signing in and issues on GitHub. API
documentation is at http://127.0.0.1:8000/docs.

### Watch the demo

This plays the whole story in 17 steps in a window of Chrome or Edge, from two versions of a requirement to one issue. It uses a database of its own and stand-ins for GitHub
and the model, so nothing is sent anywhere. Build the screens first:

```powershell
npm run check --prefix frontend
```

```powershell
python -m uv run --project backend python scripts/check_screens.py --watch
```

`--record demo.mp4` instead of `--watch` saves it as a video. That takes about 3 minutes.

## Run the checks

PostgreSQL must be running, and Chrome or Edge installed. The tests create and remove their own databases. This also runs the demo, and compares the published results with
what the code does now:

```powershell
docker compose up -d --wait
```

```powershell
python -m uv run --project backend python scripts/check.py
```

Measure quality (see [evals](evals/README.md)):

```powershell
python -m uv run --project backend python evals/run_alignment.py dev
python -m uv run --project backend python evals/run_changes.py dev
python -m uv run --project backend python evals/run_library.py dev
python -m uv run --project backend python evals/run_retrieval.py dev
```

## Limits

- Tried only with synthetic documents and small projects.
- PDF files were tried only from Word and Chrome. Scanned pages are pictures, so SpecDiff says that it cannot read them.
- Creating an issue and reading a private repository worked on the real GitHub, tried once each. Failures were tested with a stand-in, and messages from GitHub only with a stand-in.
- About three of four suggested places are not affected, so a person must check them.

## Documentation

[How it works](docs/architecture.md) · [Design decisions](docs/decisions.md) · [Setting up](docs/setup.md) · [Threat model](docs/threat-model.md) · [Measurements](evals/README.md) · [Example data](examples/ledgerlite/README.md)
