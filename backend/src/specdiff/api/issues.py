"""A text for an issue about a change, and the approval that lets SpecDiff create it on GitHub."""

import hashlib
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from specdiff.api.access import App, Tenant, Who, reads_only
from specdiff.api.affected import RowBody, find_row, read_change
from specdiff.compare.issue_text import MAX_BODY, MAX_TITLE, AffectedPlace, Code, write_issue
from specdiff.ingest.secrets import may_hold_secret
from specdiff.storage.issues import Approval, approve_issue, list_issues
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.repositories import Followed, find_followed
from specdiff.storage.reviews import Review, list_reviews
from specdiff.storage.sources import source_name

router = APIRouter()

ON_THIS_COMPUTER = (
    "This repository is not on GitHub for SpecDiff, so copy the text to where you plan your work."
)
TURNED_OFF = (
    "Creating issues on GitHub is not turned on. You can copy the text and create it yourself."
)


class IssueBody(RowBody):
    # What the person saw and agreed to. PostgreSQL cannot store the character with the number 0.
    title: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[^\x00\r\n]+$")] = (
        Field(max_length=MAX_TITLE)
    )
    body: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[^\x00]+$")] = Field(
        max_length=MAX_BODY
    )
    evidence: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class Draft(BaseModel):
    title: str
    body: str
    evidence: str  # Names the decisions that this text is about.
    is_fixed: bool  # GitHub may have it already, so it can only be approved as it is.


class IssueView(BaseModel):
    id: UUID
    evidence: str
    title: str
    approved_by: str
    approved_at: datetime
    state: Literal["waiting", "created", "failed"]
    number: int | None
    address: str | None  # On GitHub, once it exists.
    is_overdue: bool
    problem: str | None


class Issues(BaseModel):
    draft: Draft | None  # None if nobody decided that a place needs work.
    left_out: int  # Places that need work, but whose file changed since the decision.
    can_create: bool  # Whether SpecDiff can create it, after an approval.
    is_public: bool  # Whether everyone could read the issue.
    hint: str | None  # Why SpecDiff cannot create it.
    issues: tuple[IssueView, ...]  # Approved before for this change.


@router.post("/sources/{source_id}/issues/draft")
@reads_only
def post_draft(source_id: UUID, body: RowBody, app: App, tenant_id: Tenant) -> Issues:
    """Write a text from the decisions. This sends nothing and saves nothing."""
    row = find_row(app, tenant_id, source_id, body)
    change = read_change(app, tenant_id, row)
    labels = app.library.labels(tenant_id, row.subject.versions, row.subject.places)
    with app.engine.connect() as connection:
        document = source_name(connection, tenant_id, source_id)
        followed = _find_followed(connection, tenant_id, row.repository.id)
        reviews = list_reviews(connection, tenant_id, row.repository, change.sha256)
        issues = list_issues(connection, tenant_id, row.repository.id, change.sha256)
    places = _need_work(reviews)
    address = app.github.address(followed.name) if followed else None
    draft = None
    if places:
        text = write_issue(
            change,
            labels,
            document,
            [AffectedPlace(x.path, x.line_start, x.line_end) for x in places],
            Code(row.repository.commit_sha, address),
        )
        evidence = _name(places)
        # A text that was approved and could not be sent is not lost.
        kept = next((x for x in issues if x.evidence_sha256 == evidence), None)
        draft = Draft(
            title=kept.title if kept else text.title,
            body=kept.body if kept else text.body,
            evidence=evidence,
            is_fixed=kept is not None and kept.is_fixed,
        )
    return Issues(
        draft=draft,
        left_out=sum(x.verdict == "needs_work" and x.file_changed for x in reviews),
        can_create=followed is not None and app.creates_issues,
        is_public=followed is not None and not followed.is_private,
        hint=None
        if followed and app.creates_issues
        else TURNED_OFF
        if followed
        else ON_THIS_COMPUTER,
        issues=tuple(
            IssueView(
                id=x.id,
                evidence=x.evidence_sha256,
                title=x.title,
                approved_by=x.approved_by,
                approved_at=x.approved_at,
                state=x.state,
                number=x.number,
                address=f"{address}/issues/{x.number}" if x.number else None,
                is_overdue=x.is_overdue,
                problem=x.problem,
            )
            for x in issues
        ),
    )


@router.post("/sources/{source_id}/issues", status_code=202)
def post_issue(source_id: UUID, body: IssueBody, app: App, tenant_id: Tenant, who: Who) -> None:
    """Approve exactly this text. The worker creates the issue afterwards, once."""
    row = find_row(app, tenant_id, source_id, body)
    change = read_change(app, tenant_id, row)
    with app.engine.connect() as connection:
        followed = _find_followed(connection, tenant_id, row.repository.id)
        reviews = list_reviews(connection, tenant_id, row.repository, change.sha256)
    # The settings allow it only together with sign-in, so there always is a person.
    if followed is None or not app.creates_issues or who.person_id is None:
        raise HTTPException(409, TURNED_OFF if followed else ON_THIS_COMPUTER)
    places = _need_work(reviews)
    if not places or _name(places) != body.evidence:
        raise HTTPException(
            409, "The decisions or files changed since this text was written. Write it again."
        )
    if may_hold_secret("issue.md", f"{body.title}\n{body.body}"):
        raise HTTPException(
            422, "This text seems to hold a password or key. Take it out before you approve it."
        )
    approval = Approval(
        repository_id=row.repository.id,
        versions=row.versions,
        change_sha256=change.sha256,
        evidence_sha256=body.evidence,
        title=body.title,
        body=body.body,
        person_id=who.person_id,
    )
    approve_issue(app.engine, tenant_id, approval)


def _find_followed(
    connection: sa.Connection, tenant_id: UUID, repository_id: UUID
) -> Followed | None:
    try:
        return find_followed(connection, tenant_id, repository_id)
    except NotFoundError:
        return None


def _need_work(reviews: tuple[Review, ...]) -> list[Review]:
    return [x for x in reviews if x.verdict == "needs_work" and not x.file_changed]


def _name(places: list[Review]) -> str:
    """The same places always have the same name, in every order."""
    text = "\n".join(sorted(str(x.chunk_id) for x in places))
    return hashlib.sha256(text.encode()).hexdigest()
