"""Measured quality of this version of SpecDiff, as shown on the metrics screen.

`evals/publish.py` writes `quality.json` from labeled documents, and `scripts/check.py` fails if the
file no longer matches what the code does. Never edit the file by hand.
"""

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

QUALITY_FILE = Path(__file__).with_name("quality.json")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Result(_Strict):
    system: str
    role: Literal["baseline", "rules", "ai"]  # "baseline" is a simpler method to beat.
    value: float = Field(ge=0, le=1)
    counts: str
    mistakes: str | None = None


class Measurement(_Strict):
    id: str
    title: str
    measure: str
    target: float | None  # Set before measuring. None if there is none.
    cases: str
    results: tuple[Result, ...]
    note: str | None = None


class SearchMethod(_Strict):
    """One way to find what a change affects. Shares are between 0 and 1."""

    system: str
    role: Literal["baseline", "rules", "ai"]
    found_5: float = Field(ge=0, le=1)  # Of all affected places, among the first 5 results.
    found_10: float = Field(ge=0, le=1)
    found_20: float = Field(ge=0, le=1)
    useful: float = Field(ge=0, le=1)  # Of the first 10 results, how many are affected.
    first_right: float = Field(ge=0, le=1)  # Mean reciprocal rank: 1 if always the first result.
    milliseconds: int  # For one change, the median. Measured once, on one computer.
    highest_dollars: float  # That one change can have cost. 0 if nothing is sent.


class SearchMethods(_Strict):
    cases: str
    methods: tuple[SearchMethod, ...]
    note: str


class ModelSpeed(_Strict):
    model: str
    calls: int
    dollars_per_call: float
    median_seconds: float


class NotMeasured(_Strict):
    title: str
    target: str
    reason: str


class Quality(_Strict):
    model_measured_on: date  # Calls to a model cost money, so they are not repeated each time.
    limits: str
    measurements: tuple[Measurement, ...]
    search_methods: SearchMethods
    model_speed: ModelSpeed
    not_measured: tuple[NotMeasured, ...]


@lru_cache
def load_quality() -> Quality:
    return Quality.model_validate_json(QUALITY_FILE.read_bytes())
