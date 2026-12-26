"""Turn texts into lists of numbers, so that texts with a similar meaning get similar lists.

OpenAI's interface, checked against its documentation on 2026-12-24. Programs that run models on
this computer, such as Ollama, offer the same one.
"""

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx2
from pydantic import SecretStr

from specdiff.models.openai import read_error
from specdiff.models.provider import ModelError

Numbers = tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Embedded:
    vectors: tuple[Numbers, ...]  # One for each text, in the same order. Each has length 1.
    reported_model: str
    input_tokens: int


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def is_local(self) -> bool:
        """Whether texts stay on this computer."""

    @property
    def most_texts(self) -> int:
        """In one call."""

    @property
    def most_bytes(self) -> int:
        """In one call. A token has at least one byte, so this limits tokens too."""

    def highest_cost(self, texts: Sequence[str]) -> Decimal:
        """An amount in US dollars that one call cannot exceed."""

    def cost(self, input_tokens: int) -> Decimal: ...

    def embed(self, texts: Sequence[str]) -> Embedded:
        """Make one call, without retrying. Raises ModelError."""


def fingerprint(embedder: Embedder, texts: Sequence[str]) -> str:
    parts = ["embedding", embedder.name, embedder.model, list(texts)]
    return sha256(json.dumps(parts).encode()).hexdigest()


# US dollars for a million tokens on 2026-12-24, and how many numbers a vector has.
OPENAI_MODELS = {
    "text-embedding-3-small": (Decimal("0.02"), 1536),
    "text-embedding-3-large": (Decimal("0.13"), 3072),
}
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_MILLION = Decimal(1_000_000)


class _Service:
    """What both kinds of service have in common."""

    name: str
    is_local: bool
    most_texts: int
    most_bytes: int

    def __init__(
        self,
        model: str,
        base_url: str,
        *,
        key: SecretStr | None,
        price: Decimal,
        size: int | None,
        seconds: float,
    ) -> None:
        self.model = model
        self._url = f"{base_url.rstrip('/')}/embeddings"
        self._key = key
        self._price = price
        self._size = size
        self._timeout = httpx2.Timeout(seconds, connect=10)

    def highest_cost(self, texts: Sequence[str]) -> Decimal:
        return self.cost(sum(len(text.encode()) for text in texts))

    def cost(self, input_tokens: int) -> Decimal:
        return input_tokens * self._price / _MILLION

    def embed(self, texts: Sequence[str]) -> Embedded:
        body = {"model": self.model, "input": list(texts), "encoding_format": "float"}
        headers = {}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key.get_secret_value()}"
        try:
            # A proxy from the environment must not receive what should stay on this computer.
            with httpx2.Client(
                timeout=self._timeout, follow_redirects=False, trust_env=not self.is_local
            ) as client:
                response = client.post(self._url, json=body, headers=headers)
        except (httpx2.ConnectError, httpx2.ConnectTimeout):
            raise ModelError("not_reachable", retry_after=1) from None
        except httpx2.HTTPError:
            raise ModelError("connection_lost", may_have_cost=True) from None
        if response.status_code != 200:
            raise read_error(response)
        try:
            return _read(response.json(), len(texts), self._size)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            raise ModelError("unreadable_reply", may_have_cost=True) from None


class OpenAIEmbedder(_Service):
    name = "openai"
    is_local = False
    most_texts = 2048
    most_bytes = 300_000

    def __init__(
        self, key: SecretStr, model: str, base_url: str = "https://api.openai.com/v1"
    ) -> None:
        if model not in OPENAI_MODELS:
            raise ValueError(
                f"no price is known for this model; choose one of {sorted(OPENAI_MODELS)}"
            )
        price, size = OPENAI_MODELS[model]
        super().__init__(model, base_url, key=key, price=price, size=size, seconds=90)


class LocalEmbedder(_Service):
    """A program on this computer. It costs nothing, and the texts stay here."""

    name = "local"
    is_local = True
    most_texts = 32  # Without a graphics card, a larger call could take minutes.
    most_bytes = 150_000

    def __init__(self, model: str, base_url: str) -> None:
        if not is_loopback(base_url):
            raise ValueError("the address must be on this computer, such as http://127.0.0.1:11434")
        super().__init__(model, base_url, key=None, price=Decimal(0), size=None, seconds=300)


class SimulatedEmbedder:
    """Counts words instead of asking a model, to try the screens. It knows nothing of meaning."""

    name = "simulated"
    model = "word-counts"
    is_local = True
    most_texts = 1000
    most_bytes = 10_000_000

    def highest_cost(self, texts: Sequence[str]) -> Decimal:
        return Decimal(0)

    def cost(self, input_tokens: int) -> Decimal:
        return Decimal(0)

    def embed(self, texts: Sequence[str]) -> Embedded:
        return Embedded(tuple(_count_words(text) for text in texts), self.model, 0)


def is_loopback(address: str) -> bool:
    try:
        parts = urlsplit(address)
        return parts.scheme == "http" and parts.hostname in LOOPBACK and parts.username is None
    except ValueError:
        return False


def _read(body: dict[str, Any], expected: int, size: int | None) -> Embedded:
    items = sorted(body["data"], key=lambda item: int(item["index"]))
    if [item["index"] for item in items] != list(range(expected)):
        raise ValueError("not one vector for each text")
    vectors = tuple(_unit([float(x) for x in item["embedding"]]) for item in items)
    if len({len(vector) for vector in vectors}) != 1 or (size and len(vectors[0]) != size):
        raise ValueError("vectors of an unexpected size")
    usage = body.get("usage") or {}
    return Embedded(vectors, str(body["model"])[:200], int(usage.get("prompt_tokens") or 0))


def _unit(vector: Sequence[float]) -> Numbers:
    length = math.sqrt(math.fsum(x * x for x in vector))
    if not (math.isfinite(length) and length > 0):
        raise ValueError("a vector without a direction")
    return tuple(x / length for x in vector)


def _count_words(text: str) -> Numbers:
    counts = [0.0] * 256
    counts[0] = 0.01  # A text without words needs a direction too.
    for word in re.findall(r"[a-z]{3,}", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()):
        counts[sha256(word.encode()).digest()[0]] += 1
    return _unit([math.sqrt(count) for count in counts])
