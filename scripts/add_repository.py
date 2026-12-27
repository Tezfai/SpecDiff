"""Store one commit of a Git repository on this computer, so that SpecDiff can search it.

Only committed text files are read. Nothing is changed in the repository, and nothing is sent
anywhere. Run it again after new commits: SpecDiff searches the version that was added last.

Usage: uv run --project backend python scripts/add_repository.py FOLDER [--name NAME]
       [--revision main]
"""

import argparse
import os
import sys
from pathlib import Path

import sqlalchemy as sa
from dev import LOCAL_SETTINGS

from specdiff.ingest.repository import RepositoryError
from specdiff.storage.database import for_tenant, open_database
from specdiff.storage.files import FileStore
from specdiff.storage.snapshots import list_repositories, open_repository, store_snapshot
from specdiff.storage.sources import NameTakenError, local_workspace


def main() -> int:
    parser = argparse.ArgumentParser(description="Add a Git repository for SpecDiff to search.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--name", help="shown in SpecDiff; the folder's name if left out")
    parser.add_argument("--revision", default="HEAD", help="branch, tag or commit")
    options = parser.parse_args()
    folder = options.folder.resolve()
    settings = LOCAL_SETTINGS | dict(os.environ)
    everything = open_database(settings["SPECDIFF_DATABASE_URL"])
    files = FileStore(Path(settings["SPECDIFF_STORAGE_DIR"]))
    try:
        local = local_workspace(everything)
        engine = for_tenant(everything, local.tenant_id)
        name = options.name or folder.name
        source_id = open_repository(engine, local.tenant_id, local.project_id, name)
        stored = store_snapshot(
            engine,
            files,
            tenant_id=local.tenant_id,
            source_id=source_id,
            repository=folder,
            revision=options.revision,
        )
        with engine.connect() as connection:
            found = list_repositories(connection, local.tenant_id)
    except (RepositoryError, NameTakenError) as error:
        print(f"Not added: {error}", file=sys.stderr)
        return 1
    except (sa.exc.OperationalError, sa.exc.ProgrammingError):
        print("The database is not ready. Start SpecDiff first: scripts/dev.py", file=sys.stderr)
        return 1
    finally:
        everything.dispose()
    if not stored.created:
        print(f"{name}: commit {stored.commit_sha[:10]} was stored already.")
        return 0
    mine = next(item for item in found if item.id == source_id)
    print(f"{name}: stored commit {stored.commit_sha[:10]} with {mine.file_count} files.")
    if mine.skipped_count:
        print(f"{mine.skipped_count} files were left out, such as pictures or very large files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
