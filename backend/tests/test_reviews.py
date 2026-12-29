"""What a person decides about single places that a change may affect."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace, make_client
from fastapi.testclient import TestClient
from test_links import CODE, OTHER, SPEC, Desk, desk

from specdiff.compare.impact import Change
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.reviews import add_review
from specdiff.storage.schema import model_run, review_decision

__all__ = ["desk"]  # A fixture.

LIKELY = json.dumps(
    {
        "impact": "likely",
        "reason": "states_earlier_rule",
        "evidence": [{"line": 2, "text": "61"}],
        "confidence": 0.9,
    }
)


def review(desk: Desk, row: dict[str, Any], piece: str, verdict: str) -> Any:
    return desk.client.post(
        f"/api/sources/{desk.source}/reviews", json={**row, "piece": piece, "verdict": verdict}
    )


def pieces(desk: Desk, row: dict[str, Any]) -> dict[str, str]:
    return {item["path"]: item["chunk_id"] for item in desk.search(row)["results"]}


def shown(reviews: Any) -> list[tuple[str, str, bool]]:
    return [(x["path"], x["verdict"], x["file_changed"]) for x in reviews]


def test_a_decision_is_kept_and_can_be_changed_or_taken_back(desk: Desk) -> None:
    row = desk.row()
    assert desk.search(row)["reviews"] == []
    found = pieces(desk, row)

    assert review(desk, row, found["session.py"], "needs_work").status_code == 200
    answer = review(desk, row, found["sessions.md"], "not_affected").json()
    assert shown(answer) == [
        ("session.py", "needs_work", False),
        ("sessions.md", "not_affected", False),
    ]
    again = desk.search(row)
    assert again["reviews"] == answer
    assert len(again["results"]) == 2  # A decision never hides a place.

    review(desk, row, found["session.py"], "not_affected")
    answer = review(desk, row, found["sessions.md"], "withdrawn").json()
    assert shown(answer) == [("session.py", "not_affected", False)]
    with desk.engine.connect() as connection:  # Nothing was overwritten.
        saved = connection.execute(
            sa.select(review_decision.c.verdict, review_decision.c.model_run_id)
            .where(review_decision.c.chunk_id.in_(found.values()))
            .order_by(review_decision.c.position)
        ).all()
    assert saved == [
        ("needs_work", None),
        ("not_affected", None),
        ("not_affected", None),
        ("withdrawn", None),
    ]


def test_the_same_decision_at_the_same_time_is_saved_once(desk: Desk) -> None:
    row = desk.row()
    piece = pieces(desk, row)["session.py"]
    assert review(desk, row, piece, "withdrawn").json() == []  # Nothing to take back.
    with ThreadPoolExecutor(4) as pool:
        for verdict in ("needs_work", "withdrawn"):
            answers = pool.map(lambda _, x=verdict: review(desk, row, piece, x), range(8))
            assert {answer.status_code for answer in answers} == {200}
    with desk.engine.connect() as connection:
        saved = connection.scalars(
            sa.select(review_decision.c.verdict)
            .where(review_decision.c.chunk_id == uuid.UUID(piece))
            .order_by(review_decision.c.position)
        ).all()
    assert saved == ["needs_work", "withdrawn"]


def test_a_decision_holds_for_the_same_words_only(desk: Desk) -> None:
    row = desk.row()
    review(desk, row, pieces(desk, row)["session.py"], "needs_work")
    # The same change between two other versions of the document.
    more = OTHER + "\n\nMore."
    desk.write(SPEC.format(60, more), SPEC.format(15, more), SPEC.format(5, more))
    kept = [("session.py", "needs_work", False)]
    assert shown(desk.search(desk.row(2, 3))["reviews"]) == kept
    assert desk.search(desk.row(3, 4))["reviews"] == []
    assert desk.search(desk.row(3, 2))["reviews"] == []  # Backwards is another change.


def test_a_decision_about_an_older_file_is_marked(desk: Desk) -> None:
    row = desk.row()
    found = pieces(desk, row)
    for piece in found.values():
        review(desk, row, piece, "needs_work")
    fixed = b"# Sessions end after this time.\nSESSION_MINUTES = 15\n"
    desk.commit({**CODE, "session.py": fixed})

    after = desk.search(row)
    assert shown(after["reviews"]) == [
        ("session.py", "needs_work", True),
        ("sessions.md", "needs_work", False),
    ]
    # Nobody can decide about a file that is not there any more, only take a decision back.
    assert review(desk, row, found["session.py"], "not_affected").status_code == 404
    assert len(desk.search(row)["reviews"]) == 2
    answer = review(desk, row, found["session.py"], "withdrawn")
    assert shown(answer.json()) == [("sessions.md", "needs_work", False)]


def test_a_decision_must_be_about_something_that_belongs_together(
    desk: Desk, client: TestClient, database: sa.Engine, tmp_path: Path
) -> None:
    row = desk.row()
    piece = pieces(desk, row)["session.py"]
    other = Desk(client, database, tmp_path)
    other.commit({"else.py": b"SESSION_MINUTES = 60  # Sessions end.\n"})
    for verdict in ("needs_work", "withdrawn"):
        elsewhere = {**row, "repository": other.repository}
        assert review(desk, elsewhere, piece, verdict).status_code == 404
        assert review(desk, row, str(uuid.uuid4()), verdict).status_code == 404
    assert review(desk, {**row, "old_places": [99]}, piece, "needs_work").status_code == 404
    assert review(desk, row, piece, "maybe").status_code == 422
    assert desk.search(row)["reviews"] == []


def test_another_tenant_cannot_decide(desk: Desk, workspace: Workspace) -> None:
    row = desk.row()
    piece = uuid.UUID(pieces(desk, row)["session.py"])
    with pytest.raises(NotFoundError):
        add_review(
            desk.engine,
            workspace.tenant_id,
            repository_id=uuid.UUID(desk.repository),
            versions=(uuid.UUID(row["old"]), uuid.UUID(row["new"])),
            change_sha256=Change(("a",), ("b",), ()).sha256,
            chunk_id=piece,
            model_run_id=None,
            verdict="needs_work",
        )


def test_stored_decisions_cannot_be_changed(desk: Desk) -> None:
    row = desk.row()
    review(desk, row, pieces(desk, row)["session.py"], "needs_work")
    with (
        pytest.raises(sa.exc.DBAPIError, match="cannot be updated"),
        desk.engine.begin() as connection,
    ):
        connection.execute(sa.update(review_decision).values(verdict="not_affected"))


def test_metrics_count_the_newest_decisions(desk: Desk) -> None:
    def activity() -> dict[str, int]:
        counts: dict[str, int] = desk.client.get("/api/metrics").json()["activity"]
        return counts

    start = activity()
    # Other words than in other tests, because this database is shared.
    desk.write(SPEC.format(62, OTHER), SPEC.format(17, OTHER))
    desk.commit({path: text.replace(b"60", b"62") for path, text in CODE.items()})
    row = desk.row()
    found = pieces(desk, row)

    def added() -> tuple[int, int]:
        now = activity()
        return tuple(now[x] - start[x] for x in ("needs_work", "not_affected"))  # type: ignore[return-value]

    for piece in found.values():
        review(desk, row, piece, "needs_work")
    assert added() == (2, 0)
    review(desk, row, found["session.py"], "not_affected")
    assert added() == (1, 1)
    review(desk, row, found["session.py"], "withdrawn")
    assert added() == (1, 0)


def test_agreement_counts_the_newest_decisions_about_answers(
    database: sa.Engine, tmp_path: Path
) -> None:
    url = database.url.render_as_string(hide_password=False)
    with make_client(url, tmp_path, checker="simulated") as client:

        def agreement() -> Any:
            return client.get("/api/metrics").json()["agreement"]

        start = agreement()
        desk = Desk(client, database, tmp_path)
        # Other words than in other tests, so that no earlier answer or decision fits.
        desk.write(SPEC.format(61, OTHER), SPEC.format(16, OTHER))
        desk.commit({path: text.replace(b"60", b"61") for path, text in CODE.items()})
        row = desk.row()
        found = pieces(desk, row)
        # Decided before a model was asked, so there is nothing to agree with.
        review(desk, row, found["sessions.md"], "needs_work")
        client.post(
            f"/api/sources/{desk.source}/findings", json={**row, "piece": found["session.py"]}
        )
        review(desk, row, found["session.py"], "not_affected")
        assert agreement() == start  # The made-up model says that it cannot tell.

        with database.begin() as connection:
            run_id = connection.scalar(
                sa.select(review_decision.c.model_run_id).where(
                    review_decision.c.chunk_id == uuid.UUID(found["session.py"])
                )
            )
            assert run_id is not None
            change_run = sa.update(model_run).where(model_run.c.id == run_id)
            connection.execute(change_run.values(output=LIKELY))
        assert agreement() == start  # An answer of the made-up model never counts.
        with database.begin() as connection:
            connection.execute(change_run.values(provider="openai"))
        assert agreement() == {**start, "decided": start["decided"] + 1}
        review(desk, row, found["session.py"], "needs_work")
        assert agreement() == {"agreed": start["agreed"] + 1, "decided": start["decided"] + 1}
        review(desk, row, found["session.py"], "withdrawn")
        assert agreement() == start
