"""Ask a model about one uncertain change, within limits, and remember the answer."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import sqlalchemy as sa

from specdiff.asking import ATTEMPTS, Task, ask_model
from specdiff.compare.changes import assess_change
from specdiff.compare.documents import can_ask
from specdiff.compare.judgement import (
    PROMPT_VERSION,
    SCHEMA_VERSION,
    TASK,
    Judgement,
    build_request,
    check_answer,
)
from specdiff.ingest.requirements import Requirement
from specdiff.library import Library
from specdiff.models.provider import InvalidAnswerError, Provider, fingerprint
from specdiff.storage.model_runs import Limits, Pair, find_answers


class NotUncertainError(ValueError):
    """The rules decided about this change already, or it is too long for the model."""


@dataclass(frozen=True, slots=True)
class Judge:
    provider: Provider
    limits: Limits

    def judge(self, library: Library, tenant_id: UUID, pair: Pair) -> Judgement:
        """The library reads the passages, so the texts are exactly those of the comparison."""
        [before], [after] = library.passages(
            tenant_id,
            (pair.old_version_id, pair.new_version_id),
            ((pair.old_place,), (pair.new_place,)),
        )
        old, new = before.item, after.item
        assessment = assess_change(old, new)
        if not can_ask(before, after, assessment):
            raise NotUncertainError("no model is needed for this change")
        with library.engine.connect() as connection:
            [known] = self.recall(connection, tenant_id, [(old, new)])
        if known:
            return known
        return ask_model(
            library.engine,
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

    def highest_cost(self, pairs: Sequence[tuple[Requirement, Requirement]]) -> Decimal:
        """Asking about all of them never costs more, with every repeated call. Usually far less."""
        requests = [build_request(old, new, assess_change(old, new)) for old, new in pairs]
        once = sum((self.provider.highest_cost(x) for x in requests), Decimal(0))
        return once * ATTEMPTS


def _checked(output: str | None, old: Requirement, new: Requirement) -> Judgement | None:
    try:
        return None if output is None else check_answer(output, old, new)
    except InvalidAnswerError:
        return None  # The checks became stricter after this answer was stored.
