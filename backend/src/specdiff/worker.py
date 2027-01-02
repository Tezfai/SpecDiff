"""The program that does background jobs. Run with: python -m specdiff.worker

It can be stopped or crash at any moment: every job is in the database, and one that was not
finished is done again. So each kind of job must give the same result if it runs twice.
"""

import argparse
import logging
import random
import signal
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import sqlalchemy as sa

from specdiff.check_jobs import CHECK_PIECE, run_check
from specdiff.config import Settings
from specdiff.correlation import configure_logging, describe_error, trace
from specdiff.following import update_repository
from specdiff.github_issues import IssueWriter
from specdiff.issuing import create_issue
from specdiff.job_results import GiveUp, NotYet, TryLater
from specdiff.removing import remove_files
from specdiff.services import Services, create_issue_writer, create_services
from specdiff.storage.database import for_system, for_tenant
from specdiff.storage.issues import CREATE_ISSUE
from specdiff.storage.jobs import (
    MAX_ATTEMPTS,
    Job,
    finish_job,
    renew_leases,
    return_job,
    take_job,
)
from specdiff.storage.removal import REMOVE_FILES
from specdiff.storage.repositories import UPDATE_REPOSITORY

logger = logging.getLogger("specdiff.worker")

Handler = Callable[[Job], None]

THREADS = 4  # Jobs mostly wait for a model, so a few at a time cost little.
LEASE = timedelta(seconds=60)
LONGEST = 600.0  # Seconds. A job that takes longer is not believed to be alive.
IDLE = 1.0  # Seconds between looking for work.
LONGEST_SILENCE = 30.0  # Seconds between two tries to reach a database that does not answer.
FIRST_WAIT, LONGEST_WAIT = 5.0, 300.0  # Seconds before trying again.
UNEXPECTED = "Something went wrong while SpecDiff did this."


