"""Delete the files of a removed document."""

from specdiff.services import Services
from specdiff.storage.jobs import Job
from specdiff.storage.removal import remove_unused_files


def remove_files(services: Services, job: Job) -> None:
    """The work of one job. If a file is in use, the worker tries again later."""
    remove_unused_files(services.engine, services.files, job.tenant_id, job.payload["files"])
