"""The OpenAI client against a small local server. Nothing here reaches OpenAI."""

import json
import threading
from collections.abc import Iterator
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from pydantic import SecretStr

from specdiff.models.openai import OpenAIProvider
from specdiff.models.provider import ModelError, ModelRequest, Reply, fingerprint

KEY = "test-key-123"
REQUEST = ModelRequest("Compare.", "{}", "change_classifier", {"type": "object"}, 1000)


def body(**changes: Any) -> dict[str, Any]:
    return {
        "model": "gpt-6.2-sol",
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": []},
            {"type": "message", "content": [{"type": "output_text", "text": '{"a": 1}'}]},
        ],
        "usage": {
            "input_tokens": 1000,
            "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 0},
            "output_tokens": 300,
            "output_tokens_details": {"reasoning_tokens": 250},
        },
    } | changes


class Server:
    def __init__(self) -> None:
        self.status = 200
        self.headers: dict[str, str] = {}
        self.hang_up = False
        self.requests: list[tuple[str, dict[str, str], Any]] = []
        self.answer: Any = body()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                data = self.rfile.read(int(self.headers["content-length"]))
                sent = {name.lower(): value for name, value in self.headers.items()}
                outer.requests.append((self.path, sent, json.loads(data)))
                if outer.hang_up:
                    return
                answer = outer.answer
                if not isinstance(answer, bytes):
                    answer = json.dumps(answer).encode()
                self.send_response(outer.status)
                for name, value in outer.headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    thread = threading.Thread(target=server.http.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    yield server
    server.http.shutdown()
    server.http.server_close()
    thread.join()


def provider(server: Server, model: str = "gpt-6.2-sol") -> OpenAIProvider:
    return OpenAIProvider(SecretStr(KEY), model, base_url=server.url)


def failure(server: Server) -> ModelError:
    with pytest.raises(ModelError) as error:
        provider(server).ask(REQUEST)
    assert KEY not in repr(error.value)
    return error.value


def test_one_request_asks_for_text_only(server: Server) -> None:
    reply = provider(server).ask(REQUEST)

    assert reply == Reply("answer", '{"a": 1}', "gpt-6.2-sol", 1000, 200, 300)
    [(path, headers, sent)] = server.requests
    assert path == "/v1/responses"
    assert headers["authorization"] == f"Bearer {KEY}"
    assert sent == {
        "model": "gpt-6.2-sol",
        "instructions": "Compare.",
        "input": "{}",
        "max_output_tokens": 1000,
        "reasoning": {"effort": "low"},
        "store": False,
        "service_tier": "default",
        "prompt_cache_options": {"mode": "explicit"},
        "text": {
            "format": {
                "type": "json_schema",
                "name": "change_classifier",
                "strict": True,
                "schema": {"type": "object"},
            }
        },
    }


def test_a_refusal_and_a_cut_answer_are_not_answers(server: Server) -> None:
    refusal = {"type": "message", "content": [{"type": "refusal", "refusal": "No."}]}
    server.answer = body(output=[refusal])
    assert provider(server).ask(REQUEST).outcome == "refused"

    server.answer = body(status="incomplete", output=[])
    reply = provider(server).ask(REQUEST)
    assert (reply.outcome, reply.output_tokens) == ("incomplete", 300)


@pytest.mark.parametrize(
    ("status", "code", "headers", "retry_after"),
    [
        (429, "rate_limit_exceeded", {"Retry-After": "3"}, 3),
        (429, "rate_limit_exceeded", {}, 1),
        (429, "rate_limit_exceeded", {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, 60),
        (429, "rate_limit_exceeded", {"Retry-After": "nan"}, 60),
        (503, "server_is_overloaded", {}, 1),
        (500, None, {}, 1),
        (429, "insufficient_quota", {}, None),
        (429, "credit_balance_exhausted", {"Retry-After": "1"}, None),
        (429, "project_spend_limit_exceeded", {}, None),
        (400, "invalid_json_schema", {}, None),
        (401, "invalid_api_key", {}, None),
        (302, None, {"Location": "http://127.0.0.1:1/"}, None),
    ],
)
def test_only_passing_problems_are_worth_another_try(
    server: Server, status: int, code: str | None, headers: dict[str, str], retry_after: int | None
) -> None:
    server.status, server.headers = status, headers
    server.answer = {"error": {"code": code, "message": f"Key {KEY} is wrong"}}

    error = failure(server)

    assert (error.code, error.retry_after) == (code or f"http_{status}", retry_after)
    assert not error.may_have_cost
    assert len(server.requests) == 1


@pytest.mark.parametrize("answer", [b"<html>", [], {"error": "x"}, {"error": {"code": f"{KEY}!"}}])
def test_an_unknown_error_becomes_its_number(server: Server, answer: Any) -> None:
    server.status, server.answer = 400, answer

    assert failure(server).code == "http_400"


@pytest.mark.parametrize("answer", [b"<html>", [], {}, body(usage=None), body(output=[{}])])
def test_an_unreadable_reply_may_have_cost_money(server: Server, answer: Any) -> None:
    server.answer = answer

    error = failure(server)

    assert (error.code, error.may_have_cost, error.retry_after) == ("unreadable_reply", True, None)


def test_a_lost_connection_may_have_cost_money_but_no_connection_has_not(server: Server) -> None:
    server.hang_up = True
    error = failure(server)
    assert (error.code, error.may_have_cost, error.retry_after) == ("connection_lost", True, None)

    nowhere = OpenAIProvider(SecretStr(KEY), "gpt-6-luna", base_url="http://127.0.0.1:1")
    with pytest.raises(ModelError) as refused:
        nowhere.ask(REQUEST)
    assert (refused.value.code, refused.value.may_have_cost) == ("not_reachable", False)


def test_cost_follows_the_price_list(server: Server) -> None:
    client = provider(server)
    reply = client.ask(REQUEST)

    # 800 new input tokens at $2, 200 cached at $0.10 and 300 output at $10, for a million each.
    assert client.cost(reply) == Decimal("0.00462")
    assert client.highest_cost(REQUEST) > Decimal("0.01")  # The output alone.


def test_a_model_without_a_price_is_refused() -> None:
    with pytest.raises(ValueError, match="no price"):
        OpenAIProvider(SecretStr(KEY), "gpt-7")


def test_the_fingerprint_covers_everything_that_can_change_an_answer(server: Server) -> None:
    client = provider(server)
    others = [
        fingerprint(provider(server, "gpt-6-luna"), REQUEST),
        fingerprint(OpenAIProvider(SecretStr(KEY), "gpt-6.2-sol", "high"), REQUEST),
        fingerprint(client, ModelRequest("Judge.", "{}", "change_classifier", {}, 1000)),
        fingerprint(client, ModelRequest("Compare.", "{ }", "change_classifier", {}, 1000)),
    ]
    assert len({fingerprint(client, REQUEST), *others}) == 5
    other_key = OpenAIProvider(SecretStr("other"), "gpt-6.2-sol")
    assert fingerprint(other_key, REQUEST) == fingerprint(client, REQUEST)