class Worker:
    def __init__(
        self, engine: sa.Engine, handlers: Mapping[str, Handler], *, lease: timedelta = LEASE
    ) -> None:
        self._engine = engine
        self._handlers = handlers
        self._lease = lease
        self._held: dict[UUID, float] = {}  # When each lease began, by its number.
        self._is_reachable = True  # The database. All threads share it, so that one line is logged.
        self._reachable = threading.Lock()

    def run(self, stop: threading.Event, threads: int = THREADS) -> None:
        """Work until `stop` is set. Jobs that were started are finished first."""
        renew_every = self._lease.total_seconds() / 3
        renewed = time.monotonic()
        with ThreadPoolExecutor(threads) as pool:
            loops = [pool.submit(self._work, stop) for _ in range(threads)]
            while wait(loops, timeout=0.5).not_done:
                if time.monotonic() - renewed >= renew_every:
                    renewed = time.monotonic()
                    self._renew(renewed)

    def run_one(self) -> bool:
        """Do the next job. False if there is none."""
        job = take_job(self._engine, self._handlers, self._lease)
        if job is None:
            return False
        with trace(job.trace_id):
            self._do_logged(job)
        return True

    def _do_logged(self, job: Job) -> None:
        started = time.monotonic()
        self._held[job.lease] = started
        try:
            outcome = self._do(job)
        finally:
            del self._held[job.lease]
        # Only IDs and sizes: a log is read by more people than the documents are.
        logger.info(
            "job %s (%s) %s after %.1f s, attempt %d",
            job.id,
            job.type,
            outcome,
            time.monotonic() - started,
            job.attempts,
        )

    def _do(self, job: Job) -> str:
        try:
            self._handlers[job.type](job)
        except NotYet as pause:
            wait_for = timedelta(seconds=pause.seconds)
            is_ours = return_job(self._engine, job, wait_for, None, counts=False)
            outcome = "waits"
        except TryLater as problem:
            is_ours, outcome = self._try_again(job, str(problem), problem.seconds)
        except GiveUp as problem:
            is_ours, outcome = finish_job(self._engine, job, str(problem)), "failed"
        except Exception as error:  # A job must never stop the worker.
            logger.error("job %s: %s", job.id, describe_error(error))
            is_ours, outcome = self._try_again(job, UNEXPECTED, 0)
        else:
            is_ours, outcome = finish_job(self._engine, job), "succeeded"
        return outcome if is_ours else "was taken over by another worker"

    def _try_again(self, job: Job, problem: str, at_least: float) -> tuple[bool, str]:
        if job.attempts >= MAX_ATTEMPTS:
            return finish_job(self._engine, job, problem), "failed"
        wait_for = timedelta(seconds=max(at_least, backoff(job.attempts)))
        return return_job(self._engine, job, wait_for, problem), "will be tried again"

    def _work(self, stop: threading.Event) -> None:
        pause = IDLE
        while not stop.is_set():
            try:
                is_busy = self.run_one()
            except sa.exc.SQLAlchemyError as error:
                # What was not saved is done again when its lease ends.
                self._note_database(type(error).__name__)
                stop.wait(pause)
                pause = min(pause * 2, LONGEST_SILENCE)
                continue
            except Exception as error:  # Otherwise this thread would end, and nobody would notice.
                logger.error("looking for work: %s", describe_error(error))
                stop.wait(pause)
                pause = min(pause * 2, LONGEST_SILENCE)
                continue
            self._note_database(None)
            pause = IDLE
            if not is_busy:
                stop.wait(IDLE)

    def _note_database(self, problem: str | None) -> None:
        """Log when the database goes away and when it is back, not every try in between."""
        with self._reachable:
            if self._is_reachable == (problem is None):
                return
            self._is_reachable = problem is None
        if problem is None:
            logger.info("the database answers again")
        else:
            logger.error("the database did not answer: %s. Trying until it does", problem)

    def _renew(self, now: float) -> None:
        alive = [lease for lease, began in list(self._held.items()) if now - began < LONGEST]
        try:
            renew_leases(self._engine, alive, self._lease)
        except sa.exc.SQLAlchemyError as error:
            logger.error("leases were not renewed: %s", type(error).__name__)


def backoff(attempts: int) -> float:
    """Longer after each attempt. Partly random, so that many jobs do not come back together."""
    longest = min(LONGEST_WAIT, FIRST_WAIT * 2 ** (attempts - 1))
    return random.uniform(longest / 2, longest)  # noqa: S311 - not a secret


def create_worker(services: Services, writer: IssueWriter | None = None) -> Worker:
    """It takes jobs of every tenant, but does each one with the rights of its tenant only.

    What asks a model cannot use the GitHub App, and what writes to GitHub gets no documents.
    """
    keyless = replace(services, github=replace(services.github, app=None))

    def run(work: Callable[[Services, Job], None], services: Services) -> Handler:
        return lambda job: work(services.for_tenant(job.tenant_id), job)

    handlers = {
        CHECK_PIECE: run(run_check, keyless),
        UPDATE_REPOSITORY: run(update_repository, services),
        REMOVE_FILES: run(remove_files, keyless),
    }
    if writer is not None:
        engine = services.engine
        handlers[CREATE_ISSUE] = lambda job: create_issue(
            for_tenant(engine, job.tenant_id), writer, job
        )
    return Worker(for_system(services.engine), handlers)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Do SpecDiff's background jobs until stopped.")
    parser.add_argument("--env-file", type=Path, help="read settings from here; variables win")
    options = parser.parse_args(arguments)
    settings = Settings(_env_file=options.env_file)
    configure_logging(settings.log_level)
    services = create_services(settings)
    if services is None:
        print("Set SPECDIFF_DATABASE_URL and SPECDIFF_STORAGE_DIR.")
        return 1
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    logger.info("ready")
    try:
        create_worker(services, create_issue_writer(settings)).run(stop)
    finally:
        services.engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
