"""Preparing a repository for search by meaning, and the combined search. No model is called."""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa
from conftest import Workspace
from gitrepo import GitRepo
from test_search import CHANGE, repo, store

from specdiff.compare.clues import Clue, find_clues
from specdiff.meaning import ATTEMPTS, MAX_TEXT_BYTES, Meaning, MeaningError
from specdiff.models.embedding import Embedded, Numbers
from specdiff.models.provider import ModelError
from specdiff.storage.embeddings import Coverage
from specdiff.storage.model_runs import spent_this_month
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import chunk_embedding, model_run
from specdiff.storage.search import Found, Near, search_snapshot

__all__ = ["repo"]  # A fixture.

# What the texts are about, in three directions. "patience" shares no word with a session.
# The first word that a text holds decides.
TOPICS = {"bread": (0, 1, 0), "session": (1, 0, 0), "patience": (0.9, 0.1, 0), "x": (0, 0, 1)}


class FakeEmbedder:
    name = "fake"
    is_local = False
    most_bytes = 100_000

    def __init__(self, *errors: ModelError, model: str = "m1", most_texts: int = 100) -> None:
        self.model = model
        self.most_texts = most_texts
        self.errors = list(errors)
        self.calls: list[list[str]] = []
        self.size = 3
        self.on_call: Callable[[], None] = lambda: None

    def highest_cost(self, texts: Sequence[str]) -> Decimal:
        return Decimal("0.10")

    def cost(self, input_tokens: int) -> Decimal:
        return Decimal("0.01")

    def embed(self, texts: Sequence[str]) -> Embedded:
        self.calls.append(list(texts))
        self.on_call()
        if self.errors:
            raise self.errors.pop(0)
        vectors = tuple(_direction(text)[: self.size] for text in texts)
        return Embedded(vectors, "m1-exact", 5)


def _direction(text: str) -> Numbers:
    return next((topic for word, topic in TOPICS.items() if word in text.lower()), (0, 0, 1))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr("specdiff.meaning.time.sleep", waits.append)
    return waits


def prepare(meaning: Meaning, workspace: Workspace, snapshot_id: UUID) -> Coverage:
    return meaning.prepare(workspace.engine, workspace.tenant_id, snapshot_id)


def ask(
    meaning: Meaning,
    workspace: Workspace,
    snapshot_id: UUID,
    text: str = "session",
    clues: Sequence[Clue] = (),
    without: Sequence[UUID] = (),
) -> tuple[Found, ...]:
    vector = meaning.locate(workspace.engine, workspace.tenant_id, text)
    with workspace.engine.connect() as connection:
        return search_snapshot(
            connection,
            workspace.tenant_id,
            snapshot_id,
            clues,
            near=Near(meaning.space, vector),
            without=without,
        )


FILES = {"a.py": "PATIENCE = 60\n", "b.py": "bread = 1\n", "c.py": "x = 1\n"}


def test_a_piece_without_a_shared_word_is_found_by_its_meaning(
    workspace: Workspace, repo: GitRepo
) -> None:
    embedder = FakeEmbedder()
    meaning = Meaning(embedder, None)
    stored = store(workspace, repo, FILES)
    assert prepare(meaning, workspace, stored.id) == Coverage(3, 3, 0)
    assert embedder.calls == [["a.py\nPATIENCE = 60\n", "b.py\nbread = 1\n", "c.py\nx = 1\n"]]

    found = ask(meaning, workspace, stored.id)
    first = found[0]
    assert first.path == "a.py" and {item.path for item in found} == FILES.keys()
    assert (first.text, first.line_start, first.line_end) == ("PATIENCE = 60\n", 1, 1)
    assert first.by_meaning and (first.in_text, first.in_path, first.lines) == ((), (), ())


