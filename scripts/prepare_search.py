"""Prepare a stored repository for search by meaning.

A model turns every piece of every file into numbers, once. Files that may hold a password or a key
are left out. If the model is not on this computer, this only says what would be sent and what it
costs at most, until you add --send. It can be stopped and started again: nothing is sent twice.

First set SPECDIFF_EMBEDDER in .env. See .env.example.

Usage: uv run --project backend python scripts/prepare_search.py [NAME] [--send]
"""

import argparse
import os
import sys

import sqlalchemy as sa
from dev import LOCAL_SETTINGS, ROOT

from specdiff.config import Settings
from specdiff.meaning import MeaningError
from specdiff.services import create_meaning
from specdiff.storage.database import for_tenant, open_database
from specdiff.storage.snapshots import list_repositories
from specdiff.storage.sources import local_workspace

ENV_FILE = ROOT / ".env"


def load_settings() -> Settings:
    """The same settings as the API gets from `dev.py`: variables win over .env."""
    prefix = "SPECDIFF_"
    given = {
        name.removeprefix(prefix).lower(): value
        for name, value in LOCAL_SETTINGS.items()
        if name.startswith(prefix) and name not in os.environ
    }
    return Settings(_env_file=ENV_FILE, **given)  # type: ignore[arg-type]


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare a repository for search by meaning.")
    parser.add_argument("name", nargs="?", help="needed if several repositories are stored")
    parser.add_argument("--send", action="store_true", help="send the texts to an outside model")
    options = parser.parse_args()
    settings = load_settings()
    meaning = create_meaning(settings)
    if meaning is None or settings.database_url is None:
        print("Search by meaning is off. Set SPECDIFF_EMBEDDER in .env, see .env.example.")
        return 1
    everything = open_database(settings.database_url.get_secret_value())
    try:
        tenant_id = local_workspace(everything).tenant_id
        engine = for_tenant(everything, tenant_id)
        with engine.connect() as connection:
            stored = list_repositories(connection, tenant_id)
        chosen = [item for item in stored if options.name in (None, item.name)]
        if len(chosen) != 1:
            names = ", ".join(item.name for item in stored) or "none. Use add_repository.py first"
            print(f"Name one repository. Stored: {names}.")
            return 1
        [repository] = chosen
        model = meaning.embedder
        plan = meaning.plan(engine, tenant_id, repository.snapshot_id)
        print(f"{repository.name}, commit {repository.commit_sha[:10]}")
        if plan.left_out:
            print("Left out, because they may hold a password or a key:")
            print("\n".join(f"  {path}" for path in plan.left_out))
        if not plan.pieces:
            print("Nothing else is missing.")
        else:
            print(f"{plan.pieces} pieces ({plan.bytes / 1000:,.0f} KB) for {model.model}.")
        if plan.pieces and not model.is_local:
            print(f"They go to {model.name} and cost at most ${plan.highest_cost:.4f}.")
            if not options.send:
                print("Nothing was sent. Add --send to do it.")
                return 0
        coverage = meaning.prepare(
            engine,
            tenant_id,
            repository.snapshot_id,
            lambda done, total: print(f"  {done} of {total}", flush=True),
        )
        print(f"Prepared: {coverage.prepared} of {coverage.pieces} pieces.")
    except MeaningError as error:
        print(f"Stopped: {error} What was done is kept, so you can start it again.")
        return 1
    except (sa.exc.OperationalError, sa.exc.ProgrammingError):
        print("The database is not ready. Start SpecDiff first: scripts/dev.py", file=sys.stderr)
        return 1
    finally:
        everything.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
