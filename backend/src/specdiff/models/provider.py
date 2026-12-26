"""What SpecDiff asks of a language model, whoever provides it.

A request holds text only. It has no tools, no credentials and no way to reach other data, so text
that tries to give the model orders can at most cause a wrong answer.
"""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Any, Literal, Protocol


@dataclass(frozen=True, slots=True)
class ModelRequest:
    instructions: str  # Written by SpecDiff.
    text: str  # Untrusted.
    schema_name: str
    schema: Mapping[str, Any]
    max_output_tokens: int


@dataclass(frozen=True, slots=True)
class Reply:
    outcome: Literal["answer", "refused", "incomplete"]
    text: str
    reported_model: str | None = None  # Can be more exact than the name that was asked for.
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0


class ModelError(Exception):
    """No reply. `code` is a short word and never holds text from the request or a credential."""

    def __init__(
        self, code: str, *, retry_after: float | None = None, may_have_cost: bool = False
    ) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after  # Seconds. None if trying again soon cannot help.
        self.may_have_cost = may_have_cost


class InvalidAnswerError(ValueError):
    """The model's answer breaks the contract. The message names the rule and quotes nothing."""


class Provider(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def settings(self) -> Mapping[str, str]: ...

    def highest_cost(self, request: ModelRequest) -> Decimal:
        """An amount in US dollars that one call cannot exceed."""

    def cost(self, reply: Reply) -> Decimal: ...

    def ask(self, request: ModelRequest) -> Reply:
        """Make one call, without retrying. Raises ModelError."""


def fingerprint(provider: Provider, request: ModelRequest) -> str:
    """Equal for two calls only if everything that can affect the answer is equal."""
    parts = [provider.name, provider.model, dict(provider.settings), asdict(request)]
    return sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


class SimulatedProvider:
    """Answers without a model, to try the screens. It always says that it cannot tell."""

    name = "simulated"
    model = "none"
    settings: Mapping[str, str] = {}

    def __init__(self, answer: str) -> None:
        self._answer = answer

    def highest_cost(self, request: ModelRequest) -> Decimal:
        return Decimal(0)

    def cost(self, reply: Reply) -> Decimal:
        return Decimal(0)

    def ask(self, request: ModelRequest) -> Reply:
        return Reply("answer", self._answer)
