"""The clients for embeddings against a small local server. Nothing here reaches OpenAI."""

import math
from decimal import Decimal
from typing import Any

import pytest
from pydantic import SecretStr
from test_openai import KEY, Server, server

from specdiff.models.embedding import (
    OPENAI_MODELS,
    LocalEmbedder,
    OpenAIEmbedder,
    SimulatedEmbedder,
    fingerprint,
    is_loopback,
)
from specdiff.models.provider import ModelError

__all__ = ["server"]  # A fixture.
SMALL = "text-embedding-3-small"


def body(*vectors: list[Any], **changes: Any) -> dict[str, Any]:
    data = [{"object": "embedding", "index": i, "embedding": x} for i, x in enumerate(vectors)]
    usage = {"prompt_tokens": 7, "total_tokens": 7}
    return {"object": "list", "data": data, "model": "exact-name", "usage": usage} | changes


def local(server: Server) -> LocalEmbedder:
    return LocalEmbedder("some-model", server.url)


def test_one_request_sends_the_texts_and_nothing_else(server: Server) -> None:
    size = OPENAI_MODELS[SMALL][1]
    server.answer = body([1.0] * size, [2.0] + [0.0] * (size - 1))
    found = OpenAIEmbedder(SecretStr(KEY), SMALL, server.url).embed(["one", "zwei ü"])

    [(path, headers, sent)] = server.requests
    assert path == "/v1/embeddings"
    assert headers["authorization"] == f"Bearer {KEY}"
    assert sent == {"model": SMALL, "input": ["one", "zwei ü"], "encoding_format": "float"}
    assert (found.input_tokens, found.reported_model) == (7, "exact-name")
    assert [len(vector) for vector in found.vectors] == [size, size]
    assert all(math.isclose(math.hypot(*vector), 1) for vector in found.vectors)


def test_a_local_program_gets_no_key_and_no_proxy(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    server.answer = body([3, 4], usage=None)
    found = local(server).embed(["one"])
    assert found.vectors == ((0.6, 0.8),)
    assert found.input_tokens == 0
    assert "authorization" not in server.requests[0][1]


def test_vectors_are_put_in_the_order_of_the_texts(server: Server) -> None:
    answer = body([1, 0], [0, 1])
    answer["data"].reverse()
    server.answer = answer
    assert local(server).embed(["one", "two"]).vectors == ((1, 0), (0, 1))


@pytest.mark.parametrize(
    "answer",
    [
        b"<html>",
        [],
        {},
        body([1, 0]),  # One for two texts.
        body([1, 0], [0, 1], [1, 1]),
        body([1, 0], [1, 0, 0]),
        body([1, 0], [0, 0]),
        body([1, 0], [float("nan"), 1]),
        body([1, 0], ["x", 1]),
        body([1, 0], []),
        {**body([1, 0], [0, 1]), "data": [{"index": 0, "embedding": [1, 0]}] * 2},
    ],
)
def test_an_unusable_reply_is_refused(server: Server, answer: Any) -> None:
    server.answer = answer
    with pytest.raises(ModelError) as error:
        local(server).embed(["one", "two"])
    assert (error.value.code, error.value.may_have_cost) == ("unreadable_reply", True)


def test_a_vector_of_another_size_than_documented_is_refused(server: Server) -> None:
    server.answer = body([1.0, 0.0])
    with pytest.raises(ModelError, match="unreadable_reply"):
        OpenAIEmbedder(SecretStr(KEY), SMALL, server.url).embed(["one"])


def test_errors_say_whether_waiting_helps_and_whether_it_cost(server: Server) -> None:
    server.status, server.headers = 429, {"Retry-After": "3"}
    server.answer = {"error": {"code": "rate_limit_exceeded", "message": KEY}}
    with pytest.raises(ModelError) as error:
        local(server).embed(["one"])
    assert (error.value.retry_after, error.value.may_have_cost) == (3, False)
    assert KEY not in repr(error.value)

    server.hang_up = True
    with pytest.raises(ModelError) as error:
        local(server).embed(["one"])
    assert (error.value.code, error.value.may_have_cost) == ("connection_lost", True)

    with pytest.raises(ModelError) as error:
        LocalEmbedder("m", "http://127.0.0.1:1/v1").embed(["one"])
    assert (error.value.code, error.value.may_have_cost) == ("not_reachable", False)


def test_cost_follows_the_price_list() -> None:
    small, large = (OpenAIEmbedder(SecretStr(KEY), model) for model in OPENAI_MODELS)
    assert small.cost(1_000_000) == Decimal("0.02")
    assert large.cost(1_000_000) == Decimal("0.13")
    # A token has at least one byte, and ü has two.
    assert small.highest_cost(["ab", "ü"]) == small.cost(4)
    assert LocalEmbedder("m", "http://localhost:11434/v1").highest_cost(["ab"]) == 0


def test_a_model_without_a_price_is_refused() -> None:
    with pytest.raises(ValueError, match="no price"):
        OpenAIEmbedder(SecretStr(KEY), "text-embedding-9")


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("http://127.0.0.1:11434/v1", True),
        ("http://localhost/v1", True),
        ("http://[::1]:8080", True),
        ("http://192.168.1.5:11434/v1", False),
        ("https://api.example.com/v1", False),
        ("http://localhost.example.com/v1", False),
        ("http://127.0.0.1@example.com/v1", False),
        ("http://user@127.0.0.1/v1", False),
        ("file://localhost/x", False),
        ("http://[bad", False),
    ],
)
def test_a_local_program_must_be_on_this_computer(address: str, expected: bool) -> None:
    assert is_loopback(address) is expected
    if not expected:
        with pytest.raises(ValueError, match="on this computer"):
            LocalEmbedder("m", address)


def test_the_simulated_model_only_counts_words() -> None:
    model = SimulatedEmbedder()
    one, two, other, empty = model.embed(
        ["session timeout", "sessionTimeout", "bake bread", ""]
    ).vectors
    assert one == two != other
    assert all(math.isclose(math.hypot(*vector), 1) for vector in (one, other, empty))


def test_the_fingerprint_covers_everything_that_can_change_an_answer() -> None:
    small, large = (OpenAIEmbedder(SecretStr(KEY), model) for model in OPENAI_MODELS)
    other = LocalEmbedder(SMALL, "http://localhost/v1")
    prints = {
        fingerprint(small, ["a", "b"]),
        fingerprint(small, ["b", "a"]),
        fingerprint(small, ["ab"]),
        fingerprint(large, ["a", "b"]),
        fingerprint(other, ["a", "b"]),
    }
    assert len(prints) == 5
    assert fingerprint(small, ["a"]) == fingerprint(small, ["a"])
