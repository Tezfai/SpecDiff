"""Search by meaning: prepare a stored repository once, then ask with a changed requirement.

Everything here is optional. If a call fails, text search still answers, and the caller is told.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

import sqlalchemy as sa

from specdiff.ingest.secrets import SECRETS_VERSION, may_hold_secret
from specdiff.models.embedding import Embedder, Numbers, fingerprint
from specdiff.models.provider import ModelError, Reply
from specdiff.storage.embeddings import (
    Coverage,
    Piece,
    list_unprepared,
    measure_coverage,
    save_left_out,
    save_vectors,
    vector_size,
)
from specdiff.storage.model_runs import (
    AlreadyRunningError,
    LimitReachedError,
    Limits,
    Outcome,
    Question,
    finish_run,
    start_run,
)

# Change it when a piece or a question is written in another way. Pieces must be prepared again.
TEXT_VERSION = "text-v1"
MAX_TEXT_BYTES = 8_000  # The models read 8,192 tokens, and a token has at least one byte.
ATTEMPTS = 5
LONGEST_WAIT = 60.0  # Seconds. Nobody waits for it in front of a screen.
_REMEMBERED = 500


class MeaningError(RuntimeError):
    """Search by meaning did not work this time. The message is for people."""


@dataclass(frozen=True, slots=True)
class Plan:
    """What preparing would send, before anything is sent."""

    pieces: int
    left_out: tuple[str, ...]  # Paths of files that may hold a secret.
    bytes: int
    highest_cost: Decimal


@dataclass(frozen=True, slots=True)
class _Text:
    piece_id: UUID
    text: str


@dataclass(frozen=True)
class Meaning:
    embedder: Embedder
    monthly_usd: Decimal | None  # The limit for all models together. None if calls are free.
    _known: OrderedDict[tuple[UUID, str], Numbers] = field(default_factory=OrderedDict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def space(self) -> str:
        """Vectors can be compared only if all of this is equal."""
        parts = (self.embedder.name, self.embedder.model, TEXT_VERSION, SECRETS_VERSION)
        return ":".join(parts)

    def coverage(self, connection: sa.Connection, tenant_id: UUID, snapshot_id: UUID) -> Coverage:
        return measure_coverage(connection, tenant_id, snapshot_id, self.space)

    def plan(self, engine: sa.Engine, tenant_id: UUID, snapshot_id: UUID) -> Plan:
        """Count what preparing would send. Sends and stores nothing."""
        send, left_out = self._sort(engine, tenant_id, snapshot_id)
        texts = [item.text for item in send]
        size = sum(len(text.encode()) for text in texts)
        paths = tuple(dict.fromkeys(path for path, _ in left_out))
        return Plan(len(send), paths, size, self.embedder.highest_cost(texts))

    def prepare(
        self,
        engine: sa.Engine,
        tenant_id: UUID,
        snapshot_id: UUID,
        progress: Callable[[int, int], None] = lambda done, total: None,
    ) -> Coverage:
        """Send every piece that is still missing. Each call is saved, so this can be repeated."""
        send, left_out = self._sort(engine, tenant_id, snapshot_id)
        save_left_out(
            engine, tenant_id, self.space, {piece_id: "secret" for _, piece_id in left_out}
        )
        done = 0
        for batch in _batches(send, self.embedder.most_texts, self.embedder.most_bytes):
            vectors = self._call_patiently(engine, tenant_id, [item.text for item in batch])
            self._check_size(engine, tenant_id, vectors[0])
            saved = {item.piece_id: x for item, x in zip(batch, vectors, strict=True)}
            save_vectors(engine, tenant_id, self.space, saved)
            done += len(batch)
            progress(done, len(send))
        with engine.connect() as connection:
            return self.coverage(connection, tenant_id, snapshot_id)

    def locate(self, engine: sa.Engine, tenant_id: UUID, text: str) -> Numbers:
        """Return where a question lies among the pieces. The same question is asked only once."""
        if may_hold_secret("", text):
            raise MeaningError("This text may hold a password or a key, so no model received it.")
        key = (tenant_id, _cut(text))
        with self._lock:  # Two equal requests at once would otherwise both be paid.
            if key not in self._known:
                vector = self._call(engine, tenant_id, [key[1]])[0]
                self._check_size(engine, tenant_id, vector)
                self._known[key] = vector
                if len(self._known) > _REMEMBERED:
                    self._known.popitem(last=False)
            self._known.move_to_end(key)
            return self._known[key]

    def _sort(
        self, engine: sa.Engine, tenant_id: UUID, snapshot_id: UUID
    ) -> tuple[list[_Text], list[tuple[str, UUID]]]:
        """Divide what is missing into pieces to send, and pieces that may hold a secret, which
        are listed with their paths.
        """
        send: list[_Text] = []
        left_out: list[tuple[str, UUID]] = []
        with engine.connect() as connection:
            self.coverage(connection, tenant_id, snapshot_id)  # Refuses a snapshot of others.
            for file in list_unprepared(connection, tenant_id, snapshot_id, self.space):
                missing: list[Piece] = [piece for piece in file.pieces if piece.is_missing]
                if may_hold_secret(file.path, "".join(piece.text for piece in file.pieces)):
                    left_out += [(file.path, piece.id) for piece in missing]
                else:
                    send += [_Text(x.id, _cut(f"{file.path}\n{x.text}")) for x in missing]
        return send, left_out

    def _check_size(self, engine: sa.Engine, tenant_id: UUID, vector: Numbers) -> None:
        with engine.connect() as connection:
            size = vector_size(connection, tenant_id, self.space)
        if size not in (None, len(vector)):
            raise MeaningError(
                "The model answers in another form than when the repository was prepared. It was "
                "probably replaced under the same name."
            )

    def _call_patiently(
        self, engine: sa.Engine, tenant_id: UUID, texts: Sequence[str]
    ) -> tuple[Numbers, ...]:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return self._call(engine, tenant_id, texts)
            except _TryAgainError as error:
                if attempt == ATTEMPTS or error.wait > LONGEST_WAIT:
                    raise
                time.sleep(max(error.wait, 2.0 ** (attempt - 1)))
        raise AssertionError("unreachable")

    def _call(
        self, engine: sa.Engine, tenant_id: UUID, texts: Sequence[str]
    ) -> tuple[Numbers, ...]:
        """Make one recorded call within the monthly limit."""
        embedder = self.embedder
        question = Question(
            task="embedding",
            provider=embedder.name,
            model=embedder.model,
            settings={},
            prompt_version=TEXT_VERSION,
            schema_version="none",
            input_sha256=fingerprint(embedder, texts),
        )
        try:
            run_id = start_run(
                engine,
                tenant_id,
                None,
                question,
                embedder.highest_cost(texts),
                Limits(0, self.monthly_usd),
            )
        except (AlreadyRunningError, LimitReachedError) as error:
            raise MeaningError(str(error)) from None
        started = time.monotonic()
        outcome: Outcome = "unknown"
        code: str | None = "stopped"
        cost: Decimal | None = None
        reply: Reply | None = None
        try:
            result = embedder.embed(texts)
            outcome, code, cost = "valid", None, embedder.cost(result.input_tokens)
            reply = Reply(
                "answer",
                "",  # The vectors are stored with their pieces.
                reported_model=result.reported_model,
                input_tokens=result.input_tokens,
            )
            return result.vectors
        except ModelError as error:
            code = error.code
            if not error.may_have_cost:
                outcome, cost = "failed", Decimal(0)
            message = f"The model for search by meaning did not answer ({code})."
            if error.retry_after is None:
                raise MeaningError(message) from None
            raise _TryAgainError(message, error.retry_after) from None
        finally:
            finish_run(
                engine,
                tenant_id,
                run_id,
                outcome,
                latency_ms=round((time.monotonic() - started) * 1000),
                cost=cost,
                reply=reply,
                error=code,
            )


class _TryAgainError(MeaningError):
    def __init__(self, message: str, wait: float) -> None:
        super().__init__(message)
        self.wait = wait


def _cut(text: str) -> str:
    """Keep the start of a very long text. The stored piece itself stays whole."""
    return text.encode()[:MAX_TEXT_BYTES].decode(errors="ignore")


def _batches(items: Sequence[_Text], most: int, most_bytes: int) -> Iterator[list[_Text]]:
    batch: list[_Text] = []
    size = 0
    for item in items:
        length = len(item.text.encode())
        if batch and (len(batch) == most or size + length > most_bytes):
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += length
    if batch:
        yield batch
