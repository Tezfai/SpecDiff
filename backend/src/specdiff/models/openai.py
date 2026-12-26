"""Calls to the OpenAI Responses API. Checked against its documentation on 2026-12-24."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

import httpx2
from pydantic import SecretStr

from specdiff.models.provider import ModelError, ModelRequest, Reply

Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True, slots=True)
class Price:
    """US dollars for a million tokens."""

    input: Decimal
    cached: Decimal
    output: Decimal


# Standard prices on 2026-12-24. A model without a price is refused, because its cost has no limit.
PRICES = {
    "gpt-6-luna": Price(Decimal("0.10"), Decimal("0.01"), Decimal("0.50")),
    "gpt-6.1-terra": Price(Decimal("1.00"), Decimal("0.05"), Decimal("5.00")),
    "gpt-6.2-sol": Price(Decimal("2.00"), Decimal("0.10"), Decimal("10.00")),
}
_MILLION = Decimal(1_000_000)
# Room for what OpenAI may add around a request. Its documentation gives no number.
_HIDDEN_TOKENS = 2_000
_TIMEOUT = httpx2.Timeout(90, connect=10)
# These cannot be fixed by waiting a moment, although they share status 429 with rate limits.
_BILLING = re.compile(r"quota|billing|spend_limit|usage_limit|credit")


class OpenAIProvider:
    name = "openai"

    def __init__(
        self,
        key: SecretStr,
        model: str,
        effort: Effort = "low",
        base_url: str = "https://api.openai.com/v1",
    ) -> None:
        if model not in PRICES:
            raise ValueError(f"no price is known for this model; choose one of {sorted(PRICES)}")
        self.model = model
        self.settings: Mapping[str, str] = {"effort": effort}
        self._price = PRICES[model]
        self._key = key
        self._url = f"{base_url.rstrip('/')}/responses"

    def highest_cost(self, request: ModelRequest) -> Decimal:
        # A token has at least one byte, so this is far more than the text and schema can need.
        size = len(json.dumps(self._body(request), ensure_ascii=False).encode()) + _HIDDEN_TOKENS
        return self._sum(input=size, cached=0, output=request.max_output_tokens)

    def cost(self, reply: Reply) -> Decimal:
        fresh = max(0, reply.input_tokens - reply.cached_tokens)
        return self._sum(input=fresh, cached=reply.cached_tokens, output=reply.output_tokens)

    def _sum(self, *, input: int, cached: int, output: int) -> Decimal:
        price = self._price
        return (input * price.input + cached * price.cached + output * price.output) / _MILLION

    def _body(self, request: ModelRequest) -> dict[str, Any]:
        return {
            "model": self.model,
            "instructions": request.instructions,
            "input": request.text,
            "max_output_tokens": request.max_output_tokens,
            "reasoning": {"effort": self.settings["effort"]},
            "store": False,
            # The project's own settings could otherwise choose a tier with other prices.
            "service_tier": "default",
            # Without marked places to cache, nothing is written to the cache, which costs extra.
            "prompt_cache_options": {"mode": "explicit"},
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": request.schema_name,
                    "strict": True,
                    "schema": request.schema,
                }
            },
        }

    def ask(self, request: ModelRequest) -> Reply:
        headers = {"Authorization": f"Bearer {self._key.get_secret_value()}"}
        try:
            with httpx2.Client(timeout=_TIMEOUT, follow_redirects=False) as client:
                response = client.post(self._url, json=self._body(request), headers=headers)
        except (httpx2.ConnectError, httpx2.ConnectTimeout):
            raise ModelError("not_reachable", retry_after=1) from None
        except httpx2.HTTPError:
            # The request may have arrived, and then it is billed.
            raise ModelError("connection_lost", may_have_cost=True) from None
        if response.status_code != 200:
            raise read_error(response)
        try:
            return _reply(response.json())
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ModelError("unreadable_reply", may_have_cost=True) from None


def _reply(body: dict[str, Any]) -> Reply:
    parts = [
        part for item in body["output"] if item["type"] == "message" for part in item["content"]
    ]
    text = "".join(part["text"] for part in parts if part["type"] == "output_text")
    outcome: Literal["answer", "refused", "incomplete"] = "answer"
    if any(part["type"] == "refusal" for part in parts):
        outcome = "refused"
    elif body["status"] != "completed":
        outcome = "incomplete"
    usage = body["usage"]
    return Reply(
        outcome,
        text,
        reported_model=str(body["model"])[:200],
        input_tokens=int(usage["input_tokens"]),
        cached_tokens=int(usage["input_tokens_details"]["cached_tokens"]),
        output_tokens=int(usage["output_tokens"]),
    )


def read_error(response: httpx2.Response) -> ModelError:
    try:
        found = str(response.json()["error"]["code"] or "")
    except (ValueError, KeyError, TypeError):
        found = ""
    # Only a plain word is kept, because messages can repeat parts of the request or the key.
    code = found if re.fullmatch(r"[a-z_]{1,60}", found) else f"http_{response.status_code}"
    temporary = response.status_code in (429, 500, 502, 503, 504)
    if not temporary or _BILLING.search(code):
        return ModelError(code)
    wait = response.headers.get("retry-after", "1")
    # It can also be a date. Treat that as a long wait.
    return ModelError(code, retry_after=float(wait) if re.fullmatch(r"\d{1,6}", wait) else 60)
