"""Hourly summary of session activity for administrators."""

from collections import Counter
from collections.abc import Iterable

REPORT_INTERVAL_SECONDS = 3600


def summarize_sessions(events: Iterable[str]) -> dict[str, int]:
    """Count session events such as "started", "refreshed" and "expired"."""
    return dict(Counter(events))
