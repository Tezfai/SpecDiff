"""Ask a model whether one suggested piece of a file needs work, and remember the answer.

It is asked about one piece at a time, so a file with hidden instructions cannot influence what is
said about another one. An answer never removes a suggestion and never links a file: a person does.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa

from specdiff.asking import Task, ask_model
from specdiff.compare.impact import (
    PROMPT_VERSION,
    SCHEMA_VERSION,
    TASK,
    Change,
    Finding,
    Piece,
    build_request,
    can_check,
    check_answer,
)
from specdiff.ingest.secrets import may_hold_secret
from specdiff.models.provider import InvalidAnswerError, Provider, fingerprint
from specdiff.storage.model_runs import CheckedPiece, Limits, find_answered_run, find_answers
from specdiff.storage.snapshots import load_piece

TOO_LONG = "This change is too long for the model. Check it yourself."


class NotCheckableError(ValueError):
    """No model may see this. The message is for people."""


@dataclass(frozen=True, slots=True)
class Checker:
    provider: Provider
    limits: Limits  # For each comparison and month. The month counts every kind of call.

    def check(
        self,
        engine: sa.Engine,
        tenant_id: UUID,
        change: Change,
        versions: tuple[UUID, UUID],
        snapshot_id: UUID,
        piece_id: UUID,
    ) -> Finding:
        """`versions` are those of the document. The piece must be in this snapshot."""
        if not can_check(change):
            raise NotCheckableError(TOO_LONG)
        with engine.connect() as connection:
            stored = load_piece(connection, tenant_id, snapshot_id, piece_id)
            piece = Piece(stored.path, stored.line_start, stored.text)
            known = self.recall(connection, tenant_id, change, {piece_id: piece})
        if known:
            return known[piece_id]
        if may_hold_secret(stored.path, stored.file_text) or may_hold_secret("", change.text):
            raise NotCheckableError(
                "This may hold a password or a key, so no model received it. Check it yourself."
            )
        return ask_model(
            engine,
            tenant_id,
            self.provider,
            self.limits,
            Task(TASK, PROMPT_VERSION, SCHEMA_VERSION),
            CheckedPiece(*versions, piece_id),
            build_request(change, piece),
            lambda text: check_answer(text, piece),
        )

    def find_run(
        self,
        connection: sa.Connection,
        tenant_id: UUID,
        change: Change,
        piece_id: UUID,
        piece: Piece,
    ) -> UUID | None:
        """The call that gave the answer that `recall` returns, if there is one."""
        if not self.recall(connection, tenant_id, change, {piece_id: piece}):
            return None
        return find_answered_run(connection, tenant_id, self.key(change, piece))

    def key(self, change: Change, piece: Piece) -> str:
        """Names one question: its words, the instructions, the model and the model's settings."""
        return fingerprint(self.provider, build_request(change, piece))

    def recall(
        self,
        connection: sa.Connection,
        tenant_id: UUID,
        change: Change,
        pieces: Mapping[UUID, Piece],
    ) -> dict[UUID, Finding]:
        """Return the answers that are stored already, checked again."""
        if not can_check(change) or not pieces:
            return {}
        hashes = {piece_id: self.key(change, piece) for piece_id, piece in pieces.items()}
        answers = find_answers(connection, tenant_id, set(hashes.values()))
        found = {}
        for piece_id, key in hashes.items():
            try:
                if key in answers:
                    found[piece_id] = check_answer(answers[key], pieces[piece_id])
            except InvalidAnswerError:
                continue  # The checks became stricter after this answer was stored.
        return found
