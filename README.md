# SpecDiff

**Evidence-backed change intelligence for software requirements.**

> Status: early. Store your current requirements and policies. When one changes, upload only the new file: SpecDiff finds the
> document it replaces and shows what changed, even if text was moved or renumbered, with exact source lines. Rules show
> changes such as 60 to 15 minutes or "should" to "shall", and say when they cannot tell. An AI model can be asked about some of
> those; this is off by default. For each change, SpecDiff can also list the code, tests and documents in a Git repository that may still
> follow the earlier version, also in a public repository on GitHub. You mark which files belong to the requirement, and it tells you when either changed since. From your decisions it writes a text for an issue, and creates it on GitHub if you approve. Reads Word (`.docx`), Markdown and plain text; no PDF yet. See [how it works](docs/architecture.md).

## The problem

When a requirement changes from "sessions should expire after 60 minutes" to "sessions shall expire
after 15 minutes", someone must find every constant, test, setting and document that still says 60.
Text diffs show changed words, not changed obligations. Manual trace links go stale, and renumbered
requirements look like deletions.

## The approach

SpecDiff matches requirements across versions and identifies what changed in meaning. It finds
artifacts that may be affected, and shows the exact lines behind each finding. A person reviews every
finding, and nothing is written to GitHub without approval.

- **Code handles what can be computed:** hashes, units, numbers, modality, permissions.
- **Models handle meaning:** paraphrase, scope changes and ambiguous relationships.
- **Trust comes from evidence:** server-checked citations, facts kept apart from inference, and
  abstention when evidence is weak.
- **Quality is measured** against simple baselines, and shown on the Metrics screen of the app.

| Question | Simple method | SpecDiff | Target |
|---|---|---|---|
| Changes of meaning found, of 61 ([report](evals/reports/2026-12-24-model.md)) | 17, comparing numbers | 30 with rules, 61 with rules and AI | 95% |
| Matching renumbered, moved, split or merged requirements, F1 ([report](evals/reports/2026-12-23-alignment.md)) | 0.256, same label | 0.949 | 0.90 |
| Replaced document suggested, of 8 ([report](evals/reports/2026-12-24-recognition.md)) | 6, same title | 7, and 0 wrong in 22 | none set |
| Affected code, tests and documents in the first 10 results, of 74 ([report](evals/reports/2026-12-24-new-projects.md)) | 47, counting shared words | 54 (73%), and 67 (91%) with [search by meaning](evals/reports/2026-12-25-search-by-meaning.md), which is off by default. It often suggests something when nothing is affected | 80% |
| Suggested files pointed out that really need work ([report](evals/reports/2026-12-26-checking-suggestions.md)) | 20%, trusting the whole list | 97% (88 of 91) with AI, off by default; none of 88 missed | 40% |
| Quotes found again at their exact place, of 134 | | 134 | 100% |

These sets are small and synthetic, and an AI agent labeled them. They show how the method works. They are **not** evidence about real
documents.

SpecDiff does not edit code or certify compliance.

## Setup

