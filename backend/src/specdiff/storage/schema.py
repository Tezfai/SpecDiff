"""Database tables. Every change here needs a migration; a test compares the two.

Links between tenant-owned tables include `tenant_id`, so the database itself refuses to connect
rows of different tenants. Version tables also have a trigger, created in the migration, that
rejects updates.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

metadata = sa.MetaData(
    naming_convention={
        "pk": "pk_%(table_name)s",
        "fk": "fk_%(table_name)s_%(referred_table_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
    }
)


class Vector(sa.types.UserDefinedType[Sequence[float]]):
    """A list of numbers, for pgvector. It has no fixed length, because each model has its own."""

    cache_ok = True

    def get_col_spec(self, **_: Any) -> str:
        return "vector"

    def bind_processor(self, dialect: sa.Dialect) -> Any:
        return lambda value: None if value is None else f"[{','.join(map(repr, value))}]"


postgresql.base.ischema_names["vector"] = Vector  # So that the test of the schema knows it.


def _id() -> sa.Column[UUID]:
    return sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.func.gen_random_uuid())


def _created_at() -> sa.Column[datetime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def _trace_id() -> sa.Column[str]:
    """The request that caused this row. See `correlation.py`."""
    return sa.Column("trace_id", sa.Text)


def _trace_check() -> sa.CheckConstraint:
    return sa.CheckConstraint("trace_id ~ '^[0-9a-f]{32}$'", name="trace_id")


def _words(column: str) -> sa.Column[str]:
    """The words of another column, for text search. The function is in migration 0006."""
    return sa.Column(
        "words",
        postgresql.TSVECTOR,
        sa.Computed(f"search_words({column})", persisted=True),
        nullable=False,
    )


def _tenant_id() -> sa.Column[UUID]:
    return sa.Column("tenant_id", sa.Uuid, nullable=False)


tenant = sa.Table(
    "tenant",
    metadata,
    _id(),
    sa.Column("name", sa.Text, nullable=False),
    _created_at(),
)

project = sa.Table(
    "project",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("name", sa.Text, nullable=False),
    _created_at(),
    sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"]),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.UniqueConstraint("tenant_id", "name"),
)

# Someone who signed in with GitHub or was invited. One person can belong to several tenants.
person = sa.Table(
    "person",
    metadata,
    _id(),
    sa.Column("github_id", sa.BigInteger, nullable=False, unique=True),
    sa.Column("name", sa.Text, nullable=False),  # As GitHub said it last.
    _created_at(),
)

membership = sa.Table(
    "membership",
    metadata,
    sa.Column("tenant_id", sa.Uuid, primary_key=True),
    sa.Column("person_id", sa.Uuid, primary_key=True),
    # Never deleted: decisions point here.
    sa.Column("role", sa.Text, nullable=False),
    _created_at(),
    sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"]),
    sa.ForeignKeyConstraint(["person_id"], ["person.id"]),
    sa.CheckConstraint("role IN ('viewer', 'reviewer', 'admin', 'removed')", name="role"),
)

session = sa.Table(
    "session",
    metadata,
    sa.Column("token_sha256", sa.Text, primary_key=True),
    _tenant_id(),
    sa.Column("person_id", sa.Uuid, nullable=False),
    _created_at(),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["tenant_id", "person_id"], ["membership.tenant_id", "membership.person_id"]
    ),
)

source = sa.Table(
    "source",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("project_id", sa.Uuid, nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    _created_at(),
    sa.Column("kind", sa.Text, nullable=False, server_default="document"),
    sa.Column("folder", sa.Text),  # Only for people to find documents. Null without one.
    sa.ForeignKeyConstraint(["tenant_id", "project_id"], ["project.tenant_id", "project.id"]),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.UniqueConstraint("tenant_id", "project_id", "name"),
    sa.CheckConstraint("kind IN ('document', 'repository')", name="kind"),
)

source_version = sa.Table(
    "source_version",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    sa.Column("content_sha256", sa.Text, nullable=False),
    sa.Column("size_bytes", sa.BigInteger, nullable=False),
    sa.Column("source_format", sa.Text, nullable=False),
    sa.Column("parser_version", sa.Text, nullable=False),
    sa.Column("issues", postgresql.JSONB, nullable=False),
    _created_at(),
    sa.Column("filename", sa.Text),  # Shown to people. Not part of the identity.
    sa.ForeignKeyConstraint(["tenant_id", "source_id"], ["source.tenant_id", "source.id"]),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha256"),
    sa.CheckConstraint("size_bytes >= 0", name="size_bytes"),
    sa.CheckConstraint(
        "source_format IN ('markdown', 'text', 'word', 'pdf')", name="source_format"
    ),
    # Finds the versions of a document in their order.
    sa.Index("ix_source_version_source", "tenant_id", "source_id", "created_at"),
)

# That a document was removed, by its old number. Its name is not kept, because it can tell a lot.
removal = sa.Table(
    "removal",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    sa.Column("versions", sa.Integer, nullable=False),  # How many it had.
    sa.Column("person_id", sa.Uuid),  # None if nobody had to sign in.
    _created_at(),
    sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"]),
    sa.ForeignKeyConstraint(
        ["tenant_id", "person_id"], ["membership.tenant_id", "membership.person_id"]
    ),
    sa.UniqueConstraint("tenant_id", "source_id"),
    sa.CheckConstraint("versions >= 0", name="versions"),
)

requirement_version = sa.Table(
    "requirement_version",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("source_version_id", sa.Uuid, nullable=False),
    sa.Column("position", sa.Integer, nullable=False),
    sa.Column("label", sa.Text),
    sa.Column("title", sa.Text),
    sa.Column("heading_path", postgresql.ARRAY(sa.Text), nullable=False),
    sa.Column("source_text", sa.Text, nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("char_start", sa.Integer, nullable=False),
    sa.Column("char_end", sa.Integer, nullable=False),
    sa.Column("line_start", sa.Integer, nullable=False),
    sa.Column("line_end", sa.Integer, nullable=False),
    sa.ForeignKeyConstraint(
        ["tenant_id", "source_version_id"], ["source_version.tenant_id", "source_version.id"]
    ),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.UniqueConstraint("tenant_id", "source_version_id", "position"),
    sa.CheckConstraint("position >= 0", name="position"),
    sa.CheckConstraint("0 <= char_start AND char_start < char_end", name="char_span"),
    sa.CheckConstraint("1 <= line_start AND line_start <= line_end", name="line_span"),
)

repository_snapshot = sa.Table(
    "repository_snapshot",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    sa.Column("commit_sha", sa.Text, nullable=False),
    sa.Column("indexer_version", sa.Text, nullable=False),
    sa.Column("skipped", postgresql.JSONB, nullable=False),
    _created_at(),
    sa.ForeignKeyConstraint(["tenant_id", "source_id"], ["source.tenant_id", "source.id"]),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.UniqueConstraint(
        "tenant_id",
        "source_id",
        "commit_sha",
        "indexer_version",
        name="uq_repository_snapshot_commit",
    ),
    sa.CheckConstraint("commit_sha ~ '^([0-9a-f]{40}|[0-9a-f]{64})$'", name="commit_sha"),
)

# Which snapshot of a repository is the current one, and when that was seen. A branch can go back to
# an earlier commit, so this is not always the snapshot that was stored last.
repository_head = sa.Table(
    "repository_head",
    metadata,
    _tenant_id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    sa.Column("snapshot_id", sa.Uuid, nullable=False),
    sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("tenant_id", "source_id"),
    sa.ForeignKeyConstraint(["tenant_id", "source_id"], ["source.tenant_id", "source.id"]),
    sa.ForeignKeyConstraint(
        ["tenant_id", "snapshot_id"], ["repository_snapshot.tenant_id", "repository_snapshot.id"]
    ),
)

# A repository that is read from GitHub. `github_id` is what it is, `name` only what it is called.
github_repository = sa.Table(
    "github_repository",
    metadata,
    _tenant_id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    sa.Column("github_id", sa.BigInteger, nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    # An admin allowed SpecDiff to read it with the GitHub App.
    sa.Column("is_private", sa.Boolean, nullable=False, server_default=sa.false()),
    _created_at(),
    sa.PrimaryKeyConstraint("tenant_id", "source_id"),
    sa.ForeignKeyConstraint(["tenant_id", "source_id"], ["source.tenant_id", "source.id"]),
    sa.UniqueConstraint("tenant_id", "github_id"),
    sa.Index("ix_github_repository_github_id", "github_id"),
)

# What GitHub sent, by the ID that GitHub gave it, so that the same message counts once. It is for
# everyone who follows the repository, so it has no tenant.
webhook_delivery = sa.Table(
    "webhook_delivery",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("event", sa.Text, nullable=False),
    sa.Column("github_id", sa.BigInteger, nullable=False),
    sa.Column("commit_sha", sa.Text, nullable=False),
    sa.Column(
        "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
)

# One path with one content. Snapshots share it while the file does not change, so links to it and
# work done on it stay valid.
artifact_version = sa.Table(
    "artifact_version",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    sa.Column("path", sa.Text, nullable=False),
    sa.Column("blob_sha", sa.Text, nullable=False),
    sa.Column("content_sha256", sa.Text, nullable=False),
    sa.Column("size_bytes", sa.BigInteger, nullable=False),
    sa.Column("language", sa.Text),
    sa.Column("indexer_version", sa.Text, nullable=False),
    _created_at(),
    _words("path"),
    sa.ForeignKeyConstraint(["tenant_id", "source_id"], ["source.tenant_id", "source.id"]),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.UniqueConstraint(
        "tenant_id",
        "source_id",
        "path",
        "content_sha256",
        "indexer_version",
        name="uq_artifact_version_content",
    ),
    sa.CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha256"),
    sa.CheckConstraint("size_bytes >= 0", name="size_bytes"),
)

artifact_chunk = sa.Table(
    "artifact_chunk",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("artifact_version_id", sa.Uuid, nullable=False),
    sa.Column("position", sa.Integer, nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("char_start", sa.Integer, nullable=False),
    sa.Column("char_end", sa.Integer, nullable=False),
    sa.Column("line_start", sa.Integer, nullable=False),
    sa.Column("line_end", sa.Integer, nullable=False),
    _words("text"),
    sa.ForeignKeyConstraint(
        ["tenant_id", "artifact_version_id"], ["artifact_version.tenant_id", "artifact_version.id"]
    ),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.UniqueConstraint("tenant_id", "artifact_version_id", "position"),
    sa.Index("ix_artifact_chunk_words", "words", postgresql_using="gin"),
    sa.CheckConstraint("position >= 0", name="position"),
    sa.CheckConstraint("0 <= char_start AND char_start < char_end", name="char_span"),
    sa.CheckConstraint("1 <= line_start AND line_start <= line_end", name="line_span"),
)

snapshot_artifact = sa.Table(
    "snapshot_artifact",
    metadata,
    _tenant_id(),
    sa.Column("snapshot_id", sa.Uuid, nullable=False),
    sa.Column("artifact_version_id", sa.Uuid, nullable=False),
    sa.PrimaryKeyConstraint("tenant_id", "snapshot_id", "artifact_version_id"),
    sa.ForeignKeyConstraint(
        ["tenant_id", "snapshot_id"], ["repository_snapshot.tenant_id", "repository_snapshot.id"]
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "artifact_version_id"], ["artifact_version.tenant_id", "artifact_version.id"]
    ),
)

# What a person decided about one requirement and one file, both at one version. Rows are only
# added: the newest one counts, and the others are the history. No row means that nobody decided.
trace_link = sa.Table(
    "trace_link",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("requirement_version_id", sa.Uuid, nullable=False),
    sa.Column("artifact_version_id", sa.Uuid, nullable=False),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("kind", sa.Text),  # What the file does for the requirement. None if nobody said it.
    sa.Column("position", sa.BigInteger, sa.Identity(always=True), nullable=False),  # Their order.
    sa.Column("person_id", sa.Uuid),  # None if nobody had to sign in.
    _created_at(),
    sa.ForeignKeyConstraint(
        ["tenant_id", "requirement_version_id"],
        ["requirement_version.tenant_id", "requirement_version.id"],
        name="fk_trace_link_requirement_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "artifact_version_id"],
        ["artifact_version.tenant_id", "artifact_version.id"],
        name="fk_trace_link_artifact_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "person_id"], ["membership.tenant_id", "membership.person_id"]
    ),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.Index("ix_trace_link_requirement_version", "tenant_id", "requirement_version_id"),
    sa.CheckConstraint("state IN ('approved', 'rejected', 'withdrawn')", name="state"),
    sa.CheckConstraint(
        "kind IS NULL OR (state = 'approved' "
        "AND kind IN ('implements', 'tests', 'documents', 'configures'))",
        name="kind",
    ),
)

# What a model made of one piece of a file, for search by meaning. `space` names the model: only
# vectors of the same space can be compared.
chunk_embedding = sa.Table(
    "chunk_embedding",
    metadata,
    _tenant_id(),
    sa.Column("space", sa.Text, nullable=False),
    sa.Column("chunk_id", sa.Uuid, nullable=False),
    sa.Column("embedding", Vector),
    sa.Column("left_out", sa.Text),  # Why this piece was never sent to the model.
    sa.PrimaryKeyConstraint("tenant_id", "space", "chunk_id"),
    sa.ForeignKeyConstraint(
        ["tenant_id", "chunk_id"], ["artifact_chunk.tenant_id", "artifact_chunk.id"]
    ),
    sa.CheckConstraint("left_out IN ('secret')", name="left_out"),
    sa.CheckConstraint("num_nonnulls(embedding, left_out) = 1", name="content"),
)

# One row for each call to a model, written before the call. A row that stays `running` after a
# crash therefore still counts its highest possible cost.
model_run = sa.Table(
    "model_run",
    metadata,
    _id(),
    _tenant_id(),
    # What it was about: two passages, found by version and place, or a piece of a file and the two
    # versions whose change made someone look at it. Empty for search by meaning. Rows from before
    # places were stored have positions among the requirements instead.
    sa.Column("old_version_id", sa.Uuid),
    sa.Column("new_version_id", sa.Uuid),
    sa.Column("old_position", sa.Integer),
    sa.Column("new_position", sa.Integer),
    sa.Column("old_place", sa.Integer),
    sa.Column("new_place", sa.Integer),
    sa.Column("chunk_id", sa.Uuid),
    # What was asked. The hash covers the whole request, the model and its settings.
    sa.Column("task", sa.Text, nullable=False),
    sa.Column("provider", sa.Text, nullable=False),
    sa.Column("model", sa.Text, nullable=False),
    sa.Column("settings", postgresql.JSONB, nullable=False),
    sa.Column("prompt_version", sa.Text, nullable=False),
    sa.Column("schema_version", sa.Text, nullable=False),
    sa.Column("input_sha256", sa.Text, nullable=False),
    # What came back.
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("error", sa.Text),
    sa.Column("output", sa.Text),
    sa.Column("reported_model", sa.Text),
    sa.Column("input_tokens", sa.Integer),
    sa.Column("cached_tokens", sa.Integer),
    sa.Column("output_tokens", sa.Integer),
    sa.Column("latency_ms", sa.Integer),
    # The highest possible cost until the real one is known.
    sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False),
    _trace_id(),
    _created_at(),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.ForeignKeyConstraint(
        ["tenant_id", "old_version_id"],
        ["source_version.tenant_id", "source_version.id"],
        name="fk_model_run_old_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "new_version_id"],
        ["source_version.tenant_id", "source_version.id"],
        name="fk_model_run_new_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "chunk_id"],
        ["artifact_chunk.tenant_id", "artifact_chunk.id"],
        name="fk_model_run_chunk",
    ),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.CheckConstraint(
        "status IN ('running', 'valid', 'invalid', 'refused', 'incomplete', 'failed', 'unknown')",
        name="status",
    ),
    _trace_check(),
    sa.CheckConstraint("(status = 'running') = (finished_at IS NULL)", name="finished_at"),
    sa.CheckConstraint("cost_usd >= 0", name="cost_usd"),
    sa.CheckConstraint(
        "num_nonnulls(old_version_id, new_version_id) IN (0, 2) AND CASE "
        "WHEN old_version_id IS NULL OR chunk_id IS NOT NULL THEN "
        "num_nonnulls(old_position, new_position, old_place, new_place) = 0 "
        "AND (old_version_id IS NOT NULL OR chunk_id IS NULL) "
        "ELSE num_nonnulls(old_position, new_position) IN (0, 2) "
        "AND num_nonnulls(old_position, old_place) = 1 "
        "AND num_nonnulls(new_position, new_place) = 1 END",
        name="subject",
    ),
    sa.CheckConstraint("input_sha256 ~ '^[0-9a-f]{64}$'", name="input_sha256"),
    # The same question cannot be asked twice at the same time.
    sa.Index(
        "uq_model_run_running",
        "tenant_id",
        "input_sha256",
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    ),
    sa.Index("ix_model_run_input", "tenant_id", "input_sha256"),
    sa.Index("ix_model_run_created_at", "tenant_id", "created_at"),
)

# What a person decided about one change and one piece of a file. Rows are only added: the newest
# one counts. The hash covers the words of the change, so equal changes share a decision. The
# versions say where it was made.
review_decision = sa.Table(
    "review_decision",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("old_version_id", sa.Uuid, nullable=False),
    sa.Column("new_version_id", sa.Uuid, nullable=False),
    sa.Column("change_sha256", sa.Text, nullable=False),
    sa.Column("chunk_id", sa.Uuid, nullable=False),
    sa.Column("model_run_id", sa.Uuid),  # The answer that was there. None without one.
    sa.Column("verdict", sa.Text, nullable=False),
    sa.Column("position", sa.BigInteger, sa.Identity(always=True), nullable=False),  # Their order.
    sa.Column("person_id", sa.Uuid),  # None if nobody had to sign in.
    _created_at(),
    sa.ForeignKeyConstraint(
        ["tenant_id", "old_version_id"],
        ["source_version.tenant_id", "source_version.id"],
        name="fk_review_decision_old_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "new_version_id"],
        ["source_version.tenant_id", "source_version.id"],
        name="fk_review_decision_new_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "chunk_id"],
        ["artifact_chunk.tenant_id", "artifact_chunk.id"],
        name="fk_review_decision_chunk",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "model_run_id"],
        ["model_run.tenant_id", "model_run.id"],
        name="fk_review_decision_model_run",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "person_id"], ["membership.tenant_id", "membership.person_id"]
    ),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.Index("ix_review_decision_change", "tenant_id", "change_sha256"),
    sa.CheckConstraint("verdict IN ('needs_work', 'not_affected', 'withdrawn')", name="verdict"),
    sa.CheckConstraint("change_sha256 ~ '^[0-9a-f]{64}$'", name="change_sha256"),
)

# Work that the worker does later. The payload holds IDs, never texts. A finished row is the history
# of its question, and the same question can be asked again as a new row.
# Written by an approval of a person. What happened to it is in `started_at` and `number`.
issue = sa.Table(
    "issue",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("source_id", sa.Uuid, nullable=False),  # The repository.
    sa.Column("old_version_id", sa.Uuid, nullable=False),
    sa.Column("new_version_id", sa.Uuid, nullable=False),
    sa.Column("change_sha256", sa.Text, nullable=False),
    sa.Column("evidence_sha256", sa.Text, nullable=False),  # The places that need work.
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("body", sa.Text, nullable=False),
    sa.Column("person_id", sa.Uuid, nullable=False),  # Who approved exactly this text.
    sa.Column(
        "approved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    # When GitHub was asked to create it. From then on it may exist, also without a number.
    sa.Column("started_at", sa.DateTime(timezone=True)),
    sa.Column("number", sa.BigInteger),  # On GitHub.
    _created_at(),
    sa.ForeignKeyConstraint(
        ["tenant_id", "source_id"], ["github_repository.tenant_id", "github_repository.source_id"]
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "old_version_id"],
        ["source_version.tenant_id", "source_version.id"],
        name="fk_issue_old_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "new_version_id"],
        ["source_version.tenant_id", "source_version.id"],
        name="fk_issue_new_version",
    ),
    sa.ForeignKeyConstraint(
        ["tenant_id", "person_id"], ["membership.tenant_id", "membership.person_id"]
    ),
    # The same decisions about the same change cannot become two issues.
    sa.UniqueConstraint(
        "tenant_id", "source_id", "change_sha256", "evidence_sha256", name="uq_issue_same"
    ),
    sa.UniqueConstraint("tenant_id", "source_id", "number", name="uq_issue_number"),
    sa.CheckConstraint("change_sha256 ~ '^[0-9a-f]{64}$'", name="change_sha256"),
    sa.CheckConstraint("evidence_sha256 ~ '^[0-9a-f]{64}$'", name="evidence_sha256"),
    sa.CheckConstraint("number IS NULL OR (number > 0 AND started_at IS NOT NULL)", name="number"),
)
job = sa.Table(
    "job",
    metadata,
    _id(),
    _tenant_id(),
    sa.Column("type", sa.Text, nullable=False),
    sa.Column("idempotency_key", sa.Text, nullable=False),
    sa.Column("payload", postgresql.JSONB, nullable=False),
    sa.Column("state", sa.Text, nullable=False, server_default="queued"),
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    # Who runs it, by a number that is new for each attempt, and until when that is believed.
    sa.Column("lease_owner", sa.Uuid),
    sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
    sa.Column(
        "run_after", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    sa.Column("last_error", sa.Text),  # Written for people.
    sa.Column("position", sa.BigInteger, sa.Identity(always=True), nullable=False),  # Their order.
    _trace_id(),
    _created_at(),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"]),
    sa.UniqueConstraint("tenant_id", "id"),
    sa.CheckConstraint(
        "state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="state"
    ),
    sa.CheckConstraint("attempts >= 0", name="attempts"),
    _trace_check(),
    sa.CheckConstraint(
        "num_nonnulls(lease_owner, lease_expires_at) = "
        "CASE WHEN state = 'running' THEN 2 ELSE 0 END",
        name="lease",
    ),
    sa.CheckConstraint(
        "(state IN ('queued', 'running')) = (finished_at IS NULL)", name="finished_at"
    ),
    # The same work cannot wait twice.
    sa.Index(
        "uq_job_unfinished",
        "tenant_id",
        "type",
        "idempotency_key",
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running')"),
    ),
    sa.Index(
        "ix_job_due",
        "run_after",
        "position",
        postgresql_where=sa.text("state IN ('queued', 'running')"),
    ),
    sa.Index("ix_job_key", "tenant_id", "type", "idempotency_key", "position"),
)
