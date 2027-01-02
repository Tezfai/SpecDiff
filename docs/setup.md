# Setting up SpecDiff

Start with "Try it" in the [README](../README.md). Everything on this page is optional. Commands are for PowerShell, from the repository root.

- [Repositories](#repositories)
- [Working with results](#working-with-results)
- [Messages from GitHub](#messages-from-github)
- [Search by meaning](#search-by-meaning)
- [Asking a model about changes](#asking-a-model-about-changes)
- [Settings](#settings)
- [Sign in with GitHub](#sign-in-with-github)
- [External services](#external-services)

## Repositories

A public repository on GitHub is added on the page "Repositories" by its name, such as `owner/name`. SpecDiff loads it in the background, without signing in,
and never changes anything in it. "Check now" looks for new commits.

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

## Working with results

Beside each result, two decisions are yours, and both are kept:

- **This change:** "Needs work" or "Not affected". It holds for this change only. "Undo" takes it back.
- **This file:** "Related" or "Not related" to the requirement. SpecDiff asks you to check it again when either changes. For a related file you can
  also say whether it builds, tests or describes the requirement, or sets its values.

**"Write an issue"** appears once you decided that something needs work. SpecDiff writes a text with the earlier and the new requirement and the exact lines, without AI. You can edit
it and copy it to where you plan your work. SpecDiff can also create the issue on GitHub, but only after someone who signed in presses "Approve and create on GitHub". This is off by
default. To turn it on, set up [sign-in](#sign-in-with-github) and the key for private repositories (above), give the GitHub App the permission "Issues: Read and write", install it on the
repository, and put `SPECDIFF_CREATE_ISSUES=true` into `.env`. This was tried once on the real GitHub. Failures were tested with a stand-in.

**"Ask AI" beside a result** asks a model whether that part of the file really needs work, and shows the lines it points to. It is off by
default. Put `SPECDIFF_CHECKER=simulated` in `.env` to try the button with made-up answers. `openai` costs money and sends the change and up to
40 lines of that file to OpenAI. In [a test with made-up projects](../evals/reports/2026-12-26-checking-suggestions.md)
it was right about 88 of the 91 results that it pointed out, and missed none.

**"Ask AI about all" below a list of files** does the same for every result with one press, and shows before what it can cost at most. The questions are asked in the background by a second program,
the worker, so you can leave the page, and they go on after a restart. `scripts/dev.py` starts the worker too. To start it alone, set the same variables as
for the API and run this in the `backend` folder:

```powershell
python -m uv run python -m specdiff.worker
```

## Messages from GitHub

GitHub can tell SpecDiff about new commits if SpecDiff has an address that GitHub can reach. Put at least 20 random characters in
`SPECDIFF_GITHUB_WEBHOOK_SECRET`. In the settings of the repository, add a webhook for push events with the address `/api/github/webhook`, the content type
`application/json` and the same secret. This was tested only with messages made up for the tests.

## Search by meaning

This can also find files that use other words. It is off by default. In [a test with made-up projects](../evals/reports/2026-12-25-search-by-meaning.md)
it raised the share of affected places found from 73% to 91%, but it always suggests something, even if nothing is affected.
Choose a model in `.env` (`SPECDIFF_EMBEDDER`, see [.env.example](../.env.example)), restart SpecDiff, and prepare the repository once, and again after
new commits:

```powershell
python -m uv run --project backend python scripts/prepare_search.py
```

With `openai`, this only says what would be sent and the highest cost. Add `--send` to send it. Files that seem to hold passwords or
keys are left out, but check the list yourself.

## Asking a model about changes

To try the "Ask AI" button without an account or cost, put `SPECDIFF_CLASSIFIER=simulated` in a file called `.env`. The answers
are made up.

`openai` instead of `simulated` uses the real service, which costs money and sends the requirement texts to OpenAI. It also needs
`SPECDIFF_OPENAI_API_KEY` and `SPECDIFF_OPENAI_MONTHLY_LIMIT_USD`. One press of "Ask AI about all" below a list of files
costs at most $1, unless you change `SPECDIFF_RUN_LIMIT_USD`. Above a comparison, "Ask AI about all" asks about the changes that the rules left open. It shows the highest cost
before, and asks at most 20 questions for each comparison, unless you change `SPECDIFF_CLASSIFIER_CALLS_PER_COMPARISON`.

## Settings

If the repository is in a synced folder such as OneDrive, keep packages outside it. Set this in each new terminal, or add it to your user environment
variables:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\specdiff"
```

Settings are environment variables; [.env.example](../.env.example) lists them. `scripts/dev.py` supplies local defaults and gives
`.env` to the API and the worker. Variables set in the terminal win over that file. Started in another way, such as for evaluations, SpecDiff
reads only real environment variables. Without
sign-in, the API runs only in the `local` environment and answers only pages on the same computer.

## Sign in with GitHub

This is optional on your own computer. It lets several people use one SpecDiff and shows who decided what.

1. On GitHub, open Settings, Developer settings, GitHub Apps, and create a new one. Turn "Webhook" off, and choose no permissions. An OAuth App works too. As
   "Homepage URL" enter `http://127.0.0.1:3000`, and as
   "Redirect URI" (or "Callback URL") `http://127.0.0.1:3000/api/sign-in/callback`.
2. Create a client secret there. Put the four settings under "Sign in with GitHub" in [.env.example](../.env.example) into your `.env`. Never
   share or commit that file.
3. Start SpecDiff again, open exactly the address in `SPECDIFF_PUBLIC_URL`, and sign in. The person in `SPECDIFF_FIRST_ADMIN` becomes the first
   admin.
4. Add others on the page "People" by their GitHub names.

| Role | May |
|---|---|
| Viewer | see everything, change nothing, and cause no cost |
| Reviewer | also upload, rename, sort into folders, add repositories, ask AI and decide |
| Admin | also add and remove people, change roles, and remove documents for good |

SpecDiff asks GitHub for no permissions. It learns only the public name and number of whoever signs in, and stores nothing about someone who was not invited. A sign-in lasts 7 days. On a server the address
must begin with `https://`.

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