def test_what_both_searches_find_comes_first(workspace: Workspace, repo: GitRepo) -> None:
    files = {
        "only_text.py": "session = timedelta(minutes=60)  # bread\n",
        "both.py": "session = timedelta(minutes=60)\n",
        "only_meaning.py": "patience\n",
    }
    stored = store(workspace, repo, files)
    meaning = Meaning(FakeEmbedder(), None)
    prepare(meaning, workspace, stored.id)
    clues = find_clues(*CHANGE)
    found = ask(meaning, workspace, stored.id, clues=clues)
    assert found[0].path == "both.py"
    assert {item.path for item in found} == files.keys()
    shown = {item.path: bool(item.lines) for item in found}
    assert shown == {"both.py": True, "only_text.py": True, "only_meaning.py": False}
    scores = [item.score for item in found]
    assert scores == sorted(scores, reverse=True)
    assert len({item.chunk_id for item in found}) == 3

    kept = ask(
        meaning, workspace, stored.id, clues=clues, without=[found[0].file_id, found[1].file_id]
    )
    assert [item.path for item in kept] == [found[2].path]


def test_a_piece_that_only_shares_words_is_kept(workspace: Workspace, repo: GitRepo) -> None:
    files = {f"{number}.txt": "patience\n" for number in range(35)}
    files["far.py"] = "session = timedelta(minutes=60)  # bread\n"
    stored = store(workspace, repo, files)
    meaning = Meaning(FakeEmbedder(), None)
    prepare(meaning, workspace, stored.id)
    found = {x.path: x for x in ask(meaning, workspace, stored.id, clues=find_clues(*CHANGE))}
    assert not found["far.py"].by_meaning and found["far.py"].lines
    assert all(item.by_meaning for path, item in found.items() if path != "far.py")


def test_only_new_pieces_are_sent_again(workspace: Workspace, repo: GitRepo) -> None:
    embedder = FakeEmbedder()
    meaning = Meaning(embedder, None)
    first = store(workspace, repo, FILES)
    plan = meaning.plan(workspace.engine, workspace.tenant_id, first.id)
    assert (plan.pieces, plan.left_out, embedder.calls) == (3, (), [])
    prepare(meaning, workspace, first.id)
    prepare(meaning, workspace, first.id)
    assert len(embedder.calls) == 1

    second = store(workspace, repo, {"b.py": "bread = 2\n"})
    assert prepare(meaning, workspace, second.id) == Coverage(3, 3, 0)
    assert embedder.calls[1:] == [["b.py\nbread = 2\n"]]
    assert {item.text for item in ask(meaning, workspace, second.id)} == {
        "PATIENCE = 60\n",
        "bread = 2\n",
        "x = 1\n",
    }


def test_files_with_secrets_are_never_sent(workspace: Workspace, repo: GitRepo) -> None:
    # The key starts in the first piece, so the second one alone would look harmless.
    key = "-----BEGIN PRIVATE KEY-----\n" + "session\n" * 60
    files = {".env": "SESSION=1\n", "notes.txt": key, "a.py": "session = 1\n"}
    embedder = FakeEmbedder()
    meaning = Meaning(embedder, None)
    stored = store(workspace, repo, files)
    plan = meaning.plan(workspace.engine, workspace.tenant_id, stored.id)
    assert (plan.pieces, plan.left_out) == (1, (".env", "notes.txt"))
    coverage = prepare(meaning, workspace, stored.id)
    assert coverage == Coverage(pieces=4, prepared=1, left_out=3)
    assert coverage.missing == 0
    assert embedder.calls == [["a.py\nsession = 1\n"]]
    assert [item.path for item in ask(meaning, workspace, stored.id)] == ["a.py"]


def test_a_question_with_a_secret_is_never_sent(workspace: Workspace) -> None:
    embedder = FakeEmbedder()
    with pytest.raises(MeaningError, match="password or a key"):
        Meaning(embedder, None).locate(
            workspace.engine, workspace.tenant_id, 'Log in with password = "h4rd2gue55".'
        )
    assert embedder.calls == []