Requires Python 3.13, Node.js 22.18 or newer, Git, [uv](https://docs.astral.sh/uv/) and Docker (for PostgreSQL). Commands are for
PowerShell, from the repository root.

```powershell
python -m pip install --user uv
```

If the repository is in a synced folder such as OneDrive, keep packages outside it. Set this in each
new terminal, or add it to your user environment variables:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\specdiff"
```

```powershell
python -m uv sync --project backend
```

```powershell
npm ci --prefix frontend
```

Start everything (Docker Desktop if it is closed, database, migrations, API, worker and screens), then open http://127.0.0.1:3000. Ctrl+C
stops all but Docker and the database:

```powershell
python -m uv run --project backend python scripts/dev.py
```

To try it, upload `examples/ledgerlite/specs/security-v1.md`, save it, and then upload `security-v2.md`.
For Word, do the same with `retention-v1.docx` and `retention-v2.docx` in `backend/tests/word`.
To go back to an earlier version, upload that file again.

To find affected code, open "Repositories" and add a public repository on GitHub by its name, such as `owner/name`. SpecDiff loads it in the background,
without signing in, and never changes anything in it. "Check now" looks for new commits. Then press "Find affected code" beside a change.

Private repositories on GitHub need a GitHub App. The one for [signing in](#sign-in-with-github) works too:

1. On the page of the app, under "Permissions & events", give it the repository permission "Contents: Read-only".
2. Under "Install App", install it on your account, and choose only the repositories that SpecDiff may read.
3. Under "Credentials", "Key pairs", create a key. GitHub downloads a file. Move it to a folder outside this project, and put its whole path into `.env` as
   `SPECDIFF_GITHUB_PRIVATE_KEY_PATH`. Without sign-in, `SPECDIFF_GITHUB_APP_ID` is needed too.
4. Start SpecDiff again, and add the repository by its name. With sign-in, only an admin can do this, because everyone who is invited can then see its code.

A Git repository on your computer, also a private one, is added with a command. Run it again after new commits. Only committed text files are read:

```powershell
python -m uv run --project backend python scripts/add_repository.py C:/path/to/repository
```

Beside each result, two decisions are yours, and both are kept:

- **This change:** "Needs work" or "Not affected". It holds for this change only. "Undo" takes it back.
- **This file:** "Related" or "Not related" to the requirement. SpecDiff asks you to check it again when either changes. For a related file you can
  also say whether it builds, tests or describes the requirement, or sets its values.

**"Write an issue"** appears once you decided that something needs work. SpecDiff writes a text with the earlier and the new requirement and the exact lines, without AI. You can edit
it and copy it to where you plan your work. SpecDiff can also create the issue on GitHub, but only after someone who signed in presses "Approve and create on GitHub". This is off by
default. To turn it on, set up [sign-in](#sign-in-with-github) and the key for private repositories (above), give the GitHub App the permission "Issues: Read and write", install it on the
repository, and put `SPECDIFF_CREATE_ISSUES=true` into `.env`. This was tested only with a stand-in for GitHub.

**"Ask AI" beside a result** asks a model whether that part of the file really needs work, and shows the lines it points to. It is off by
default. Put `SPECDIFF_CHECKER=simulated` in `.env` to try the button with made-up answers. `openai` costs money and sends the change and up to
40 lines of that file to OpenAI. In [a test with made-up projects](evals/reports/2026-12-26-checking-suggestions.md)
it was right about 88 of the 91 results that it pointed out, and missed none.

**"Ask AI about all"** does the same for every result with one press, and shows before what it can cost at most. The questions are asked in the background by a second program,
the worker, so you can leave the page, and they go on after a restart. `scripts/dev.py` starts the worker too. To start it alone, set the same variables as
for the API and run this in the `backend` folder:

```powershell
python -m uv run python -m specdiff.worker
```

**GitHub can tell SpecDiff about new commits** if SpecDiff has an address that GitHub can reach. Put at least 20 random characters in
`SPECDIFF_GITHUB_WEBHOOK_SECRET`. In the settings of the repository, add a webhook for push events with the address `/api/github/webhook`, the content type
`application/json` and the same secret. This was tested only with messages made up for the tests.

**Search by meaning** can also find files that use other words. It is off by default. In [a test with made-up projects](evals/reports/2026-12-25-search-by-meaning.md)
it raised the share of affected places found from 73% to 91%, but it always suggests something, even if nothing is affected.
Choose a model in `.env` (`SPECDIFF_EMBEDDER`, see [.env.example](.env.example)), restart SpecDiff, and prepare the repository once, and again after
new commits:

```powershell
python -m uv run --project backend python scripts/prepare_search.py
```

With `openai`, this only says what would be sent and the highest cost. Add `--send` to send it. Files that seem to hold passwords or
keys are left out, but check the list yourself.

API documentation is at http://127.0.0.1:8000/docs. After changing backend code, stop the script and start it again.

Run every check. PostgreSQL must be running, and Chrome or Edge installed to test the screens. The tests create and remove their own
databases:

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

To try the "Ask AI" button without an account or cost, put `SPECDIFF_CLASSIFIER=simulated` in a file called `.env`. The answers
are made up.

`openai` instead of `simulated` uses the real service, which costs money and sends the requirement texts to OpenAI. It also needs
`SPECDIFF_OPENAI_API_KEY` and `SPECDIFF_OPENAI_MONTHLY_LIMIT_USD`. One press of "Ask AI about all" costs at most $1, unless you change
`SPECDIFF_RUN_LIMIT_USD`.

Settings are environment variables; [.env.example](.env.example) lists them. `scripts/dev.py` supplies local defaults and gives
`.env` to the API and the worker. Variables set in the terminal win over that file. Started in another way, such as for evaluations, SpecDiff
reads only real environment variables. Without
sign-in, the API runs only in the `local` environment and answers only pages on the same computer.

## Sign in with GitHub

This is optional on your own computer. It lets several people use one SpecDiff and shows who decided what.

1. On GitHub, open Settings, Developer settings, GitHub Apps, and create a new one. Turn "Webhook" off, and choose no permissions. An OAuth App works too. As
   "Homepage URL" enter `http://127.0.0.1:3000`, and as
   "Redirect URI" (or "Callback URL") `http://127.0.0.1:3000/api/sign-in/callback`.
2. Create a client secret there. Put the four settings under "Sign in with GitHub" in [.env.example](.env.example) into your `.env`. Never
   share or commit that file.
3. Start SpecDiff again, open exactly the address in `SPECDIFF_PUBLIC_URL`, and sign in. The person in `SPECDIFF_FIRST_ADMIN` becomes the first
   admin.
4. Add others on the page "People" by their GitHub names.

| Role | May |
|---|---|
| Viewer | see everything, change nothing, and cause no cost |
| Reviewer | also upload, add repositories, ask AI and decide |
| Admin | also add and remove people, and change roles |

SpecDiff asks GitHub for no permissions. It learns only the public name and number of whoever signs in. A sign-in lasts 7 days. On a server the address
must begin with `https://`.

## Example data

[LedgerLite](examples/ledgerlite/README.md) is a fictional product with two requirement versions, a small
repository that still follows the old one, and a hand-written answer key. Tests keep the key and files in step.

## External services

None are required. PostgreSQL runs locally in Docker; a hosted database is needed only at deployment.

| Service | First needed | Setup |
|---|---|---|
| OpenAI | to use either "Ask AI" button or search by meaning for real | a key, a monthly limit here, and the same limit in the OpenAI dashboard |
| GitHub | to add a public repository by its name | none |
| GitHub | to add a private repository | a GitHub App with a private key, see above |
| GitHub | to create issues | the same app, with the permission for issues, see above |
| GitHub | to sign in | a GitHub App or OAuth App, see above |
| Local embedding model, such as Ollama | instead of OpenAI for search by meaning | install it yourself; nothing leaves the computer |

## Documentation

[How it works](docs/architecture.md) · [Threat model](docs/threat-model.md) · [Measurements](evals/README.md) · [Example data](examples/ledgerlite/README.md)
