"""Ask a model about one uncertain change, within limits, and remember the answer."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa

from specdiff.asking import Task, ask_model
from specdiff.compare.changes import assess_change
from specdiff.compare.judgement import (
    PROMPT_VERSION,
    SCHEMA_VERSION,
    TASK,
    Judgement,
    build_request,
    can_judge,
    check_answer,
)
from specdiff.ingest.requirements import Requirement
from specdiff.models.provider import InvalidAnswerError, Provider, fingerprint
from specdiff.storage.documents import load_document
from specdiff.storage.model_runs import Limits, Pair, find_answers
from specdiff.storage.ownership import NotFoundError


class NotUncertainError(ValueError):
    """The rules decided about this change already, or it is too long for the model."""


@dataclass(frozen=True, slots=True)
class Judge:
    provider: Provider
    limits: Limits

    def judge(self, engine: sa.Engine, tenant_id: UUID, pair: Pair) -> Judgement:
        with engine.connect() as connection:
            old = _requirement(connection, tenant_id, pair.old_version_id, pair.old_position)
            new = _requirement(connection, tenant_id, pair.new_version_id, pair.new_position)
            assessment = assess_change(old, new)
            if not can_judge(old, new, assessment):
                raise NotUncertainError("no model is needed for this change")
            [known] = self.recall(connection, tenant_id, [(old, new)])
        if known:
            return known
        return ask_model(
            engine,
            tenant_id,
            self.provider,
            self.limits,
            Task(TASK, PROMPT_VERSION, SCHEMA_VERSION),
            pair,
            build_request(old, new, assessment),
            lambda text: check_answer(text, old, new),
        )

    def recall(
        self,
        connection: sa.Connection,
        tenant_id: UUID,
        pairs: Sequence[tuple[Requirement, Requirement]],
    ) -> list[Judgement | None]:
        """Return the stored answers, checked again, for pairs that the rules left uncertain."""
        hashes = [
            fingerprint(self.provider, build_request(old, new, assess_change(old, new)))
            for old, new in pairs
        ]
        answers = find_answers(connection, tenant_id, hashes) if hashes else {}
        return [
            _checked(answers.get(key), old, new)
            for key, (old, new) in zip(hashes, pairs, strict=True)
        ]


def _checked(output: str | None, old: Requirement, new: Requirement) -> Judgement | None:
    try:
        return None if output is None else check_answer(output, old, new)
    except InvalidAnswerError:
        return None  # The checks became stricter after this answer was stored.


def _requirement(
    connection: sa.Connection, tenant_id: UUID, version_id: UUID, position: int
) -> Requirement:
    requirements = load_document(connection, tenant_id, version_id).requirements
    if not 0 <= position < len(requirements):
        raise NotFoundError("requirement not found")
    return requirements[position]