def test_a_stopped_preparation_continues_where_it_was(workspace: Workspace, repo: GitRepo) -> None:
    embedder = FakeEmbedder(most_texts=1)
    meaning = Meaning(embedder, None)
    stored = store(workspace, repo, FILES)
    seen: list[tuple[int, int]] = []

    def stop(done: int, total: int) -> None:
        seen.append((done, total))
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        meaning.prepare(workspace.engine, workspace.tenant_id, stored.id, stop)
    assert seen == [(1, 3)]
    with workspace.engine.connect() as connection:
        coverage = meaning.coverage(connection, workspace.tenant_id, stored.id)
    assert (coverage.prepared, coverage.missing) == (1, 2)
    assert prepare(meaning, workspace, stored.id).missing == 0
    assert len(embedder.calls) == 3


def test_calls_stay_within_the_limits_of_the_service(workspace: Workspace, repo: GitRepo) -> None:
    embedder = FakeEmbedder(most_texts=2)
    stored = store(workspace, repo, {f"{n}.py": f"x = {n}\n" for n in range(5)})
    prepare(Meaning(embedder, None), workspace, stored.id)
    assert [len(call) for call in embedder.calls] == [2, 2, 1]

    embedder = FakeEmbedder(model="m2")
    embedder.most_bytes = len("0.py\nx = 0\n") * 3
    prepare(Meaning(embedder, None), workspace, stored.id)
    assert [len(call) for call in embedder.calls] == [3, 2]


def test_a_very_long_text_is_cut_between_characters(workspace: Workspace, repo: GitRepo) -> None:
    embedder = FakeEmbedder()
    text = "é" * 4_000
    stored = store(workspace, repo, {"a.txt": text})
    prepare(Meaning(embedder, None), workspace, stored.id)
    (sent,) = embedder.calls[0]
    assert MAX_TEXT_BYTES - 2 < len(sent.encode()) <= MAX_TEXT_BYTES
    assert f"a.txt\n{text}".startswith(sent)


def test_each_call_is_recorded_and_counts_for_the_monthly_limit(
    workspace: Workspace, repo: GitRepo
) -> None:
    embedder = FakeEmbedder(most_texts=1)
    meaning = Meaning(embedder, Decimal("0.115"))
    stored = store(workspace, repo, FILES)
    with pytest.raises(MeaningError, match=r"monthly limit of \$0\.115\.$"):
        prepare(meaning, workspace, stored.id)  # The third could reach $0.12.
    assert len(embedder.calls) == 2
    run = model_run.c
    with workspace.engine.connect() as connection:
        assert spent_this_month(connection, workspace.tenant_id) == Decimal("0.02")
        rows = connection.execute(
            sa.select(run.task, run.status, run.old_version_id, run.input_tokens, run.output).where(
                run.tenant_id == workspace.tenant_id
            )
        ).all()
    assert rows == [("embedding", "valid", None, 5, "")] * 2


def test_passing_problems_are_tried_again_and_others_are_not(
    workspace: Workspace, repo: GitRepo, no_waiting: list[float]
) -> None:
    stored = store(workspace, repo, FILES)
    busy = ModelError("rate_limit_exceeded", retry_after=7)
    embedder = FakeEmbedder(busy, busy)
    assert prepare(Meaning(embedder, None), workspace, stored.id).missing == 0
    assert (len(embedder.calls), no_waiting) == (3, [7, 7])

    embedder = FakeEmbedder(ModelError("invalid_api_key"), model="m2")
    with pytest.raises(MeaningError, match="invalid_api_key"):
        prepare(Meaning(embedder, None), workspace, stored.id)
    assert len(embedder.calls) == 1

    embedder = FakeEmbedder(*[busy] * 9, model="m3")
    with pytest.raises(MeaningError):
        prepare(Meaning(embedder, None), workspace, stored.id)
    assert len(embedder.calls) == ATTEMPTS

    embedder = FakeEmbedder(ModelError("rate_limit_exceeded", retry_after=600), model="m4")
    with pytest.raises(MeaningError):
        prepare(Meaning(embedder, None), workspace, stored.id)
    assert len(embedder.calls) == 1


def test_an_unknown_cost_keeps_the_highest_one(workspace: Workspace) -> None:
    lost = ModelError("connection_lost", may_have_cost=True)
    free = ModelError("invalid_api_key")
    meaning = Meaning(FakeEmbedder(lost, free), None)
    for _ in range(2):
        with pytest.raises(MeaningError):
            meaning.locate(workspace.engine, workspace.tenant_id, "session")
    with workspace.engine.connect() as connection:
        assert spent_this_month(connection, workspace.tenant_id) == Decimal("0.10")


def test_the_same_question_is_paid_once(workspace: Workspace, stranger: Workspace) -> None:
    embedder = FakeEmbedder()
    meaning = Meaning(embedder, None)
    with ThreadPoolExecutor(8) as pool:
        calls = [
            pool.submit(meaning.locate, workspace.engine, workspace.tenant_id, "session")
            for _ in range(8)
        ]
        assert {call.result() for call in calls} == {(1, 0, 0)}
    assert len(embedder.calls) == 1
    meaning.locate(stranger.engine, stranger.tenant_id, "session")
    assert len(embedder.calls) == 2  # Another tenant pays for its own.


def test_a_model_that_was_replaced_is_noticed(workspace: Workspace, repo: GitRepo) -> None:
    embedder = FakeEmbedder()
    stored = store(workspace, repo, FILES)
    prepare(Meaning(embedder, None), workspace, stored.id)
    embedder.size = 2
    with pytest.raises(MeaningError, match="another form"):
        Meaning(embedder, None).locate(workspace.engine, workspace.tenant_id, "session")
    more = store(workspace, repo, {"d.py": "x = 2\n"})
    with pytest.raises(MeaningError, match="another form"):
        prepare(Meaning(embedder, None), workspace, more.id)


def test_vectors_of_different_models_are_never_mixed(workspace: Workspace, repo: GitRepo) -> None:
    stored = store(workspace, repo, FILES)
    one, two = (Meaning(FakeEmbedder(model=name), None) for name in ("m1", "m2"))
    prepare(one, workspace, stored.id)
    with workspace.engine.connect() as connection:
        assert two.coverage(connection, workspace.tenant_id, stored.id) == Coverage(3, 0, 0)
    assert ask(two, workspace, stored.id) == ()
    assert len(ask(one, workspace, stored.id)) == 3


def test_other_tenants_and_other_snapshots_are_never_found(
    workspace: Workspace, stranger: Workspace, repo: GitRepo, tmp_path: Path
) -> None:
    meaning = Meaning(FakeEmbedder(), None)
    mine = store(workspace, repo, FILES)
    theirs = store(stranger, GitRepo(tmp_path / "theirs"), {"secret.py": "session = 1\n"})
    prepare(meaning, workspace, mine.id)
    prepare(meaning, stranger, theirs.id)
    newer = store(workspace, repo, {"a.py": "bread = 3\n"})
    prepare(meaning, workspace, newer.id)

    assert {item.path for item in ask(meaning, workspace, mine.id)} == FILES.keys()
    assert "PATIENCE = 60\n" not in {x.text for x in ask(meaning, workspace, newer.id)}
    assert [item.path for item in ask(meaning, stranger, theirs.id)] == ["secret.py"]
    for action in (
        lambda: prepare(meaning, workspace, theirs.id),
        lambda: ask(meaning, workspace, theirs.id),
        lambda: meaning.plan(workspace.engine, workspace.tenant_id, theirs.id),
    ):
        with pytest.raises(NotFoundError):
            action()


def test_the_database_refuses_a_vector_for_a_piece_of_another_tenant(
    workspace: Workspace, stranger: Workspace, repo: GitRepo
) -> None:
    meaning = Meaning(FakeEmbedder(), None)
    stored = store(workspace, repo, FILES)
    prepare(meaning, workspace, stored.id)
    piece = ask(meaning, workspace, stored.id)[0].chunk_id
    with pytest.raises(sa.exc.IntegrityError), workspace.engine.begin() as connection:
        connection.execute(
            sa.insert(chunk_embedding).values(
                tenant_id=stranger.tenant_id, space="s", chunk_id=piece, embedding=[1.0]
            )
        )
